from __future__ import annotations

import colorsys
import math
import threading
import time
from dataclasses import dataclass

import numpy as np

from macambient.core.models import (
    AudioConfig,
    AudioPalette,
    LightFixtureConfig,
    RoomLayoutConfig,
    ZoneState,
)


@dataclass(slots=True, frozen=True)
class AudioMetrics:
    bass: float = 0.0
    mid: float = 0.0
    high: float = 0.0
    energy: float = 0.0
    bass_punch: float = 0.0
    active: bool = False


class AudioAnalyzer:
    """Real-time NumPy FFT audio analyzer fed by macOS ScreenCaptureKit PCM callbacks."""

    def __init__(self, cfg: AudioConfig, window_size: int = 2048) -> None:
        self.cfg = cfg
        self.window_size = window_size
        self._lock = threading.Lock()
        self._ring = np.zeros(window_size, dtype=np.float32)
        self._last_push_ts: float = 0.0

        self._hann = np.hanning(window_size).astype(np.float32)
        freqs = np.fft.rfftfreq(window_size, d=1.0 / float(cfg.sample_rate))
        self._bass_mask = (freqs >= 20.0) & (freqs < 160.0)
        self._mid_mask = (freqs >= 160.0) & (freqs < 1600.0)
        self._high_mask = (freqs >= 1600.0) & (freqs < 9000.0)

        self._agc_peak: float = 0.05
        self._ema_bass: float = 0.0
        self._ema_mid: float = 0.0
        self._ema_high: float = 0.0
        self._bass_baseline: float = 0.0
        self._hue_phase: float = 0.0
        self._last_analyze_ts: float = time.monotonic()

    def update_config(self, cfg: AudioConfig) -> None:
        self.cfg = cfg

    def reset(self) -> None:
        with self._lock:
            self._ring.fill(0.0)
            self._last_push_ts = 0.0
        self._agc_peak = 0.05
        self._ema_bass = 0.0
        self._ema_mid = 0.0
        self._ema_high = 0.0
        self._bass_baseline = 0.0

    def push_pcm_float32(self, samples: np.ndarray) -> None:
        """Accepts 1D mono or 2D (frames, channels) float32 PCM audio from GCD thread."""
        if samples.size == 0:
            return
        if samples.ndim == 2:
            mono = np.mean(samples, axis=1, dtype=np.float32)
        else:
            mono = np.asarray(samples, dtype=np.float32).ravel()
        mono = np.nan_to_num(mono, nan=0.0, posinf=0.0, neginf=0.0)
        n = int(mono.shape[0])
        if n <= 0:
            return

        with self._lock:
            if n >= self.window_size:
                self._ring[:] = mono[-self.window_size :]
            else:
                self._ring[:-n] = self._ring[n:]
                self._ring[-n:] = mono
            self._last_push_ts = time.monotonic()

    def analyze(self, now_mono: float | None = None) -> AudioMetrics:
        now = time.monotonic() if now_mono is None else now_mono
        dt = max(0.01, min(0.5, now - self._last_analyze_ts))
        self._last_analyze_ts = now

        with self._lock:
            stale = (self._last_push_ts <= 0.0) or ((now - self._last_push_ts) > 0.75)
            buf = self._ring.copy()

        if stale or not self.cfg.enabled:
            self._ema_bass *= 0.8
            self._ema_mid *= 0.8
            self._ema_high *= 0.8
            return AudioMetrics()

        rms = float(np.sqrt(np.mean(buf * buf)))
        if rms < self.cfg.noise_floor:
            self._ema_bass *= 0.75
            self._ema_mid *= 0.75
            self._ema_high *= 0.75
            return AudioMetrics(active=False)

        spectrum = np.abs(np.fft.rfft(buf * self._hann)) / float(self.window_size)
        raw_bass = float(np.mean(spectrum[self._bass_mask])) if np.any(self._bass_mask) else 0.0
        raw_mid = float(np.mean(spectrum[self._mid_mask])) if np.any(self._mid_mask) else 0.0
        raw_high = float(np.mean(spectrum[self._high_mask])) if np.any(self._high_mask) else 0.0

        peak_now = max(raw_bass * 1.1, raw_mid * 1.4, raw_high * 2.2, 1e-4)
        decay = 0.992 ** (dt * 60.0)
        self._agc_peak = max(peak_now, self._agc_peak * decay, 0.008)

        sens = self.cfg.music_sensitivity
        norm_bass = max(0.0, min(1.0, (raw_bass * 1.1 * sens) / self._agc_peak))
        norm_mid = max(0.0, min(1.0, (raw_mid * 1.5 * sens) / self._agc_peak))
        norm_high = max(0.0, min(1.0, (raw_high * 2.4 * sens) / self._agc_peak))

        self._ema_bass = 0.45 * norm_bass + 0.55 * self._ema_bass
        self._ema_mid = 0.40 * norm_mid + 0.60 * self._ema_mid
        self._ema_high = 0.45 * norm_high + 0.55 * self._ema_high

        self._bass_baseline = 0.08 * self._ema_bass + 0.92 * self._bass_baseline
        bass_punch = max(0.0, min(1.0, (self._ema_bass - self._bass_baseline) * 2.6))
        energy = max(
            0.0,
            min(1.0, 0.50 * self._ema_bass + 0.32 * self._ema_mid + 0.18 * self._ema_high),
        )

        # Advance ambient hue wheel smoothly proportional to music energy & punches
        self._hue_phase = (self._hue_phase + dt * (0.03 + 0.12 * energy + 0.18 * bass_punch)) % 1.0

        return AudioMetrics(
            bass=round(self._ema_bass, 3),
            mid=round(self._ema_mid, 3),
            high=round(self._ema_high, 3),
            energy=round(energy, 3),
            bass_punch=round(bass_punch, 3),
            active=True,
        )

    def _palette_rgb(
        self,
        palette: AudioPalette,
        spatial_offset: float,
        metrics: AudioMetrics,
    ) -> tuple[int, int, int]:
        if palette == "cinema_fire":
            hue = (0.02 + 0.09 * metrics.mid + 0.05 * spatial_offset) % 1.0
            sat = min(1.0, 0.85 + 0.15 * metrics.bass)
        elif palette == "neon_club":
            hue = (0.78 + 0.30 * metrics.high - 0.18 * metrics.bass + 0.18 * spatial_offset) % 1.0
            sat = 1.0
        elif palette == "aurora":
            hue = (0.38 + 0.28 * metrics.mid + 0.22 * spatial_offset + 0.15 * self._hue_phase) % 1.0
            sat = min(1.0, 0.78 + 0.22 * metrics.high)
        else:
            hue = (self._hue_phase + spatial_offset * 0.35 + metrics.high * 0.16) % 1.0
            sat = min(1.0, 0.75 + 0.25 * (metrics.bass + metrics.mid))

        r, g, b = colorsys.hsv_to_rgb(hue, sat, 1.0)
        return (
            int(max(0, min(255, round(r * 255.0)))),
            int(max(0, min(255, round(g * 255.0)))),
            int(max(0, min(255, round(b * 255.0)))),
        )

    def compute_music_state(
        self,
        metrics: AudioMetrics,
        light: LightFixtureConfig,
        layout: RoomLayoutConfig,
        min_bri: int,
        max_bri: int,
    ) -> ZoneState:
        """Generates spatial audio-reactive color and optional multi-LED gradient."""
        if not light.enabled or light.brightness_scale <= 0.005:
            return ZoneState()

        nx = light.x_cm / max(1.0, layout.width_cm)
        ny = light.y_cm / max(1.0, layout.height_cm)
        spatial_offset = 0.65 * nx + 0.35 * ny

        # Role/height maps different frequency emphasis across the room
        if light.role == "monitor":
            band_power = 0.55 * metrics.mid + 0.30 * metrics.bass + 0.15 * metrics.high
        elif light.height_z >= 0.72:
            band_power = 0.55 * metrics.high + 0.30 * metrics.mid + 0.15 * metrics.bass
        else:
            band_power = 0.68 * metrics.bass + 0.22 * metrics.mid + 0.10 * metrics.high

        intensity = max(0.0, min(1.0, band_power + 0.45 * metrics.bass_punch))
        raw_bri = min_bri + (intensity**1.15) * (max_bri - min_bri)
        bri = int(max(1, min(255, round(raw_bri * light.brightness_scale))))
        if not metrics.active:
            bri = max(1, int(round(min_bri * light.brightness_scale)))

        rgb = self._palette_rgb(self.cfg.music_palette, spatial_offset, metrics)

        strip_pixels: tuple[tuple[int, int, int], ...] | None = None
        if light.led_count > 1:
            pixels: list[tuple[int, int, int]] = []
            denom = max(1, light.led_count - 1)
            for idx in range(light.led_count):
                pos = idx / denom
                wave = 0.5 + 0.5 * math.sin(
                    (pos * math.pi * 2.0) + (self._hue_phase * math.pi * 4.0)
                )
                px_rgb = self._palette_rgb(
                    self.cfg.music_palette, spatial_offset + pos * 0.4, metrics
                )
                gain = max(0.25, min(1.0, 0.45 + 0.55 * wave * (0.4 + 0.6 * intensity)))
                pixels.append(
                    (
                        int(px_rgb[0] * gain),
                        int(px_rgb[1] * gain),
                        int(px_rgb[2] * gain),
                    )
                )
            strip_pixels = tuple(pixels)

        return ZoneState(rgb=rgb, brightness=bri, is_black=False, strip_rgb=strip_pixels)

    @staticmethod
    def apply_cinema_hybrid_boost(
        state: ZoneState,
        metrics: AudioMetrics,
        boost_amount: float,
        max_bri: int,
    ) -> ZoneState:
        """Modulates screen-derived brightness on bass impacts (explosions/music hits)."""
        if (
            boost_amount <= 0.01
            or not metrics.active
            or state.is_black
            or state.brightness <= 0
            or metrics.bass_punch <= 0.05
        ):
            return state
        mult = 1.0 + (metrics.bass_punch * boost_amount)
        boosted = int(max(1, min(max_bri, round(state.brightness * mult))))
        return ZoneState(
            rgb=state.rgb,
            brightness=boosted,
            is_black=state.is_black,
            strip_rgb=state.strip_rgb,
        )
