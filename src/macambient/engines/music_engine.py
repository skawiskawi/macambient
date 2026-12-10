from __future__ import annotations

import copy
import math
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

import numpy as np

from macambient.core.color_math import (
    lerp_oklab_u8,
    linear_to_oklab_vec,
    linear_vec_to_srgb_u8,
    oklab_to_linear_vec,
    srgb_u8_to_linear_vec,
)
from macambient.core.models import ZoneState

# 10 built-in color scenes (1st all-white studio + 9 vibrant color palettes)
PALETTE_CATALOG: list[dict[str, Any]] = [
    {
        "id": "pure_white",
        "name": "Pure White (Studio)",
        "subtitle": "All-white lighting — concert beam & strobe show",
        "colors": [
            [255, 255, 255],
            [244, 248, 255],
            [255, 248, 238],
            [236, 245, 255],
        ],
    },
    {
        "id": "neon_club",
        "name": "Neon Club",
        "subtitle": "Violet, cyan, magenta, and electric cobalt",
        "colors": [
            [145, 35, 255],
            [0, 215, 255],
            [255, 20, 170],
            [35, 95, 255],
        ],
    },
    {
        "id": "sunset_heat",
        "name": "Sunset Heat",
        "subtitle": "Blazing fire, amber, magenta, and deep violet",
        "colors": [
            [255, 65, 20],
            [255, 165, 10],
            [255, 20, 105],
            [175, 35, 255],
        ],
    },
    {
        "id": "cyber_ice",
        "name": "Cyber Ice",
        "subtitle": "Arctic blue, mint, cobalt, and amethyst",
        "colors": [
            [0, 195, 255],
            [30, 255, 195],
            [65, 95, 255],
            [185, 95, 255],
        ],
    },
    {
        "id": "acid_rave",
        "name": "Acid Rave",
        "subtitle": "Lime, neon yellow, cyan, and hot pink",
        "colors": [
            [45, 255, 55],
            [225, 255, 0],
            [0, 235, 255],
            [255, 20, 150],
        ],
    },
    {
        "id": "warm_vinyl",
        "name": "Warm Vinyl",
        "subtitle": "Warm amber, coral, gold, and burgundy",
        "colors": [
            [255, 130, 45],
            [255, 75, 55],
            [255, 195, 90],
            [195, 65, 135],
        ],
    },
    {
        "id": "blood_moon",
        "name": "Blood Moon",
        "subtitle": "Crimson, dark purple, ember, and midnight indigo",
        "colors": [
            [255, 18, 35],
            [195, 0, 105],
            [255, 95, 15],
            [95, 15, 255],
        ],
    },
    {
        "id": "emerald_pulse",
        "name": "Emerald Pulse",
        "subtitle": "Emerald, turquoise, lime, and deep blue",
        "colors": [
            [16, 235, 130],
            [0, 210, 225],
            [150, 255, 55],
            [10, 115, 255],
        ],
    },
    {
        "id": "royal_gold",
        "name": "Royal Gold",
        "subtitle": "Gold, champagne white, deep violet, and royal blue",
        "colors": [
            [255, 195, 25],
            [255, 238, 175],
            [135, 35, 245],
            [30, 80, 255],
        ],
    },
    {
        "id": "tokyo_rose",
        "name": "Tokyo Rose",
        "subtitle": "Cherry neon, lavender, sky blue, and coral",
        "colors": [
            [255, 45, 125],
            [195, 115, 255],
            [45, 200, 255],
            [255, 120, 85],
        ],
    },
]

PALETTES: dict[str, list[tuple[int, int, int]]] = {
    item["id"]: [(int(c[0]), int(c[1]), int(c[2])) for c in item["colors"]]
    for item in PALETTE_CATALOG
}

TRIGGER_SOURCES: list[tuple[str, str]] = [
    ("bass", "Bass / Kick (25–130 Hz)"),
    ("sub_bass", "Sub-Bass / 808 (25–65 Hz)"),
    ("kick_beat", "Beat Hit (Kick Onset)"),
    ("low_mid", "Low-Mid / Guitars (130–400 Hz)"),
    ("vocals", "Vocals / Melody (400–2400 Hz)"),
    ("snare", "Snare / Clap (2.4–5.5 kHz)"),
    ("hihat", "Hi-Hat / Sparkle (5.5–12 kHz)"),
    ("drop", "Drop / Climax"),
    ("buildup", "Buildup / Tension"),
    ("stereo_l", "Left Channel (Stereo L)"),
    ("stereo_r", "Right Channel (Stereo R)"),
    ("energy", "Overall Track Energy"),
]

MUSIC_ROLES = (
    "wash",
    "bass",
    "melody",
    "strobe",
    "ping_pong_l",
    "ping_pong_r",
    "chase",
    "stereo_l",
    "stereo_r",
    "hihat",
)

# Built-in choreography scenes
MUSIC_SCENES: dict[str, dict[str, Any]] = {
    "club_strobe": {
        "label": "Club / Strobe",
        "color_change_beats": 8,
        "strobe_enabled": True,
        "lights": {
            "monitor_left": {
                "role": "ping_pong_l",
                "lock_brightness": False,
                "min_brightness": 38,
                "max_brightness": 240,
                "attack": 0.88,
                "release": 0.16,
                "max_hz": 8.0,
                "disable_transition": True,
            },
            "monitor_right": {
                "role": "ping_pong_r",
                "lock_brightness": False,
                "min_brightness": 38,
                "max_brightness": 240,
                "attack": 0.88,
                "release": 0.16,
                "max_hz": 8.0,
                "disable_transition": True,
            },
            "room_right": {
                "role": "strobe",
                "lock_brightness": False,
                "min_brightness": 0,
                "max_brightness": 255,
                "attack": 1.0,
                "release": 0.35,
                "max_hz": 6.0,
                "disable_transition": True,
            },
            "room_back_top": {
                "role": "wash",
                "lock_brightness": True,
                "min_brightness": 95,
                "max_brightness": 115,
                "attack": 0.14,
                "release": 0.06,
                "max_hz": 2.5,
                "disable_transition": True,
            },
        },
    },
    "chill_smooth": {
        "label": "Chill / Smooth (Zero Flicker)",
        "color_change_beats": 16,
        "strobe_enabled": False,
        "lights": {
            "monitor_left": {
                "role": "melody",
                "lock_brightness": True,
                "min_brightness": 135,
                "max_brightness": 155,
                "attack": 0.15,
                "release": 0.06,
                "max_hz": 4.0,
                "disable_transition": True,
            },
            "monitor_right": {
                "role": "wash",
                "lock_brightness": True,
                "min_brightness": 135,
                "max_brightness": 155,
                "attack": 0.12,
                "release": 0.05,
                "max_hz": 4.0,
                "disable_transition": True,
            },
            "room_right": {
                "role": "wash",
                "lock_brightness": True,
                "min_brightness": 100,
                "max_brightness": 115,
                "attack": 0.10,
                "release": 0.05,
                "max_hz": 2.5,
                "disable_transition": True,
            },
            "room_back_top": {
                "role": "melody",
                "lock_brightness": True,
                "min_brightness": 85,
                "max_brightness": 100,
                "attack": 0.10,
                "release": 0.05,
                "max_hz": 2.0,
                "disable_transition": True,
            },
        },
    },
    "concert_stereo": {
        "label": "Concert / Stereo L-P",
        "color_change_beats": 8,
        "strobe_enabled": True,
        "lights": {
            "monitor_left": {
                "role": "stereo_l",
                "lock_brightness": False,
                "min_brightness": 55,
                "max_brightness": 240,
                "attack": 0.76,
                "release": 0.14,
                "max_hz": 8.0,
                "disable_transition": True,
            },
            "monitor_right": {
                "role": "stereo_r",
                "lock_brightness": False,
                "min_brightness": 55,
                "max_brightness": 240,
                "attack": 0.76,
                "release": 0.14,
                "max_hz": 8.0,
                "disable_transition": True,
            },
            "room_right": {
                "role": "hihat",
                "lock_brightness": False,
                "min_brightness": 45,
                "max_brightness": 225,
                "attack": 0.85,
                "release": 0.18,
                "max_hz": 5.0,
                "disable_transition": True,
            },
            "room_back_top": {
                "role": "wash",
                "lock_brightness": True,
                "min_brightness": 95,
                "max_brightness": 120,
                "attack": 0.14,
                "release": 0.06,
                "max_hz": 2.5,
                "disable_transition": True,
            },
        },
    },
    "room_wave": {
        "label": "Room Wave",
        "color_change_beats": 4,
        "strobe_enabled": False,
        "lights": {
            "monitor_left": {
                "role": "chase",
                "lock_brightness": False,
                "min_brightness": 45,
                "max_brightness": 240,
                "attack": 0.82,
                "release": 0.14,
                "max_hz": 7.0,
                "disable_transition": True,
            },
            "monitor_right": {
                "role": "chase",
                "lock_brightness": False,
                "min_brightness": 45,
                "max_brightness": 240,
                "attack": 0.82,
                "release": 0.14,
                "max_hz": 7.0,
                "disable_transition": True,
            },
            "room_right": {
                "role": "chase",
                "lock_brightness": False,
                "min_brightness": 45,
                "max_brightness": 220,
                "attack": 0.68,
                "release": 0.14,
                "max_hz": 5.0,
                "disable_transition": True,
            },
            "room_back_top": {
                "role": "chase",
                "lock_brightness": False,
                "min_brightness": 45,
                "max_brightness": 185,
                "attack": 0.58,
                "release": 0.12,
                "max_hz": 4.0,
                "disable_transition": True,
            },
        },
    },
}


def default_music_config() -> dict[str, Any]:
    return {
        "capture_system_audio": True,
        "no_effects": False,
        "palette": "pure_white",
        "scene": "club_strobe",
        "sensitivity": 1.7,
        "color_change_beats": 8,
        "strobe_enabled": True,
        "strobe_threshold": 0.62,
        "strobe_cooldown_ms": 280,
        "strobe_duration_ms": 115,
        "contrast_amount": 0.65,
        "peak_white_boost": 0.35,
        "lights": copy.deepcopy(MUSIC_SCENES["club_strobe"]["lights"]),
        "custom_palettes": [],
        "rules": [],
    }


@dataclass
class MusicLightOutput:
    state: ZoneState
    should_send: bool
    transition: float
    on_off_only: bool = False


class MusicSyncEngine:
    """Concert-grade Music Sync engine: 6-band FFT, dynamics, contrast, and trigger rules."""

    def __init__(
        self,
        music_cfg: dict[str, Any],
        color_cfg: dict[str, Any],
        sample_rate: int = 48000,
        fft_size: int = 2048,
    ) -> None:
        self.cfg = music_cfg
        self.color_cfg = color_cfg
        self.sample_rate = sample_rate
        self.fft_size = fft_size

        self._window = np.hanning(fft_size).astype(np.float32)
        freqs = np.fft.rfftfreq(fft_size, d=1.0 / sample_rate)
        self._freqs = freqs.astype(np.float32)

        # 6 precision musical frequency bands
        self._sub_mask = (freqs >= 25.0) & (freqs < 65.0)
        self._kick_mask = (freqs >= 65.0) & (freqs <= 130.0)
        self._low_mid_mask = (freqs > 130.0) & (freqs < 400.0)
        self._vocal_mask = (freqs >= 400.0) & (freqs <= 2400.0)
        self._snare_mask = (freqs > 2400.0) & (freqs <= 5500.0)
        self._hihat_mask = (freqs > 5500.0) & (freqs <= 12000.0)
        self._flux_low_mask = (freqs >= 28.0) & (freqs <= 260.0)
        self._flux_high_mask = (freqs >= 2400.0) & (freqs <= 11000.0)
        self._stereo_mask = (freqs >= 40.0) & (freqs <= 2600.0)

        # Real logarithmic FFT spectrum bins for the visualizer (24 mono + 16 stereo L/R)
        self._spec_slices_24 = self._build_log_slices(freqs, 24, 32.0, 14000.0)
        self._spec_slices_16 = self._build_log_slices(freqs, 16, 45.0, 12000.0)
        self._spec_tilt_24 = np.linspace(0.82, 1.55, 24, dtype=np.float32)
        self._spec_tilt_16 = np.linspace(0.85, 1.48, 16, dtype=np.float32)
        self._spec_peak_24 = np.full(24, 0.045, dtype=np.float32)
        self._spec_peak_16 = np.full(16, 0.045, dtype=np.float32)
        self._spec_m = np.zeros(24, dtype=np.float32)
        self._spec_l = np.zeros(16, dtype=np.float32)
        self._spec_r = np.zeros(16, dtype=np.float32)

        # DSP and per-band AGC state
        self._prev_mag_low: np.ndarray | None = None
        self._prev_mag_high: np.ndarray | None = None
        self._flux_low_hist: deque[float] = deque(maxlen=42)
        self._flux_high_hist: deque[float] = deque(maxlen=36)
        self._agc_peak: dict[str, float] = {
            "sub": 0.08,
            "kick": 0.08,
            "low_mid": 0.08,
            "vocals": 0.08,
            "snare": 0.06,
            "hihat": 0.05,
            "stereo": 0.08,
        }

        # Beat counter, BPM, and palette
        self.beat_count: int = 0
        self.palette_index: int = 0
        self._last_beat_ts: float = 0.0
        self._beat_times: deque[float] = deque(maxlen=16)
        self.estimated_bpm: float = 0.0
        self._dynamic_palette: list[tuple[int, int, int]] | None = None
        self._beat_flash: float = 0.0
        self._snare_flash: float = 0.0
        self._drop_impact_flash: float = 0.0
        self._chase_direction: int = 1
        self._rule_flash_env: dict[str, float] = {}

        # Track dynamics: silence / calm / buildup / pre_drop / drop
        self.section: str = "silence"
        self._fast_energy: float = 0.0
        self._slow_energy: float = 0.0
        self._drop_until: float = 0.0
        self._pre_drop_until: float = 0.0
        self._buildup_score: float = 0.0
        self._centroid_smooth: float = 0.35

        # Strobe
        self._strobe_active_until: float = 0.0
        self._strobe_last_ts: float = 0.0
        self._strobe_timestamps: deque[float] = deque(maxlen=12)

        # Live FX
        self.live_hold_strobe: bool = False
        self.live_blackout: bool = False

        # Per-light state
        self._env_val: dict[str, float] = {}
        self._ema_oklab: dict[str, np.ndarray] = {}
        self._last_sent_state: dict[str, ZoneState] = {}
        self._last_sent_ts: dict[str, float] = {}

        # Telemetry for WebUI
        self.telemetry: dict[str, Any] = {
            "active": False,
            "section": "silence",
            "sub_bass_pct": 0,
            "kick_pct": 0,
            "low_mid_pct": 0,
            "vocals_pct": 0,
            "snare_pct": 0,
            "hihat_pct": 0,
            "punch_pct": 0,
            "stereo_l_pct": 0,
            "stereo_r_pct": 0,
            "stereo_pan": 0.0,
            "centroid_pct": 35,
            "buildup_pct": 0,
            "beat_count": 0,
            "beat_in_bar": 1,
            "bpm": 0,
            "color_change_beats": int(self.cfg.get("color_change_beats", 8)),
            "palette_index": 0,
            "strobe_firing": False,
            "live_hold_strobe": False,
            "live_blackout": False,
            "active_rules": [],
            "spectrum": [0] * 24,
            "spectrum_l": [0] * 16,
            "spectrum_r": [0] * 16,
            "light_states": {},
        }

    @staticmethod
    def _build_log_slices(
        freqs: np.ndarray, n_bins: int, f_min: float, f_max: float
    ) -> list[tuple[int, int]]:
        edges = np.geomspace(f_min, f_max, n_bins + 1)
        max_idx = len(freqs)
        slices: list[tuple[int, int]] = []
        for i in range(n_bins):
            lo = int(np.searchsorted(freqs, edges[i], side="left"))
            hi = int(np.searchsorted(freqs, edges[i + 1], side="right"))
            lo = max(1, min(max_idx - 1, lo))
            hi = max(lo + 1, min(max_idx, hi))
            slices.append((lo, hi))
        return slices

    def _compute_spectrum_bins(
        self,
        mag: np.ndarray,
        slices: list[tuple[int, int]],
        tilt: np.ndarray,
        peaks: np.ndarray,
        sens: float,
        *,
        update_peaks: bool = True,
    ) -> np.ndarray:
        raw = np.empty(len(slices), dtype=np.float32)
        for i, (lo, hi) in enumerate(slices):
            seg = mag[lo:hi]
            raw[i] = float(np.sqrt(np.mean(seg * seg))) if seg.size > 0 else 0.0
        weighted = raw * tilt
        if update_peaks:
            # Fast attack and gentle decay per-band AGC + global peak reference
            decayed = np.maximum(0.014, peaks * 0.990)
            updated = np.where(weighted > decayed, 0.72 * decayed + 0.28 * weighted, decayed)
            np.copyto(peaks, updated)
        global_ref = float(np.percentile(peaks, 75)) * 0.38
        denom = np.maximum(0.014, 0.65 * peaks + global_ref)
        gain = 0.52 + 0.34 * sens
        norm = np.clip((weighted / denom) * gain, 0.0, 1.0)
        return np.asarray(np.power(norm, 0.86), dtype=np.float32)

    def reset(self) -> None:
        self._prev_mag_low = None
        self._prev_mag_high = None
        self._flux_low_hist.clear()
        self._flux_high_hist.clear()
        self._env_val.clear()
        self._ema_oklab.clear()
        self._last_sent_state.clear()
        self._last_sent_ts.clear()
        self._rule_flash_env.clear()
        self.section = "silence"
        self._fast_energy = 0.0
        self._slow_energy = 0.0
        self._drop_until = 0.0
        self._pre_drop_until = 0.0
        self._buildup_score = 0.0
        self._beat_flash = 0.0
        self._snare_flash = 0.0
        self._drop_impact_flash = 0.0
        self._beat_times.clear()
        self.estimated_bpm = 0.0
        self._spec_m.fill(0.0)
        self._spec_l.fill(0.0)
        self._spec_r.fill(0.0)

    def set_dynamic_palette(self, colors: list[tuple[int, int, int]] | None) -> None:
        if colors and len(colors) >= 4:
            new_pal = [(int(c[0]), int(c[1]), int(c[2])) for c in colors[:4]]
            if new_pal != self._dynamic_palette:
                self._dynamic_palette = new_pal
                if self.cfg.get("palette") == "cover_art":
                    self.invalidate_light()
        elif colors is None and self._dynamic_palette is not None:
            self._dynamic_palette = None
            if self.cfg.get("palette") == "cover_art":
                self.invalidate_light()

    def _find_custom_palette(self, palette_id: str) -> dict[str, Any] | None:
        custom_list = self.cfg.get("custom_palettes")
        if not isinstance(custom_list, list):
            return None
        for item in custom_list:
            if isinstance(item, dict) and item.get("id") == palette_id:
                return item
        return None

    def _active_palette(self) -> list[tuple[int, int, int]]:
        palette_name = str(self.cfg.get("palette", "pure_white"))
        if (
            palette_name == "cover_art"
            and self._dynamic_palette
            and len(self._dynamic_palette) >= 4
        ):
            return self._dynamic_palette

        custom = self._find_custom_palette(palette_name)
        if custom and isinstance(custom.get("colors"), list) and custom["colors"]:
            parsed = [
                (
                    max(0, min(255, int(c[0]))),
                    max(0, min(255, int(c[1]))),
                    max(0, min(255, int(c[2]))),
                )
                for c in custom["colors"]
                if isinstance(c, (list, tuple)) and len(c) >= 3
            ]
            if parsed:
                while len(parsed) < 4:
                    parsed.append(parsed[-1])
                return parsed[:4]

        return PALETTES.get(palette_name, PALETTES["pure_white"])

    def _palette_light_override(self, light_id: str) -> tuple[int, int, int] | None:
        palette_name = str(self.cfg.get("palette", "pure_white"))
        custom = self._find_custom_palette(palette_name)
        if custom and isinstance(custom.get("light_colors"), dict):
            raw = custom["light_colors"].get(light_id)
            if isinstance(raw, (list, tuple)) and len(raw) >= 3:
                return (int(raw[0]), int(raw[1]), int(raw[2]))
        return None

    def _update_bpm(self, now: float) -> None:
        self._beat_times.append(now)
        if len(self._beat_times) < 4:
            return
        intervals: list[float] = []
        pts = list(self._beat_times)
        for i in range(1, len(pts)):
            dt = pts[i] - pts[i - 1]
            if 0.28 <= dt <= 1.25:
                intervals.append(dt)
        if len(intervals) < 3:
            return
        med_dt = float(np.median(np.array(intervals, dtype=np.float32)))
        if med_dt <= 0.0:
            return
        bpm = 60.0 / med_dt
        while bpm < 75.0:
            bpm *= 2.0
        while bpm > 175.0:
            bpm *= 0.5
        if self.estimated_bpm <= 0.0:
            self.estimated_bpm = bpm
        else:
            self.estimated_bpm = 0.72 * self.estimated_bpm + 0.28 * bpm

    def invalidate_light(self, light_id: str | None = None) -> None:
        if light_id is None:
            self._last_sent_state.clear()
            self._last_sent_ts.clear()
        else:
            self._last_sent_state.pop(light_id, None)
            self._last_sent_ts.pop(light_id, None)

    def trigger_next_color(self) -> None:
        palette = self._active_palette()
        self.palette_index = (self.palette_index + 1) % len(palette)
        self._chase_direction *= -1
        self.invalidate_light()

    def apply_scene(self, scene_name: str) -> None:
        scene = MUSIC_SCENES.get(scene_name)
        if not scene:
            return
        self.cfg["scene"] = scene_name
        self.cfg["color_change_beats"] = scene["color_change_beats"]
        self.cfg["strobe_enabled"] = scene["strobe_enabled"]
        existing_lights = self.cfg.get("lights") or {}
        new_lights = copy.deepcopy(scene["lights"])
        # Preserve any extra fixtures (e.g., 5th light) along with their custom_color / on_off_fx
        for lid, prev_cfg in existing_lights.items():
            if lid not in new_lights and isinstance(prev_cfg, dict):
                new_lights[lid] = copy.deepcopy(prev_cfg)
            elif lid in new_lights and isinstance(prev_cfg, dict):
                if prev_cfg.get("custom_color") is not None:
                    new_lights[lid]["custom_color"] = prev_cfg["custom_color"]
                if prev_cfg.get("on_off_fx"):
                    new_lights[lid]["on_off_fx"] = True
        self.cfg["lights"] = new_lights
        self.invalidate_light()

    def _get_light_music_cfg(self, light_id: str) -> dict[str, Any]:
        lights_map: dict[str, dict[str, Any]] = self.cfg.setdefault("lights", {})
        if light_id not in lights_map:
            lights_map[light_id] = {
                "role": "wash",
                "lock_brightness": False,
                "min_brightness": 55,
                "max_brightness": 220,
                "attack": 0.45,
                "release": 0.12,
                "max_hz": 5.0,
                "disable_transition": True,
                "on_off_fx": False,
                "custom_color": None,
            }
        return lights_map[light_id]

    def _agc_norm(self, key: str, value: float, sens: float) -> float:
        peak = self._agc_peak[key]
        peak = peak * 0.72 + value * 0.28 if value > peak else max(0.022, peak * 0.995)
        self._agc_peak[key] = peak
        return float(np.clip((value / max(peak, 1e-5)) * (sens / 1.5), 0.0, 1.0))

    def _evaluate_rules_for_light(
        self,
        light_id: str,
        signals: dict[str, float],
        now: float,
        is_silent: bool,
    ) -> tuple[tuple[int, int, int], float, float, int, int, str, str] | None:
        """Evaluates user-defined trigger rules (Band -> Light -> Color) by priority."""
        raw_rules = self.cfg.get("rules")
        if not isinstance(raw_rules, list) or not raw_rules:
            return None

        matching = [
            r
            for r in raw_rules
            if isinstance(r, dict)
            and r.get("enabled", True)
            and str(r.get("light_id", "")) in (light_id, "all")
        ]
        if not matching:
            return None

        matching.sort(key=lambda r: int(r.get("priority", 10)), reverse=True)
        for rule in matching:
            rid = str(rule.get("id", "rule"))
            src = str(rule.get("source", "bass"))
            behavior = str(rule.get("behavior", "pulse"))
            thr = float(np.clip(float(rule.get("threshold", 0.22)), 0.0, 0.95))
            raw_col = rule.get("color", [255, 45, 85])
            if not isinstance(raw_col, (list, tuple)) or len(raw_col) < 3:
                continue
            color = (
                max(0, min(255, int(raw_col[0]))),
                max(0, min(255, int(raw_col[1]))),
                max(0, min(255, int(raw_col[2]))),
            )
            r_min = max(0, min(255, int(rule.get("min_brightness", 20))))
            r_max = max(max(1, r_min), min(255, int(rule.get("max_brightness", 245))))

            sig = 0.0 if is_silent else float(signals.get(src, 0.0))
            norm_excess = (
                max(0.0, min(1.0, (sig - thr) / max(0.05, 1.0 - thr))) if sig >= thr else 0.0
            )
            env_key = f"{rid}:{light_id}"
            prev_env = self._rule_flash_env.get(env_key, 0.0)

            if behavior == "wash":
                level = 0.28 + 0.72 * (norm_excess if sig >= thr else sig * 0.5)
                self._rule_flash_env[env_key] = level
                return color, level, 0.22, r_min, r_max, rid, behavior

            if behavior == "glow":
                if sig < thr and prev_env < 0.04:
                    continue
                target = norm_excess if sig >= thr else 0.0
                env = prev_env + (0.28 if target >= prev_env else 0.08) * (target - prev_env)
                self._rule_flash_env[env_key] = env
                if env >= 0.04:
                    return color, env, 0.18, r_min, r_max, rid, behavior
                continue

            if behavior == "flash":
                env = (
                    max(prev_env, 0.55 + 0.45 * norm_excess)
                    if sig >= thr
                    else prev_env * 0.68
                )
                self._rule_flash_env[env_key] = env
                if env >= 0.06:
                    return color, env, 0.85, r_min, r_max, rid, behavior
                continue

            if behavior == "strobe":
                if sig >= thr:
                    pulse_on = (int(now * 10.0) % 2) == 0
                    self._rule_flash_env[env_key] = 1.0 if pulse_on else 0.0
                    return (
                        color if pulse_on else (0, 0, 0),
                        1.0 if pulse_on else 0.0,
                        1.0,
                        0,
                        r_max,
                        rid,
                        behavior,
                    )
                self._rule_flash_env[env_key] = 0.0
                continue

            # pulse (default)
            env = (
                prev_env + 0.72 * (norm_excess - prev_env)
                if sig >= thr
                else prev_env * 0.78
            )
            self._rule_flash_env[env_key] = env
            if env >= 0.05:
                return color, env, 0.48, r_min, r_max, rid, behavior

        return None

    def step(
        self,
        pcm_l: np.ndarray,
        pcm_r: np.ndarray,
        light_ids: list[str],
        enabled_map: dict[str, bool],
        gain_overrides: dict[str, dict[str, float]],
    ) -> dict[str, MusicLightOutput]:
        now = time.monotonic()
        sens = float(np.clip(self.cfg.get("sensitivity", 1.7), 0.4, 3.5))
        contrast = float(np.clip(self.cfg.get("contrast_amount", 0.65), 0.0, 1.0))
        white_boost = float(np.clip(self.cfg.get("peak_white_boost", 0.35), 0.0, 1.0))

        # 1. Stereo L/R FFT analysis (6 bands + Spectral Centroid)
        n = min(len(pcm_l), len(pcm_r), self.fft_size)
        if n < self.fft_size:
            wl = np.pad(pcm_l, (self.fft_size - n, 0))
            wr = np.pad(pcm_r, (self.fft_size - n, 0))
        else:
            wl = pcm_l[-self.fft_size :]
            wr = pcm_r[-self.fft_size :]

        mono = 0.5 * (wl + wr)
        rms = float(np.sqrt(np.mean(mono * mono)))
        is_silent = rms < 0.0022

        mag_l = np.abs(np.fft.rfft(wl * self._window)) / (self.fft_size * 0.5)
        mag_r = np.abs(np.fft.rfft(wr * self._window)) / (self.fft_size * 0.5)
        mag_m = 0.5 * (mag_l + mag_r)

        if is_silent:
            sub_bass = kick = low_mid = vocals = snare = hihat = st_l = st_r = 0.0
            bass = inst_energy = stereo_pan = 0.0
            self._beat_flash *= 0.80
            self._snare_flash *= 0.75
            self._drop_impact_flash *= 0.78
            self._fast_energy *= 0.88
            self._slow_energy *= 0.96
            self._buildup_score = max(0.0, self._buildup_score - 0.08)
            self.section = "silence"
            self._spec_m *= 0.68
            self._spec_l *= 0.68
            self._spec_r *= 0.68
            self._spec_m[self._spec_m < 0.01] = 0.0
            self._spec_l[self._spec_l < 0.01] = 0.0
            self._spec_r[self._spec_r < 0.01] = 0.0
        else:
            raw_spec_m = self._compute_spectrum_bins(
                mag_m, self._spec_slices_24, self._spec_tilt_24, self._spec_peak_24, sens
            )
            raw_spec_l = self._compute_spectrum_bins(
                mag_l, self._spec_slices_16, self._spec_tilt_16, self._spec_peak_16, sens
            )
            raw_spec_r = self._compute_spectrum_bins(
                mag_r,
                self._spec_slices_16,
                self._spec_tilt_16,
                self._spec_peak_16,
                sens,
                update_peaks=False,
            )
            self._spec_m = np.where(
                raw_spec_m >= self._spec_m,
                0.28 * self._spec_m + 0.72 * raw_spec_m,
                0.62 * self._spec_m + 0.38 * raw_spec_m,
            )
            self._spec_l = np.where(
                raw_spec_l >= self._spec_l,
                0.28 * self._spec_l + 0.72 * raw_spec_l,
                0.62 * self._spec_l + 0.38 * raw_spec_l,
            )
            self._spec_r = np.where(
                raw_spec_r >= self._spec_r,
                0.28 * self._spec_r + 0.72 * raw_spec_r,
                0.62 * self._spec_r + 0.38 * raw_spec_r,
            )
            raw_sub = float(np.sqrt(np.mean(mag_m[self._sub_mask] ** 2)))
            raw_kick = float(np.sqrt(np.mean(mag_m[self._kick_mask] ** 2)))
            raw_low_mid = float(np.sqrt(np.mean(mag_m[self._low_mid_mask] ** 2)))
            raw_vocals = float(np.sqrt(np.mean(mag_m[self._vocal_mask] ** 2)))
            raw_snare = float(np.sqrt(np.mean(mag_m[self._snare_mask] ** 2)))
            raw_hihat = float(np.sqrt(np.mean(mag_m[self._hihat_mask] ** 2)))

            raw_l = float(np.sqrt(np.mean(mag_l[self._stereo_mask] ** 2)))
            raw_r = float(np.sqrt(np.mean(mag_r[self._stereo_mask] ** 2)))

            sub_bass = self._agc_norm("sub", raw_sub, sens)
            kick = self._agc_norm("kick", raw_kick, sens)
            low_mid = self._agc_norm("low_mid", raw_low_mid, sens)
            vocals = self._agc_norm("vocals", raw_vocals, sens)
            snare = self._agc_norm("snare", raw_snare, sens)
            hihat = self._agc_norm("hihat", raw_hihat, sens)
            bass = max(sub_bass * 0.92, kick)
            st_l = self._agc_norm("stereo", raw_l, sens)
            st_r = self._agc_norm("stereo", raw_r, sens)

            lr_sum = raw_l + raw_r + 1e-6
            stereo_pan = float(np.clip((raw_r - raw_l) / lr_sum * 2.5, -1.0, 1.0))

            # Sound brightness (Spectral Centroid -> 0 = warm bass, 1 = bright highs)
            mag_sum = float(np.sum(mag_m)) + 1e-6
            centroid_hz = float(np.sum(self._freqs * mag_m)) / mag_sum
            centroid_norm = float(np.clip((centroid_hz - 180.0) / 3600.0, 0.0, 1.0))
            self._centroid_smooth = 0.85 * self._centroid_smooth + 0.15 * centroid_norm

            # Spectral Flux (dodatni przyrost energii widma)
            cur_low = mag_m[self._flux_low_mask]
            cur_high = mag_m[self._flux_high_mask]
            if self._prev_mag_low is not None and self._prev_mag_high is not None:
                flux_low = float(np.sum(np.maximum(0.0, cur_low - self._prev_mag_low)))
                flux_high = float(np.sum(np.maximum(0.0, cur_high - self._prev_mag_high)))
            else:
                flux_low = 0.0
                flux_high = 0.0

            self._prev_mag_low = cur_low
            self._prev_mag_high = cur_high
            self._flux_low_hist.append(flux_low)
            self._flux_high_hist.append(flux_high)

            if len(self._flux_low_hist) >= 10:
                arr_l = np.array(self._flux_low_hist, dtype=np.float32)
                thr_low = float(np.mean(arr_l) + 1.32 * np.std(arr_l))
            else:
                thr_low = 999.0

            beat_detected = (
                flux_low > thr_low
                and bass > 0.32
                and (now - self._last_beat_ts) >= 0.23
            )
            if beat_detected:
                self._last_beat_ts = now
                self._update_bpm(now)
                self.beat_count += 1
                self._beat_flash = 1.0
                change_every = max(1, int(self.cfg.get("color_change_beats", 8)))
                if self.beat_count % change_every == 0:
                    palette = self._active_palette()
                    self.palette_index = (self.palette_index + 1) % len(palette)
                    if self.beat_count % (change_every * 2) == 0:
                        self._chase_direction *= -1
            else:
                self._beat_flash *= 0.78
                if self.estimated_bpm >= 65.0 and self._fast_energy > 0.22:
                    period = 60.0 / self.estimated_bpm
                    since_beat = now - self._last_beat_ts
                    if period * 1.02 <= since_beat <= period * 1.35:
                        self._last_beat_ts = now
                        self.beat_count += 1
                        self._beat_flash = max(self._beat_flash, 0.55)

            if len(self._flux_high_hist) >= 10:
                arr_h = np.array(self._flux_high_hist, dtype=np.float32)
                thr_high = float(np.mean(arr_h) + 1.40 * np.std(arr_h))
            else:
                thr_high = 999.0

            if flux_high > thr_high and max(snare, hihat) > 0.28:
                self._snare_flash = 1.0
            else:
                self._snare_flash *= 0.70

            self._drop_impact_flash *= 0.80

            # Dramaturgia utworu (calm -> buildup -> pre_drop -> drop)
            inst_energy = (
                0.38 * bass
                + 0.14 * low_mid
                + 0.24 * vocals
                + 0.14 * snare
                + 0.10 * hihat
            )
            self._fast_energy = 0.22 * inst_energy + 0.78 * self._fast_energy
            self._slow_energy = 0.015 * inst_energy + 0.985 * self._slow_energy

            ratio = self._fast_energy / max(self._slow_energy, 0.08)
            was_drop = self.section == "drop"

            if (
                (ratio > 1.28 or self._buildup_score > 0.45)
                and bass > 0.55
                and self._beat_flash > 0.70
            ):
                if not was_drop:
                    self._drop_impact_flash = 1.0
                    palette = self._active_palette()
                    self.palette_index = (self.palette_index + 1) % len(palette)
                self._drop_until = max(self._drop_until, now + 4.8)
                self._buildup_score = 0.0
                self._pre_drop_until = 0.0
            elif now < self._drop_until and inst_energy > 0.44:
                self._drop_until = max(self._drop_until, now + 1.2)
            elif self._buildup_score > 0.52 and inst_energy < 0.28 and bass < 0.22:
                # Brief breath before drop (Pre-Drop Dip -> stronger hit contrast)
                self._pre_drop_until = max(self._pre_drop_until, now + 0.40)

            if now < self._drop_until:
                self.section = "drop"
            elif now < self._pre_drop_until:
                self.section = "pre_drop"
            elif ratio > 1.06 and (
                hihat > 0.42
                or snare > 0.45
                or self._snare_flash > 0.5
                or self._centroid_smooth > 0.48
            ):
                self._buildup_score = min(1.0, self._buildup_score + 0.065)
                self.section = "buildup" if self._buildup_score > 0.30 else "calm"
            else:
                self._buildup_score = max(0.0, self._buildup_score - 0.035)
                self.section = "calm"

        # Signal map for user trigger rules (Band -> Light -> Color)
        signals: dict[str, float] = {
            "bass": bass,
            "sub_bass": sub_bass,
            "kick_beat": max(self._beat_flash, kick * 0.85),
            "low_mid": low_mid,
            "vocals": vocals,
            "snare": max(snare, self._snare_flash),
            "hihat": hihat,
            "drop": 1.0 if self.section == "drop" else self._drop_impact_flash,
            "buildup": self._buildup_score if self.section == "buildup" else 0.0,
            "stereo_l": st_l,
            "stereo_r": st_r,
            "energy": inst_energy,
        }

        # Gated Strobe / Blinder
        no_effects = bool(self.cfg.get("no_effects", False))
        strobe_enabled = bool(self.cfg.get("strobe_enabled", True)) and not no_effects
        strobe_thr = float(self.cfg.get("strobe_threshold", 0.62))
        cooldown_s = max(0.14, float(self.cfg.get("strobe_cooldown_ms", 280)) / 1000.0)
        duration_s = max(0.06, float(self.cfg.get("strobe_duration_ms", 115)) / 1000.0)

        while self._strobe_timestamps and (now - self._strobe_timestamps[0]) > 1.0:
            self._strobe_timestamps.popleft()

        strobe_firing = False
        if not no_effects and self.live_hold_strobe:
            strobe_firing = (int(now * 8) % 2) == 0
        elif (
            strobe_enabled
            and not is_silent
            and (
                self.section == "drop"
                or (self.section == "buildup" and self._buildup_score > 0.55)
            )
        ):
            peak_trigger = max(
                self._beat_flash * bass,
                self._snare_flash * max(snare, hihat),
                self._drop_impact_flash,
            )
            if (
                peak_trigger >= strobe_thr
                and (now - self._strobe_last_ts) >= cooldown_s
                and len(self._strobe_timestamps) < 4
            ):
                self._strobe_last_ts = now
                self._strobe_active_until = now + duration_s
                self._strobe_timestamps.append(now)
            strobe_firing = now < self._strobe_active_until

        # Active palette colors
        palette_name = str(self.cfg.get("palette", "pure_white"))
        is_pure_white = palette_name == "pure_white"
        palette = self._active_palette()
        c_primary = palette[self.palette_index % len(palette)]
        c_secondary = palette[(self.palette_index + 1) % len(palette)]
        c_accent = palette[(self.palette_index + 2) % len(palette)]
        c_fourth = palette[(self.palette_index + 3) % len(palette)]

        chase_ids = [
            lid
            for lid in light_ids
            if enabled_map.get(lid, True) and self._get_light_music_cfg(lid).get("role") == "chase"
        ]
        # During buildup the chase wave runs 2x faster to build tension
        chase_step = self.beat_count * (2 if self.section == "buildup" else 1)
        chase_head = (
            (chase_step * self._chase_direction) % len(chase_ids) if chase_ids else 0
        )

        section_scale = {
            "silence": 0.0,
            "calm": 0.68,
            "buildup": 0.72 + 0.28 * self._buildup_score,
            "pre_drop": 0.18,
            "drop": 1.00,
        }.get(self.section, 0.8)

        outputs: dict[str, MusicLightOutput] = {}
        active_rule_ids: list[str] = []

        for idx, lid in enumerate(light_ids):
            if not enabled_map.get(lid, True):
                continue

            lcfg = self._get_light_music_cfg(lid)
            role = str(lcfg.get("role", "wash"))
            lock_bri = bool(lcfg.get("lock_brightness", False))
            floor_bri = int(np.clip(int(lcfg.get("min_brightness", 50)), 0, 255))
            ceil_bri = int(np.clip(int(lcfg.get("max_brightness", 230)), max(1, floor_bri), 255))
            attack = float(np.clip(lcfg.get("attack", 0.5), 0.05, 1.0))
            release = float(np.clip(lcfg.get("release", 0.12), 0.02, 0.8))
            max_hz = float(np.clip(lcfg.get("max_hz", 6.0), 0.5, 20.0))
            disable_trans = bool(lcfg.get("disable_transition", True))
            on_off_fx = bool(lcfg.get("on_off_fx", False))

            if self.live_blackout:
                st = ZoneState(rgb=(0, 0, 0), brightness=0, is_black=True)
                bo_onoff = (
                    (not no_effects)
                    and on_off_fx
                    and role in ("strobe", "ping_pong_l", "ping_pong_r")
                )
                should = self._should_send(
                    lid, st, now, max_hz=12.0, force_deadband=1, on_off_only=bo_onoff
                )
                outputs[lid] = MusicLightOutput(
                    state=st, should_send=should, transition=0.0, on_off_only=bo_onoff
                )
                continue

            if no_effects:
                raw_lamp_col = lcfg.get("custom_color")
                if isinstance(raw_lamp_col, (list, tuple)) and len(raw_lamp_col) >= 3:
                    steady_rgb = (
                        int(np.clip(int(raw_lamp_col[0]), 0, 255)),
                        int(np.clip(int(raw_lamp_col[1]), 0, 255)),
                        int(np.clip(int(raw_lamp_col[2]), 0, 255)),
                    )
                else:
                    steady_rgb = palette[(self.palette_index + idx) % len(palette)]

                if lock_bri:
                    steady_bri = max(1, floor_bri)
                elif floor_bri > 0:
                    steady_bri = int(round(floor_bri + 0.50 * (ceil_bri - floor_bri)))
                else:
                    steady_bri = max(95, int(round(0.55 * ceil_bri)))
                steady_bri = int(np.clip(steady_bri, 1, 255))

                target_lab = linear_to_oklab_vec(srgb_u8_to_linear_vec(steady_rgb))
                if lid not in self._ema_oklab:
                    self._ema_oklab[lid] = target_lab
                else:
                    self._ema_oklab[lid] = 0.08 * target_lab + 0.92 * self._ema_oklab[lid]
                out_rgb = linear_vec_to_srgb_u8(oklab_to_linear_vec(self._ema_oklab[lid]))

                ov = gain_overrides.get(lid) or {}
                r = out_rgb[0] * float(ov.get("gain_r", self.color_cfg.get("gain_r", 1.0)))
                g = out_rgb[1] * float(ov.get("gain_g", self.color_cfg.get("gain_g", 1.0)))
                b = out_rgb[2] * float(ov.get("gain_b", self.color_cfg.get("gain_b", 1.0)))
                peak = max(r, g, b, 1e-6)
                out_rgb = (
                    int(np.clip(round((r / peak) * 255.0), 0, 255)),
                    int(np.clip(round((g / peak) * 255.0), 0, 255)),
                    int(np.clip(round((b / peak) * 255.0), 0, 255)),
                )
                state = ZoneState(rgb=out_rgb, brightness=steady_bri, is_black=False)
                should_send = self._should_send(
                    lid, state, now, max_hz=min(max_hz, 1.5), force_deadband=8
                )
                transition = 0.0 if disable_trans else 0.65
                outputs[lid] = MusicLightOutput(
                    state=state, should_send=should_send, transition=transition
                )
                continue

            color_alpha = 0.25
            bypass_envelope = False
            use_on_off_only = False
            target_level = 0.0
            target_rgb = c_primary

            # 1) Check user trigger rules (Band -> Light -> Color)
            rule_hit = self._evaluate_rules_for_light(lid, signals, now, is_silent)
            if rule_hit is not None:
                r_col, r_lvl, r_alpha, r_min, r_max, r_id, r_beh = rule_hit
                target_rgb = r_col
                target_level = r_lvl
                color_alpha = r_alpha
                floor_bri = r_min
                ceil_bri = r_max
                bypass_envelope = r_alpha >= 0.80
                if on_off_fx and r_beh == "strobe":
                    use_on_off_only = True
                if r_id not in active_rule_ids:
                    active_rule_ids.append(r_id)
            elif on_off_fx and role in ("strobe", "ping_pong_l", "ping_pong_r"):
                # Fast ON/OFF toggle mode for Strobe and Ping-Pong (no color updates sent)
                use_on_off_only = True
                bypass_envelope = True
                color_alpha = 1.0
                raw_lamp_col = lcfg.get("custom_color")
                steady_rgb = (
                    (int(raw_lamp_col[0]), int(raw_lamp_col[1]), int(raw_lamp_col[2]))
                    if isinstance(raw_lamp_col, (list, tuple)) and len(raw_lamp_col) >= 3
                    else (255, 255, 255)
                )
                if role == "strobe":
                    is_on = strobe_firing
                else:
                    is_my_turn = (self.beat_count % 2) == (0 if role == "ping_pong_l" else 1)
                    is_on = (not is_silent) and is_my_turn
                target_level = 1.0 if is_on else 0.0
                target_rgb = steady_rgb if is_on else (0, 0, 0)
            else:
                # 2) Concert choreography with phase contrast and section dynamics
                wave_spd = 1.2 if self.section == "drop" else 0.55
                phase_wave = 0.5 + 0.5 * math.sin(now * wave_spd + idx * 1.35)

                if role == "wash":
                    wash_mix = 0.45 * vocals + 0.35 * phase_wave + 0.20 * self._centroid_smooth
                    target_rgb = lerp_oklab_u8(c_primary, c_secondary, wash_mix)
                    base_wash = 0.26 + 0.58 * (0.55 * vocals + 0.25 * low_mid + 0.20 * bass)
                    # During drops, wash breathes anti-phase to kick (negative space depth)
                    duck = 0.28 * contrast * self._beat_flash if self.section == "drop" else 0.0
                    target_level = base_wash * section_scale * (1.0 - duck)
                    color_alpha = 0.14

                elif role == "bass":
                    bass_mix = min(1.0, self._beat_flash * 0.72 + sub_bass * 0.25)
                    target_rgb = lerp_oklab_u8(c_primary, c_accent, bass_mix)
                    target_level = max(bass * 0.88, self._beat_flash) * section_scale
                    color_alpha = 0.42

                elif role == "melody":
                    mel_mix = min(1.0, vocals * 0.8 + self._centroid_smooth * 0.3)
                    target_rgb = lerp_oklab_u8(c_secondary, c_accent, mel_mix)
                    target_level = (0.20 + 0.80 * max(vocals, low_mid * 0.7)) * section_scale
                    color_alpha = 0.24

                elif role == "hihat":
                    hh_mix = min(1.0, self._snare_flash * 0.70 + hihat * 0.25)
                    target_rgb = lerp_oklab_u8(c_accent, (255, 255, 255), hh_mix)
                    hh_lvl = max(snare * 0.80, hihat * 0.78, self._snare_flash)
                    target_level = hh_lvl * section_scale
                    color_alpha = 0.52

                elif role == "ping_pong_l":
                    is_my_turn = (self.beat_count % 2) == 0
                    target_rgb = c_primary if is_my_turn else c_secondary
                    off_level = max(0.06, (0.28 - 0.20 * contrast) * bass)
                    target_level = (
                        max(bass * 0.82, self._beat_flash) if is_my_turn else off_level
                    ) * section_scale
                    color_alpha = 0.42

                elif role == "ping_pong_r":
                    is_my_turn = (self.beat_count % 2) == 1
                    target_rgb = c_accent if is_my_turn else c_primary
                    off_level = max(0.06, (0.28 - 0.20 * contrast) * bass)
                    target_level = (
                        max(bass * 0.82, self._beat_flash) if is_my_turn else off_level
                    ) * section_scale
                    color_alpha = 0.42

                elif role == "chase":
                    my_pos = chase_ids.index(lid) if lid in chase_ids else 0
                    dist = (my_pos - chase_head) % max(1, len(chase_ids))
                    if dist == 0:
                        target_level = max(0.82, self._beat_flash) * section_scale
                        target_rgb = c_accent
                    elif dist == 1:
                        target_level = (0.38 - 0.16 * contrast) * section_scale
                        target_rgb = c_secondary
                    else:
                        target_level = (0.14 - 0.08 * contrast) * section_scale
                        target_rgb = c_primary
                    color_alpha = 0.42

                elif role == "stereo_l":
                    pan_boost = max(0.0, -stereo_pan) * 0.55
                    target_rgb = lerp_oklab_u8(c_primary, c_fourth, min(1.0, vocals + pan_boost))
                    target_level = min(1.0, (st_l * 0.85 + pan_boost) * section_scale)
                    color_alpha = 0.34

                elif role == "stereo_r":
                    pan_boost = max(0.0, stereo_pan) * 0.55
                    target_rgb = lerp_oklab_u8(c_secondary, c_accent, min(1.0, vocals + pan_boost))
                    target_level = min(1.0, (st_r * 0.85 + pan_boost) * section_scale)
                    color_alpha = 0.34

                elif role == "strobe":
                    bypass_envelope = True
                    if strobe_firing:
                        target_rgb = (255, 255, 255)
                        target_level = 1.0
                    elif self.section == "buildup" and self._buildup_score > 0.45:
                        # Near buildup peak, strobe softly glimmers at the edge
                        target_rgb = c_accent
                        target_level = 0.22 * self._buildup_score * phase_wave
                    else:
                        target_rgb = c_primary
                        target_level = 0.0
                    color_alpha = 1.0

                # Optional fixed color from custom palette or per-lamp custom_color
                pal_ov = self._palette_light_override(lid)
                raw_lamp_col = lcfg.get("custom_color")
                if pal_ov is not None and not (role == "strobe" and strobe_firing):
                    target_rgb = pal_ov
                elif (
                    isinstance(raw_lamp_col, (list, tuple))
                    and len(raw_lamp_col) >= 3
                    and not (role == "strobe" and strobe_firing)
                ):
                    target_rgb = (int(raw_lamp_col[0]), int(raw_lamp_col[1]), int(raw_lamp_col[2]))

                # Cinematic impact on 1st drop beat + beam white highlight on strong peaks
                if not is_silent and not (role == "strobe" and not strobe_firing):
                    if self._drop_impact_flash > 0.30:
                        target_level = min(1.0, max(target_level, 0.85 * self._drop_impact_flash))
                        if white_boost > 0.05:
                            target_rgb = lerp_oklab_u8(
                                target_rgb, (255, 255, 255), self._drop_impact_flash * white_boost
                            )
                    elif (
                        not is_pure_white
                        and white_boost > 0.05
                        and self.section == "drop"
                        and target_level > 0.80
                        and self._beat_flash > 0.65
                    ):
                        target_rgb = lerp_oklab_u8(
                            target_rgb, (255, 255, 255), 0.35 * white_boost * self._beat_flash
                        )

                # Dynamic contrast shaping (sharper peaks, deeper valleys)
                if contrast > 0.01 and not bypass_envelope and role != "wash":
                    gamma_c = 1.0 + 0.75 * contrast
                    target_level = float(max(0.0, min(1.0, target_level)) ** gamma_c)

            if is_silent and not self.live_hold_strobe:
                target_level = 0.0

            if use_on_off_only:
                is_on = target_level >= 0.5
                bri = ceil_bri if is_on else 0
                out_rgb = target_rgb if is_on else (0, 0, 0)
                state = ZoneState(rgb=out_rgb, brightness=bri, is_black=(not is_on))
                eff_hz = (
                    max(max_hz, 10.0)
                    if (role == "strobe" or self.live_hold_strobe or rule_hit is not None)
                    else max(max_hz, 6.0)
                )
                should_send = self._should_send(
                    lid, state, now, max_hz=eff_hz, on_off_only=True
                )
                outputs[lid] = MusicLightOutput(
                    state=state, should_send=should_send, transition=0.0, on_off_only=True
                )
                continue

            # Asymmetric Attack / Release envelope
            if bypass_envelope:
                env = target_level
            else:
                prev_env = self._env_val.get(lid, 0.0)
                coeff = attack if target_level >= prev_env else release
                env = prev_env + coeff * (target_level - prev_env)
                self._env_val[lid] = env

            if role == "strobe" and not strobe_firing and rule_hit is None and target_level <= 0.01:
                bri = floor_bri
            elif lock_bri and rule_hit is None:
                bri = max(1, floor_bri)
            else:
                bri = int(round(floor_bri + np.clip(env, 0.0, 1.0) * (ceil_bri - floor_bri)))
                if floor_bri > 0:
                    bri = max(floor_bri, bri)

            # Oklab color smoothing + LED white balance
            target_lab = linear_to_oklab_vec(srgb_u8_to_linear_vec(target_rgb))
            if lid not in self._ema_oklab or color_alpha >= 0.99:
                self._ema_oklab[lid] = target_lab
            else:
                self._ema_oklab[lid] = (
                    color_alpha * target_lab + (1.0 - color_alpha) * self._ema_oklab[lid]
                )

            out_rgb = linear_vec_to_srgb_u8(oklab_to_linear_vec(self._ema_oklab[lid]))

            if not (role == "strobe" and strobe_firing):
                ov = gain_overrides.get(lid) or {}
                r = out_rgb[0] * float(ov.get("gain_r", self.color_cfg.get("gain_r", 1.0)))
                g = out_rgb[1] * float(ov.get("gain_g", self.color_cfg.get("gain_g", 1.0)))
                b = out_rgb[2] * float(ov.get("gain_b", self.color_cfg.get("gain_b", 1.0)))
                peak = max(r, g, b, 1e-6)
                out_rgb = (
                    int(np.clip(round((r / peak) * 255.0), 0, 255)),
                    int(np.clip(round((g / peak) * 255.0), 0, 255)),
                    int(np.clip(round((b / peak) * 255.0), 0, 255)),
                )

            state = ZoneState(rgb=out_rgb, brightness=bri, is_black=(bri <= 0))
            is_strobe_burst = role == "strobe" and (strobe_firing or self.live_hold_strobe)
            eff_hz = max(max_hz, 10.0) if (is_strobe_burst or rule_hit is not None) else max_hz
            should_send = self._should_send(lid, state, now, max_hz=eff_hz)
            no_trans = disable_trans or role == "strobe" or rule_hit is not None
            transition = 0.0 if no_trans else round(0.6 / max(max_hz, 1.0), 2)
            outputs[lid] = MusicLightOutput(
                state=state, should_send=should_send, transition=transition
            )

        change_every = max(1, int(self.cfg.get("color_change_beats", 8)))
        self.telemetry = {
            "active": not is_silent,
            "section": self.section,
            "sub_bass_pct": int(round(sub_bass * 100)),
            "kick_pct": int(round(bass * 100)),
            "low_mid_pct": int(round(low_mid * 100)),
            "vocals_pct": int(round(vocals * 100)),
            "snare_pct": int(round(snare * 100)),
            "hihat_pct": int(round(hihat * 100)),
            "punch_pct": int(round(self._beat_flash * 100)),
            "stereo_l_pct": int(round(st_l * 100)),
            "stereo_r_pct": int(round(st_r * 100)),
            "stereo_pan": round(stereo_pan, 2),
            "centroid_pct": int(round(self._centroid_smooth * 100)),
            "buildup_pct": int(round(self._buildup_score * 100)),
            "beat_count": self.beat_count,
            "beat_in_bar": (self.beat_count % change_every) + 1,
            "bpm": int(round(self.estimated_bpm)) if not is_silent else 0,
            "color_change_beats": change_every,
            "palette_index": self.palette_index,
            "strobe_firing": strobe_firing,
            "no_effects": no_effects,
            "live_hold_strobe": False if no_effects else self.live_hold_strobe,
            "live_blackout": self.live_blackout,
            "active_rules": active_rule_ids,
            "spectrum": [int(round(float(v) * 100.0)) for v in self._spec_m],
            "spectrum_l": [int(round(float(v) * 100.0)) for v in self._spec_l],
            "spectrum_r": [int(round(float(v) * 100.0)) for v in self._spec_r],
            "light_states": {
                lid: {
                    "rgb": [int(out.state.rgb[0]), int(out.state.rgb[1]), int(out.state.rgb[2])],
                    "brightness": int(out.state.brightness),
                }
                for lid, out in outputs.items()
            },
        }
        return outputs

    def _should_send(
        self,
        light_id: str,
        state: ZoneState,
        now: float,
        max_hz: float,
        force_deadband: int | None = None,
        on_off_only: bool = False,
    ) -> bool:
        prev = self._last_sent_state.get(light_id)
        if prev is None:
            self._last_sent_state[light_id] = state
            self._last_sent_ts[light_id] = now
            return True

        on_off_changed = (state.brightness == 0) != (prev.brightness == 0)
        if on_off_only:
            if not on_off_changed:
                return False
            min_toggle_dt = 1.0 / max(1.0, max_hz)
            if (now - self._last_sent_ts.get(light_id, 0.0)) < min_toggle_dt:
                return False
            self._last_sent_state[light_id] = state
            self._last_sent_ts[light_id] = now
            return True

        min_interval = 1.0 / max(0.5, max_hz)
        if not on_off_changed and (now - self._last_sent_ts.get(light_id, 0.0)) < min_interval:
            return False

        deadband = force_deadband if force_deadband is not None else 6
        rgb_diff = max(abs(a - b) for a, b in zip(state.rgb, prev.rgb, strict=True))
        bri_diff = abs(state.brightness - prev.brightness)

        if on_off_changed or rgb_diff >= deadband or bri_diff >= deadband:
            self._last_sent_state[light_id] = state
            self._last_sent_ts[light_id] = now
            return True
        return False
