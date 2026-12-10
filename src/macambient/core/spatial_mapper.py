from __future__ import annotations

import math
from dataclasses import dataclass

from macambient.core.models import LightFixtureConfig, RoomLayoutConfig


@dataclass(slots=True, frozen=True)
class SpatialProjection:
    zone: tuple[float, float, float, float]
    role_label: str
    distance_cm: float
    is_behind_viewer: bool
    suggested_smoothing_scale: float
    suggested_brightness_scale: float


def _screen_local_coords(
    x_cm: float,
    y_cm: float,
    layout: RoomLayoutConfig,
) -> tuple[float, float]:
    """Transforms room (x_cm, y_cm) into monitor-centered (dx_right, dy_front) cm."""
    scr = layout.screen
    rad = math.radians(scr.angle_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)

    vx = x_cm - scr.x_cm
    vy = y_cm - scr.y_cm
    # angle_deg=0 => screen faces +Y (viewer below), screen right is +X
    dx_right = vx * cos_a + vy * sin_a
    dy_front = -vx * sin_a + vy * cos_a
    return dx_right, dy_front


def compute_spatial_projection(
    light: LightFixtureConfig,
    layout: RoomLayoutConfig,
    monitor_zone_width: float = 0.25,
) -> SpatialProjection:
    """Projects a 2.5D room fixture position onto a normalized screen sampling rectangle."""
    dx, dy = _screen_local_coords(light.x_cm, light.y_cm, layout)
    _, viewer_dy = _screen_local_coords(layout.viewer.x_cm, layout.viewer.y_cm, layout)
    viewer_dist = max(35.0, abs(viewer_dy))

    dist_cm = math.hypot(dx, dy)
    half_screen = max(15.0, layout.screen.width_cm * 0.5)
    is_behind = dy > (viewer_dist + 25.0)
    z = max(0.0, min(1.0, light.height_z))

    # 1. Monitor-role fixtures hug screen edges tightly based on lateral offset
    if light.role == "monitor" and dist_cm <= max(95.0, half_screen * 2.4):
        zw = max(0.10, min(0.50, float(monitor_zone_width)))
        norm_x = max(-1.0, min(1.0, dx / half_screen))
        if norm_x <= -0.25:
            x1, x2 = 0.0, zw
            h_label = "Screen L"
        elif norm_x >= 0.25:
            x1, x2 = 1.0 - zw, 1.0
            h_label = "Screen R"
        else:
            cx = 0.5 + norm_x * 0.25
            x1 = max(0.0, cx - zw * 0.65)
            x2 = min(1.0, cx + zw * 0.65)
            h_label = "Screen Center"

        y1, y2 = _vertical_band(z, spread=0.88)
        return SpatialProjection(
            zone=(round(x1, 3), round(y1, 3), round(x2, 3), round(y2, 3)),
            role_label=h_label,
            distance_cm=round(dist_cm, 1),
            is_behind_viewer=False,
            suggested_smoothing_scale=1.0,
            suggested_brightness_scale=1.0,
        )

    # 2. Room / peripheral / rear lights use angular projection from the viewer's gaze
    v_dx = dx - _screen_local_coords(layout.viewer.x_cm, layout.viewer.y_cm, layout)[0]
    if is_behind:
        # Rear lamps cast broad ambient wash biased slightly toward their lateral side
        bias = max(-0.22, min(0.22, v_dx / max(140.0, layout.width_cm * 0.6)))
        width = 0.88
        cx = 0.5 + bias
        x1 = max(0.0, cx - width * 0.5)
        x2 = min(1.0, cx + width * 0.5)
        y1, y2 = _vertical_band(z, spread=0.72)
        v_tag = "Top" if z >= 0.72 else ("Low" if z <= 0.28 else "Mid")
        label = f"Back / {v_tag}"
        return SpatialProjection(
            zone=(round(x1, 3), round(y1, 3), round(x2, 3), round(y2, 3)),
            role_label=label,
            distance_cm=round(dist_cm, 1),
            is_behind_viewer=True,
            suggested_smoothing_scale=0.45,
            suggested_brightness_scale=0.38,
        )

    # Front or side room lights: azimuth angle relative to viewer looking toward screen
    forward_ref = max(30.0, viewer_dist - dy)
    azimuth_rad = math.atan2(v_dx, forward_ref)
    # Map [-75 deg, +75 deg] to [0.0, 1.0]
    cx = max(0.0, min(1.0, 0.5 + (azimuth_rad / math.radians(150.0))))
    room_diag = max(150.0, math.hypot(layout.width_cm, layout.height_cm))
    dist_norm = min(1.0, dist_cm / (room_diag * 0.85))
    width = 0.34 + 0.20 * dist_norm

    if cx <= 0.22:
        x1, x2 = 0.0, min(1.0, width)
        side_label = "Side L"
    elif cx >= 0.78:
        x1, x2 = max(0.0, 1.0 - width), 1.0
        side_label = "Side R"
    else:
        x1 = max(0.0, cx - width * 0.5)
        x2 = min(1.0, cx + width * 0.5)
        side_label = "Front"

    y_spread = 0.65 if z >= 0.75 or z <= 0.25 else 0.84
    y1, y2 = _vertical_band(z, spread=y_spread)
    if z >= 0.78:
        side_label = f"{side_label} / Ceiling"
    elif z <= 0.22:
        side_label = f"{side_label} / Low"

    smooth_scale = round(max(0.30, min(0.85, 0.80 - 0.40 * dist_norm)), 2)
    bri_scale = round(max(0.35, min(0.85, 0.80 - 0.30 * dist_norm)), 2)
    return SpatialProjection(
        zone=(round(x1, 3), round(y1, 3), round(x2, 3), round(y2, 3)),
        role_label=side_label,
        distance_cm=round(dist_cm, 1),
        is_behind_viewer=False,
        suggested_smoothing_scale=smooth_scale,
        suggested_brightness_scale=bri_scale,
    )


def _vertical_band(height_z: float, spread: float) -> tuple[float, float]:
    """Maps physical height z (0=floor, 1=ceiling) to screen Y band (0=top, 1=bottom)."""
    center_y = 1.0 - max(0.0, min(1.0, height_z))
    half = max(0.15, min(0.50, spread * 0.5))
    y1 = max(0.0, center_y - half)
    y2 = min(1.0, center_y + half)
    if (y2 - y1) < spread * 0.9:
        if y1 <= 0.001:
            y2 = min(1.0, spread)
        elif y2 >= 0.999:
            y1 = max(0.0, 1.0 - spread)
    return y1, y2


def apply_spatial_layout(
    lights: list[LightFixtureConfig],
    layout: RoomLayoutConfig,
    monitor_zone_width: float = 0.25,
) -> None:
    """Recomputes screen zones and role labels for all fixtures with spatial_auto=True."""
    for light in lights:
        if not light.spatial_auto:
            continue
        proj = compute_spatial_projection(light, layout, monitor_zone_width=monitor_zone_width)
        light.zone = proj.zone
        light.role_label = proj.role_label


def pick_primary_monitor_pair(
    lights: list[LightFixtureConfig],
    layout: RoomLayoutConfig,
) -> tuple[LightFixtureConfig | None, LightFixtureConfig | None]:
    """Returns (left_primary, right_primary) fixtures for preview stage & menu bar icon."""
    candidates = [lt for lt in lights if lt.role == "monitor"] or list(lights)
    if not candidates:
        return None, None
    ranked = sorted(
        candidates,
        key=lambda lt: _screen_local_coords(lt.x_cm, lt.y_cm, layout)[0],
    )
    if len(ranked) == 1:
        return ranked[0], ranked[0]
    return ranked[0], ranked[-1]
