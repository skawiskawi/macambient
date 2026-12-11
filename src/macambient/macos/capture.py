from __future__ import annotations

import asyncio
import contextlib
import ctypes
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

import CoreMedia
import Foundation
import numpy as np
import objc
import Quartz
import ScreenCaptureKit
from Quartz import CoreVideo

logger = logging.getLogger(__name__)

_BGRA_PIXEL_FORMAT = 0x42475241  # kCVPixelFormatType_32BGRA
_STREAM_OUTPUT_SCREEN = 0  # SCStreamOutputTypeScreen
_STREAM_OUTPUT_AUDIO = 1  # SCStreamOutputTypeAudio

_SC_STREAM_PROTOCOLS: list[Any] = []
for _proto_name in ("SCStreamOutput", "SCStreamDelegate"):
    with contextlib.suppress(objc.error):
        _SC_STREAM_PROTOCOLS.append(objc.protocolNamed(_proto_name))


class _SCStreamDelegate(Foundation.NSObject, protocols=_SC_STREAM_PROTOCOLS):  # type: ignore[misc, call-arg]
    """Receives GPU-paced video frames and system audio PCM from SCStream."""

    def initWithVideoCallback_audioCallback_stopCallback_(
        self,
        video_cb: Any,
        audio_cb: Any,
        stop_cb: Any,
    ) -> Any:
        self = objc.super(_SCStreamDelegate, self).init()
        if self is None:
            return None
        self._video_cb = video_cb
        self._audio_cb = audio_cb
        self._stop_cb = stop_cb
        return self

    def stream_didOutputSampleBuffer_ofType_(
        self,
        _stream: Any,
        sample_buffer: Any,
        output_type: int,
    ) -> None:
        with objc.autorelease_pool():
            if output_type == _STREAM_OUTPUT_SCREEN:
                pixel_buffer = CoreMedia.CMSampleBufferGetImageBuffer(sample_buffer)
                if pixel_buffer is not None:
                    self._video_cb(pixel_buffer)
            elif output_type == _STREAM_OUTPUT_AUDIO and self._audio_cb is not None:
                self._audio_cb(sample_buffer)

    def stream_didStopWithError_(self, _stream: Any, error: Any) -> None:
        logger.warning("SCStream stopped with error: %s", error)
        if self._stop_cb is not None:
            self._stop_cb(error)


class MacScreenCapture:
    """macOS screen & system audio capture via continuous SCStream with screenshot fallback."""

    def __init__(
        self,
        display_index: int = 0,
        width: int = 160,
        height: int = 90,
        fps: float = 6.0,
        prefer_stream: bool = True,
        capture_audio: bool = False,
        sample_rate: int = 48000,
        on_audio_samples: Callable[[np.ndarray], None] | None = None,
        frame_timeout: float = 2.0,
    ) -> None:
        self.display_index = display_index
        self.width = width
        self.height = height
        self.fps = max(0.5, fps)
        self.prefer_stream = prefer_stream
        self.capture_audio = capture_audio
        self.sample_rate = sample_rate
        self.on_audio_samples = on_audio_samples
        self.frame_timeout = frame_timeout

        self._filter: Any = None
        self._config: Any = None
        self._stream: Any = None
        self._delegate: Any = None
        self._stream_active: bool = False
        self._stream_fallback_used: bool = False
        self._audio_output_attached: bool = False
        self._display_id: int | None = None

        self._loop: asyncio.AbstractEventLoop | None = None
        self._frame_event: asyncio.Event | None = None
        self._frame_lock = threading.Lock()
        self._latest_frame: np.ndarray | None = None
        self._last_frame_ts: float = 0.0
        self._consecutive_failures: int = 0
        self._frames_captured: int = 0
        self.last_error: str | None = None

        self._color_space: Any = (
            Quartz.CGColorSpaceCreateWithName(Quartz.kCGColorSpaceSRGB)
            or Quartz.CGColorSpaceCreateDeviceRGB()
        )
        self._rgba_buf = bytearray(self.width * self.height * 4)

    def status(self) -> dict[str, Any]:
        if self._stream_active:
            backend = "sc_stream"
        elif self._filter is not None and self._config is not None:
            backend = "screenshot"
        else:
            backend = "idle"
        return {
            "active": backend != "idle",
            "backend": backend,
            "frames": self._frames_captured,
            "error": self.last_error,
        }

    def _on_stream_stopped_error(self, error: Any) -> None:
        self._stream_active = False
        self.last_error = str(error) if error is not None else "SCStream stopped"
        if self._loop is not None and self._frame_event is not None:
            self._loop.call_soon_threadsafe(self._frame_event.set)

    def _active_display_id(self) -> int | None:
        with objc.autorelease_pool():
            if self.display_index == 0:
                main_id = int(Quartz.CGMainDisplayID())
                if main_id > 0:
                    return main_id
            err, displays, count = Quartz.CGGetActiveDisplayList(16, None, None)
            if err != 0 or not displays or count == 0:
                return None
            idx = min(self.display_index, len(displays) - 1)
            return int(displays[idx])

    def _start_shareable_content_query(
        self, loop: asyncio.AbstractEventLoop, fut: asyncio.Future[Any]
    ) -> None:
        def on_content(content: Any, error: Any) -> None:
            if fut.done():
                return
            if error is not None:
                loop.call_soon_threadsafe(
                    fut.set_exception,
                    RuntimeError(
                        f"ScreenCaptureKit error: {error}. "
                        "Verify Screen Recording permission in macOS System Settings."
                    ),
                )
            else:
                loop.call_soon_threadsafe(fut.set_result, content)

        with objc.autorelease_pool():
            ScreenCaptureKit.SCShareableContent.getShareableContentWithCompletionHandler_(
                on_content
            )

    def _build_stream_config(self, target_display: Any) -> tuple[Any, Any]:
        with objc.autorelease_pool():
            sc_filter = (
                ScreenCaptureKit.SCContentFilter.alloc().initWithDisplay_excludingWindows_(
                    target_display, []
                )
            )
            cfg = ScreenCaptureKit.SCStreamConfiguration.alloc().init()
            cfg.setWidth_(self.width)
            cfg.setHeight_(self.height)
            cfg.setShowsCursor_(False)
            if hasattr(cfg, "setCapturesAudio_"):
                cfg.setCapturesAudio_(bool(self.capture_audio))
            if hasattr(cfg, "setSampleRate_"):
                cfg.setSampleRate_(int(self.sample_rate))
            if hasattr(cfg, "setChannelCount_"):
                cfg.setChannelCount_(1)
            if hasattr(cfg, "setPixelFormat_"):
                cfg.setPixelFormat_(_BGRA_PIXEL_FORMAT)
            if hasattr(cfg, "setQueueDepth_"):
                cfg.setQueueDepth_(3)
            if hasattr(cfg, "setMinimumFrameInterval_"):
                timescale = max(1, int(round(self.fps * 10)))
                cfg.setMinimumFrameInterval_(CoreMedia.CMTimeMake(10, timescale))
            if hasattr(cfg, "setColorSpaceName_"):
                try:
                    cfg.setColorSpaceName_(Quartz.kCGColorSpaceSRGB)
                except (AttributeError, TypeError, ValueError) as exc:
                    logger.debug("Skipping setColorSpaceName_: %s", exc)
            return sc_filter, cfg

    def _handle_pixel_buffer(self, pixel_buffer: Any) -> None:
        lock_flag = int(getattr(CoreVideo, "kCVPixelBufferLock_ReadOnly", 1))
        if CoreVideo.CVPixelBufferLockBaseAddress(pixel_buffer, lock_flag) != 0:
            return
        try:
            width = int(CoreVideo.CVPixelBufferGetWidth(pixel_buffer))
            height = int(CoreVideo.CVPixelBufferGetHeight(pixel_buffer))
            bpr = int(CoreVideo.CVPixelBufferGetBytesPerRow(pixel_buffer))
            base = CoreVideo.CVPixelBufferGetBaseAddress(pixel_buffer)
            if base is None or width <= 0 or height <= 0 or bpr < width * 4:
                return

            size = bpr * height
            if hasattr(base, "as_buffer"):
                raw = np.frombuffer(base.as_buffer(size), dtype=np.uint8).reshape((height, bpr))
            elif isinstance(base, int):
                raw_buf = (ctypes.c_ubyte * size).from_address(base)
                raw = np.frombuffer(raw_buf, dtype=np.uint8).reshape((height, bpr))
            else:
                raw = np.frombuffer(base, dtype=np.uint8, count=size).reshape((height, bpr))

            bgra = raw[:, : width * 4].reshape((height, width, 4))
            rgb = np.ascontiguousarray(bgra[:, :, 2::-1])
            with self._frame_lock:
                self._latest_frame = rgb
                self._last_frame_ts = time.monotonic()
                self._frames_captured += 1
            self.last_error = None
            if self._loop is not None and self._frame_event is not None:
                self._loop.call_soon_threadsafe(self._frame_event.set)
        except Exception as exc:
            logger.debug("PixelBuffer extraction error: %s", exc)
        finally:
            CoreVideo.CVPixelBufferUnlockBaseAddress(pixel_buffer, lock_flag)

    def _handle_audio_buffer(self, sample_buffer: Any) -> None:
        if self.on_audio_samples is None or not self.capture_audio:
            return
        try:
            block_buf = CoreMedia.CMSampleBufferGetDataBuffer(sample_buffer)
            if block_buf is None:
                return
            total_len = int(CoreMedia.CMBlockBufferGetDataLength(block_buf))
            if total_len < 4:
                return

            out = bytearray(total_len)
            status = CoreMedia.CMBlockBufferCopyDataBytes(block_buf, 0, total_len, out)
            err_code = status[0] if isinstance(status, tuple) else int(status)
            if err_code != 0:
                return
            usable = (total_len // 4) * 4
            samples = np.frombuffer(out, dtype=np.float32, count=usable // 4)
            self.on_audio_samples(samples)
        except Exception as exc:
            logger.debug("Audio SampleBuffer extraction error: %s", exc)

    async def initialize(self) -> None:
        """Discovers displays and initializes SCStream (video + optional system audio)."""
        await self.close()
        loop = asyncio.get_running_loop()
        self._loop = loop
        self._frame_event = asyncio.Event()

        fut: asyncio.Future[Any] = loop.create_future()
        self._start_shareable_content_query(loop, fut)
        async with asyncio.timeout(5.0):
            content = await fut

        displays = content.displays()
        if not displays:
            raise RuntimeError("No active display detected by ScreenCaptureKit.")

        idx = min(self.display_index, len(displays) - 1)
        target_display = displays[idx]
        if self.display_index == 0:
            try:
                main_id = int(Quartz.CGMainDisplayID())
                for disp in displays:
                    if int(disp.displayID()) == main_id:
                        target_display = disp
                        break
            except Exception:
                pass
        self._display_id = int(target_display.displayID())
        self._filter, self._config = self._build_stream_config(target_display)
        self._consecutive_failures = 0

        if self.prefer_stream and not self._stream_fallback_used:
            started = await self._start_sc_stream(loop, include_audio=bool(self.capture_audio))
            if not started and self.capture_audio and self._config is not None:
                logger.warning("Retrying SCStream without system audio capture.")
                with objc.autorelease_pool():
                    if hasattr(self._config, "setCapturesAudio_"):
                        self._config.setCapturesAudio_(False)
                started = await self._start_sc_stream(loop, include_audio=False)
            if started:
                self.last_error = None
                logger.info(
                    "SCStream active on display %s (%dx%d @ %.1f FPS, audio=%s)",
                    self._display_id,
                    self.width,
                    self.height,
                    self.fps,
                    self._audio_output_attached and self.capture_audio,
                )
                return
            logger.warning("Falling back to SCScreenshotManager capture mode.")

    async def _start_sc_stream(
        self, loop: asyncio.AbstractEventLoop, include_audio: bool = False
    ) -> bool:
        try:
            with objc.autorelease_pool():
                delegate = (
                    _SCStreamDelegate.alloc().initWithVideoCallback_audioCallback_stopCallback_(
                        self._handle_pixel_buffer,
                        self._handle_audio_buffer,
                        self._on_stream_stopped_error,
                    )
                )
                stream = ScreenCaptureKit.SCStream.alloc().initWithFilter_configuration_delegate_(
                    self._filter, self._config, delegate
                )
                ok, err = stream.addStreamOutput_type_sampleHandlerQueue_error_(
                    delegate, _STREAM_OUTPUT_SCREEN, None, None
                )
                if not ok:
                    self.last_error = f"addStreamOutput(screen) failed: {err}"
                    logger.warning("addStreamOutput(screen) failed: %s", err)
                    return False

                if include_audio:
                    audio_ok, audio_err = stream.addStreamOutput_type_sampleHandlerQueue_error_(
                        delegate, _STREAM_OUTPUT_AUDIO, None, None
                    )
                    self._audio_output_attached = bool(audio_ok)
                    if not audio_ok:
                        logger.debug("Audio output not attached: %s", audio_err)
                else:
                    self._audio_output_attached = False

            start_fut: asyncio.Future[bool] = loop.create_future()

            def on_started(error: Any) -> None:
                if start_fut.done():
                    return
                if error is not None:
                    loop.call_soon_threadsafe(
                        start_fut.set_exception, RuntimeError(str(error))
                    )
                else:
                    loop.call_soon_threadsafe(start_fut.set_result, True)

            with objc.autorelease_pool():
                stream.startCaptureWithCompletionHandler_(on_started)

            async with asyncio.timeout(4.0):
                await start_fut
            self._delegate = delegate
            self._stream = stream
            self._stream_active = True
            return True
        except Exception as exc:
            self.last_error = str(exc)
            logger.warning("SCStream initialization failed: %s", exc)
            self._stream = None
            self._delegate = None
            self._stream_active = False
            self._audio_output_attached = False
            return False

    async def _push_stream_config(self) -> None:
        if not self._stream_active or self._stream is None or self._config is None:
            return
        loop = asyncio.get_running_loop()
        upd_fut: asyncio.Future[bool] = loop.create_future()

        def on_updated(error: Any) -> None:
            if not upd_fut.done():
                loop.call_soon_threadsafe(upd_fut.set_result, error is None)

        with objc.autorelease_pool():
            self._stream.updateConfiguration_completionHandler_(self._config, on_updated)
        try:
            async with asyncio.timeout(2.0):
                await upd_fut
        except TimeoutError:
            logger.warning("Timed out updating SCStream configuration.")

    async def set_fps(self, fps: float) -> None:
        clamped = max(0.5, min(60.0, float(fps)))
        if abs(clamped - self.fps) < 0.05:
            return
        self.fps = clamped
        if self._stream_active and self._config is not None:
            with objc.autorelease_pool():
                timescale = max(1, int(round(self.fps * 10)))
                self._config.setMinimumFrameInterval_(CoreMedia.CMTimeMake(10, timescale))
            await self._push_stream_config()

    async def set_audio_capture(self, enabled: bool) -> None:
        target = bool(enabled)
        if target == self.capture_audio:
            return
        self.capture_audio = target
        if (
            self._stream_active
            and self._config is not None
            and hasattr(self._config, "setCapturesAudio_")
        ):
            with objc.autorelease_pool():
                self._config.setCapturesAudio_(target)
            await self._push_stream_config()

    async def ensure_stream_running(self) -> None:
        """Starts SCStream if not running (used by audio-only music mode)."""
        if self._stream_active:
            return
        await self.initialize()

    async def close(self) -> None:
        if self._stream is not None and self._stream_active:
            loop = asyncio.get_running_loop()
            stop_fut: asyncio.Future[bool] = loop.create_future()

            def on_stopped(_error: Any) -> None:
                if not stop_fut.done():
                    loop.call_soon_threadsafe(stop_fut.set_result, True)

            try:
                with objc.autorelease_pool():
                    self._stream.stopCaptureWithCompletionHandler_(on_stopped)
                async with asyncio.timeout(2.0):
                    await stop_fut
            except Exception as exc:
                logger.debug("Error stopping SCStream: %s", exc)

        self._stream = None
        self._delegate = None
        self._stream_active = False
        self._stream_fallback_used = False
        self._audio_output_attached = False
        self._filter = None
        self._config = None
        with self._frame_lock:
            self._latest_frame = None

    async def grab_frame(self) -> np.ndarray | None:
        """Returns an (H, W, 3) uint8 sRGB NumPy array or None on transient timeout."""
        current_display = self._active_display_id()
        if (
            self._filter is None
            or self._config is None
            or (self.prefer_stream and not self._stream_active and self._consecutive_failures >= 3)
            or (self._display_id is not None and current_display not in (None, self._display_id))
        ):
            logger.info("Initializing or reconfiguring display capture.")
            await self.initialize()

        if self._stream_active and self._frame_event is not None:
            return await self._grab_from_stream()
        return await self._grab_screenshot()

    async def _grab_from_stream(self) -> np.ndarray | None:
        assert self._frame_event is not None
        with self._frame_lock:
            cached = self._latest_frame
            age = time.monotonic() - self._last_frame_ts

        if cached is not None and age < max(0.5, 2.0 / self.fps):
            self._frame_event.clear()
            return cached

        wait_limit = max(0.5, min(self.frame_timeout, 2.0 / self.fps))
        try:
            async with asyncio.timeout(wait_limit):
                await self._frame_event.wait()
            self._frame_event.clear()
        except TimeoutError:
            with self._frame_lock:
                if self._latest_frame is not None:
                    self._consecutive_failures = 0
                    return self._latest_frame
            self._consecutive_failures += 1
            if self._consecutive_failures >= 3:
                logger.warning(
                    "SCStream produced no frames; switching to SCScreenshotManager fallback."
                )
                self._stream_fallback_used = True
                if self._stream is not None and self._stream_active:
                    try:
                        loop = asyncio.get_running_loop()
                        stop_fut: asyncio.Future[bool] = loop.create_future()

                        def _on_stop(_err: Any) -> None:
                            if not stop_fut.done():
                                loop.call_soon_threadsafe(stop_fut.set_result, True)

                        with objc.autorelease_pool():
                            self._stream.stopCaptureWithCompletionHandler_(_on_stop)
                        async with asyncio.timeout(1.5):
                            await stop_fut
                    except Exception:
                        pass
                self._stream = None
                self._delegate = None
                self._stream_active = False
                self._consecutive_failures = 0
                return await self._grab_screenshot()
            return None

        self._consecutive_failures = 0
        with self._frame_lock:
            return self._latest_frame

    async def _grab_screenshot(self) -> np.ndarray | None:
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[np.ndarray | None] = loop.create_future()

        def on_image(cg_image: Any, error: Any) -> None:
            if fut.done():
                return
            if error is not None or cg_image is None:
                self.last_error = str(error) if error is not None else "Empty screenshot frame"
                logger.warning("Screenshot capture error: %s", self.last_error)
                loop.call_soon_threadsafe(fut.set_result, None)
                return
            try:
                rgb = self._cgimage_to_rgb(cg_image)
                self._frames_captured += 1
                self.last_error = None
                loop.call_soon_threadsafe(fut.set_result, rgb)
            except Exception as exc:
                self.last_error = str(exc)
                logger.warning("CGImage conversion failed: %s", exc)
                loop.call_soon_threadsafe(fut.set_result, None)

        with objc.autorelease_pool():
            ScreenCaptureKit.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(
                self._filter, self._config, on_image
            )

        try:
            async with asyncio.timeout(self.frame_timeout):
                frame = await fut
        except TimeoutError:
            self._consecutive_failures += 1
            self.last_error = "Screenshot capture timed out"
            logger.warning("Screenshot capture timed out (%d)", self._consecutive_failures)
            if self._consecutive_failures >= 3:
                await self.initialize()
            return None

        if frame is not None:
            self._consecutive_failures = 0
        else:
            self._consecutive_failures += 1
            if self._consecutive_failures >= 3:
                await self.initialize()
        return frame

    def _cgimage_to_rgb(self, cg_image: Any) -> np.ndarray:
        """Renders CGImage directly into a single reusable RGBA buffer."""
        with objc.autorelease_pool():
            w, h = self.width, self.height
            bitmap_info = (
                Quartz.kCGImageAlphaPremultipliedLast | Quartz.kCGBitmapByteOrder32Big
            )
            ctx = Quartz.CGBitmapContextCreate(
                self._rgba_buf, w, h, 8, w * 4, self._color_space, bitmap_info
            )
            if ctx is None:
                raise RuntimeError("Failed to create CGBitmapContext.")
            Quartz.CGContextSetBlendMode(ctx, Quartz.kCGBlendModeCopy)
            Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0, 0, w, h), cg_image)
            rgba = np.frombuffer(self._rgba_buf, dtype=np.uint8).reshape((h, w, 4))
            return np.ascontiguousarray(rgba[:, :, :3])