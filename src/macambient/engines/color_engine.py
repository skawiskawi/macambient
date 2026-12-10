from __future__ import annotations

import colorsys
import datetime
import math
import time
from collections.abc import Sequence

import numpy as np

from macambient.core.color_math import (
    estimate_kelvin_from_rgb,
    kelvin_to_srgb_unit,
    linear_to_oklab_vec,
    linear_to_srgb,
    oklab_to_linear_vec,
    srgb_to_linear,
)
from macambient.core.models import (
    BiasConfig,
    ColorConfig,
    ExtractionMode,
    LightFixtureConfig,
    NightCapConfig,
    ZoneState,
)

__all__ = [
    "ColorEngine",
    "ZoneState",
    "compute_adaptive_bias",
    "dt_adjusted_alpha",
    "estimate_kelvin_from_rgb",
    "is_night_cap_active",
    "kelvin_to_srgb_unit",
]

_REF_FPS = 6.0
_CROP_TIGHTEN_SECONDS = 1.35


def compute_adaptive_bias(
    bias_cfg: BiasConfig,
    sun_elevation: float | None = None,
    now: datetime.datetime | None = None,
) -> tuple[int, int]:
    """Computes adaptive Kelvin and base brightness from HA sun elevation or local clock."""
    day_k = bias_cfg.day_kelvin
    night_k = bias_cfg.night_kelvin
    day_bri = bias_cfg.brightness
    night_bri = bias_cfg.night_brightness

    if not bias_cfg.adaptive:
        return bias_cfg.kelvin, day_bri

    if bias_cfg.use_sun_elevation and sun_elevation is not None and math.isfinite(sun_elevation):
        t = max(0.0, min(1.0, (sun_elevation + 6.0) / 24.0))
        weight = 0.5 * (1.0 - math.cos(math.pi * t))
    else:
        dt = now or datetime.datetime.now()
        hour = dt.hour + dt.minute / 60.0
        if 6.0 <= hour < 8.5:
            t = (hour - 6.0) / 2.5
            weight = 0.5 * (1.0 - math.cos(math.pi * t))
        elif 8.5 <= hour < 18.0:
            weight = 1.0
        elif 18.0 <= hour < 22.0:
            t = (hour - 18.0) / 4.0
            weight = 1.0 - 0.5 * (1.0 - math.cos(math.pi * t))
        else:
            weight = 0.0

    kelvin = int(round(night_k + weight * (day_k - night_k)))
    brightness = int(round(night_bri + weight * (day_bri - night_bri)))
    return kelvin, max(1, min(255, brightness))


def is_night_cap_active(night_cap: NightCapConfig, now: datetime.datetime | None = None) -> bool:
    if not night_cap.enabled:
        return False
    hour = (now or datetime.datetime.now()).hour
    start, end = night_cap.start_hour, night_cap.end_hour
    if start == end:
        return True
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def dt_adjusted_alpha(base_alpha: float, dt: float) -> float:
    """Converts per-frame EMA alpha (referenced at 6 FPS) to FPS-independent alpha."""
    alpha_ref = max(0.02, min(1.0, float(base_alpha)))
    if alpha_ref >= 0.999:
        return 1.0
    dt_clamped = max(0.005, min(2.0, float(dt)))
    return float(1.0 - ((1.0 - alpha_ref) ** (dt_clamped * _REF_FPS)))


class ColorEngine:
    def __init__(self, cfg: ColorConfig) -> None:
        self.cfg = cfg

        self._pos_oklab: dict[str, np.ndarray | None] = {}
        self._vel_oklab: dict[str, np.ndarray] = {}
        self._pos_bri: dict[str, float | None] = {}
        self._vel_bri: dict[str, float] = {}
        self._strip_ema: dict[str, np.ndarray] = {}
        self._last_sent: dict[str, ZoneState | None] = {}
        self._last_ts: dict[str, float] = {}

        self._crop_px: list[int] = [0, 0, 0, 0]
        self._tighten_elapsed: list[float] = [0.0, 0.0, 0.0, 0.0]
        self.crop_pct: dict[str, int] = {"top": 0, "bottom": 0, "left": 0, "right": 0}
        self._last_frame_mono: float | None = None
        self.last_scene_cut: bool = False

    def update_config(self, cfg: ColorConfig) -> None:
        self.cfg = cfg

    def reset(self) -> None:
        self._pos_oklab.clear()
        self._vel_oklab.clear()
        self._pos_bri.clear()
        self._vel_bri.clear()
        self._strip_ema.clear()
        self._last_sent.clear()
        self._last_ts.clear()
        self._crop_px = [0, 0, 0, 0]
        self._tighten_elapsed = [0.0, 0.0, 0.0, 0.0]
        self.crop_pct = {"top": 0, "bottom": 0, "left": 0, "right": 0}
        self._last_frame_mono = None
        self.last_scene_cut = False

    def reset_light(self, light_id: str) -> None:
        self._pos_oklab.pop(light_id, None)
        self._vel_oklab.pop(light_id, None)
        self._pos_bri.pop(light_id, None)
        self._vel_bri.pop(light_id, None)
        self._strip_ema.pop(light_id, None)
        self._last_sent.pop(light_id, None)
        self._last_ts.pop(light_id, None)

    def invalidate_light(self, light_id: str) -> None:
        self._last_sent.pop(light_id, None)
        self._last_ts.pop(light_id, None)

    def invalidate_all_sent(self) -> None:
        self._last_sent.clear()
        self._last_ts.clear()

    def _effective_max_brightness(self, now: datetime.datetime | None = None) -> int:
        max_bri = self.cfg.max_brightness
        if is_night_cap_active(self.cfg.night_cap, now=now):
            return max(
                self.cfg.min_brightness,
                min(max_bri, self.cfg.night_cap.max_brightness),
            )
        return max_bri

    def compute_bias_state(
        self,
        bias_cfg: BiasConfig,
        brightness_scale: float = 1.0,
        gain_r: float | None = None,
        gain_g: float | None = None,
        gain_b: float | None = None,
        sun_elevation: float | None = None,
        now: datetime.datetime | None = None,
        gain_override: dict[str, float] | None = None,
    ) -> tuple[ZoneState, int]:
        if isinstance(gain_override, dict):
            gain_r = gain_override.get("gain_r", gain_r)
            gain_g = gain_override.get("gain_g", gain_g)
            gain_b = gain_override.get("gain_b", gain_b)
        kelvin, base_bri = compute_adaptive_bias(bias_cfg, sun_elevation=sun_elevation, now=now)
        if is_night_cap_active(self.cfg.night_cap, now=now):
            base_bri = min(base_bri, self.cfg.night_cap.max_brightness)

        scale = max(0.0, min(1.0, float(brightness_scale)))
        if scale <= 0.005:
            return ZoneState(rgb=(0, 0, 0), brightness=0, is_black=True), kelvin

        r, g, b = kelvin_to_srgb_unit(kelvin)
        r *= gain_r if gain_r is not None else self.cfg.gain_r
        g *= gain_g if gain_g is not None else self.cfg.gain_g
        b *= gain_b if gain_b is not None else self.cfg.gain_b

        peak = max(r, g, b)
        if peak > 1e-6:
            rgb = (
                int(max(0, min(255, round((r / peak) * 255.0)))),
                int(max(0, min(255, round((g / peak) * 255.0)))),
                int(max(0, min(255, round((b / peak) * 255.0)))),
            )
        else:
            rgb = (255, 255, 255)

        bri = base_bri if scale >= 0.999 else max(1, int(max(1, min(255, round(base_bri * scale)))))
        return ZoneState(rgb=rgb, brightness=bri, is_black=False), kelvin

    def process_frame(
        self,
        frame: np.ndarray,
        lights: Sequence[LightFixtureConfig],
        now_mono: float | None = None,
        now_wall: datetime.datetime | None = None,
    ) -> dict[str, tuple[ZoneState, bool]]:
        if frame.ndim != 3 or frame.shape[0] < 4 or frame.shape[1] < 4 or frame.shape[2] < 3:
            return {}

        now = time.monotonic() if now_mono is None else now_mono
        dt = (
            (1.0 / _REF_FPS)
            if self._last_frame_mono is None
            else max(0.005, min(2.0, now - self._last_frame_mono))
        )
        self._last_frame_mono = now
        self.last_scene_cut = False

        srgb_full = np.nan_to_num(
            frame[:, :, :3].astype(np.float32) / 255.0, nan=0.0, posinf=1.0, neginf=0.0
        )
        h, w, _ = srgb_full.shape

        top, bottom, left, right = self._resolve_crop(srgb_full, dt)
        y_end = max(top + 2, h - bottom)
        x_end = max(left + 2, w - right)
        cropped_srgb = srgb_full[top:y_end, left:x_end, :]
        if cropped_srgb.size == 0:
            return {}

        cropped_lin = self._srgb_to_linear(cropped_srgb)
        luma_full = (
            0.2126 * cropped_lin[:, :, 0]
            + 0.7152 * cropped_lin[:, :, 1]
            + 0.0722 * cropped_lin[:, :, 2]
        )
        max_bri = self._effective_max_brightness(now=now_wall)
        ch, cw, _ = cropped_srgb.shape

        results: dict[str, tuple[ZoneState, bool]] = {}
        for l_cfg in lights:
            if not l_cfg.enabled:
                results[l_cfg.id] = (ZoneState(), False)
                continue
            iy1, iy2, ix1, ix2 = self._slice_bounds(ch, cw, l_cfg.zone)
            st = self._compute_light_zone(
                l_cfg,
                cropped_srgb[iy1:iy2, ix1:ix2, :],
                cropped_lin[iy1:iy2, ix1:ix2, :],
                luma_full[iy1:iy2, ix1:ix2],
                dt,
                max_bri,
            )
            should_send = self._should_send(l_cfg, st, now)
            results[l_cfg.id] = (st, should_send)

        return results

    @staticmethod
    def _slice_bounds(
        ch: int, cw: int, zone: tuple[float, float, float, float]
    ) -> tuple[int, int, int, int]:
        x1, y1, x2, y2 = zone
        ix1 = max(0, min(cw - 1, int(math.floor(x1 * cw))))
        ix2 = max(ix1 + 1, min(cw, int(math.ceil(x2 * cw))))
        iy1 = max(0, min(ch - 1, int(math.floor(y1 * ch))))
        iy2 = max(iy1 + 1, min(ch, int(math.ceil(y2 * ch))))
        return iy1, iy2, ix1, ix2

    def _resolve_crop(self, srgb: np.ndarray, dt: float) -> tuple[int, int, int, int]:
        h, w, _ = srgb.shape
        base_v = min(h // 2 - 2, int(h * self.cfg.vertical_margin))

        if not self.cfg.auto_crop_black_bars:
            self._crop_px = [base_v, base_v, 0, 0]
            self.crop_pct = {"top": 0, "bottom": 0, "left": 0, "right": 0}
            return base_v, base_v, 0, 0

        v = srgb.max(axis=-1)
        thr = self.cfg.black_threshold

        if float(np.mean(v >= thr)) < 0.05:
            crop_t, crop_b, crop_l, crop_r = self._crop_px
            return (
                min(max(crop_t, base_v), h // 2 - 2),
                min(max(crop_b, base_v), h // 2 - 2),
                min(crop_l, w // 2 - 2),
                min(crop_r, w // 2 - 2),
            )

        max_y = int(h * self.cfg.max_crop_ratio)
        max_x = int(w * self.cfg.max_crop_ratio)

        row_active = np.mean(v >= thr, axis=1) > 0.12
        col_active = np.mean(v >= thr, axis=0) > 0.12

        def scan_edge(flags: np.ndarray, limit: int) -> int:
            for idx in range(limit):
                if flags[idx] and (idx + 1 >= len(flags) or flags[idx + 1]):
                    return idx
            return limit

        detected = [
            scan_edge(row_active, max_y),
            scan_edge(row_active[::-1], max_y),
            scan_edge(col_active, max_x),
            scan_edge(col_active[::-1], max_x),
        ]

        for i in range(4):
            if detected[i] <= self._crop_px[i]:
                self._crop_px[i] = detected[i]
                self._tighten_elapsed[i] = 0.0
            else:
                self._tighten_elapsed[i] += dt
                if self._tighten_elapsed[i] >= _CROP_TIGHTEN_SECONDS:
                    self._crop_px[i] = detected[i]
                    self._tighten_elapsed[i] = 0.0

        top = min(max(self._crop_px[0], base_v), h // 2 - 2)
        bottom = min(max(self._crop_px[1], base_v), h // 2 - 2)
        left = min(self._crop_px[2], w // 2 - 2)
        right = min(self._crop_px[3], w // 2 - 2)

        self.crop_pct = {
            "top": int(round((self._crop_px[0] / h) * 100)) if h else 0,
            "bottom": int(round((self._crop_px[1] / h) * 100)) if h else 0,
            "left": int(round((self._crop_px[2] / w) * 100)) if w else 0,
            "right": int(round((self._crop_px[3] / w) * 100)) if w else 0,
        }
        return top, bottom, left, right

    @staticmethod
    def _srgb_to_linear(arr: np.ndarray) -> np.ndarray:
        return srgb_to_linear(arr)

    @staticmethod
    def _linear_to_srgb(arr: np.ndarray) -> np.ndarray:
        return linear_to_srgb(arr)

    @staticmethod
    def _linear_to_oklab(rgb_lin: np.ndarray) -> np.ndarray:
        return linear_to_oklab_vec(rgb_lin)

    @staticmethod
    def _oklab_to_linear(lab: np.ndarray) -> np.ndarray:
        return oklab_to_linear_vec(lab)

    def _sample_rgb_srgb(
        self,
        srgb: np.ndarray,
        lin: np.ndarray,
        active_mask: np.ndarray,
        mode: ExtractionMode,
    ) -> tuple[float, float, float]:
        if mode == "accent" and bool(np.any(active_mask)):
            active_srgb = srgb[active_mask]
            active_lin = lin[active_mask]
            c_max = active_srgb.max(axis=-1)
            c_min = active_srgb.min(axis=-1)
            chroma = c_max - c_min
            weights = (chroma**2.0) * np.clip(c_max, 0.05, 1.0) + 1e-5
            w_sum = float(np.sum(weights))
            if w_sum > 1e-8:
                weighted_lin = np.sum(active_lin * weights[:, None], axis=0) / w_sum
                out_srgb = self._linear_to_srgb(weighted_lin)
                return float(out_srgb[0]), float(out_srgb[1]), float(out_srgb[2])

        mean_lin = np.mean(lin, axis=(0, 1))
        out_srgb = self._linear_to_srgb(mean_lin)
        return float(out_srgb[0]), float(out_srgb[1]), float(out_srgb[2])

    def _extract_zone_color(
        self,
        srgb: np.ndarray,
        lin: np.ndarray,
        luma: np.ndarray,
        max_bri: int,
        extraction_mode: ExtractionMode = "average",
        sat_mult: float = 1.0,
        gain_r: float | None = None,
        gain_g: float | None = None,
        gain_b: float | None = None,
    ) -> tuple[np.ndarray, float, bool]:
        if srgb.size == 0 or luma.size == 0:
            raw_bri = 0.0 if self.cfg.turn_off_on_black else float(self.cfg.min_brightness)
            return np.zeros(3, dtype=np.float32), raw_bri, True

        v = srgb.max(axis=-1)
        active_mask = v >= self.cfg.black_threshold
        non_black_ratio = float(np.mean(active_mask))
        min_bri = self.cfg.min_brightness

        if non_black_ratio < self.cfg.min_non_black_ratio:
            raw_bri = 0.0 if self.cfg.turn_off_on_black else float(min_bri)
            return np.zeros(3, dtype=np.float32), raw_bri, True

        r, g, b = self._sample_rgb_srgb(srgb, lin, active_mask, extraction_mode)

        neutral_thr = self.cfg.shadow_neutral_threshold
        abs_chroma = max(r, g, b) - min(r, g, b)
        if neutral_thr > 1e-4 and abs_chroma < neutral_thr:
            gray = 0.2126 * r + 0.7152 * g + 0.0722 * b
            low_cut = neutral_thr * 0.35
            denom = max(1e-5, neutral_thr - low_cut)
            blend = max(0.0, min(1.0, (abs_chroma - low_cut) / denom))
            r = gray + (r - gray) * blend
            g = gray + (g - gray) * blend
            b = gray + (b - gray) * blend

        mean_lin_luma = float(np.clip(np.mean(luma), 0.0, 1.0))
        mean_perceptual = mean_lin_luma ** (1.0 / 2.2)

        if self.cfg.luma_mode == "accent_peak" and bool(np.any(active_mask)):
            pct = self.cfg.accent_luma_percentile
            peak_lin = float(np.clip(np.percentile(luma[active_mask], pct), 0.0, 1.0))
            peak_v = float(np.clip(np.percentile(v[active_mask], pct), 0.0, 1.0))
            peak_perceptual = max(peak_lin ** (1.0 / 2.2), 0.65 * peak_v)
            area_factor = min(1.0, 0.45 + 0.55 * math.sqrt(min(1.0, non_black_ratio / 0.08)))
            perceptual_luma = max(mean_perceptual, peak_perceptual * area_factor)
        else:
            perceptual_luma = mean_perceptual

        curved_luma = perceptual_luma**self.cfg.brightness_gamma
        target_bri = min_bri + curved_luma * (max_bri - min_bri)

        sat_boost = self.cfg.saturation_boost * sat_mult
        if abs(sat_boost - 1.0) > 1e-3:
            hue, sat, val = colorsys.rgb_to_hsv(r, g, b)
            sat = min(1.0, max(0.0, sat * sat_boost))
            r, g, b = colorsys.hsv_to_rgb(hue, sat, val)

        if abs(self.cfg.gamma - 1.0) > 1e-3:
            r = max(0.0, min(1.0, r)) ** self.cfg.gamma
            g = max(0.0, min(1.0, g)) ** self.cfg.gamma
            b = max(0.0, min(1.0, b)) ** self.cfg.gamma

        r *= gain_r if gain_r is not None else self.cfg.gain_r
        g *= gain_g if gain_g is not None else self.cfg.gain_g
        b *= gain_b if gain_b is not None else self.cfg.gain_b

        red_cut = self.cfg.low_bri_red_cut
        if red_cut > 0.0 and target_bri < 95.0:
            peak_pre = max(r, g, b, 1e-6)
            non_red_ratio = max(g, b) / peak_pre
            dim_factor = ((95.0 - target_bri) / 95.0) ** 1.3
            r *= 1.0 - (red_cut * dim_factor * non_red_ratio)

        peak = max(r, g, b)
        if peak > 1e-6:
            norm_srgb = np.array([r / peak, g / peak, b / peak], dtype=np.float32)
        else:
            norm_srgb = np.zeros(3, dtype=np.float32)

        target_oklab = self._linear_to_oklab(self._srgb_to_linear(norm_srgb))
        return target_oklab, float(target_bri), False

    def _step_smoothing(
        self,
        light_id: str,
        target_lab: np.ndarray,
        target_bri: float,
        base_alpha: float,
        dt: float,
    ) -> tuple[np.ndarray, float]:
        """Hybrid-Inertia spring-damper or dt-aware EMA with low-bri anti-flicker."""
        prev_lab = self._pos_oklab.get(light_id)
        prev_bri = self._pos_bri.get(light_id)
        if prev_lab is None or prev_bri is None or not np.all(np.isfinite(prev_lab)):
            self._pos_oklab[light_id] = target_lab
            self._vel_oklab[light_id] = np.zeros(3, dtype=np.float32)
            self._pos_bri[light_id] = target_bri
            self._vel_bri[light_id] = 0.0
            return target_lab, target_bri

        delta_e = float(np.linalg.norm(target_lab - prev_lab))
        bri_delta = abs(target_bri - prev_bri)

        # Anti-flicker hysteresis: suppresses 8-bit micro-oscillations in shadows
        thr = self.cfg.anti_flicker_threshold
        if thr > 0.0:
            low_bri_scale = 1.0 + (0.85 * max(0.0, 75.0 - target_bri) / 75.0)
            if delta_e < (thr * low_bri_scale) and bri_delta < (2.4 * low_bri_scale):
                target_lab = prev_lab
                target_bri = prev_bri

        # Crisp scene-cut response overrides both EMA and inertia
        if delta_e >= self.cfg.scene_cut_threshold:
            self.last_scene_cut = True
            jump = max(dt_adjusted_alpha(base_alpha, dt), self.cfg.scene_cut_boost)
            next_lab = np.asarray(jump * target_lab + (1.0 - jump) * prev_lab, dtype=np.float32)
            next_bri = jump * target_bri + (1.0 - jump) * prev_bri
            self._pos_oklab[light_id] = next_lab
            self._vel_oklab[light_id] = np.zeros(3, dtype=np.float32)
            self._pos_bri[light_id] = float(next_bri)
            self._vel_bri[light_id] = 0.0
            return next_lab, float(next_bri)

        if self.cfg.smoothing_mode == "ema":
            alpha = dt_adjusted_alpha(base_alpha, dt)
            next_lab = np.asarray(alpha * target_lab + (1.0 - alpha) * prev_lab, dtype=np.float32)
            next_bri = alpha * target_bri + (1.0 - alpha) * prev_bri
            self._pos_oklab[light_id] = next_lab
            self._pos_bri[light_id] = float(next_bri)
            return next_lab, float(next_bri)

        # Critically-damped physical inertia (semi-implicit Euler with sub-steps)
        vel_lab = self._vel_oklab.get(light_id, np.zeros(3, dtype=np.float32))
        vel_bri = self._vel_bri.get(light_id, 0.0)
        pos_lab = prev_lab.copy()
        pos_bri = float(prev_bri)

        omega = math.sqrt(self.cfg.inertia_stiffness) * (0.45 + 1.45 * base_alpha)
        zeta = self.cfg.inertia_damping
        sub_steps = max(1, min(16, int(math.ceil(dt / 0.02))))
        h = dt / float(sub_steps)
        w2 = omega * omega
        damp = 2.0 * zeta * omega

        for _ in range(sub_steps):
            acc_lab = w2 * (target_lab - pos_lab) - damp * vel_lab
            vel_lab = vel_lab + acc_lab * h
            pos_lab = pos_lab + vel_lab * h

            acc_bri = w2 * (target_bri - pos_bri) - damp * vel_bri
            vel_bri = vel_bri + acc_bri * h
            pos_bri = pos_bri + vel_bri * h

        pos_lab = np.asarray(
            [
                max(0.0, min(1.0, float(pos_lab[0]))),
                max(-0.45, min(0.45, float(pos_lab[1]))),
                max(-0.45, min(0.45, float(pos_lab[2]))),
            ],
            dtype=np.float32,
        )
        pos_bri = max(0.0, min(255.0, pos_bri))
        self._pos_oklab[light_id] = pos_lab
        self._vel_oklab[light_id] = np.asarray(vel_lab, dtype=np.float32)
        self._pos_bri[light_id] = pos_bri
        self._vel_bri[light_id] = float(vel_bri)
        return pos_lab, pos_bri

    def _sample_strip_pixels(
        self,
        l_cfg: LightFixtureConfig,
        lin: np.ndarray,
        dt: float,
    ) -> tuple[tuple[int, int, int], ...]:
        """Samples per-LED linear colors along the fixture's longer zone axis."""
        count = l_cfg.led_count
        zh, zw, _ = lin.shape
        horizontal = zw >= zh
        axis_len = zw if horizontal else zh
        raw_strip = np.zeros((count, 3), dtype=np.float32)

        for i in range(count):
            s0 = int((i * axis_len) / count)
            s1 = max(s0 + 1, int(((i + 1) * axis_len) / count))
            seg = lin[:, s0:s1, :] if horizontal else lin[s0:s1, :, :]
            raw_strip[i] = np.mean(seg, axis=(0, 1)) if seg.size else 0.0

        gain = np.array(
            [
                l_cfg.gain_r if l_cfg.gain_r is not None else self.cfg.gain_r,
                l_cfg.gain_g if l_cfg.gain_g is not None else self.cfg.gain_g,
                l_cfg.gain_b if l_cfg.gain_b is not None else self.cfg.gain_b,
            ],
            dtype=np.float32,
        )
        target_srgb = self._linear_to_srgb(raw_strip) * gain
        base_alpha = max(0.05, min(1.0, self.cfg.smoothing * l_cfg.smoothing_scale))
        alpha = dt_adjusted_alpha(base_alpha, dt)
        prev = self._strip_ema.get(l_cfg.id)
        if prev is None or prev.shape != target_srgb.shape:
            smoothed = target_srgb
        else:
            smoothed = np.asarray(alpha * target_srgb + (1.0 - alpha) * prev, dtype=np.float32)
        self._strip_ema[l_cfg.id] = smoothed

        clipped = np.clip(np.round(smoothed * 255.0), 0, 255).astype(np.uint8)
        return tuple((int(px[0]), int(px[1]), int(px[2])) for px in clipped)

    def _compute_light_zone(
        self,
        l_cfg: LightFixtureConfig,
        srgb: np.ndarray,
        lin: np.ndarray,
        luma: np.ndarray,
        dt: float,
        max_bri: int,
    ) -> ZoneState:
        if l_cfg.brightness_scale <= 0.005:
            return ZoneState(rgb=(0, 0, 0), brightness=0, is_black=True)

        target_oklab, raw_bri, is_black = self._extract_zone_color(
            srgb,
            lin,
            luma,
            max_bri=max_bri,
            extraction_mode=l_cfg.extraction_mode,
            sat_mult=l_cfg.saturation_scale,
            gain_r=l_cfg.gain_r,
            gain_g=l_cfg.gain_g,
            gain_b=l_cfg.gain_b,
        )
        target_bri = raw_bri * l_cfg.brightness_scale
        if not (is_black and self.cfg.turn_off_on_black):
            target_bri = max(1.0, target_bri)

        prev_lab = self._pos_oklab.get(l_cfg.id)
        if is_black and prev_lab is not None and not self.cfg.turn_off_on_black:
            target_oklab = prev_lab

        base_alpha = max(0.03, min(1.0, self.cfg.smoothing * l_cfg.smoothing_scale))
        next_lab, next_bri = self._step_smoothing(
            l_cfg.id, target_oklab, target_bri, base_alpha, dt
        )

        out_srgb = self._linear_to_srgb(self._oklab_to_linear(next_lab))
        out_srgb = np.nan_to_num(out_srgb, nan=0.0, posinf=1.0, neginf=0.0)
        out_peak = float(np.max(out_srgb))
        if out_peak > 1e-6 and not (is_black and self.cfg.turn_off_on_black):
            out_srgb = out_srgb / out_peak

        rgb_int = (
            int(max(0, min(255, round(float(out_srgb[0]) * 255.0)))),
            int(max(0, min(255, round(float(out_srgb[1]) * 255.0)))),
            int(max(0, min(255, round(float(out_srgb[2]) * 255.0)))),
        )
        bri_int = int(max(0, min(255, round(next_bri))))
        if not (is_black and self.cfg.turn_off_on_black):
            bri_int = max(1, bri_int)

        strip_rgb = self._sample_strip_pixels(l_cfg, lin, dt) if l_cfg.led_count > 1 else None
        return ZoneState(rgb=rgb_int, brightness=bri_int, is_black=is_black, strip_rgb=strip_rgb)

    def _should_send(self, l_cfg: LightFixtureConfig, state: ZoneState, now: float) -> bool:
        if l_cfg.transport != "ha" and l_cfg.led_count > 1:
            return True

        prev = self._last_sent.get(l_cfg.id)
        if prev is None:
            self._last_sent[l_cfg.id] = state
            self._last_ts[l_cfg.id] = now
            return True

        elapsed = now - self._last_ts.get(l_cfg.id, 0.0)
        if l_cfg.min_interval > 0.0 and elapsed < l_cfg.min_interval:
            return False

        deadband = max(1, int(round(self.cfg.deadband * l_cfg.deadband_scale)))
        rgb_diff = max(abs(a - b) for a, b in zip(state.rgb, prev.rgb, strict=True))
        bri_diff = abs(state.brightness - prev.brightness)

        if rgb_diff >= deadband or bri_diff >= deadband or state.is_black != prev.is_black:
            self._last_sent[l_cfg.id] = state
            self._last_ts[l_cfg.id] = now
            return True
        return False
