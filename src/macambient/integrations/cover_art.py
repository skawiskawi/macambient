from __future__ import annotations

import asyncio
import contextlib
import logging
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any

import Foundation
import numpy as np
import objc
import Quartz

from macambient.engines.accent_engine import AccentEngine, AccentSettings, oklch_to_srgb255

logger = logging.getLogger(__name__)

_SPOTIFY_SCRIPT = """
tell application "System Events"
    if not (exists process "Spotify") then return ""
end tell
tell application "Spotify"
    set pState to player state as string
    if pState is not "playing" and pState is not "paused" then return ""
    set tName to name of current track
    set tArtist to artist of current track
    set tArt to artwork url of current track
    set tPos to player position
    set tDur to (duration of current track) / 1000
    return tArtist & "|||" & tName & "|||" & tArt & "|||" & pState & "|||" & tPos & "|||" & tDur
end tell
"""

_MUSIC_SCRIPT = """
tell application "System Events"
    if not (exists process "Music") then return ""
end tell
tell application "Music"
    set pState to player state as string
    if pState is not "playing" and pState is not "paused" then return ""
    set tName to name of current track
    set tArtist to artist of current track
    set tPos to player position
    set tDur to duration of current track
    set outPath to "/tmp/mac_ambient_cover.dat"
    try
        set rawData to raw data of artwork 1 of current track
        set fRef to open for access POSIX file outPath with write permission
        set eof of fRef to 0
        write rawData to fRef
        close access fRef
        set metaTail to "|||" & pState & "|||" & tPos & "|||" & tDur
        return tArtist & "|||" & tName & "|||file://" & outPath & metaTail
    on error
        return tArtist & "|||" & tName & "||||||" & pState & "|||" & tPos & "|||" & tDur
    end try
end tell
"""


def _parse_apple_float(raw: str) -> float:
    try:
        return max(0.0, float(raw.strip().replace(",", ".")))
    except (ValueError, AttributeError):
        return 0.0


def extract_palette_from_rgb_array(frame: np.ndarray) -> list[tuple[int, int, int]]:
    """Extracts a 4-color OKLCH palette from an (H, W, 3) uint8 album artwork array."""
    settings = AccentSettings(
        chroma_power=2.2,
        chroma_threshold=0.035,
        hysteresis=0.0,
        min_area_pct=0.25,
        exclude_top_pct=0.0,
        exclude_bottom_pct=0.0,
        exclude_corners=False,
        spatial_coherence=False,
        smoothing=1.0,
        saturation_boost=1.2,
    )
    engine = AccentEngine(settings)
    res = engine.process_frame(frame, min_brightness=30, max_brightness=245)
    cands = res.get("telemetry", {}).get("candidates", [])

    palette: list[tuple[int, int, int]] = []
    for cand in cands:
        rgb = cand.get("rgb")
        if isinstance(rgb, list) and len(rgb) == 3:
            palette.append((int(rgb[0]), int(rgb[1]), int(rgb[2])))
        if len(palette) >= 4:
            break

    if not palette:
        pri = res.get("primary_rgb", [203, 60, 255])
        palette.append((int(pri[0]), int(pri[1]), int(pri[2])))

    # Fill missing slots harmoniously in OKLCH so all 4 Music Sync roles look rich
    if len(palette) < 4:
        seed = palette[0]
        arr = np.array([[[seed[0] / 255.0, seed[1] / 255.0, seed[2] / 255.0]]], dtype=np.float32)
        from macambient.core.color_math import srgb01_array_to_oklab

        l_arr, a_arr, b_arr = srgb01_array_to_oklab(arr)
        l_v = max(0.55, float(l_arr[0, 0]))
        a_v, b_v = float(a_arr[0, 0]), float(b_arr[0, 0])
        chroma = max(0.14, float((a_v * a_v + b_v * b_v) ** 0.5))
        base_hue = (float(np.degrees(np.arctan2(b_v, a_v))) + 360.0) % 360.0
        offsets = (42.0, 155.0, 215.0)
        for deg in offsets:
            if len(palette) >= 4:
                break
            rgb_list = oklch_to_srgb255(l_v, chroma, (base_hue + deg) % 360.0)
            palette.append((rgb_list[0], rgb_list[1], rgb_list[2]))

    return palette[:4]


def decode_image_bytes_to_rgb(data: bytes, size: int = 96) -> np.ndarray | None:
    """Decodes JPEG/PNG bytes via native macOS ImageIO + Quartz (zero Pillow dependency)."""
    if not data:
        return None
    with objc.autorelease_pool():
        ns_data = Foundation.NSData.dataWithBytes_length_(data, len(data))
        src = Quartz.CGImageSourceCreateWithData(ns_data, None)
        if src is None:
            return None
        cg_img = Quartz.CGImageSourceCreateImageAtIndex(src, 0, None)
        if cg_img is None:
            return None

        cs = (
            Quartz.CGColorSpaceCreateWithName(Quartz.kCGColorSpaceSRGB)
            or Quartz.CGColorSpaceCreateDeviceRGB()
        )
        buf = bytearray(size * size * 4)
        bitmap_info = (
            Quartz.kCGImageAlphaPremultipliedLast | Quartz.kCGBitmapByteOrder32Big
        )
        ctx = Quartz.CGBitmapContextCreate(buf, size, size, 8, size * 4, cs, bitmap_info)
        if ctx is None:
            return None
        Quartz.CGContextSetInterpolationQuality(ctx, Quartz.kCGInterpolationMedium)
        Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0, 0, size, size), cg_img)
        rgba = np.frombuffer(buf, dtype=np.uint8).reshape((size, size, 4))
        return np.ascontiguousarray(rgba[:, :, :3])


def _detect_image_mime(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"GIF8"):
        return "image/gif"
    return "image/jpeg"


class CoverArtService:
    """Fetches Now Playing artwork on macOS (Spotify / Apple Music) & extracts OKLCH colors."""

    def __init__(
        self, poll_interval_sec: float = 3.5, spotify_api: Any = None
    ) -> None:
        self.poll_interval_sec = poll_interval_sec
        self.spotify_api = spotify_api
        self._using_remote_spotify: bool = False
        self._last_poll_mono: float = 0.0
        self._last_track_key: str = ""
        self._inflight: bool = False
        self.palette: list[tuple[int, int, int]] | None = None
        self.artwork_bytes: bytes | None = None
        self.artwork_mime: str = "image/jpeg"
        self._artwork_rev: int = 0
        self.telemetry: dict[str, Any] = {
            "source": "none",
            "artist": "",
            "track": "",
            "palette": [],
            "artwork_url": "",
            "has_artwork": False,
            "artwork_rev": 0,
            "is_playing": False,
            "position_sec": 0.0,
            "duration_sec": 0.0,
            "updated_ts": 0.0,
        }

    def _run_osascript(self, script: str) -> str:
        try:
            proc = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True,
                text=True,
                timeout=1.8,
                check=False,
            )
            return proc.stdout.strip() if proc.returncode == 0 else ""
        except Exception as exc:
            logger.debug("osascript query failed: %s", exc)
            return ""

    def _query_now_playing_sync(
        self,
    ) -> tuple[str, str, str, str, bool, float, float] | None:
        raw = self._run_osascript(_SPOTIFY_SCRIPT)
        source = "spotify"
        if not raw:
            raw = self._run_osascript(_MUSIC_SCRIPT)
            source = "apple_music"
        if not raw or "|||" not in raw:
            return None
        parts = raw.split("|||")
        if len(parts) < 3:
            return None
        artist = parts[0].strip()
        track = parts[1].strip()
        art_loc = parts[2].strip()
        is_playing = (parts[3].strip().lower() == "playing") if len(parts) > 3 else True
        pos_sec = _parse_apple_float(parts[4]) if len(parts) > 4 else 0.0
        dur_sec = _parse_apple_float(parts[5]) if len(parts) > 5 else 0.0
        return source, artist, track, art_loc, is_playing, pos_sec, dur_sec

    def _media_command_sync(self, cmd: str, position_sec: float | None = None) -> bool:
        cur_src = str(self.telemetry.get("source") or "none")
        apps: tuple[str, ...]
        if cur_src == "spotify":
            apps = ("Spotify",)
        elif cur_src == "apple_music":
            apps = ("Music",)
        else:
            apps = ("Spotify", "Music")

        for app_name in apps:
            if cmd == "play_pause":
                body = "playpause"
            elif cmd == "next":
                body = "next track"
            elif cmd == "prev":
                body = "previous track"
            elif cmd == "seek" and position_sec is not None:
                pos = max(0.0, float(position_sec))
                body = f"set player position to {pos:.2f}"
            else:
                return False

            script = f"""
tell application "System Events"
    if not (exists process "{app_name}") then return "NOAPP"
end tell
tell application "{app_name}"
    {body}
    return "OK"
end tell
"""
            out = self._run_osascript(script)
            if out == "OK":
                return True
        return False

    async def media_command(self, cmd: str, position_sec: float | None = None) -> bool:
        use_remote = (
            self._using_remote_spotify
            and self.spotify_api is not None
            and self.spotify_api.connected
        )
        ok = False
        if use_remote:
            ok = await self.spotify_api.media_command(cmd, position_sec)
        else:
            ok = await asyncio.to_thread(self._media_command_sync, cmd, position_sec)
            if not ok and self.spotify_api is not None and self.spotify_api.connected:
                ok = await self.spotify_api.media_command(cmd, position_sec)
        if ok:
            if cmd == "seek" and position_sec is not None:
                self.telemetry["position_sec"] = max(0.0, float(position_sec))
                self.telemetry["updated_ts"] = time.time()
            elif cmd == "play_pause":
                self.telemetry["is_playing"] = not bool(self.telemetry.get("is_playing"))
                self.telemetry["updated_ts"] = time.time()
            await asyncio.sleep(0.12)
            await self.poll_if_due(force=True)
        return ok

    def _load_artwork_bytes_sync(self, location: str) -> bytes | None:
        if not location:
            return None
        if location.startswith("file://"):
            path = Path(location[len("file://") :])
            if path.exists():
                return path.read_bytes()
            return None
        if location.startswith(("https://", "http://")):
            req = urllib.request.Request(
                location, headers={"User-Agent": "MacAmbientLight/3.2"}
            )
            with contextlib.closing(urllib.request.urlopen(req, timeout=3.0)) as resp:
                data: bytes = resp.read(2 * 1024 * 1024)
                return data
        return None

    async def poll_if_due(self, force: bool = False) -> list[tuple[int, int, int]] | None:
        now = time.monotonic()
        if self._inflight:
            return self.palette
        if not force and (now - self._last_poll_mono) < self.poll_interval_sec:
            return self.palette

        self._inflight = True
        self._last_poll_mono = now
        try:
            info = await asyncio.to_thread(self._query_now_playing_sync)
            sp_pb: dict[str, Any] | None = None
            if self.spotify_api is not None and self.spotify_api.connected:
                sp_pb = await self.spotify_api.poll_playback(force=force)

            # Hybrid fallback: if local Mac Spotify/Music is idle (or paused while
            # Spotify Connect is actively playing on another device), use Spotify API!
            use_sp_fallback = bool(
                sp_pb
                and sp_pb.get("track")
                and (info is None or (not info[4] and bool(sp_pb.get("is_playing"))))
            )
            if use_sp_fallback and sp_pb is not None:
                dev_name = str((sp_pb.get("device") or {}).get("name") or "Remote")
                info = (
                    f"spotify_connect:{dev_name}",
                    str(sp_pb.get("artist") or ""),
                    str(sp_pb.get("track") or ""),
                    str(sp_pb.get("artwork_url") or ""),
                    bool(sp_pb.get("is_playing")),
                    float(sp_pb.get("position_sec") or 0.0),
                    float(sp_pb.get("duration_sec") or 0.0),
                )
                self._using_remote_spotify = True
            else:
                self._using_remote_spotify = False

            if info is None:
                if self._last_track_key:
                    self._last_track_key = ""
                    self.artwork_bytes = None
                    self._artwork_rev += 1
                    self.telemetry = {
                        "source": "none",
                        "artist": "",
                        "track": "",
                        "palette": [list(c) for c in (self.palette or [])],
                        "artwork_url": "",
                        "has_artwork": False,
                        "artwork_rev": self._artwork_rev,
                        "is_playing": False,
                        "position_sec": 0.0,
                        "duration_sec": 0.0,
                        "updated_ts": time.time(),
                    }
                return self.palette

            source, artist, track, art_loc, is_playing, pos_sec, dur_sec = info
            track_key = f"{source}:{artist}:{track}:{art_loc}"
            now_wall = time.time()
            if track_key == self._last_track_key and not force and self.palette:
                self.telemetry["is_playing"] = is_playing
                self.telemetry["position_sec"] = round(pos_sec, 2)
                self.telemetry["duration_sec"] = round(dur_sec, 2)
                self.telemetry["updated_ts"] = now_wall
                return self.palette

            raw_bytes = await asyncio.to_thread(self._load_artwork_bytes_sync, art_loc)
            if raw_bytes:
                self.artwork_bytes = raw_bytes
                self.artwork_mime = _detect_image_mime(raw_bytes)
                self._artwork_rev += 1
                rgb_arr = await asyncio.to_thread(decode_image_bytes_to_rgb, raw_bytes, 96)
                if rgb_arr is not None:
                    self.palette = extract_palette_from_rgb_array(rgb_arr)
            else:
                self.artwork_bytes = None

            self._last_track_key = track_key
            self.telemetry = {
                "source": source,
                "artist": artist,
                "track": track,
                "palette": [list(c) for c in (self.palette or [])],
                "artwork_url": art_loc if art_loc.startswith("http") else "",
                "has_artwork": self.artwork_bytes is not None,
                "artwork_rev": self._artwork_rev,
                "is_playing": is_playing,
                "position_sec": round(pos_sec, 2),
                "duration_sec": round(dur_sec, 2),
                "updated_ts": now_wall,
            }
            return self.palette
        except Exception as exc:
            logger.debug("Cover art poll failed: %s", exc)
            return self.palette
        finally:
            self._inflight = False
