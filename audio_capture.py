from __future__ import annotations

import asyncio
import contextlib
import threading
import time
from collections.abc import Callable
from typing import Any

import CoreMedia
import Foundation
import numpy as np
import objc
import ScreenCaptureKit

try:
    _SC_OUTPUT_PROTOCOLS = [objc.protocolNamed("SCStreamOutput")]
except objc.error:
    _SC_OUTPUT_PROTOCOLS = []

try:
    _SC_DELEGATE_PROTOCOLS = [objc.protocolNamed("SCStreamDelegate")]
except objc.error:
    _SC_DELEGATE_PROTOCOLS = []


class _StereoAudioOutput(Foundation.NSObject, protocols=_SC_OUTPUT_PROTOCOLS):  # type: ignore[misc, call-arg]
    def initWithCallback_(self, callback: Callable[[Any], None]) -> Any:
        self = objc.super(_StereoAudioOutput, self).init()
        if self is None:
            return None
        self._callback = callback
        return self

    def stream_didOutputSampleBuffer_ofType_(
        self, _stream: Any, sample_buffer: Any, output_type: int
    ) -> None:
        if output_type == ScreenCaptureKit.SCStreamOutputTypeAudio:
            with objc.autorelease_pool():
                self._callback(sample_buffer)


class _StereoStreamDelegate(Foundation.NSObject, protocols=_SC_DELEGATE_PROTOCOLS):  # type: ignore[misc, call-arg]
    def initWithOnStop_(self, on_stop: Callable[[Any], None]) -> Any:
        self = objc.super(_StereoStreamDelegate, self).init()
        if self is None:
            return None
        self._on_stop = on_stop
        return self

    def stream_didStopWithError_(self, _stream: Any, error: Any) -> None:
        self._on_stop(error)


class MacStereoAudioCapture:
    """Przechwytuje systemowy dźwięk stereo (L/P, 48 kHz) przez natywny ScreenCaptureKit."""

    def __init__(self, sample_rate: int = 48000, buffer_size: int = 4096) -> None:
        self.sample_rate = int(sample_rate)
        self.buffer_size = int(buffer_size)

        self._lock = threading.Lock()
        self._ring_l = np.zeros(self.buffer_size, dtype=np.float32)
        self._ring_r = np.zeros(self.buffer_size, dtype=np.float32)
        self._has_signal = False
        self._last_sample_mono: float = 0.0

        self._stream: Any = None
        self._delegate: Any = None
        self._stream_delegate: Any = None
        self.running = False
        self.last_error: str | None = None

    def _on_stream_stopped(self, error: Any) -> None:
        if error is not None:
            self.last_error = f"Audio stream stopped: {error}"
        self.running = False
        self._stream = None
        with self._lock:
            self._ring_l.fill(0.0)
            self._ring_r.fill(0.0)
            self._has_signal = False

    async def start(self) -> None:
        if self.running:
            return
        self.last_error = None
        loop = asyncio.get_running_loop()

        content_fut: asyncio.Future[Any] = loop.create_future()

        def on_content(content: Any, error: Any) -> None:
            if content_fut.done():
                return
            if error is not None:
                loop.call_soon_threadsafe(
                    content_fut.set_exception, RuntimeError(f"SCShareableContent: {error}")
                )
            else:
                loop.call_soon_threadsafe(content_fut.set_result, content)

        with objc.autorelease_pool():
            ScreenCaptureKit.SCShareableContent.getShareableContentWithCompletionHandler_(
                on_content
            )
        content = await content_fut

        with objc.autorelease_pool():
            displays = content.displays()
            if not displays:
                raise RuntimeError("Brak aktywnego ekranu dla strumienia audio ScreenCaptureKit.")

            sc_filter = ScreenCaptureKit.SCContentFilter.alloc().initWithDisplay_excludingWindows_(
                displays[0], []
            )
            cfg = ScreenCaptureKit.SCStreamConfiguration.alloc().init()
            cfg.setWidth_(2)
            cfg.setHeight_(2)
            cfg.setMinimumFrameInterval_(CoreMedia.CMTimeMake(1, 1))
            cfg.setShowsCursor_(False)
            if hasattr(cfg, "setCapturesAudio_"):
                cfg.setCapturesAudio_(True)
            if hasattr(cfg, "setExcludesCurrentProcessAudio_"):
                cfg.setExcludesCurrentProcessAudio_(True)
            if hasattr(cfg, "setSampleRate_"):
                cfg.setSampleRate_(self.sample_rate)
            if hasattr(cfg, "setChannelCount_"):
                cfg.setChannelCount_(2)

            stream_delegate = _StereoStreamDelegate.alloc().initWithOnStop_(
                self._on_stream_stopped
            )
            stream = ScreenCaptureKit.SCStream.alloc().initWithFilter_configuration_delegate_(
                sc_filter, cfg, stream_delegate
            )
            delegate = _StereoAudioOutput.alloc().initWithCallback_(self._on_sample_buffer)

            ok, err = stream.addStreamOutput_type_sampleHandlerQueue_error_(
                delegate, ScreenCaptureKit.SCStreamOutputTypeAudio, None, None
            )
            if not ok:
                raise RuntimeError(f"Nie udało się podpiąć wyjścia audio SCStream: {err}")

            start_fut: asyncio.Future[bool] = loop.create_future()

            def on_started(error: Any) -> None:
                if start_fut.done():
                    return
                if error is not None:
                    loop.call_soon_threadsafe(
                        start_fut.set_exception, RuntimeError(f"SCStream start error: {error}")
                    )
                else:
                    loop.call_soon_threadsafe(start_fut.set_result, True)

            stream.startCaptureWithCompletionHandler_(on_started)

        await start_fut

        self._stream = stream
        self._delegate = delegate
        self._stream_delegate = stream_delegate
        self.running = True

    async def stop(self) -> None:
        if not self.running or self._stream is None:
            self.running = False
            return

        loop = asyncio.get_running_loop()
        stop_fut: asyncio.Future[Any] = loop.create_future()

        def on_stopped(error: Any) -> None:
            if not stop_fut.done():
                loop.call_soon_threadsafe(stop_fut.set_result, error)

        with objc.autorelease_pool():
            try:
                self._stream.stopCaptureWithCompletionHandler_(on_stopped)
            except Exception:
                if not stop_fut.done():
                    stop_fut.set_result(None)

        with contextlib.suppress(Exception):
            await asyncio.wait_for(stop_fut, timeout=1.5)

        self._stream = None
        self._delegate = None
        self._stream_delegate = None
        self.running = False
        with self._lock:
            self._ring_l.fill(0.0)
            self._ring_r.fill(0.0)
            self._has_signal = False

    def _on_sample_buffer(self, sample_buffer: Any) -> None:
        try:
            if not CoreMedia.CMSampleBufferIsValid(sample_buffer):
                return
            if not CoreMedia.CMSampleBufferDataIsReady(sample_buffer):
                return

            num_frames = int(CoreMedia.CMSampleBufferGetNumSamples(sample_buffer))
            if num_frames <= 0:
                return

            block_buf = CoreMedia.CMSampleBufferGetDataBuffer(sample_buffer)
            if block_buf is None:
                return

            data_len = int(CoreMedia.CMBlockBufferGetDataLength(block_buf))
            if data_len < 4:
                return

            raw: Any = bytearray(data_len)
            res = CoreMedia.CMBlockBufferCopyDataBytes(block_buf, 0, data_len, raw)
            if isinstance(res, tuple):
                err = res[0]
                if len(res) > 1 and res[1] is not None:
                    raw = res[1]
            else:
                err = res
            if err != 0:
                return

            samples = np.frombuffer(raw, dtype=np.float32)
            if samples.size == 0:
                return

            channels = 2
            is_planar = True
            fmt = CoreMedia.CMSampleBufferGetFormatDescription(sample_buffer)
            if fmt is not None:
                asbd = CoreMedia.CMAudioFormatDescriptionGetStreamBasicDescription(fmt)
                if asbd is not None:
                    channels = int(getattr(asbd, "mChannelsPerFrame", 2) or 2)
                    flags = int(getattr(asbd, "mFormatFlags", 0x20) or 0)
                    is_planar = bool(flags & 0x20)

            if channels >= 2 and samples.size >= num_frames * 2:
                if is_planar:
                    stride = samples.size // channels
                    left = samples[:num_frames]
                    right = samples[stride : stride + num_frames]
                else:
                    inter = samples[: num_frames * channels].reshape((num_frames, channels))
                    left = inter[:, 0]
                    right = inter[:, 1]
            else:
                n_mono = min(num_frames, samples.size)
                left = samples[:n_mono]
                right = left

            n = min(left.size, right.size)
            if n <= 0:
                return

            with self._lock:
                if n >= self.buffer_size:
                    self._ring_l[:] = left[-self.buffer_size :]
                    self._ring_r[:] = right[-self.buffer_size :]
                else:
                    self._ring_l[:-n] = self._ring_l[n:]
                    self._ring_l[-n:] = left
                    self._ring_r[:-n] = self._ring_r[n:]
                    self._ring_r[-n:] = right
                self._has_signal = True
                self._last_sample_mono = time.monotonic()
        except Exception as exc:
            self.last_error = str(exc)

    def get_latest(self, n_samples: int = 2048) -> tuple[np.ndarray, np.ndarray]:
        """Zwraca kopię ostatnich N próbek dla kanału lewego i prawego."""
        n = min(n_samples, self.buffer_size)
        now = time.monotonic()
        with self._lock:
            if self._last_sample_mono > 0.0 and (now - self._last_sample_mono) > 0.65:
                self._ring_l.fill(0.0)
                self._ring_r.fill(0.0)
                self._has_signal = False
            return self._ring_l[-n:].copy(), self._ring_r[-n:].copy()
