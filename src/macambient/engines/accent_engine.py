"""
Accent / Theme Engine (OKLCH) for Mac Ambient Light.
Extracts the dominant accent color even from small, high-contrast elements on dark backgrounds
(e.g., a yellow arrow on a black screen) with full support for:
1. Two-color harmony (Primary + Secondary: single / dual_frame / analogous / complementary)
2. UI masking (macOS menu bar, Dock, optional HUD corners) + spatial coherence filter
3. Dark-Scene Mood Scaling (independent brightness in dark scenes)
4. Instant Scene-Cut Snap detection + color hysteresis
5. Top 4 candidates for Live Color Radar + color freeze
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from macambient.core.color_math import (
    linear_to_srgb_scalar,
    oklab_to_linear_scalar,
    srgb01_array_to_oklab,
)
from macambient.core.models import AccentConfig


def _rgb_tuple_to_oklch(rgb: tuple[int, int, int]) -> tuple[float, float, float]:
    arr = np.array([[[rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0]]], dtype=np.float32)
    l_arr, a_arr, b_arr = srgb01_array_to_oklab(arr)
    l_v, a_v, b_v = float(l_arr[0, 0]), float(a_arr[0, 0]), float(b_arr[0, 0])
    chroma = math.hypot(a_v, b_v)
    hue = (math.degrees(math.atan2(b_v, a_v)) + 360.0) % 360.0
    return l_v, chroma, hue


def oklch_to_srgb255(
    l_val: float, c_val: float, h_deg: float, normalize_for_led: bool = True
) -> list[int]:
    """Konwertuje OKLCH -> sRGB 0..255 z zachowaniem odcienia (gamut clamping po C)."""
    lightness = max(0.05, min(0.98, l_val))
    chroma = max(0.0, c_val)
    rad = math.radians(h_deg % 360.0)
    cos_h, sin_h = math.cos(rad), math.sin(rad)

    r, g, b = oklab_to_linear_scalar(lightness, chroma * cos_h, chroma * sin_h)
    if min(r, g, b) < 0.0 or max(r, g, b) > 1.0:
        lo, hi = 0.0, chroma
        for _ in range(8):
            mid = 0.5 * (lo + hi)
            tr, tg, tb = oklab_to_linear_scalar(lightness, mid * cos_h, mid * sin_h)
            if min(tr, tg, tb) >= 0.0 and max(tr, tg, tb) <= 1.0:
                lo = mid
            else:
                hi = mid
        r, g, b = oklab_to_linear_scalar(lightness, lo * cos_h, lo * sin_h)

    sr = linear_to_srgb_scalar(max(0.0, min(1.0, r)))
    sg = linear_to_srgb_scalar(max(0.0, min(1.0, g)))
    sb = linear_to_srgb_scalar(max(0.0, min(1.0, b)))

    if normalize_for_led:
        peak = max(sr, sg, sb)
        if peak > 0.01:
            sr /= peak
            sg /= peak
            sb /= peak

    return [
        int(round(max(0.0, min(1.0, sr)) * 255)),
        int(round(max(0.0, min(1.0, sg)) * 255)),
        int(round(max(0.0, min(1.0, sb)) * 255)),
    ]


def _apply_led_gain(rgb: list[int], gain: tuple[float, float, float]) -> list[int]:
    return [
        max(0, min(255, int(round(rgb[0] * gain[0])))),
        max(0, min(255, int(round(rgb[1] * gain[1])))),
        max(0, min(255, int(round(rgb[2] * gain[2])))),
    ]


def _lerp_oklch(
    cur: tuple[float, float, float] | None,
    target: tuple[float, float, float],
    alpha: float,
) -> tuple[float, float, float]:
    if cur is None:
        return target
    l0, c0, h0 = cur
    l1, c1, h1 = target
    l_out = l0 + (l1 - l0) * alpha
    c_out = c0 + (c1 - c0) * alpha
    diff = (h1 - h0 + 180.0) % 360.0 - 180.0
    if c0 < 0.02:
        h_out = h1
    elif c1 < 0.02:
        h_out = h0
    else:
        h_out = (h0 + diff * alpha) % 360.0
    return (l_out, c_out, h_out)


@dataclass
class AccentSettings:
    chroma_power: float = 2.8
    chroma_threshold: float = 0.045
    hysteresis: float = 0.22
    min_area_pct: float = 0.30
    harmony_mode: str = "dual_frame"
    exclude_top_pct: float = 4.0
    exclude_bottom_pct: float = 7.0
    exclude_corners: bool = False
    spatial_coherence: bool = True
    dark_scene_scaling: bool = True
    dark_scene_base_bri: float = 0.42
    scene_cut_sensitivity: float = 0.24
    smoothing: float = 0.24
    saturation_boost: float = 1.15
    frozen_rgb: list[int] | None = None

    @classmethod
    def from_config(cls, cfg: AccentConfig) -> AccentSettings:
        return cls(
            chroma_power=cfg.chroma_power,
            chroma_threshold=cfg.chroma_threshold,
            hysteresis=cfg.hysteresis,
            min_area_pct=cfg.min_area_pct,
            harmony_mode=cfg.harmony_mode,
            exclude_top_pct=cfg.exclude_top_pct,
            exclude_bottom_pct=cfg.exclude_bottom_pct,
            exclude_corners=cfg.exclude_corners,
            spatial_coherence=cfg.spatial_coherence,
            dark_scene_scaling=cfg.dark_scene_scaling,
            dark_scene_base_bri=cfg.dark_scene_base_bri,
            scene_cut_sensitivity=cfg.scene_cut_sensitivity,
            smoothing=cfg.smoothing,
            saturation_boost=cfg.saturation_boost,
            frozen_rgb=None,
        )

    def to_config(self) -> AccentConfig:
        raw = self.to_dict()
        raw.pop("frozen_rgb", None)
        return AccentConfig.model_validate(raw)

    def update(self, patch: dict[str, Any]) -> None:
        for key, val in patch.items():
            if not hasattr(self, key):
                continue
            if key == "frozen_rgb":
                if val is None:
                    self.frozen_rgb = None
                elif isinstance(val, (list, tuple)) and len(val) == 3:
                    self.frozen_rgb = [
                        max(0, min(255, int(val[0]))),
                        max(0, min(255, int(val[1]))),
                        max(0, min(255, int(val[2]))),
                    ]
            elif key == "harmony_mode":
                if val in ("single", "dual_frame", "analogous", "complementary"):
                    self.harmony_mode = str(val)
            elif isinstance(getattr(self, key), bool):
                setattr(self, key, bool(val))
            elif isinstance(getattr(self, key), float):
                setattr(self, key, float(val))
            else:
                setattr(self, key, val)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class AccentEngine:
    """Dominant Accent / Theme mode engine (OKLCH)."""

    def __init__(self, settings: AccentSettings | None = None) -> None:
        self.settings = settings or AccentSettings()
        self._locked_bin: int | None = None
        self._prev_thumb: np.ndarray | None = None
        self._smooth_primary: tuple[float, float, float] | None = None
        self._smooth_secondary: tuple[float, float, float] | None = None
        self._smooth_bri: float | None = None
        self._last_scene_cut: bool = False
        self._last_candidates: list[dict[str, Any]] = []
        self._last_telemetry: dict[str, Any] = {
            "primary_rgb": [203, 60, 255],
            "secondary_rgb": [0, 194, 255],
            "brightness": 140,
            "scene_cut": False,
            "scene_diff": 0.0,
            "mean_luma_pct": 0,
            "accent_area_pct": 0.0,
            "frozen_rgb": None,
            "candidates": [],
        }

    def reset(self) -> None:
        self._locked_bin = None
        self._prev_thumb = None
        self._smooth_primary = None
        self._smooth_secondary = None
        self._smooth_bri = None

    @property
    def telemetry(self) -> dict[str, Any]:
        return dict(self._last_telemetry)

    def _downsample(self, frame: np.ndarray, target_w: int = 96, target_h: int = 54) -> np.ndarray:
        h, w = frame.shape[:2]
        if h <= target_h and w <= target_w:
            return frame[:, :, :3]
        ys = np.linspace(0, h - 1, min(h, target_h)).astype(np.int32)
        xs = np.linspace(0, w - 1, min(w, target_w)).astype(np.int32)
        return frame[np.ix_(ys, xs)][:, :, :3]

    def _spatial_coherence_mask(self, mask: np.ndarray) -> np.ndarray:
        if mask.shape[0] < 3 or mask.shape[1] < 3:
            return mask
        m = mask.astype(np.uint8)
        neighbors = (
            m[:-2, :-2]
            + m[:-2, 1:-1]
            + m[:-2, 2:]
            + m[1:-1, :-2]
            + m[1:-1, 2:]
            + m[2:, :-2]
            + m[2:, 1:-1]
            + m[2:, 2:]
        )
        out = np.zeros_like(mask, dtype=bool)
        out[1:-1, 1:-1] = mask[1:-1, 1:-1] & (neighbors >= 2)
        return out if bool(np.any(out)) else mask

    def process_frame(
        self,
        frame: np.ndarray | None,
        min_brightness: int = 10,
        max_brightness: int = 230,
        gain: tuple[float, float, float] = (1.0, 1.0, 1.0),
        is_bgr: bool = False,
    ) -> dict[str, Any]:
        cfg = self.settings
        if frame is None or frame.size == 0 or frame.ndim < 3:
            return {
                "primary_rgb": self._last_telemetry["primary_rgb"],
                "secondary_rgb": self._last_telemetry["secondary_rgb"],
                "brightness": self._last_telemetry["brightness"],
                "telemetry": self.telemetry,
            }

        small = self._downsample(frame)
        if is_bgr:
            small = small[:, :, ::-1]

        sh = small.shape[0]
        y0 = int(round(sh * max(0.0, min(0.25, cfg.exclude_top_pct / 100.0))))
        y1 = sh - int(round(sh * max(0.0, min(0.25, cfg.exclude_bottom_pct / 100.0))))
        if y1 <= y0 + 4:
            y0, y1 = 0, sh
        cropped = small[y0:y1, :, :]
        rgb01 = cropped.astype(np.float32) * (1.0 / 255.0)

        thumb = rgb01[::3, ::4, :]
        scene_diff = 0.0
        scene_cut = False
        if self._prev_thumb is not None and self._prev_thumb.shape == thumb.shape:
            scene_diff = float(np.mean(np.abs(thumb - self._prev_thumb)))
            if scene_diff >= cfg.scene_cut_sensitivity:
                scene_cut = True
                self._locked_bin = None
        self._prev_thumb = thumb.copy()
        self._last_scene_cut = scene_cut

        l_map, a_map, b_map = srgb01_array_to_oklab(rgb01)
        c_map = np.hypot(a_map, b_map)
        h_map = (np.degrees(np.arctan2(b_map, a_map)) + 360.0) % 360.0

        roi_mask = np.ones(l_map.shape, dtype=bool)
        if cfg.exclude_corners and l_map.shape[0] >= 12 and l_map.shape[1] >= 12:
            ch = max(1, int(l_map.shape[0] * 0.12))
            cw = max(1, int(l_map.shape[1] * 0.12))
            roi_mask[:ch, :cw] = False
            roi_mask[:ch, -cw:] = False
            roi_mask[-ch:, :cw] = False
            roi_mask[-ch:, -cw:] = False

        valid = roi_mask & (c_map >= cfg.chroma_threshold) & (l_map >= 0.10) & (l_map <= 0.995)
        if cfg.spatial_coherence and bool(np.any(valid)):
            valid = self._spatial_coherence_mask(valid)

        total_pixels = max(1, int(np.sum(roi_mask)))
        mean_luma = float(np.mean(l_map[roi_mask]))

        bg_l = float(np.median(l_map[roi_mask]))
        bg_a = float(np.median(a_map[roi_mask]))
        bg_b = float(np.median(b_map[roi_mask]))
        delta_e = np.sqrt((l_map - bg_l) ** 2 + (a_map - bg_a) ** 2 + (b_map - bg_b) ** 2)
        f_luma = np.clip((l_map - 0.08) / 0.32, 0.25, 1.0)

        weights = np.zeros_like(c_map, dtype=np.float32)
        if bool(np.any(valid)):
            c_v = c_map[valid]
            weights[valid] = (
                np.power(c_v, cfg.chroma_power) * (1.0 + 2.2 * delta_e[valid]) * f_luma[valid]
            )

        bins = (np.floor(h_map / 10.0).astype(np.int32)) % 36
        hist = np.bincount(bins[valid], weights=weights[valid], minlength=36).astype(np.float64)

        smooth_hist = 0.25 * np.roll(hist, 1) + 0.50 * hist + 0.25 * np.roll(hist, -1)

        scored_hist = smooth_hist.copy()
        if self._locked_bin is not None and not scene_cut and cfg.hysteresis > 0:
            lb = self._locked_bin
            scored_hist[lb] *= 1.0 + cfg.hysteresis
            scored_hist[(lb - 1) % 36] *= 1.0 + 0.5 * cfg.hysteresis
            scored_hist[(lb + 1) % 36] *= 1.0 + 0.5 * cfg.hysteresis

        candidates: list[dict[str, Any]] = []
        work_scores = scored_hist.copy()
        total_score = float(np.sum(smooth_hist))

        for _ in range(4):
            peak = int(np.argmax(work_scores))
            peak_score = float(work_scores[peak])
            if peak_score <= 1e-7:
                break

            sector_bins = ((peak - 1) % 36, peak, (peak + 1) % 36)
            sector_mask = valid & (
                (bins == sector_bins[0]) | (bins == sector_bins[1]) | (bins == sector_bins[2])
            )
            px_count = int(np.sum(sector_mask))
            area_pct = (px_count / total_pixels) * 100.0

            if px_count > 0:
                sw_px = weights[sector_mask]
                w_sum = float(np.sum(sw_px)) + 1e-9
                c_l = float(np.sum(l_map[sector_mask] * sw_px) / w_sum)
                c_a = float(np.sum(a_map[sector_mask] * sw_px) / w_sum)
                c_b = float(np.sum(b_map[sector_mask] * sw_px) / w_sum)
                c_c = math.hypot(c_a, c_b) * cfg.saturation_boost
                c_h = (math.degrees(math.atan2(c_b, c_a)) + 360.0) % 360.0
                rgb_preview = oklch_to_srgb255(c_l, c_c, c_h, normalize_for_led=True)
                raw_score = float(smooth_hist[peak])
                share_pct = round(min(100.0, (raw_score / max(1e-9, total_score)) * 100.0), 1)
                candidates.append(
                    {
                        "bin": peak,
                        "rgb": rgb_preview,
                        "oklch": (c_l, c_c, c_h),
                        "score": raw_score,
                        "share_pct": share_pct,
                        "area_pct": round(area_pct, 2),
                    }
                )

            for offset in range(-3, 4):
                work_scores[(peak + offset) % 36] = 0.0

        primary_area_pct = 0.0
        if cfg.frozen_rgb is not None and len(cfg.frozen_rgb) == 3:
            frozen_tuple = (
                int(cfg.frozen_rgb[0]),
                int(cfg.frozen_rgb[1]),
                int(cfg.frozen_rgb[2]),
            )
            target_primary = _rgb_tuple_to_oklch(frozen_tuple)
            primary_area_pct = 100.0
        elif candidates and candidates[0]["area_pct"] >= cfg.min_area_pct:
            best = candidates[0]
            self._locked_bin = int(best["bin"])
            target_primary = best["oklch"]
            primary_area_pct = float(best["area_pct"])
        else:
            self._locked_bin = None
            target_primary = (max(0.55, mean_luma), 0.0, 240.0)
            primary_area_pct = 0.0

        p_l, p_c, p_h = target_primary
        if cfg.harmony_mode == "single":
            target_secondary = target_primary
        elif cfg.harmony_mode == "analogous":
            target_secondary = (p_l, p_c, (p_h + 38.0) % 360.0)
        elif cfg.harmony_mode == "complementary":
            target_secondary = (p_l, max(p_c * 0.92, 0.0), (p_h + 155.0) % 360.0)
        else:
            sec_cand = None
            if len(candidates) >= 2 and cfg.frozen_rgb is None:
                p_score = float(candidates[0]["score"])
                for cand in candidates[1:]:
                    hue_gap = abs(((cand["oklch"][2] - p_h + 180.0) % 360.0) - 180.0)
                    if (
                        hue_gap >= 50.0
                        and float(cand["score"]) >= p_score * 0.18
                        and float(cand["area_pct"]) >= cfg.min_area_pct * 0.7
                    ):
                        sec_cand = cand
                        break
            if sec_cand is not None:
                target_secondary = sec_cand["oklch"]
            else:
                target_secondary = (p_l, p_c * 0.88, (p_h + 32.0) % 360.0)

        if cfg.dark_scene_scaling:
            if primary_area_pct > 0.0:
                area_factor = min(1.0, math.sqrt(primary_area_pct / 100.0) * 1.15)
                luma_factor = min(1.0, mean_luma * 1.35)
                bri_norm = cfg.dark_scene_base_bri + (1.0 - cfg.dark_scene_base_bri) * min(
                    1.0, 0.65 * luma_factor + 0.35 * area_factor
                )
            else:
                bri_norm = max(0.08, mean_luma)
        else:
            bri_norm = max(0.12, min(1.0, mean_luma * 1.2))

        target_bri = min_brightness + bri_norm * max(1, (max_brightness - min_brightness))

        alpha = 0.88 if scene_cut else max(0.04, min(1.0, cfg.smoothing))
        self._smooth_primary = _lerp_oklch(self._smooth_primary, target_primary, alpha)
        self._smooth_secondary = _lerp_oklch(
            self._smooth_secondary, target_secondary, alpha * 0.85
        )
        if self._smooth_bri is None:
            self._smooth_bri = target_bri
        else:
            self._smooth_bri += (target_bri - self._smooth_bri) * alpha

        pri_raw = oklch_to_srgb255(*self._smooth_primary, normalize_for_led=True)
        sec_raw = oklch_to_srgb255(*self._smooth_secondary, normalize_for_led=True)

        pri_rgb = _apply_led_gain(pri_raw, gain)
        sec_rgb = _apply_led_gain(sec_raw, gain)
        final_bri = max(min_brightness, min(max_brightness, int(round(self._smooth_bri))))

        radar_list = [
            {
                "rgb": c["rgb"],
                "share_pct": c["share_pct"],
                "area_pct": c["area_pct"],
            }
            for c in candidates
        ]
        self._last_candidates = radar_list
        self._last_telemetry = {
            "primary_rgb": pri_rgb,
            "secondary_rgb": sec_rgb,
            "brightness": final_bri,
            "scene_cut": scene_cut,
            "scene_diff": round(scene_diff, 3),
            "mean_luma_pct": int(round(mean_luma * 100)),
            "accent_area_pct": round(primary_area_pct, 2),
            "frozen_rgb": cfg.frozen_rgb,
            "candidates": radar_list,
        }

        return {
            "primary_rgb": pri_rgb,
            "secondary_rgb": sec_rgb,
            "brightness": final_bri,
            "telemetry": self.telemetry,
        }
