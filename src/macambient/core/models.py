from __future__ import annotations

import logging
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

logger = logging.getLogger(__name__)

ExtractionMode = Literal["average", "accent"]
LumaMode = Literal["mean", "accent_peak"]
OperationMode = Literal["ambient", "bias", "music", "accent", "scenes"]
SmoothingMode = Literal["ema", "inertia"]
AudioPalette = Literal["spectrum", "cinema_fire", "neon_club", "aurora"]
TransportType = Literal["ha", "udp_ddp", "udp_wled"]
LightRole = Literal["monitor", "ambient", "accent"]
ColorCapability = Literal["rgb", "color_temp", "brightness", "onoff"]
WallSide = Literal["top", "bottom", "left", "right"]
SceneName = Literal[
    "fireplace",
    "aurora",
    "ocean",
    "storm",
    "sunrise",
    "cyberpunk",
    "forest",
    "sunset",
    "cosmos",
    "sakura",
    "lava",
    "arctic",
    "rainbow",
    "candlelight",
]
FlashPattern = Literal["pulse", "breathe", "double_blink"]
MusicRole = Literal[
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
]
MusicPaletteName = Literal[
    "pure_white",
    "neon_club",
    "sunset_heat",
    "cyber_ice",
    "acid_rave",
    "warm_vinyl",
    "blood_moon",
    "emerald_pulse",
    "royal_gold",
    "tokyo_rose",
    "cover_art",
]
MusicTriggerSource = Literal[
    "bass",
    "sub_bass",
    "kick_beat",
    "low_mid",
    "vocals",
    "snare",
    "hihat",
    "drop",
    "buildup",
    "stereo_l",
    "stereo_r",
    "energy",
]
MusicRuleBehavior = Literal["pulse", "flash", "glow", "strobe", "wash"]
HarmonyMode = Literal["single", "dual_frame", "analogous", "complementary"]


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


@dataclass(slots=True, frozen=True)
class ZoneState:
    rgb: tuple[int, int, int] = (0, 0, 0)
    brightness: int = 0
    is_black: bool = True
    strip_rgb: tuple[tuple[int, int, int], ...] | None = None


@dataclass(slots=True, frozen=True)
class LightTelemetry:
    latency_ms: float = 0.0
    sent_count: int = 0
    dropped_count: int = 0


class HomeAssistantConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    url: str = "http://localhost:8123"
    sync_switch: str | None = "input_boolean.mac_ambient_sync"
    mode_select: str | None = None
    preset_select: str | None = None
    transition: float = Field(default=0.15, ge=0.0, le=5.0)
    restore_on_stop: bool = True
    manual_override_enabled: bool = True
    manual_override_timeout_sec: float = Field(default=1800.0, ge=0.0, le=86400.0)


class DeskPlacement(BaseModel):
    model_config = ConfigDict(extra="ignore")

    x_cm: float = Field(default=4.0, ge=0.0)
    y_cm: float = Field(default=42.0, ge=0.0)
    width_cm: float = Field(default=106.0, ge=30.0)
    depth_cm: float = Field(default=34.0, ge=20.0)


class ScreenPlacement(BaseModel):
    model_config = ConfigDict(extra="ignore")

    x_cm: float = Field(default=66.0, ge=0.0)
    y_cm: float = Field(default=54.0, ge=0.0)
    width_cm: float = Field(default=72.0, ge=25.0, le=220.0)
    angle_deg: float = Field(default=0.0, ge=-180.0, le=180.0)


class ViewerPlacement(BaseModel):
    model_config = ConfigDict(extra="ignore")

    x_cm: float = Field(default=68.0, ge=0.0)
    y_cm: float = Field(default=94.0, ge=0.0)


class DoorOpening(BaseModel):
    model_config = ConfigDict(extra="ignore")

    wall: WallSide = "left"
    start_cm: float = Field(default=112.0, ge=0.0)
    length_cm: float = Field(default=90.0, ge=30.0)
    hinge: Literal["start", "end"] = "end"
    inward: bool = True


class WindowOpening(BaseModel):
    model_config = ConfigDict(extra="ignore")

    wall: WallSide = "right"
    start_cm: float = Field(default=84.0, ge=0.0)
    length_cm: float = Field(default=130.0, ge=30.0)
    leaves: int = Field(default=2, ge=1, le=2)


class RoomLayoutConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    width_cm: float = Field(default=363.0, ge=100.0, le=1500.0)
    height_cm: float = Field(default=235.0, ge=100.0, le=1500.0)
    desk: DeskPlacement = Field(default_factory=DeskPlacement)
    screen: ScreenPlacement = Field(default_factory=ScreenPlacement)
    viewer: ViewerPlacement = Field(default_factory=ViewerPlacement)
    doors: list[DoorOpening] = Field(default_factory=lambda: [DoorOpening()])
    windows: list[WindowOpening] = Field(default_factory=lambda: [WindowOpening()])


class LightFixtureConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=80)
    entity_id: str = Field(default="", max_length=120)
    transport: TransportType = "ha"
    udp_host: str | None = Field(default=None, max_length=128)
    udp_port: int = Field(default=4048, ge=1, le=65535)
    led_count: int = Field(default=1, ge=1, le=1024)
    udp_reverse: bool = False
    role: LightRole = "ambient"
    role_label: str = "Room"
    enabled: bool = True
    x_cm: float = Field(default=180.0, ge=0.0)
    y_cm: float = Field(default=115.0, ge=0.0)
    height_z: float = Field(default=0.5, ge=0.0, le=1.0)
    spatial_auto: bool = True
    zone: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
    brightness_scale: float = Field(default=0.7, ge=0.0, le=1.0)
    smoothing_scale: float = Field(default=0.6, ge=0.05, le=1.0)
    saturation_scale: float = Field(default=1.0, ge=0.3, le=1.8)
    deadband_scale: float = Field(default=1.0, ge=0.25, le=4.0)
    min_interval: float = Field(default=0.15, ge=0.0, le=5.0)
    transition_mult: float = Field(default=1.5, ge=0.0, le=10.0)
    extraction_mode: ExtractionMode = "accent"
    color_capability: ColorCapability = "rgb"
    hs_no_brightness: bool = False
    min_kelvin: int = Field(default=2000, ge=1000, le=9000)
    max_kelvin: int = Field(default=6500, ge=1500, le=12000)
    gain_r: float | None = Field(default=None, ge=0.2, le=1.5)
    gain_g: float | None = Field(default=None, ge=0.2, le=1.5)
    gain_b: float | None = Field(default=None, ge=0.2, le=1.5)

    @model_validator(mode="after")
    def validate_bounds(self) -> LightFixtureConfig:
        x1, y1, x2, y2 = self.zone
        x1 = max(0.0, min(0.95, float(x1)))
        y1 = max(0.0, min(0.95, float(y1)))
        x2 = max(x1 + 0.05, min(1.0, float(x2)))
        y2 = max(y1 + 0.05, min(1.0, float(y2)))
        self.zone = (round(x1, 3), round(y1, 3), round(x2, 3), round(y2, 3))
        if self.min_kelvin > self.max_kelvin:
            self.min_kelvin, self.max_kelvin = self.max_kelvin, self.min_kelvin
        if self.transport == "ha" and not self.entity_id.strip():
            raise ValueError(f"HA light '{self.id}' requires non-empty entity_id")
        if self.transport != "ha":
            if not self.udp_host or not self.udp_host.strip():
                raise ValueError(f"UDP light '{self.id}' requires non-empty udp_host")
            self.udp_host = self.udp_host.strip()
        return self


class CaptureConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    display_index: int = Field(default=0, ge=0, le=8)
    width: int = Field(default=160, ge=32, le=640)
    height: int = Field(default=90, ge=18, le=360)
    fps: float = Field(default=6.0, ge=0.5, le=60.0)
    prefer_stream: bool = True


class AudioConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    enabled: bool = True
    cinema_hybrid_boost: float = Field(default=0.45, ge=0.0, le=1.5)
    music_sensitivity: float = Field(default=1.0, ge=0.2, le=3.0)
    music_palette: AudioPalette = "spectrum"
    sample_rate: int = Field(default=48000, ge=16000, le=96000)
    noise_floor: float = Field(default=0.004, ge=0.0005, le=0.05)


class NightCapConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    enabled: bool = True
    start_hour: int = Field(default=22, ge=0, le=23)
    end_hour: int = Field(default=6, ge=0, le=23)
    max_brightness: int = Field(default=110, ge=10, le=255)


class ColorConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    zone_width: float = Field(default=0.25, ge=0.05, le=0.5)
    vertical_margin: float = Field(default=0.06, ge=0.0, le=0.25)
    auto_crop_black_bars: bool = True
    black_threshold: float = Field(default=0.05, ge=0.01, le=0.25)
    min_non_black_ratio: float = Field(default=0.03, ge=0.001, le=0.25)
    luma_mode: LumaMode = "mean"
    accent_luma_percentile: float = Field(default=95.0, ge=70.0, le=99.5)
    max_crop_ratio: float = Field(default=0.30, ge=0.05, le=0.42)
    saturation_boost: float = Field(default=1.0, ge=0.3, le=2.0)
    gamma: float = Field(default=1.0, ge=0.5, le=2.5)
    brightness_gamma: float = Field(default=1.8, ge=1.0, le=3.0)
    shadow_neutral_threshold: float = Field(default=0.045, ge=0.0, le=0.2)
    low_bri_red_cut: float = Field(default=0.35, ge=0.0, le=0.75)
    gain_r: float = Field(default=1.0, ge=0.2, le=1.5)
    gain_g: float = Field(default=1.0, ge=0.2, le=1.5)
    gain_b: float = Field(default=1.0, ge=0.2, le=1.5)
    smoothing: float = Field(default=0.30, ge=0.05, le=1.0)
    smoothing_mode: SmoothingMode = "inertia"
    inertia_stiffness: float = Field(default=18.0, ge=2.0, le=80.0)
    inertia_damping: float = Field(default=0.88, ge=0.45, le=1.5)
    anti_flicker_threshold: float = Field(default=0.018, ge=0.0, le=0.10)
    deadband: int = Field(default=6, ge=1, le=40)
    min_brightness: int = Field(default=15, ge=1, le=255)
    max_brightness: int = Field(default=230, ge=1, le=255)
    turn_off_on_black: bool = False
    scene_cut_threshold: float = Field(default=0.22, ge=0.05, le=0.8)
    scene_cut_boost: float = Field(default=0.78, ge=0.1, le=1.0)
    night_cap: NightCapConfig = Field(default_factory=NightCapConfig)

    @model_validator(mode="after")
    def validate_brightness_bounds(self) -> ColorConfig:
        if self.min_brightness > self.max_brightness:
            raise ValueError(
                f"min_brightness ({self.min_brightness}) cannot exceed "
                f"max_brightness ({self.max_brightness})"
            )
        return self


class BiasConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    adaptive: bool = True
    use_sun_elevation: bool = True
    kelvin: int = Field(default=6500, ge=1800, le=9000)
    day_kelvin: int = Field(default=6500, ge=2500, le=9000)
    night_kelvin: int = Field(default=2900, ge=1800, le=5000)
    brightness: int = Field(default=140, ge=1, le=255)
    night_brightness: int = Field(default=95, ge=1, le=255)
    use_native_kelvin: bool = False


class PresetConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    fps: float = Field(default=6.0, ge=0.5, le=60.0)
    smoothing: float = Field(default=0.30, ge=0.05, le=1.0)
    smoothing_mode: SmoothingMode = "inertia"
    saturation_boost: float = Field(default=1.0, ge=0.3, le=2.0)
    brightness_gamma: float = Field(default=1.8, ge=1.0, le=3.0)
    shadow_neutral_threshold: float = Field(default=0.045, ge=0.0, le=0.2)
    low_bri_red_cut: float = Field(default=0.35, ge=0.0, le=0.75)
    deadband: int = Field(default=6, ge=1, le=40)
    luma_mode: LumaMode = "mean"
    min_non_black_ratio: float = Field(default=0.03, ge=0.001, le=0.25)
    accent_luma_percentile: float = Field(default=95.0, ge=70.0, le=99.5)
    monitor_extraction_mode: ExtractionMode | None = None
    cinema_hybrid_boost: float | None = None


class AppProfileRule(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(min_length=1, max_length=64)
    match_bundle_ids: list[str] = Field(default_factory=list)
    match_app_names: list[str] = Field(default_factory=list)
    mode: OperationMode | None = None
    preset: str | None = None
    enabled: bool = True


class WebUIConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1024, le=65535)
    language: Literal["en", "pl"] = "en"
    theme: Literal["glass", "minimalist"] = "glass"
    accent_color: str = "#D14BFF"


class MusicLightConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    role: MusicRole = "melody"
    lock_brightness: bool = False
    min_brightness: int = Field(default=55, ge=0, le=255)
    max_brightness: int = Field(default=220, ge=1, le=255)
    attack: float = Field(default=0.45, ge=0.05, le=1.0)
    release: float = Field(default=0.12, ge=0.02, le=0.8)
    max_hz: float = Field(default=5.0, ge=0.5, le=20.0)
    disable_transition: bool = True
    on_off_fx: bool = False
    custom_color: tuple[int, int, int] | None = None


class CustomMusicPalette(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(min_length=1, max_length=48)
    name: str = Field(min_length=1, max_length=60)
    colors: list[tuple[int, int, int]] = Field(min_length=1, max_length=8)
    light_colors: dict[str, tuple[int, int, int]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def normalize_colors(self) -> CustomMusicPalette:
        clamped: list[tuple[int, int, int]] = []
        for c in self.colors:
            clamped.append(
                (
                    max(0, min(255, int(c[0]))),
                    max(0, min(255, int(c[1]))),
                    max(0, min(255, int(c[2]))),
                )
            )
        while len(clamped) < 4:
            clamped.append(clamped[-1])
        self.colors = clamped[:4]
        self.light_colors = {
            lid: (
                max(0, min(255, int(rgb[0]))),
                max(0, min(255, int(rgb[1]))),
                max(0, min(255, int(rgb[2]))),
            )
            for lid, rgb in self.light_colors.items()
            if lid
        }
        return self


class MusicTriggerRule(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(min_length=1, max_length=48)
    name: str = Field(default="", max_length=64)
    enabled: bool = True
    source: MusicTriggerSource = "bass"
    light_id: str = Field(min_length=1, max_length=64)
    color: tuple[int, int, int] = (255, 45, 85)
    behavior: MusicRuleBehavior = "pulse"
    threshold: float = Field(default=0.22, ge=0.0, le=0.95)
    min_brightness: int = Field(default=20, ge=0, le=255)
    max_brightness: int = Field(default=245, ge=1, le=255)
    priority: int = Field(default=10, ge=1, le=100)

    @model_validator(mode="after")
    def clamp_bounds(self) -> MusicTriggerRule:
        self.color = (
            max(0, min(255, int(self.color[0]))),
            max(0, min(255, int(self.color[1]))),
            max(0, min(255, int(self.color[2]))),
        )
        if self.min_brightness > self.max_brightness:
            self.min_brightness = self.max_brightness
        return self


def default_music_lights() -> dict[str, MusicLightConfig]:
    return {
        "monitor_left": MusicLightConfig(
            role="ping_pong_l",
            lock_brightness=False,
            min_brightness=45,
            max_brightness=235,
            attack=0.85,
            release=0.16,
            max_hz=8.0,
        ),
        "monitor_right": MusicLightConfig(
            role="ping_pong_r",
            lock_brightness=False,
            min_brightness=45,
            max_brightness=235,
            attack=0.85,
            release=0.16,
            max_hz=8.0,
        ),
        "room_right": MusicLightConfig(
            role="strobe",
            lock_brightness=False,
            min_brightness=0,
            max_brightness=255,
            attack=1.0,
            release=0.35,
            max_hz=6.0,
        ),
        "room_back_top": MusicLightConfig(
            role="wash",
            lock_brightness=True,
            min_brightness=95,
            max_brightness=110,
            attack=0.12,
            release=0.06,
            max_hz=2.5,
        ),
    }


def normalize_song_key(artist: str, track: str) -> str:
    clean_track = " ".join(str(track or "").strip().lower().split())
    if not clean_track:
        return ""
    clean_artist = " ".join(str(artist or "").strip().lower().split())
    return f"{clean_artist} — {clean_track}" if clean_artist else clean_track


class MusicSongProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")

    song_key: str = Field(min_length=1, max_length=240)
    artist: str = Field(default="", max_length=140)
    track: str = Field(min_length=1, max_length=160)
    palette: str = "pure_white"
    scene: str = "club_strobe"
    sensitivity: float = Field(default=1.7, ge=0.4, le=3.5)
    color_change_beats: int = Field(default=8, ge=1, le=64)
    strobe_enabled: bool = True
    strobe_threshold: float = Field(default=0.62, ge=0.2, le=0.99)
    strobe_cooldown_ms: int = Field(default=280, ge=100, le=2000)
    strobe_duration_ms: int = Field(default=115, ge=40, le=1000)
    contrast_amount: float = Field(default=0.65, ge=0.0, le=1.0)
    peak_white_boost: float = Field(default=0.35, ge=0.0, le=1.0)
    lights: dict[str, MusicLightConfig] = Field(default_factory=dict)
    rules: list[MusicTriggerRule] = Field(default_factory=list)


class MusicConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    capture_system_audio: bool = True
    no_effects: bool = False
    palette: str = "pure_white"
    scene: str = "club_strobe"
    sensitivity: float = Field(default=1.7, ge=0.4, le=3.5)
    color_change_beats: int = Field(default=8, ge=1, le=64)
    strobe_enabled: bool = True
    strobe_threshold: float = Field(default=0.62, ge=0.2, le=0.99)
    strobe_cooldown_ms: int = Field(default=280, ge=100, le=2000)
    strobe_duration_ms: int = Field(default=115, ge=40, le=1000)
    contrast_amount: float = Field(default=0.65, ge=0.0, le=1.0)
    peak_white_boost: float = Field(default=0.35, ge=0.0, le=1.0)
    lights: dict[str, MusicLightConfig] = Field(default_factory=default_music_lights)
    custom_palettes: list[CustomMusicPalette] = Field(default_factory=list)
    rules: list[MusicTriggerRule] = Field(default_factory=list)
    song_profiles: dict[str, MusicSongProfile] = Field(default_factory=dict)


class AccentConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    chroma_power: float = Field(default=2.8, ge=1.0, le=4.5)
    chroma_threshold: float = Field(default=0.045, ge=0.01, le=0.20)
    hysteresis: float = Field(default=0.22, ge=0.0, le=0.80)
    min_area_pct: float = Field(default=0.30, ge=0.05, le=10.0)
    harmony_mode: HarmonyMode = "dual_frame"
    exclude_top_pct: float = Field(default=4.0, ge=0.0, le=25.0)
    exclude_bottom_pct: float = Field(default=7.0, ge=0.0, le=25.0)
    exclude_corners: bool = False
    spatial_coherence: bool = True
    dark_scene_scaling: bool = True
    dark_scene_base_bri: float = Field(default=0.42, ge=0.10, le=0.95)
    scene_cut_sensitivity: float = Field(default=0.24, ge=0.05, le=0.80)
    smoothing: float = Field(default=0.24, ge=0.04, le=1.0)
    saturation_boost: float = Field(default=1.15, ge=0.5, le=2.0)


class SceneConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    active_scene: SceneName = "aurora"
    speed: float = Field(default=1.0, ge=0.2, le=3.0)
    brightness: int = Field(default=165, ge=15, le=255)
    saturation: float = Field(default=1.0, ge=0.4, le=1.5)


class HotkeysConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    enabled: bool = True


def default_lights() -> list[LightFixtureConfig]:
    return [
        LightFixtureConfig(
            id="monitor_left",
            name="Monitor Left",
            entity_id="light.desk_left",
            role="monitor",
            role_label="Screen L",
            x_cm=37.0,
            y_cm=46.0,
            height_z=0.45,
            zone=(0.0, 0.06, 0.25, 0.94),
            brightness_scale=1.0,
            smoothing_scale=1.0,
            saturation_scale=1.0,
            deadband_scale=1.0,
            min_interval=0.0,
            transition_mult=1.0,
            extraction_mode="average",
        ),
        LightFixtureConfig(
            id="monitor_right",
            name="Monitor Right",
            entity_id="light.desk_right",
            role="monitor",
            role_label="Screen R",
            x_cm=95.0,
            y_cm=46.0,
            height_z=0.45,
            zone=(0.75, 0.06, 1.0, 0.94),
            brightness_scale=1.0,
            smoothing_scale=1.0,
            saturation_scale=1.0,
            deadband_scale=1.0,
            min_interval=0.0,
            transition_mult=1.0,
            extraction_mode="average",
        ),
        LightFixtureConfig(
            id="room_right",
            name="Side Lamp",
            entity_id="light.room_side",
            role="ambient",
            role_label="Side R",
            x_cm=342.0,
            y_cm=56.0,
            height_z=0.55,
            zone=(0.56, 0.08, 1.0, 0.92),
            brightness_scale=0.60,
            smoothing_scale=0.45,
            saturation_scale=0.95,
            deadband_scale=1.25,
            min_interval=0.25,
            transition_mult=2.0,
            extraction_mode="accent",
        ),
        LightFixtureConfig(
            id="room_back_top",
            name="Back Lamp",
            entity_id="light.room_back",
            role="ambient",
            role_label="Back / Top",
            x_cm=128.0,
            y_cm=208.0,
            height_z=0.88,
            zone=(0.12, 0.0, 1.0, 0.72),
            brightness_scale=0.35,
            smoothing_scale=0.50,
            saturation_scale=1.0,
            deadband_scale=1.0,
            min_interval=0.25,
            transition_mult=0.0,
            extraction_mode="accent",
            gain_r=1.0,
            gain_g=1.0,
            gain_b=1.0,
        ),
    ]


def default_presets() -> dict[str, PresetConfig]:
    return {
        "natural": PresetConfig(
            fps=6.0,
            smoothing=0.30,
            smoothing_mode="inertia",
            saturation_boost=1.0,
            brightness_gamma=1.8,
            shadow_neutral_threshold=0.045,
            low_bri_red_cut=0.35,
            deadband=6,
            luma_mode="mean",
            min_non_black_ratio=0.03,
            accent_luma_percentile=95.0,
            monitor_extraction_mode="average",
            cinema_hybrid_boost=0.0,
        ),
        "film": PresetConfig(
            fps=6.0,
            smoothing=0.25,
            smoothing_mode="inertia",
            saturation_boost=1.05,
            brightness_gamma=1.9,
            shadow_neutral_threshold=0.05,
            low_bri_red_cut=0.35,
            deadband=7,
            luma_mode="mean",
            min_non_black_ratio=0.03,
            accent_luma_percentile=95.0,
            monitor_extraction_mode="average",
            cinema_hybrid_boost=0.25,
        ),
        "cinema_accent": PresetConfig(
            fps=8.0,
            smoothing=0.35,
            smoothing_mode="inertia",
            saturation_boost=1.35,
            brightness_gamma=1.05,
            shadow_neutral_threshold=0.015,
            low_bri_red_cut=0.30,
            deadband=4,
            luma_mode="accent_peak",
            min_non_black_ratio=0.005,
            accent_luma_percentile=95.0,
            monitor_extraction_mode="accent",
            cinema_hybrid_boost=0.55,
        ),
        "game": PresetConfig(
            fps=14.0,
            smoothing=0.92,
            smoothing_mode="ema",
            saturation_boost=1.22,
            brightness_gamma=1.45,
            shadow_neutral_threshold=0.03,
            low_bri_red_cut=0.25,
            deadband=2,
            luma_mode="mean",
            min_non_black_ratio=0.02,
            accent_luma_percentile=95.0,
            monitor_extraction_mode="average",
            cinema_hybrid_boost=0.35,
        ),
        "relax": PresetConfig(
            fps=3.0,
            smoothing=0.12,
            smoothing_mode="inertia",
            saturation_boost=0.95,
            brightness_gamma=2.0,
            shadow_neutral_threshold=0.06,
            low_bri_red_cut=0.40,
            deadband=10,
            luma_mode="mean",
            min_non_black_ratio=0.03,
            accent_luma_percentile=95.0,
            monitor_extraction_mode="average",
            cinema_hybrid_boost=0.0,
        ),
    }


def _migrate_legacy_lights(raw: dict[str, Any]) -> list[dict[str, Any]]:
    ha_raw = _as_dict(raw.get("home_assistant"))
    mon_raw = _as_dict(raw.get("monitor_lights"))
    left_m = _as_dict(mon_raw.get("left"))
    right_m = _as_dict(mon_raw.get("right"))

    left_ent = str(ha_raw.get("left_light", "light.desk_left"))
    right_ent = str(ha_raw.get("right_light", "light.desk_right"))

    migrated: list[dict[str, Any]] = [
        {
            "id": "monitor_left",
            "name": "Monitor Left",
            "entity_id": left_ent,
            "role": "monitor",
            "role_label": "Screen L",
            "enabled": bool(left_m.get("enabled", True)),
            "x_cm": 37.0,
            "y_cm": 46.0,
            "height_z": 0.45,
            "spatial_auto": True,
            "zone": [0.0, 0.06, 0.25, 0.94],
            "brightness_scale": float(left_m.get("brightness_scale", 1.0)),
            "smoothing_scale": 1.0,
            "saturation_scale": 1.0,
            "deadband_scale": 1.0,
            "min_interval": 0.0,
            "transition_mult": 1.0,
            "extraction_mode": str(left_m.get("extraction_mode", "average")),
            "gain_r": left_m.get("gain_r"),
            "gain_g": left_m.get("gain_g"),
            "gain_b": left_m.get("gain_b"),
        },
        {
            "id": "monitor_right",
            "name": "Monitor Right",
            "entity_id": right_ent,
            "role": "monitor",
            "role_label": "Screen R",
            "enabled": bool(right_m.get("enabled", True)),
            "x_cm": 95.0,
            "y_cm": 46.0,
            "height_z": 0.45,
            "spatial_auto": True,
            "zone": [0.75, 0.06, 1.0, 0.94],
            "brightness_scale": float(right_m.get("brightness_scale", 1.0)),
            "smoothing_scale": 1.0,
            "saturation_scale": 1.0,
            "deadband_scale": 1.0,
            "min_interval": 0.0,
            "transition_mult": 1.0,
            "extraction_mode": str(right_m.get("extraction_mode", "average")),
            "gain_r": right_m.get("gain_r"),
            "gain_g": right_m.get("gain_g"),
            "gain_b": right_m.get("gain_b"),
        },
    ]

    known_pos = {
        "room_right": (342.0, 56.0, 0.55),
        "room_back_top": (128.0, 208.0, 0.88),
    }
    room_list = raw.get("room_lights")
    if isinstance(room_list, list):
        for idx, item in enumerate(room_list):
            if not isinstance(item, dict):
                continue
            lid = str(item.get("id", f"room_{idx}"))
            px, py, pz = known_pos.get(lid, (220.0, 120.0 + idx * 25.0, 0.60))
            migrated.append(
                {
                    **item,
                    "role": "ambient",
                    "x_cm": px,
                    "y_cm": py,
                    "height_z": pz,
                    "spatial_auto": True,
                }
            )
    return migrated


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    home_assistant: HomeAssistantConfig = Field(default_factory=HomeAssistantConfig)
    mode: OperationMode = "ambient"
    autostart: bool = True
    current_preset: str = "natural"
    room_layout: RoomLayoutConfig = Field(default_factory=RoomLayoutConfig)
    lights: list[LightFixtureConfig] = Field(default_factory=default_lights)
    capture: CaptureConfig = Field(default_factory=CaptureConfig)
    audio: AudioConfig = Field(default_factory=AudioConfig)
    color: ColorConfig = Field(default_factory=ColorConfig)
    bias: BiasConfig = Field(default_factory=BiasConfig)
    presets: dict[str, PresetConfig] = Field(default_factory=default_presets)
    auto_profile_enabled: bool = True
    app_rules: list[AppProfileRule] = Field(default_factory=list)
    webui: WebUIConfig = Field(default_factory=WebUIConfig)
    music: MusicConfig = Field(default_factory=MusicConfig)
    accent: AccentConfig = Field(default_factory=AccentConfig)
    scenes: SceneConfig = Field(default_factory=SceneConfig)
    hotkeys: HotkeysConfig = Field(default_factory=HotkeysConfig)

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_schema(cls, data: Any) -> Any:
        if isinstance(data, dict) and "lights" not in data:
            ha_section = _as_dict(data.get("home_assistant"))
            has_legacy = (
                "monitor_lights" in data or "room_lights" in data or "left_light" in ha_section
            )
            if has_legacy:
                patched = dict(data)
                patched["lights"] = _migrate_legacy_lights(data)
                return patched
        return data

    @model_validator(mode="after")
    def ensure_defaults(self) -> AppConfig:
        if not self.presets:
            self.presets = default_presets()
        if self.current_preset not in self.presets:
            self.current_preset = next(iter(self.presets))
        seen: set[str] = set()
        for light in self.lights:
            light.x_cm = round(max(0.0, min(self.room_layout.width_cm, light.x_cm)), 1)
            light.y_cm = round(max(0.0, min(self.room_layout.height_cm, light.y_cm)), 1)
            if light.id in seen:
                raise ValueError(f"Duplicate light id: {light.id}")
            seen.add(light.id)
            self.music.lights.setdefault(light.id, MusicLightConfig())
        return self


def load_config(path: Path) -> AppConfig:
    raw: dict[str, Any] = {}
    if path.exists():
        content = path.read_text(encoding="utf-8")
        loaded = yaml.safe_load(content)
        if isinstance(loaded, dict):
            raw = loaded
            if "token" in _as_dict(raw.get("home_assistant")):
                logger.warning(
                    "Found 'token' key in %s. Ignoring it; use HA_TOKEN env variable instead.",
                    path.name,
                )
    return AppConfig.model_validate(raw)


def _tuples_to_lists(obj: Any) -> Any:
    if isinstance(obj, tuple):
        return [_tuples_to_lists(x) for x in obj]
    if isinstance(obj, list):
        return [_tuples_to_lists(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _tuples_to_lists(v) for k, v in obj.items()}
    return obj


def atomic_save_config(path: Path, cfg: AppConfig) -> float:
    """Atomically writes validated configuration without secrets and returns new mtime."""
    payload = _tuples_to_lists(cfg.model_dump(mode="python"))

    serialized = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".config_", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return path.stat().st_mtime
