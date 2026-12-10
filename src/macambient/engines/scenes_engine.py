from __future__ import annotations

import math
import time
from collections.abc import Sequence
from typing import Any

from macambient.core.models import (
    ColorConfig,
    LightFixtureConfig,
    RoomLayoutConfig,
    SceneConfig,
    SceneName,
    ZoneState,
)
from macambient.engines.accent_engine import oklch_to_srgb255
from macambient.engines.color_engine import is_night_cap_active

SCENE_CATALOG: list[dict[str, str]] = [
    {
        "id": "fireplace",
        "name": "Fireplace",
        "subtitle": "Warm embers, flickering flames, and amber sparks",
        "accent": "#ff6b2b",
    },
    {
        "id": "aurora",
        "name": "Aurora Borealis",
        "subtitle": "Slow curtains of emerald, turquoise, and violet in OKLCH",
        "accent": "#14ca74",
    },
    {
        "id": "ocean",
        "name": "Ocean",
        "subtitle": "Deep blue and bioluminescent waves across the room",
        "accent": "#00c2ff",
    },
    {
        "id": "storm",
        "name": "Storm",
        "subtitle": "Midnight indigo with distant natural lightning flashes",
        "accent": "#7f9cff",
    },
    {
        "id": "sunrise",
        "name": "Sunrise",
        "subtitle": "Calm cycle from dawn through rose and gold into daylight",
        "accent": "#fdb52a",
    },
    {
        "id": "cyberpunk",
        "name": "Cyberpunk Neon",
        "subtitle": "Pulsing magenta, electric cyan, and midnight violet",
        "accent": "#cb3cff",
    },
    {
        "id": "forest",
        "name": "Emerald Forest",
        "subtitle": "Lush moss greens with warm sunbeams filtering through leaves",
        "accent": "#22c55e",
    },
    {
        "id": "sunset",
        "name": "Golden Sunset",
        "subtitle": "Warm coral, peach, and deep twilight plum horizon",
        "accent": "#ff5e7e",
    },
    {
        "id": "cosmos",
        "name": "Deep Cosmos",
        "subtitle": "Indigo nebulae drifting with violet and starlight shimmer",
        "accent": "#818cf8",
    },
    {
        "id": "sakura",
        "name": "Sakura Breeze",
        "subtitle": "Soft cherry blossom pink, warm ivory, and gentle lavender",
        "accent": "#f472b6",
    },
    {
        "id": "lava",
        "name": "Volcanic Lava",
        "subtitle": "Slow-flowing molten crimson, ember orange, and deep glow",
        "accent": "#ef4444",
    },
    {
        "id": "arctic",
        "name": "Arctic Ice",
        "subtitle": "Crisp glacier cyan, frost mint, and cool polar cobalt",
        "accent": "#38bdf8",
    },
    {
        "id": "rainbow",
        "name": "Prism Spectrum",
        "subtitle": "Silky full-spectrum OKLCH color wave gliding across the room",
        "accent": "#a855f7",
    },
    {
        "id": "candlelight",
        "name": "Candlelight",
        "subtitle": "Calm intimate warm glow with gentle organic flame sway",
        "accent": "#f59e0b",
    },
]


class SceneEngine:
    """Procedural OKLCH lighting scenes operating spatially across all room lights."""

    def __init__(self, scene_cfg: SceneConfig, color_cfg: ColorConfig) -> None:
        self.cfg = scene_cfg
        self.color_cfg = color_cfg
        self._start_mono: float = time.monotonic()
        self._phase: float = 0.0
        self._last_mono: float | None = None
        self._last_sent: dict[str, ZoneState] = {}
        self._last_ts: dict[str, float] = {}
        self._lightning_flash: float = 0.0
        self._next_lightning_at: float = self._start_mono + 5.5

    def update_config(self, scene_cfg: SceneConfig, color_cfg: ColorConfig) -> None:
        self.cfg = scene_cfg
        self.color_cfg = color_cfg

    def reset(self) -> None:
        self._last_sent.clear()
        self._last_ts.clear()
        self._last_mono = None
        self._lightning_flash = 0.0

    def invalidate_light(self, light_id: str | None = None) -> None:
        if light_id is None:
            self._last_sent.clear()
            self._last_ts.clear()
        else:
            self._last_sent.pop(light_id, None)
            self._last_ts.pop(light_id, None)

    def step(
        self,
        lights: Sequence[LightFixtureConfig],
        layout: RoomLayoutConfig,
        now_mono: float | None = None,
    ) -> dict[str, tuple[ZoneState, bool]]:
        now = time.monotonic() if now_mono is None else now_mono
        dt = 0.1 if self._last_mono is None else max(0.01, min(1.0, now - self._last_mono))
        self._last_mono = now
        self._phase += dt * self.cfg.speed

        # Storm lightning state update
        if self.cfg.active_scene == "storm":
            if now >= self._next_lightning_at:
                self._lightning_flash = 1.0
                pseudo_gap = 3.5 + ((math.sin(now * 1.73) * 0.5 + 0.5) * 6.5) / max(
                    0.3, self.cfg.speed
                )
                self._next_lightning_at = now + pseudo_gap
            else:
                self._lightning_flash *= max(0.0, 1.0 - dt * 5.2)
        else:
            self._lightning_flash = 0.0

        base_bri = self.cfg.brightness
        if is_night_cap_active(self.color_cfg.night_cap):
            base_bri = min(base_bri, self.color_cfg.night_cap.max_brightness)

        results: dict[str, tuple[ZoneState, bool]] = {}
        for idx, light in enumerate(lights):
            if not light.enabled or light.brightness_scale <= 0.005:
                results[light.id] = (ZoneState(), False)
                continue

            nx = light.x_cm / max(1.0, layout.width_cm)
            ny = light.y_cm / max(1.0, layout.height_cm)
            nz = light.height_z
            spatial = 0.65 * nx + 0.25 * ny + 0.10 * nz + idx * 0.07

            l_val, c_val, h_deg, bri_mult = self._sample_scene(
                self.cfg.active_scene, self._phase, spatial, nz
            )
            c_scaled = c_val * self.cfg.saturation
            raw_rgb = oklch_to_srgb255(l_val, c_scaled, h_deg, normalize_for_led=True)
            rgb = self._apply_gain(raw_rgb, light)

            bri = int(
                max(
                    self.color_cfg.min_brightness,
                    min(
                        255,
                        round(base_bri * bri_mult * light.brightness_scale),
                    ),
                )
            )
            strip_rgb: tuple[tuple[int, int, int], ...] | None = None
            if light.led_count > 1:
                strip_pixels: list[tuple[int, int, int]] = []
                denom = max(1, light.led_count - 1)
                for led_i in range(light.led_count):
                    pos = led_i / denom
                    sl, sc, sh, _ = self._sample_scene(
                        self.cfg.active_scene, self._phase, spatial + pos * 0.45, nz
                    )
                    s_raw = oklch_to_srgb255(
                        sl, sc * self.cfg.saturation, sh, normalize_for_led=True
                    )
                    strip_pixels.append(self._apply_gain(s_raw, light))
                strip_rgb = tuple(strip_pixels)

            state = ZoneState(rgb=rgb, brightness=bri, is_black=False, strip_rgb=strip_rgb)
            should = self._should_send(light, state, now)
            results[light.id] = (state, should)

        return results

    def _sample_scene(
        self, scene: SceneName, t: float, spatial: float, height_z: float
    ) -> tuple[float, float, float, float]:
        """Returns (L, C, H_deg, brightness_multiplier) in OKLCH space."""
        if scene == "fireplace":
            flicker = (
                0.55
                + 0.22 * math.sin(t * 2.3 + spatial * 5.0)
                + 0.15 * math.sin(t * 5.7 + spatial * 11.0)
                + 0.08 * math.sin(t * 11.3 + spatial * 3.0)
            )
            hue = 30.0 + 26.0 * flicker + 8.0 * height_z
            chroma = 0.19 + 0.04 * flicker
            bri_mult = 0.52 + 0.48 * max(0.0, min(1.0, flicker))
            return 0.68, chroma, hue, bri_mult

        if scene == "aurora":
            wave = 0.5 + 0.5 * math.sin(t * 0.42 + spatial * 3.8)
            ribbon = 0.5 + 0.5 * math.sin(t * 0.19 - spatial * 2.1 + height_z * 2.0)
            # Sweeps smoothly across emerald (150°) -> cyan (200°) -> violet (305°)
            hue = (148.0 + 158.0 * (0.6 * wave + 0.4 * ribbon)) % 360.0
            chroma = 0.17 + 0.05 * wave
            bri_mult = 0.62 + 0.35 * (0.5 + 0.5 * math.cos(t * 0.31 + spatial * 4.5))
            return 0.72, chroma, hue, bri_mult

        if scene == "ocean":
            swell = 0.5 + 0.5 * math.sin(t * 0.55 - spatial * 4.2)
            foam = 0.5 + 0.5 * math.sin(t * 1.15 + spatial * 7.5)
            hue = 205.0 + 48.0 * (1.0 - swell) - 15.0 * foam * height_z
            chroma = 0.15 + 0.05 * swell
            bri_mult = 0.58 + 0.36 * (0.7 * swell + 0.3 * foam)
            return 0.66, chroma, hue, bri_mult

        if scene == "storm":
            sky = 0.5 + 0.5 * math.sin(t * 0.35 + spatial * 3.0)
            flash = self._lightning_flash * (0.6 + 0.4 * height_z)
            if flash > 0.25:
                return 0.94, 0.03, 245.0, min(1.35, 0.75 + 0.6 * flash)
            hue = 250.0 + 28.0 * sky
            chroma = 0.13 + 0.04 * sky
            bri_mult = 0.38 + 0.22 * sky
            return 0.52, chroma, hue, bri_mult

        if scene == "sunrise":
            cycle = 0.5 + 0.5 * math.sin(t * 0.18 + spatial * 1.1)
            # Deep indigo (280°) -> warm rose (15°) -> golden amber (68°)
            if cycle < 0.35:
                frac = cycle / 0.35
                hue = (285.0 + frac * 90.0) % 360.0
                chroma = 0.14 + 0.04 * frac
            else:
                frac = (cycle - 0.35) / 0.65
                hue = 15.0 + frac * 58.0
                chroma = 0.18 - 0.05 * frac
            bri_mult = 0.42 + 0.58 * cycle
            return 0.70, chroma, hue, bri_mult

        if scene == "forest":
            canopy = 0.5 + 0.5 * math.sin(t * 0.32 + spatial * 3.5)
            sunbeam = 0.5 + 0.5 * math.sin(t * 0.71 - spatial * 5.2 + height_z * 2.4)
            # Deep emerald (148°) -> moss (128°) -> warm sunlit leaf (98°)
            hue = 148.0 - 46.0 * (0.55 * canopy + 0.45 * sunbeam * height_z)
            chroma = 0.16 + 0.04 * sunbeam
            bri_mult = 0.55 + 0.42 * (0.6 * canopy + 0.4 * sunbeam)
            return 0.67, chroma, hue, bri_mult

        if scene == "sunset":
            drift = 0.5 + 0.5 * math.sin(t * 0.24 + spatial * 2.6)
            glow = 0.5 + 0.5 * math.cos(t * 0.48 - spatial * 1.9)
            # Twilight plum (325°) -> coral rose (14°) -> golden peach (52°)
            hue = (325.0 + 87.0 * (0.65 * drift + 0.35 * glow)) % 360.0
            chroma = 0.19 + 0.04 * glow
            bri_mult = 0.56 + 0.40 * drift
            return 0.69, chroma, hue, bri_mult

        if scene == "cosmos":
            nebula = 0.5 + 0.5 * math.sin(t * 0.28 + spatial * 3.1)
            star = max(0.0, math.sin(t * 1.9 + spatial * 13.0)) ** 6
            # Deep space indigo (268°) -> nebula violet (302°) with starlight lift
            hue = 264.0 + 42.0 * nebula - 28.0 * star
            chroma = 0.18 * (1.0 - 0.45 * star)
            bri_mult = 0.46 + 0.34 * nebula + 0.32 * star
            return 0.58 + 0.18 * star, chroma, hue, bri_mult

        if scene == "sakura":
            breeze = 0.5 + 0.5 * math.sin(t * 0.38 + spatial * 3.4)
            petal = 0.5 + 0.5 * math.sin(t * 0.85 - spatial * 4.8)
            # Blossom pink (348°) -> lavender (316°) -> warm ivory tint
            hue = 316.0 + 36.0 * breeze
            chroma = 0.11 + 0.05 * petal
            bri_mult = 0.66 + 0.28 * (0.5 * breeze + 0.5 * petal)
            return 0.78, chroma, hue, bri_mult

        if scene == "lava":
            magma = 0.5 + 0.5 * math.sin(t * 0.40 + spatial * 4.6)
            surge = 0.5 + 0.5 * math.sin(t * 0.92 - spatial * 6.4)
            # Deep crimson (18°) -> molten orange-amber (46°)
            hue = 18.0 + 28.0 * (0.65 * magma + 0.35 * surge)
            chroma = 0.21 + 0.03 * surge
            bri_mult = 0.48 + 0.50 * (0.7 * magma + 0.3 * surge)
            return 0.63, chroma, hue, bri_mult

        if scene == "arctic":
            glacier = 0.5 + 0.5 * math.sin(t * 0.34 + spatial * 3.6)
            frost = 0.5 + 0.5 * math.cos(t * 0.78 + spatial * 5.4)
            # Frost mint (188°) -> glacier cyan (212°) -> polar cobalt (238°)
            hue = 188.0 + 50.0 * (0.6 * glacier + 0.4 * frost)
            chroma = 0.14 + 0.04 * glacier
            bri_mult = 0.62 + 0.34 * frost
            return 0.75, chroma, hue, bri_mult

        if scene == "rainbow":
            hue = (t * 28.0 + spatial * 120.0) % 360.0
            shimmer = 0.5 + 0.5 * math.sin(t * 0.65 + spatial * 2.5)
            return 0.72, 0.20, hue, 0.72 + 0.22 * shimmer

        if scene == "candlelight":
            sway = (
                0.62
                + 0.20 * math.sin(t * 1.8 + spatial * 4.2)
                + 0.12 * math.sin(t * 4.1 - spatial * 6.7)
                + 0.06 * math.sin(t * 7.9 + spatial * 2.1)
            )
            hue = 52.0 + 14.0 * sway
            chroma = 0.14 + 0.02 * sway
            bri_mult = 0.58 + 0.30 * max(0.0, min(1.0, sway))
            return 0.71, chroma, hue, bri_mult

        # cyberpunk
        pulse = 0.5 + 0.5 * math.sin(t * 0.95 + spatial * 4.8)
        hue = (318.0 + 245.0 * pulse) % 360.0
        chroma = 0.24
        bri_mult = 0.68 + 0.30 * (0.5 + 0.5 * math.cos(t * 1.4 - spatial * 3.2))
        return 0.70, chroma, hue, bri_mult

    def _apply_gain(
        self, raw_rgb: list[int], light: LightFixtureConfig
    ) -> tuple[int, int, int]:
        gr = light.gain_r if light.gain_r is not None else self.color_cfg.gain_r
        gg = light.gain_g if light.gain_g is not None else self.color_cfg.gain_g
        gb = light.gain_b if light.gain_b is not None else self.color_cfg.gain_b
        r = raw_rgb[0] * gr
        g = raw_rgb[1] * gg
        b = raw_rgb[2] * gb
        peak = max(r, g, b, 1e-6)
        return (
            int(max(0, min(255, round((r / peak) * 255.0)))),
            int(max(0, min(255, round((g / peak) * 255.0)))),
            int(max(0, min(255, round((b / peak) * 255.0)))),
        )

    def _should_send(
        self, light: LightFixtureConfig, state: ZoneState, now: float
    ) -> bool:
        if light.transport != "ha" and light.led_count > 1:
            return True
        prev = self._last_sent.get(light.id)
        if prev is None:
            self._last_sent[light.id] = state
            self._last_ts[light.id] = now
            return True

        min_iv = max(0.12, float(light.min_interval))
        if (now - self._last_ts.get(light.id, 0.0)) < min_iv:
            return False

        deadband = max(2, int(round(self.color_cfg.deadband * light.deadband_scale)))
        rgb_diff = max(abs(a - b) for a, b in zip(state.rgb, prev.rgb, strict=True))
        bri_diff = abs(state.brightness - prev.brightness)
        if rgb_diff >= deadband or bri_diff >= deadband:
            self._last_sent[light.id] = state
            self._last_ts[light.id] = now
            return True
        return False

    def telemetry(self) -> dict[str, Any]:
        return {
            "active_scene": self.cfg.active_scene,
            "speed": self.cfg.speed,
            "brightness": self.cfg.brightness,
            "saturation": self.cfg.saturation,
            "catalog": SCENE_CATALOG,
        }
