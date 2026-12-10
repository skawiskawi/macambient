from __future__ import annotations

import asyncio
import datetime
import secrets
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from pydantic import ValidationError

from macambient.app import AmbientController
from macambient.core.alerts import AlertOverlay, PomodoroManager, parse_color_input
from macambient.core.models import (
    AppConfig,
    AppProfileRule,
    AudioConfig,
    BiasConfig,
    ColorConfig,
    LightFixtureConfig,
    NightCapConfig,
    RoomLayoutConfig,
    SceneConfig,
    SceneName,
    TransportType,
    ZoneState,
    atomic_save_config,
    default_lights,
    default_presets,
    load_config,
)
from macambient.core.spatial_mapper import apply_spatial_layout, compute_spatial_projection
from macambient.engines.accent_engine import AccentEngine, AccentSettings
from macambient.engines.audio_engine import AudioAnalyzer, AudioMetrics
from macambient.engines.color_engine import ColorEngine, compute_adaptive_bias, dt_adjusted_alpha
from macambient.engines.music_engine import PALETTE_CATALOG, MusicSyncEngine, default_music_config
from macambient.engines.scenes_engine import SceneEngine
from macambient.integrations.cover_art import extract_palette_from_rgb_array
from macambient.integrations.ha_client import (
    HomeAssistantClient,
    LightCommand,
    resolve_color_capability,
)
from macambient.integrations.udp_transport import build_ddp_packets, build_wled_drgb_packet
from macambient.web.webui import create_webui_app, is_allowed_ws_origin


def test_color_config_rejects_inverted_brightness() -> None:
    with pytest.raises(ValidationError):
        ColorConfig(min_brightness=200, max_brightness=100)


def test_udp_fixture_validation() -> None:
    with pytest.raises(ValidationError):
        LightFixtureConfig(id="led1", name="LED", transport="udp_ddp", udp_host=None)
    strip = LightFixtureConfig(
        id="led1", name="Desk Strip", transport="udp_wled", udp_host="192.168.1.50", led_count=60
    )
    assert strip.led_count == 60 and strip.udp_host == "192.168.1.50"


def test_atomic_save_excludes_token_and_preserves_lights(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.yaml"
    cfg = AppConfig()
    atomic_save_config(cfg_path, cfg)
    raw = cfg_path.read_text(encoding="utf-8")
    assert "token:" not in raw
    reloaded = load_config(cfg_path)
    assert len(reloaded.lights) == 4
    assert reloaded.room_layout.width_cm == 363.0


def test_spatial_projection_matches_room_plan() -> None:
    layout = RoomLayoutConfig()
    lights = default_lights()
    apply_spatial_layout(lights, layout, monitor_zone_width=0.25)

    by_id = {lt.id: lt for lt in lights}
    assert by_id["monitor_left"].zone[0] == 0.0 and by_id["monitor_left"].zone[2] == 0.25
    assert by_id["monitor_right"].zone[0] == 0.75 and by_id["monitor_right"].zone[2] == 1.0
    assert by_id["room_right"].zone[0] >= 0.45 and by_id["room_right"].zone[2] == 1.0
    assert by_id["room_back_top"].zone[1] == 0.0 and by_id["room_back_top"].zone[3] <= 0.75

    moved = LightFixtureConfig(
        id="movable", name="Test", entity_id="light.test", x_cm=15.0, y_cm=56.0, height_z=0.5
    )
    proj = compute_spatial_projection(moved, layout)
    assert proj.zone[0] == 0.0 and proj.zone[2] < 0.70


def test_dt_aware_alpha_and_inertia_anti_flicker() -> None:
    assert dt_adjusted_alpha(0.30, 1.0 / 12.0) < dt_adjusted_alpha(0.30, 1.0 / 6.0)

    cfg = ColorConfig(
        smoothing=0.35,
        smoothing_mode="inertia",
        anti_flicker_threshold=0.03,
        night_cap=NightCapConfig(enabled=False),
    )
    engine = ColorEngine(cfg)
    lights = [default_lights()[0]]

    base = np.full((90, 160, 3), [40, 42, 44], dtype=np.uint8)
    s1 = engine.process_frame(base, lights, now_mono=1.0)["monitor_left"][0]
    noisy = np.full((90, 160, 3), [41, 42, 43], dtype=np.uint8)
    s2 = engine.process_frame(noisy, lights, now_mono=1.16)["monitor_left"][0]
    assert s1.rgb == s2.rgb and s1.brightness == s2.brightness


def test_cinema_accent_lights_up_small_green_element_on_black() -> None:
    cinema = default_presets()["cinema_accent"]
    cfg = ColorConfig(
        smoothing=1.0,
        smoothing_mode="ema",
        luma_mode=cinema.luma_mode,
        min_non_black_ratio=cinema.min_non_black_ratio,
        accent_luma_percentile=cinema.accent_luma_percentile,
        brightness_gamma=cinema.brightness_gamma,
        saturation_boost=cinema.saturation_boost,
        shadow_neutral_threshold=cinema.shadow_neutral_threshold,
        night_cap=NightCapConfig(enabled=False),
    )
    engine = ColorEngine(cfg)
    lights = [
        LightFixtureConfig(
            id="l",
            name="L",
            entity_id="light.l",
            zone=(0.0, 0.0, 0.25, 1.0),
            brightness_scale=1.0,
            smoothing_scale=1.0,
            extraction_mode="accent",
        ),
        LightFixtureConfig(
            id="r",
            name="R",
            entity_id="light.r",
            zone=(0.75, 0.0, 1.0, 1.0),
            brightness_scale=1.0,
            smoothing_scale=1.0,
            extraction_mode="accent",
        ),
    ]
    frame = np.zeros((90, 160, 3), dtype=np.uint8)
    frame[40:46, 10:16] = [0, 240, 0]
    res = engine.process_frame(frame, lights, now_mono=1.0)
    assert res["l"][0].is_black is False and res["l"][0].rgb[1] >= 240
    assert res["l"][0].brightness >= 110 and res["r"][0].is_black is True


def test_audio_analyzer_fft_and_hybrid_cinema_boost() -> None:
    analyzer = AudioAnalyzer(AudioConfig(sample_rate=48000, noise_floor=0.001))
    t = np.arange(2048, dtype=np.float32) / 48000.0
    bass_wave = 0.6 * np.sin(2.0 * np.pi * 80.0 * t).astype(np.float32)
    analyzer.push_pcm_float32(bass_wave)
    metrics = analyzer.analyze(now_mono=time.monotonic())

    assert metrics.active is True
    assert metrics.bass > metrics.high

    strip = LightFixtureConfig(
        id="strip",
        name="Strip",
        transport="udp_wled",
        udp_host="192.168.1.99",
        led_count=12,
        brightness_scale=1.0,
    )
    st = analyzer.compute_music_state(metrics, strip, RoomLayoutConfig(), 15, 230)
    assert st.strip_rgb is not None and len(st.strip_rgb) == 12

    base = ZoneState(rgb=(0, 200, 100), brightness=100, is_black=False)
    hit = AudioMetrics(bass=0.9, energy=0.8, bass_punch=0.8, active=True)
    boosted = AudioAnalyzer.apply_cinema_hybrid_boost(base, hit, boost_amount=0.5, max_bri=230)
    assert boosted.brightness > base.brightness


def test_udp_ddp_and_wled_packet_builders() -> None:
    pixels = [(255, 128, 0), (0, 255, 64)]
    ddp = build_ddp_packets(pixels, brightness=128, seq=3)
    assert len(ddp) == 1
    assert ddp[0][0] == 0x41 and ddp[0][1] == 3 and len(ddp[0]) == 10 + 6

    large = [(10, 20, 30)] * 500
    chunked = build_ddp_packets(large, brightness=255, seq=1)
    assert len(chunked) == 2
    assert chunked[0][0] == 0x40 and chunked[1][0] == 0x41

    wled = build_wled_drgb_packet(pixels, brightness=255, timeout_sec=2, reverse=True)
    assert wled[0] == 2 and wled[1] == 2
    assert tuple(wled[2:5]) == (0, 255, 64)


def test_smart_manual_override_detection() -> None:
    client = HomeAssistantClient(
        url="http://localhost:8123",
        token=secrets.token_hex(16),
        managed_lights=["light.pokoj_lampa"],
    )
    now = 100.0
    cmd = LightCommand(entity_id="light.pokoj_lampa", rgb=(20, 200, 50), brightness=150)
    client._recent_commands["light.pokoj_lampa"] = (now, cmd)
    client._own_contexts["ctx-own"] = now + 30.0

    # Own context -> not external
    assert (
        client._is_external_light_change(
            "light.pokoj_lampa", {"state": "off", "context": {"id": "ctx-own"}}, now=now + 0.2
        )
        is False
    )
    # Matching Tuya echo inside grace window -> not external
    assert (
        client._is_external_light_change(
            "light.pokoj_lampa",
            {
                "state": "on",
                "attributes": {"brightness": 146, "rgb_color": [22, 196, 52]},
                "context": {"id": "ctx-tuya"},
            },
            now=now + 0.5,
        )
        is False
    )
    # User turned light off from phone -> external override triggered
    assert (
        client._is_external_light_change(
            "light.pokoj_lampa",
            {"state": "off", "context": {"id": "ctx-phone"}},
            now=now + 0.6,
        )
        is True
    )


def test_bias_sun_elevation_and_capability() -> None:
    bias = BiasConfig(adaptive=True, use_sun_elevation=True, day_kelvin=6500, night_kelvin=2900)
    assert compute_adaptive_bias(bias, sun_elevation=25.0)[0] == 6500
    assert compute_adaptive_bias(bias, sun_elevation=-10.0)[0] == 2900
    assert resolve_color_capability(["rgbw"]) == "rgb"
    assert resolve_color_capability(["color_temp"]) == "color_temp"

    night_cap = NightCapConfig(enabled=True, start_hour=22, end_hour=6, max_brightness=80)
    st, _ = ColorEngine(ColorConfig(night_cap=night_cap)).compute_bias_state(
        bias, sun_elevation=20.0, now=datetime.datetime(2026, 12, 6, 23, 30)
    )
    assert st.brightness <= 80


@pytest.mark.asyncio
async def test_ha_client_cct_and_latest_wins() -> None:
    client = HomeAssistantClient(url="http://localhost:8123", token=secrets.token_hex(16))
    client.connected = True
    captured: list[dict[str, Any]] = []

    async def fake_call(
        domain: str, service: str, service_data: dict[str, Any], max_wait: float = 2.5
    ) -> bool:
        captured.append(service_data)
        return True

    client.call_service_wait = fake_call  # type: ignore[method-assign]
    await client.set_light_immediate("light.cct_lamp", (255, 180, 90), 120, capability="color_temp")
    assert "color_temp_kelvin" in captured[0] and "rgb_color" not in captured[0]

    sent_commands: list[LightCommand] = []
    gate = asyncio.Event()

    async def fake_execute(cmd: LightCommand) -> bool:
        sent_commands.append(cmd)
        await gate.wait()
        return True

    client._execute_light_command = fake_execute  # type: ignore[method-assign]
    client.enqueue_light("light.pokoj_ambientl", (10, 0, 0), 50)
    await asyncio.sleep(0.02)
    client.enqueue_light("light.pokoj_ambientl", (20, 0, 0), 80)
    client.enqueue_light("light.pokoj_ambientl", (40, 0, 0), 160)
    gate.set()
    await asyncio.sleep(0.05)
    await client.stop()
    assert len(sent_commands) == 2 and sent_commands[-1].rgb == (40, 0, 0)


def test_accent_engine_detects_small_yellow_object_and_freeze() -> None:
    settings = AccentSettings(smoothing=1.0, harmony_mode="complementary")
    engine = AccentEngine(settings)

    frame = np.zeros((90, 160, 3), dtype=np.uint8)
    frame[36:48, 70:86] = [255, 225, 0]

    res = engine.process_frame(frame, min_brightness=15, max_brightness=230)
    pri = res["primary_rgb"]
    sec = res["secondary_rgb"]
    assert pri[0] >= 220 and pri[1] >= 180 and pri[2] < 80
    assert sec != pri
    assert len(res["telemetry"]["candidates"]) >= 1

    settings.update({"frozen_rgb": [0, 120, 255]})
    frozen_res = engine.process_frame(frame, min_brightness=15, max_brightness=230)
    assert frozen_res["primary_rgb"][2] > frozen_res["primary_rgb"][0]


def test_music_sync_engine_stereo_dsp_and_scenes() -> None:
    cfg = default_music_config()
    engine = MusicSyncEngine(cfg, {"gain_r": 1.0, "gain_g": 1.0, "gain_b": 1.0})
    lights = ["monitor_left", "monitor_right", "room_right"]
    enabled = {lid: True for lid in lights}

    silence = np.zeros(2048, dtype=np.float32)
    out_silent = engine.step(silence, silence, lights, enabled, {})
    assert engine.telemetry["active"] is False
    assert out_silent["room_right"].state.brightness == 0

    t = np.arange(2048, dtype=np.float32) / 48000.0
    kick_wave = (0.75 * np.sin(2.0 * np.pi * 65.0 * t)).astype(np.float32)
    out_loud = engine.step(kick_wave, kick_wave * 0.4, lights, enabled, {})
    assert engine.telemetry["active"] is True
    assert engine.telemetry["kick_pct"] > 25
    assert out_loud["monitor_left"].state.brightness >= 45

    engine.apply_scene("chill_smooth")
    out_chill = engine.step(kick_wave, kick_wave, lights, enabled, {})
    assert out_chill["monitor_left"].state.brightness == 135

    engine.live_blackout = True
    out_black = engine.step(kick_wave, kick_wave, lights, enabled, {})
    assert out_black["monitor_left"].state.brightness == 0


@pytest.mark.asyncio
async def test_controller_udp_hs_quirk_atomic_save_and_profiles(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.yaml"
    cfg = AppConfig(
        lights=[
            LightFixtureConfig(
                id="monitor_left",
                name="Monitor L",
                entity_id="light.pokoj_ambientl",
                role="monitor",
                spatial_auto=False,
                zone=(0.0, 0.05, 0.25, 0.95),
            ),
            LightFixtureConfig(
                id="mood",
                name="Moodlight",
                entity_id="light.pokoj_lsc_moodlight",
                role="ambient",
                hs_no_brightness=True,
            ),
            LightFixtureConfig(
                id="wled_desk",
                name="WLED Strip",
                transport="udp_wled",
                udp_host="192.168.1.77",
                udp_port=21324,
                led_count=3,
            ),
        ],
        app_rules=[
            AppProfileRule(
                name="Cinema",
                match_bundle_ids=["com.colliderli.iina"],
                mode="ambient",
                preset="cinema_accent",
            )
        ],
    )
    assert cfg.lights[1].hs_no_brightness is True
    atomic_save_config(cfg_path, cfg)

    ctrl = AmbientController(cfg_path, token=secrets.token_hex(16))
    udp_calls: list[dict[str, Any]] = []

    def fake_udp_send(
        key: str,
        protocol: TransportType,
        host: str,
        port: int,
        pixels: Sequence[tuple[int, int, int]],
        brightness: int,
        reverse: bool = False,
    ) -> bool:
        udp_calls.append(
            {
                "key": key,
                "protocol": protocol,
                "host": host,
                "port": port,
                "pixels": list(pixels),
                "brightness": brightness,
                "reverse": reverse,
            }
        )
        return True

    ctrl.udp.send_light = fake_udp_send  # type: ignore[method-assign]
    strip_fixture = ctrl.app_cfg.lights[2]
    strip_pixels = ((255, 0, 0), (0, 255, 0), (0, 0, 255))
    await ctrl._send_fixture(
        strip_fixture, (255, 255, 255), 180, strip_rgb=strip_pixels
    )
    assert len(udp_calls) == 1
    assert udp_calls[0]["protocol"] == "udp_wled"
    assert udp_calls[0]["pixels"] == list(strip_pixels)
    assert udp_calls[0]["brightness"] == 180

    # Verify hs_no_brightness sends hs_color without brightness to HA
    ctrl.ha.connected = True
    ha_payloads: list[dict[str, Any]] = []

    async def fake_ha_call(
        domain: str, service: str, service_data: dict[str, Any], max_wait: float = 2.5
    ) -> bool:
        ha_payloads.append(service_data)
        return True

    ctrl.ha.call_service_wait = fake_ha_call  # type: ignore[method-assign]
    await ctrl._send_fixture(ctrl.app_cfg.lights[1], (255, 0, 128), 200, immediate=True)
    assert "hs_color" in ha_payloads[0] and "brightness" not in ha_payloads[0]

    # Dynamic zone_width, app rule auto-profile, manual override, and atomic config save
    ctrl.update_settings({"zone_width": 0.40})
    assert ctrl.app_cfg.lights[0].zone[2] == 0.40

    await ctrl.set_mode("bias", sync_ha=False)
    await ctrl.apply_frontmost_app("com.colliderli.iina", "IINA")
    assert ctrl.mode == "ambient" and ctrl.current_preset == "cinema_accent"

    await ctrl._on_external_light_change("light.pokoj_lsc_moodlight", {"state": "off"})
    assert "mood" in ctrl.get_snapshot()["manual_overrides"]
    ctrl.clear_manual_override("mood")
    assert "mood" not in ctrl.get_snapshot()["manual_overrides"]

    ctrl.update_music_settings({"sensitivity": 2.6})
    ctrl.update_accent_settings({"chroma_power": 3.4, "frozen_rgb": [10, 20, 30]})
    ctrl.save_config()

    reloaded = load_config(cfg_path)
    assert reloaded.music.sensitivity == 2.6
    assert reloaded.accent.chroma_power == 3.4


def test_webui_ws_origin_check_and_workspace_config() -> None:
    assert is_allowed_ws_origin(None, "127.0.0.1") is True
    assert is_allowed_ws_origin("http://127.0.0.1:8765", "127.0.0.1") is True
    assert is_allowed_ws_origin("http://localhost:8765", "127.0.0.1") is True
    assert is_allowed_ws_origin("https://evil.example.com", "127.0.0.1") is False

    # LAN / same-origin support when bound to 0.0.0.0 while still blocking cross-site requests
    assert is_allowed_ws_origin("http://192.168.1.21:8765", "0.0.0.0", "192.168.1.21:8765") is True
    assert (
        is_allowed_ws_origin("http://macbook.local:8765", "0.0.0.0", "macbook.local:8765")
        is True
    )
    assert is_allowed_ws_origin("http://192.168.1.21:8765", "0.0.0.0") is True
    assert is_allowed_ws_origin("https://evil.example.com", "0.0.0.0", "192.168.1.21:8765") is False
    assert is_allowed_ws_origin("http://192.168.1.99:8765", "0.0.0.0", "192.168.1.21:8765") is False

    live_cfg_path = Path(__file__).resolve().parent.parent / "config.yaml"
    if live_cfg_path.exists():
        loaded = load_config(live_cfg_path)
        assert len(loaded.lights) >= 4


def test_scene_engine_all_procedural_scenes_and_strip() -> None:
    layout = RoomLayoutConfig()
    lights = [
        *default_lights()[:2],
        LightFixtureConfig(
            id="desk_strip",
            name="Strip",
            transport="udp_wled",
            udp_host="192.168.1.90",
            led_count=6,
        ),
    ]
    all_scenes: tuple[SceneName, ...] = (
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
    )
    for sc_name in all_scenes:
        engine = SceneEngine(
            SceneConfig(active_scene=sc_name, speed=1.2, brightness=180),
            ColorConfig(night_cap=NightCapConfig(enabled=False)),
        )
        out = engine.step(lights, layout, now_mono=10.0)
        assert out["monitor_left"][0].brightness >= 15
        assert out["desk_strip"][0].strip_rgb is not None
        assert len(out["desk_strip"][0].strip_rgb) == 6


def test_cover_art_palette_extraction_and_music_bpm() -> None:
    # Synthetic vibrant 2-color album cover (magenta + cyan blocks)
    cover = np.zeros((64, 64, 3), dtype=np.uint8)
    cover[:, :32] = [235, 30, 180]
    cover[:, 32:] = [0, 210, 255]
    pal = extract_palette_from_rgb_array(cover)
    assert len(pal) == 4
    assert all(len(c) == 3 for c in pal)

    cfg = default_music_config()
    cfg["palette"] = "cover_art"
    engine = MusicSyncEngine(cfg, {"gain_r": 1.0, "gain_g": 1.0, "gain_b": 1.0})
    engine.set_dynamic_palette(pal)
    assert engine._active_palette() == pal

    # Feed 120 BPM beat timestamps (0.5s apart)
    for idx in range(6):
        engine._update_bpm(100.0 + idx * 0.5)
    assert 115.0 <= engine.estimated_bpm <= 125.0


def test_alert_overlay_pomodoro_and_color_parser() -> None:
    assert parse_color_input("#14ca74") == (20, 202, 116)
    assert parse_color_input([300, -5, 128]) == (255, 0, 128)

    overlay = AlertOverlay()
    overlay.trigger(
        (0, 194, 255),
        pattern="double_blink",
        duration_ms=1000,
        brightness=200,
        light_ids=["room_right"],
        now_mono=50.0,
    )
    assert overlay.is_active(now_mono=50.2) is True
    assert overlay.sample("monitor_left", now_mono=50.2) is None
    sample = overlay.sample("room_right", now_mono=50.21)
    assert sample is not None and sample[0] == (0, 194, 255) and sample[1] > 150
    assert overlay.is_active(now_mono=51.1) is False

    pomo = PomodoroManager(work_min=1, break_min=1)
    pomo.start(now_mono=10.0)
    assert pomo.tick(now_mono=40.0) is None
    assert pomo.tick(now_mono=75.0) == "break_started"
    assert pomo.phase == "break" and pomo.completed_cycles == 1
    assert pomo.tick(now_mono=140.0) == "work_started"
    assert pomo.phase == "work"


@pytest.mark.asyncio
async def test_controller_room_map_zones_calib_and_webui_routes(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.yaml"
    atomic_save_config(cfg_path, AppConfig())
    ctrl = AmbientController(cfg_path, token=secrets.token_hex(16))

    # Move room light -> spatial_auto recalculates zone
    ctrl.update_light_config("room_right", {"x_cm": 30.0, "y_cm": 56.0, "spatial_auto": True})
    rr = ctrl._find_light("room_right")
    assert rr is not None and rr.zone[0] == 0.0

    # Custom drawn 16:9 zone disables spatial_auto
    ctrl.update_light_config("room_right", {"zone": [0.1, 0.2, 0.4, 0.8]})
    assert rr.spatial_auto is False and rr.zone == (0.1, 0.2, 0.4, 0.8)

    # Per-lamp calibration & reset
    ctrl.update_light_config("monitor_left", {"gain_r": 0.78, "hs_no_brightness": True})
    ml = ctrl._find_light("monitor_left")
    assert ml is not None and ml.gain_r == 0.78 and ml.hs_no_brightness is True
    ctrl.update_light_config("monitor_left", {"gain_r": None})
    assert ml.gain_r is None

    # App rules CRUD & scene update
    ctrl.upsert_app_rule(
        None,
        {"name": "Spotify", "match_bundle_ids": ["com.spotify.client"], "mode": "music"},
    )
    assert len(ctrl.app_cfg.app_rules) == 1
    ctrl.delete_app_rule(0)
    assert len(ctrl.app_cfg.app_rules) == 0

    ctrl.update_scene_settings({"active_scene": "fireplace", "speed": 1.6, "brightness": 190})
    assert ctrl.app_cfg.scenes.active_scene == "fireplace"
    ctrl.toggle_accent_freeze_current()
    assert ctrl.accent_settings.frozen_rgb is not None
    ctrl.toggle_accent_freeze_current()
    assert ctrl.accent_settings.frozen_rgb is None

    # Verify FastAPI app routes registration
    app = create_webui_app(ctrl)
    paths = {getattr(route, "path", "") for route in app.routes}
    assert "/mini" in paths
    assert "/api/flash" in paths
    assert "/api/apps" in paths
    assert "/api/cover" in paths
    assert "/api/status" in paths


def test_music_8_palettes_custom_scene_and_trigger_rules(tmp_path: Path) -> None:
    # 1) Verify 10 predefined color scenes with Pure White first
    assert len(PALETTE_CATALOG) == 10
    assert PALETTE_CATALOG[0]["id"] == "pure_white"
    assert PALETTE_CATALOG[0]["colors"][0] == [255, 255, 255]

    # 2) Verify Trigger Rule: Bass -> Light 5 -> Red/Pink color
    cfg = default_music_config()
    cfg["palette"] = "pure_white"
    cfg["rules"] = [
        {
            "id": "r_bass_5",
            "name": "Bass -> Lamp 5",
            "enabled": True,
            "source": "bass",
            "light_id": "pokoj_lsc_moodlight",
            "color": [255, 20, 70],
            "behavior": "pulse",
            "threshold": 0.15,
            "min_brightness": 25,
            "max_brightness": 250,
            "priority": 30,
        }
    ]
    engine = MusicSyncEngine(cfg, {"gain_r": 1.0, "gain_g": 1.0, "gain_b": 1.0})
    lights = ["monitor_left", "monitor_right", "room_right", "room_back_top", "pokoj_lsc_moodlight"]
    enabled = {lid: True for lid in lights}

    t = np.arange(2048, dtype=np.float32) / 48000.0
    bass_wave = (0.8 * np.sin(2.0 * np.pi * 75.0 * t)).astype(np.float32)
    out = engine.step(bass_wave, bass_wave, lights, enabled, {})

    assert "r_bass_5" in engine.telemetry["active_rules"]
    assert engine.telemetry["sub_bass_pct"] >= 0 and engine.telemetry["kick_pct"] > 30
    lamp5_rgb = out["pokoj_lsc_moodlight"].state.rgb
    assert lamp5_rgb[0] > 200 and lamp5_rgb[0] > lamp5_rgb[1] * 2
    # Monitor left stays pure white under pure_white palette
    ml_rgb = out["monitor_left"].state.rgb
    assert min(ml_rgb) >= 220

    # 3) Verify custom palette & rule persistence via AmbientController atomic save
    cfg_path = tmp_path / "config.yaml"
    atomic_save_config(cfg_path, AppConfig())
    ctrl = AmbientController(cfg_path, token=secrets.token_hex(16))
    ctrl.save_custom_music_palette(
        {
            "id": "custom_stage",
            "name": "My Scene",
            "colors": ["#ffffff", "#00ff88", "#0088ff", "#ff00aa"],
            "light_colors": {"monitor_left": "#00ff88"},
        },
        activate=True,
    )
    ctrl.save_music_rule(
        {
            "id": "rule_bass_test",
            "source": "bass",
            "light_id": "room_right",
            "color": "#ff1e56",
            "behavior": "flash",
            "threshold": 0.2,
        }
    )
    ctrl.save_config()

    reloaded = load_config(cfg_path)
    assert reloaded.music.palette == "custom_stage"
    assert len(reloaded.music.custom_palettes) == 1
    assert reloaded.music.custom_palettes[0].light_colors["monitor_left"] == (0, 255, 136)
    assert len(reloaded.music.rules) == 1
    assert reloaded.music.rules[0].source == "bass" and reloaded.music.rules[0].color == (
        255,
        30,
        86,
    )


@pytest.mark.asyncio
async def test_lsc_moodlight_no_transition_and_no_false_override() -> None:
    client = HomeAssistantClient(
        url="http://localhost:8123",
        token=secrets.token_hex(16),
        managed_lights=["light.pokoj_lsc_moodlight"],
    )
    client.connected = True
    # LSC Moodlight has supported_features=4 (EFFECT only, no TRANSITION=32)
    client._cache_entity_features(
        "light.pokoj_lsc_moodlight",
        {"attributes": {"supported_features": 4}},
    )
    sent_payloads: list[dict[str, Any]] = []

    async def fake_call(
        domain: str, service: str, service_data: dict[str, Any], max_wait: float = 2.5
    ) -> bool:
        sent_payloads.append(service_data)
        return True

    client.call_service_wait = fake_call  # type: ignore[method-assign]
    await client.set_light_immediate(
        "light.pokoj_lsc_moodlight",
        (0, 200, 255),
        180,
        transition=0.45,
        hs_no_brightness=False,
    )
    assert sent_payloads[0]["brightness"] == 180
    assert sent_payloads[0]["rgb_color"] == [0, 200, 255]
    assert "transition" not in sent_payloads[0]

    # Rapid second command + delayed Tuya echo of command 1 must NOT trigger manual override
    await client.set_light_immediate("light.pokoj_lsc_moodlight", (255, 40, 80), 60)
    delayed_echo = {
        "state": "on",
        "attributes": {"brightness": 178, "rgb_color": [0, 198, 255]},
        "context": {"id": "ctx-tuya-delayed"},
    }
    assert client._is_external_light_change("light.pokoj_lsc_moodlight", delayed_echo) is False

    # Periodic heartbeat 10s later matching latest command must NOT trigger manual override
    latest_ts = client._recent_commands["light.pokoj_lsc_moodlight"][0]
    heartbeat = {
        "state": "on",
        "attributes": {"brightness": 60, "rgb_color": [255, 40, 80]},
        "context": {"id": "ctx-tuya-hb"},
    }
    assert (
        client._is_external_light_change(
            "light.pokoj_lsc_moodlight", heartbeat, now=latest_ts + 10.0
        )
        is False
    )


@pytest.mark.asyncio
async def test_lsc_moodlight_on_off_strobe_and_ping_pong() -> None:
    # 1) MusicSyncEngine with on_off_fx=True turns strobe and ping-pong into pure ON/OFF
    cfg = default_music_config()
    cfg["lights"]["pokoj_lsc_moodlight"] = {
        "role": "strobe",
        "lock_brightness": False,
        "min_brightness": 55,  # must still turn OFF (bri=0) in on_off_fx strobe!
        "max_brightness": 220,
        "attack": 1.0,
        "release": 0.35,
        "max_hz": 10.0,
        "disable_transition": True,
        "on_off_fx": True,
    }
    engine = MusicSyncEngine(cfg, {"gain_r": 1.0, "gain_g": 1.0, "gain_b": 1.0})
    t = np.arange(2048, dtype=np.float32) / 48000.0
    wave = (0.5 * np.sin(2.0 * np.pi * 120.0 * t)).astype(np.float32)

    out_idle = engine.step(wave, wave, ["pokoj_lsc_moodlight"], {"pokoj_lsc_moodlight": True}, {})
    mo = out_idle["pokoj_lsc_moodlight"]
    assert mo.on_off_only is True
    assert mo.state.brightness == 0
    assert mo.state.is_black is True
    assert mo.should_send is True

    # Same OFF state on next frame -> no redundant HA call
    out_idle2 = engine.step(wave, wave, ["pokoj_lsc_moodlight"], {"pokoj_lsc_moodlight": True}, {})
    assert out_idle2["pokoj_lsc_moodlight"].should_send is False

    # Ping-pong alternates strictly ON/OFF on beat_count parity without changing colors
    cfg["lights"]["pokoj_lsc_moodlight"]["role"] = "ping_pong_l"
    engine.invalidate_light("pokoj_lsc_moodlight")
    engine.beat_count = 0
    out_even = engine.step(wave, wave, ["pokoj_lsc_moodlight"], {"pokoj_lsc_moodlight": True}, {})
    assert out_even["pokoj_lsc_moodlight"].on_off_only is True
    assert out_even["pokoj_lsc_moodlight"].state.brightness == 220

    engine._last_sent_ts["pokoj_lsc_moodlight"] = 0.0
    engine.beat_count = 1
    out_odd = engine.step(wave, wave, ["pokoj_lsc_moodlight"], {"pokoj_lsc_moodlight": True}, {})
    assert out_odd["pokoj_lsc_moodlight"].on_off_only is True
    assert out_odd["pokoj_lsc_moodlight"].state.brightness == 0
    assert out_odd["pokoj_lsc_moodlight"].should_send is True

    # 2) HomeAssistantClient on_off_only sends pure turn_on / turn_off without color or brightness
    client = HomeAssistantClient(
        url="http://localhost:8123",
        token=secrets.token_hex(16),
        managed_lights=["light.pokoj_lsc_moodlight"],
    )
    client.connected = True
    calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_call(
        domain: str, service: str, service_data: dict[str, Any], max_wait: float = 2.5
    ) -> bool:
        calls.append((f"{domain}.{service}", service_data))
        return True

    client.call_service_wait = fake_call  # type: ignore[method-assign]
    await client.set_light_immediate(
        "light.pokoj_lsc_moodlight", (255, 0, 128), 220, on_off_only=True
    )
    await client.set_light_immediate(
        "light.pokoj_lsc_moodlight", (0, 0, 0), 0, turn_off=True, on_off_only=True
    )
    assert calls == [
        ("light.turn_on", {"entity_id": "light.pokoj_lsc_moodlight"}),
        ("light.turn_off", {"entity_id": "light.pokoj_lsc_moodlight"}),
    ]

    # Turning ON with on_off_only must not trigger manual override regardless of bulb's own color
    await client.set_light_immediate(
        "light.pokoj_lsc_moodlight", (255, 255, 255), 220, on_off_only=True
    )
    echo = {
        "state": "on",
        "attributes": {"brightness": 90, "rgb_color": [12, 240, 80]},
        "context": {"id": "ctx-tuya-onoff"},
    }
    assert client._is_external_light_change("light.pokoj_lsc_moodlight", echo) is False


@pytest.mark.asyncio
async def test_song_profile_auto_save_reload_and_config_autosave(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.yaml"
    atomic_save_config(cfg_path, AppConfig())
    ctrl = AmbientController(cfg_path, token=secrets.token_hex(16))

    # Baseline global music settings before any song plays
    ctrl.update_music_settings({"palette": "neon_club", "sensitivity": 1.6})
    assert ctrl.music_cfg["palette"] == "neon_club"

    # Song A starts playing -> user customizes palette, lamp role, and rule
    ctrl.cover_art.telemetry["artist"] = "Daft Punk"
    ctrl.cover_art.telemetry["track"] = "One More Time"
    ctrl._sync_song_profile_for_current_track()
    ctrl.update_music_settings({"palette": "blood_moon", "sensitivity": 2.4})
    ctrl.update_music_light("monitor_left", {"role": "strobe", "on_off_fx": True})
    ctrl.save_music_rule(
        {
            "id": "r_daft_bass",
            "source": "bass",
            "light_id": "monitor_right",
            "color": "#00ffaa",
            "behavior": "pulse",
        }
    )

    song_a_key = "daft punk — one more time"
    assert song_a_key in ctrl.music_cfg["song_profiles"]
    snap_a = ctrl.get_snapshot()
    assert snap_a["active_song_profile"]["has_profile"] is True
    assert snap_a["active_song_profile"]["song_key"] == song_a_key

    # Wait briefly for debounced autosave to persist to disk automatically
    await asyncio.sleep(0.7)
    reloaded = load_config(cfg_path)
    assert song_a_key in reloaded.music.song_profiles
    assert reloaded.music.song_profiles[song_a_key].palette == "blood_moon"
    assert reloaded.music.song_profiles[song_a_key].lights["monitor_left"].role == "strobe"
    assert reloaded.music.song_profiles[song_a_key].lights["monitor_left"].on_off_fx is True
    assert len(reloaded.music.song_profiles[song_a_key].rules) == 1

    # Song B (no profile) plays -> baseline ("neon_club", 1.6) is cleanly restored
    ctrl.cover_art.telemetry["artist"] = "Kavinsky"
    ctrl.cover_art.telemetry["track"] = "Nightcall"
    rev_before = ctrl._music_settings_rev
    ctrl._sync_song_profile_for_current_track()
    assert ctrl.music_cfg["palette"] == "neon_club"
    assert ctrl.music_cfg["sensitivity"] == pytest.approx(1.6)
    assert ctrl._music_settings_rev > rev_before
    assert ctrl.get_snapshot()["active_song_profile"]["has_profile"] is False

    # Song A plays AGAIN -> its saved settings are automatically loaded back!
    ctrl.cover_art.telemetry["artist"] = "Daft Punk"
    ctrl.cover_art.telemetry["track"] = "One More Time"
    rev_before_a = ctrl._music_settings_rev
    loaded_flag = ctrl._sync_song_profile_for_current_track()
    assert loaded_flag is True
    assert ctrl.music_cfg["palette"] == "blood_moon"
    assert ctrl.music_cfg["sensitivity"] == pytest.approx(2.4)
    assert ctrl.music_cfg["lights"]["monitor_left"]["role"] == "strobe"
    assert len(ctrl.music_cfg["rules"]) == 1
    assert ctrl._music_settings_rev > rev_before_a

    # Deleting Song A's profile restores baseline
    assert ctrl.delete_song_profile(song_a_key) is True
    assert song_a_key not in ctrl.music_cfg["song_profiles"]
    assert ctrl.music_cfg["palette"] == "neon_club"


@pytest.mark.asyncio
async def test_unavailable_lights_are_skipped_until_recovered() -> None:
    recovered_ids: list[str] = []

    async def on_avail(entity_id: str) -> None:
        recovered_ids.append(entity_id)

    client = HomeAssistantClient(
        url="http://localhost:8123",
        token=secrets.token_hex(16),
        managed_lights=["light.pokoj_lsc_moodlight", "light.pokoj_ambientl"],
        on_light_available=on_avail,
    )
    client.connected = True
    calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_call(
        domain: str, service: str, service_data: dict[str, Any], max_wait: float = 2.5
    ) -> bool:
        calls.append((f"{domain}.{service}", service_data))
        return True

    client.call_service_wait = fake_call  # type: ignore[method-assign]

    # Mark LSC Moodlight unavailable via HA state event
    await client._dispatch_entity_state(
        "light.pokoj_lsc_moodlight", {"state": "unavailable", "attributes": {}}, is_initial=False
    )
    assert client.is_entity_available("light.pokoj_lsc_moodlight") is False
    assert client.is_entity_available("light.pokoj_ambientl") is True

    # Commands to unavailable light must NOT hit HA at all
    ok = await client.set_light_immediate("light.pokoj_lsc_moodlight", (255, 0, 0), 200)
    assert ok is False
    client.enqueue_light("light.pokoj_lsc_moodlight", (0, 255, 0), 180)
    assert calls == []

    # snapshot_lights must exclude unavailable light (prevents Invalid state: unavailable)
    await client.snapshot_lights(["light.pokoj_lsc_moodlight", "light.pokoj_ambientl"])
    assert calls == [
        (
            "scene.create",
            {
                "scene_id": "mac_ambient_snapshot",
                "snapshot_entities": ["light.pokoj_ambientl"],
            },
        )
    ]

    # Once HA reports light back online, commands resume automatically
    calls.clear()
    await client._dispatch_entity_state(
        "light.pokoj_lsc_moodlight",
        {"state": "on", "attributes": {"supported_features": 4}},
        is_initial=False,
    )
    assert client.is_entity_available("light.pokoj_lsc_moodlight") is True
    assert recovered_ids == ["light.pokoj_lsc_moodlight"]
    ok2 = await client.set_light_immediate("light.pokoj_lsc_moodlight", (0, 120, 255), 160)
    assert ok2 is True
    assert len(calls) == 1 and calls[0][0] == "light.turn_on"


@pytest.mark.asyncio
async def test_manual_lights_hub_controls_and_moods(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.yaml"
    atomic_save_config(cfg_path, AppConfig())
    ctrl = AmbientController(cfg_path, token=secrets.token_hex(16))
    ctrl.ha.connected = True
    sent: list[tuple[str, dict[str, Any]]] = []

    async def fake_call(
        domain: str, service: str, service_data: dict[str, Any], max_wait: float = 2.5
    ) -> bool:
        sent.append((f"{domain}.{service}", service_data))
        return True

    ctrl.ha.call_service_wait = fake_call  # type: ignore[method-assign]

    ok = await ctrl.manual_control_light(
        "monitor_left", on=True, rgb="#00c2ff", brightness=210
    )
    assert ok is True
    assert ctrl.light_states["monitor_left"].rgb == (0, 194, 255)
    assert ctrl.light_states["monitor_left"].brightness == 210
    assert sent[-1][0] == "light.turn_on"
    assert sent[-1][1]["rgb_color"] == [0, 194, 255]

    await ctrl.manual_apply_mood("warm_relax")
    assert all(ctrl.light_states[lt.id].brightness == 145 for lt in ctrl.app_cfg.lights)

    ctrl.enabled = True
    await ctrl.manual_all_lights_power(False)
    assert all(ctrl.light_states[lt.id].brightness == 0 for lt in ctrl.app_cfg.lights)
    assert sent[-1][0] == "light.turn_off"
    assert ctrl._manual_overrides == {}
    assert ctrl.enabled is False


@pytest.mark.asyncio
async def test_cover_art_playback_progress_and_media_command() -> None:
    from macambient.integrations.cover_art import CoverArtService

    svc = CoverArtService(poll_interval_sec=0.0)
    calls: list[str] = []

    def fake_osascript(script: str) -> str:
        calls.append(script)
        if "playpause" in script or "set player position" in script or "next track" in script:
            return "OK"
        if 'application "Spotify"' in script:
            return "Daft Punk|||Around the World||||||playing|||82,5|||240,0"
        return ""

    svc._run_osascript = fake_osascript  # type: ignore[method-assign]
    await svc.poll_if_due(force=True)
    assert svc.telemetry["source"] == "spotify"
    assert svc.telemetry["artist"] == "Daft Punk"
    assert svc.telemetry["track"] == "Around the World"
    assert svc.telemetry["is_playing"] is True
    assert svc.telemetry["position_sec"] == pytest.approx(82.5)
    assert svc.telemetry["duration_sec"] == pytest.approx(240.0)

    ok_seek = await svc.media_command("seek", position_sec=120.0)
    assert ok_seek is True
    assert any("set player position to 120.00" in c for c in calls)
    ok_next = await svc.media_command("next")
    assert ok_next is True
    assert any("next track" in c for c in calls)


def test_music_engine_real_multibin_stereo_spectrum() -> None:
    cfg = default_music_config()
    engine = MusicSyncEngine(cfg, {"gain_r": 1.0, "gain_g": 1.0, "gain_b": 1.0})
    t = np.arange(2048, dtype=np.float32) / 48000.0
    # Left channel: strong 80 Hz bass; right channel: 6000 Hz high tone
    pcm_l = (0.55 * np.sin(2.0 * np.pi * 80.0 * t)).astype(np.float32)
    pcm_r = (0.55 * np.sin(2.0 * np.pi * 6000.0 * t)).astype(np.float32)

    for _ in range(3):
        engine.step(
            pcm_l,
            pcm_r,
            ["monitor_left", "monitor_right"],
            {"monitor_left": True, "monitor_right": False},
            {},
        )

    spec = engine.telemetry["spectrum"]
    spec_l = engine.telemetry["spectrum_l"]
    spec_r = engine.telemetry["spectrum_r"]
    light_states = engine.telemetry["light_states"]
    assert "monitor_left" in light_states
    assert "monitor_right" not in light_states
    assert len(light_states["monitor_left"]["rgb"]) == 3
    assert light_states["monitor_left"]["brightness"] > 0
    assert len(spec) == 24
    assert len(spec_l) == 16
    assert len(spec_r) == 16
    assert max(spec[:6]) > 35  # bass visible in lower bins
    assert max(spec[16:]) > 35  # highs visible in upper bins
    assert max(spec_l[:5]) > max(spec_r[:5])  # bass on left channel
    assert max(spec_r[11:]) > max(spec_l[11:])  # highs on right channel

    # Bins smoothly decay to silence
    zeros = np.zeros(2048, dtype=np.float32)
    for _ in range(15):
        engine.step(zeros, zeros, ["monitor_left"], {"monitor_left": True}, {})
    assert engine.telemetry["active"] is False
    assert max(engine.telemetry["spectrum"]) <= 2


@pytest.mark.asyncio
async def test_import_and_delete_ha_lights(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.yaml"
    atomic_save_config(cfg_path, AppConfig())
    ctrl = AmbientController(cfg_path, token=secrets.token_hex(16))
    ctrl.ha.connected = True

    async def fake_discover() -> list[dict[str, Any]]:
        return [
            {
                "entity_id": "light.desk_left",
                "name": "Desk Left",
                "state": "on",
                "available": True,
                "supported_color_modes": ["rgb"],
                "color_capability": "rgb",
                "min_kelvin": 2000,
                "max_kelvin": 6500,
            },
            {
                "entity_id": "light.kitchen_strip",
                "name": "Kitchen Strip",
                "state": "on",
                "available": True,
                "supported_color_modes": ["rgbw"],
                "color_capability": "rgb",
                "min_kelvin": 2200,
                "max_kelvin": 6500,
            },
            {
                "entity_id": "light.hallway_bulb",
                "name": "Hallway Bulb",
                "state": "off",
                "available": True,
                "supported_color_modes": ["color_temp"],
                "color_capability": "color_temp",
                "min_kelvin": 2700,
                "max_kelvin": 6500,
            },
        ]

    managed_updates: list[list[str]] = []

    async def fake_set_managed(entities: Sequence[str]) -> None:
        managed_updates.append(list(entities))

    ctrl.ha.discover_lights = fake_discover  # type: ignore[method-assign]
    ctrl.ha.set_managed_lights = fake_set_managed  # type: ignore[method-assign]

    disc = await ctrl.discover_ha_lights()
    assert disc["connected"] is True
    by_eid = {item["entity_id"]: item for item in disc["lights"]}
    assert by_eid["light.desk_left"]["already_imported"] is True
    assert by_eid["light.kitchen_strip"]["already_imported"] is False

    added = await ctrl.import_ha_lights(
        [
            {"entity_id": "light.desk_left", "name": "Dup"},
            {"entity_id": "light.kitchen_strip", "name": "Kitchen Strip", "role": "ambient"},
            "light.hallway_bulb",
        ]
    )
    assert len(added) == 2
    assert {a["entity_id"] for a in added} == {"light.kitchen_strip", "light.hallway_bulb"}
    kitchen_id = next(a["id"] for a in added if a["entity_id"] == "light.kitchen_strip")
    hallway_id = next(a["id"] for a in added if a["entity_id"] == "light.hallway_bulb")

    assert ctrl._find_light(kitchen_id) is not None
    assert ctrl._find_light(hallway_id) is not None
    assert ctrl._find_light(hallway_id).color_capability == "color_temp"  # type: ignore[union-attr]
    assert kitchen_id in ctrl.music_cfg["lights"]
    assert "light.kitchen_strip" in managed_updates[-1]

    deleted = await ctrl.delete_light(kitchen_id)
    assert deleted is True
    assert ctrl._find_light(kitchen_id) is None
    assert kitchen_id not in ctrl.light_states
    assert kitchen_id not in ctrl.music_cfg["lights"]
    assert "light.kitchen_strip" not in managed_updates[-1]
    assert await ctrl.delete_light("nonexistent_light") is False


@pytest.mark.asyncio
async def test_app_settings_token_persistence_and_masking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_path = tmp_path / "config.yaml"
    env_path = tmp_path / ".env"
    env_path.write_text("OTHER_KEY=keep_me\n", encoding="utf-8")
    monkeypatch.delenv("HA_TOKEN", raising=False)

    atomic_save_config(cfg_path, AppConfig())
    ctrl = AmbientController(cfg_path, token="")
    ctrl.env_path = env_path

    reconf_calls: list[dict[str, Any]] = []

    async def fake_reconfigure(**kwargs: Any) -> None:
        reconf_calls.append(kwargs)
        if kwargs.get("token") is not None:
            ctrl.ha.token = str(kwargs["token"])
        if kwargs.get("url") is not None:
            ctrl.ha.ws_url = ctrl.ha._build_ws_url(str(kwargs["url"]))

    ctrl.ha.reconfigure = fake_reconfigure  # type: ignore[method-assign]

    secret_token = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9_TEST9876"
    res = await ctrl.update_app_settings(
        {
            "ha_url": "http://192.168.1.10:8123",
            "ha_token": secret_token,
            "ha_sync_switch": "input_boolean.ambient_main",
            "night_cap_enabled": True,
            "night_cap_start_hour": 22,
            "night_cap_end_hour": 7,
            "night_cap_max_brightness": 95,
            "manual_override_timeout_sec": 900,
            "reconnect_ha": True,
        }
    )
    assert res["ok"] is True and res["ha_token_configured"] is True

    # Token is persisted in .env alongside other keys and NEVER exposed in snapshot or config.yaml
    env_raw = env_path.read_text(encoding="utf-8")
    assert "OTHER_KEY=keep_me" in env_raw
    assert f"HA_TOKEN={secret_token}" in env_raw

    ctrl.save_config()
    cfg_raw = cfg_path.read_text(encoding="utf-8")
    assert secret_token not in cfg_raw
    assert "token:" not in cfg_raw

    snap = ctrl.get_snapshot()
    app_s = snap["app_settings"]
    assert app_s["ha_url"] == "http://192.168.1.10:8123"
    assert app_s["ha_token_configured"] is True
    assert app_s["ha_token_hint"] == "••••9876"
    assert secret_token not in str(snap)
    assert app_s["night_cap_max_brightness"] == 95
    assert reconf_calls[-1]["token"] == secret_token

    # Clearing token removes it from .env and updates snapshot
    await ctrl.update_app_settings({"clear_ha_token": True, "reconnect_ha": True})
    assert "HA_TOKEN=" not in env_path.read_text(encoding="utf-8")
    assert "OTHER_KEY=keep_me" in env_path.read_text(encoding="utf-8")
    assert ctrl.get_snapshot()["app_settings"]["ha_token_configured"] is False


@pytest.mark.asyncio
async def test_set_lights_enabled_batch(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.yaml"
    atomic_save_config(cfg_path, AppConfig())
    ctrl = AmbientController(cfg_path, token=secrets.token_hex(16))

    # Select first 3 lights
    first_three = [lt.id for lt in ctrl.app_cfg.lights[:3]]
    await ctrl.set_lights_enabled_batch(first_three)
    assert [lt.id for lt in ctrl.app_cfg.lights if lt.enabled] == first_three

    # Turn off all
    await ctrl.set_lights_enabled_batch([])
    assert [lt.id for lt in ctrl.app_cfg.lights if lt.enabled] == []

    # Turn on all
    all_ids = [lt.id for lt in ctrl.app_cfg.lights]
    await ctrl.set_lights_enabled_batch(all_ids)
    assert [lt.id for lt in ctrl.app_cfg.lights if lt.enabled] == all_ids


@pytest.mark.asyncio
async def test_tuya_manual_override_false_positive_protection() -> None:
    triggered: list[str] = []

    async def on_ext(entity_id: str, _state_obj: dict[str, Any]) -> None:
        triggered.append(entity_id)

    client = HomeAssistantClient(
        url="http://localhost:8123",
        token=secrets.token_hex(16),
        managed_lights=["light.pokoj_lampa"],
        on_external_light_change=on_ext,
    )
    client.connected = True
    now = 500.0

    # 1) HA normalizes rgb_color to full value (max=255) in hs/xy mode:
    #    sending (120, 40, 20) -> HA reports [255, 85, 42] must NOT trigger override
    cmd1 = LightCommand(entity_id="light.pokoj_lampa", rgb=(120, 40, 20), brightness=150)
    cmd2 = LightCommand(entity_id="light.pokoj_lampa", rgb=(20, 60, 180), brightness=70)
    client._recent_commands["light.pokoj_lampa"] = (now + 0.2, cmd2)
    client._recent_history["light.pokoj_lampa"] = __import__("collections").deque(
        [(now, cmd1), (now + 0.2, cmd2)], maxlen=64
    )

    assert (
        client._is_external_light_change(
            "light.pokoj_lampa",
            {
                "state": "on",
                "attributes": {"brightness": 148, "rgb_color": [255, 85, 42]},
                "context": {"id": "ctx-tuya-norm", "parent_id": None, "user_id": None},
            },
            now=now + 0.4,
        )
        is False
    )

    # 2) Tuya split-DPS intermediate packet (color from cmd1 + brightness from cmd2) -> NOT override
    assert (
        client._is_external_light_change(
            "light.pokoj_lampa",
            {
                "state": "on",
                "attributes": {"brightness": 72, "rgb_color": [255, 85, 42]},
                "context": {"id": "ctx-tuya-split", "parent_id": None, "user_id": None},
            },
            now=now + 0.5,
        )
        is False
    )

    # 3) Reconnection recovery from unavailable -> NOT override
    assert (
        client._is_external_light_change(
            "light.pokoj_lampa",
            {
                "state": "on",
                "attributes": {"brightness": 255, "rgb_color": [255, 255, 255]},
                "context": {"id": "ctx-reconn", "parent_id": None, "user_id": None},
            },
            now=now + 20.0,
            from_state={"state": "unavailable", "attributes": {}},
        )
        is False
    )

    # 4) Non-visual metadata refresh (same visual state) -> NOT override
    same_state = {
        "state": "on",
        "attributes": {"brightness": 255, "rgb_color": [0, 255, 0], "rssi": -55},
        "context": {"id": "ctx-meta", "parent_id": None, "user_id": None},
    }
    assert (
        client._is_external_light_change(
            "light.pokoj_lampa",
            same_state,
            now=now + 20.0,
            from_state={
                "state": "on",
                "attributes": {"brightness": 255, "rgb_color": [0, 255, 0], "rssi": -58},
            },
        )
        is False
    )

    # 5) Explicit HA UI / Mobile App action (user_id present) -> genuine override!
    assert (
        client._is_external_light_change(
            "light.pokoj_lampa",
            {
                "state": "on",
                "attributes": {"brightness": 240, "rgb_color": [255, 255, 0]},
                "context": {"id": "ctx-ha-ui", "parent_id": None, "user_id": "user-123"},
            },
            now=now + 0.6,
            from_state={
                "state": "on",
                "attributes": {"brightness": 70, "rgb_color": [28, 85, 255]},
            },
        )
        is True
    )

    # 6) Settled (>8s) Tuya Smart Life app color change (user_id=None) -> genuine override!
    assert (
        client._is_external_light_change(
            "light.pokoj_lampa",
            {
                "state": "on",
                "attributes": {"brightness": 240, "rgb_color": [255, 200, 0]},
                "context": {"id": "ctx-smartlife", "parent_id": None, "user_id": None},
            },
            now=now + 12.0,
            from_state={
                "state": "on",
                "attributes": {"brightness": 70, "rgb_color": [28, 85, 255]},
            },
        )
        is True
    )

    # 7) WS race condition: state_changed arrives BEFORE call_service result records context.id
    rpc_gate = asyncio.Event()

    async def slow_call(
        domain: str, service: str, service_data: dict[str, Any], max_wait: float = 2.5
    ) -> bool:
        await rpc_gate.wait()
        # Simulate HA result frame arriving right after the event
        await client._handle_message(
            {
                "type": "result",
                "id": 999,
                "success": True,
                "result": {"context": {"id": "ctx-inflight-1", "user_id": "token-owner"}},
            }
        )
        return True

    client.call_service_wait = slow_call  # type: ignore[method-assign]
    cmd_task = asyncio.create_task(
        client.set_light_immediate("light.pokoj_lampa", (255, 0, 128), 200)
    )
    await asyncio.sleep(0.01)

    # Event arrives WHILE call_service is still in-flight (ctx-inflight-1 not recorded yet!)
    await client._handle_message(
        {
            "type": "event",
            "event": {
                "variables": {
                    "trigger": {
                        "entity_id": "light.pokoj_lampa",
                        "from_state": {
                            "state": "on",
                            "attributes": {"brightness": 70, "rgb_color": [28, 85, 255]},
                        },
                        "to_state": {
                            "state": "on",
                            "attributes": {"brightness": 199, "rgb_color": [255, 0, 130]},
                            "context": {
                                "id": "ctx-inflight-1",
                                "parent_id": None,
                                "user_id": "token-owner",
                            },
                        },
                    }
                }
            },
        }
    )
    rpc_gate.set()
    await cmd_task
    await asyncio.sleep(0.02)
    assert triggered == []


@pytest.mark.asyncio
async def test_initial_ha_sync_switch_does_not_clobber_and_activate_mode(tmp_path: Path) -> None:
    toggled: list[bool] = []

    async def on_toggle(val: bool) -> None:
        toggled.append(val)

    client = HomeAssistantClient(
        url="http://localhost:8123",
        token=secrets.token_hex(16),
        sync_switch="input_boolean.mac_ambient_sync",
        on_remote_toggle=on_toggle,
    )
    # Initial state snapshot from HA must NOT force sync OFF
    await client._dispatch_entity_state(
        "input_boolean.mac_ambient_sync",
        {"state": "off"},
        is_initial=True,
    )
    assert toggled == []

    # Live HA state change MUST still toggle sync
    await client._dispatch_entity_state(
        "input_boolean.mac_ambient_sync",
        {"state": "on"},
        is_initial=False,
    )
    assert toggled == [True]

    # activate_mode enables sync even when already in music mode and updates autostart
    cfg_path = tmp_path / "config.yaml"
    cfg = AppConfig()
    cfg.mode = "music"
    cfg.autostart = False
    atomic_save_config(cfg_path, cfg)

    ctrl = AmbientController(cfg_path, token=secrets.token_hex(16))
    assert ctrl.enabled is False
    assert ctrl.mode == "music"
    await ctrl.activate_mode("music")
    assert ctrl.enabled is True
    assert ctrl.mode == "music"
    assert ctrl.app_cfg.autostart is True


def test_music_set_dynamic_palette_does_not_bypass_max_hz() -> None:
    cfg = default_music_config()
    cfg["palette"] = "cover_art"
    cfg["lights"]["monitor_left"]["max_hz"] = 2.0  # 0.5s min interval
    engine = MusicSyncEngine(cfg, ColorConfig().model_dump())

    pal = [(255, 40, 80), (40, 180, 255), (255, 200, 40), (180, 60, 255)]
    engine.set_dynamic_palette(pal)

    t = np.linspace(0.0, 2048 / 48000.0, 2048, dtype=np.float32)
    pcm = 0.25 * np.sin(2.0 * np.pi * 80.0 * t).astype(np.float32)

    out1 = engine.step(pcm, pcm, ["monitor_left"], {"monitor_left": True}, {})
    assert out1["monitor_left"].should_send is True

    # Calling set_dynamic_palette with the SAME palette on the next 30 FPS frame
    # must NOT invalidate _last_sent_ts or bypass max_hz throttling!
    engine.set_dynamic_palette(list(pal))
    out2 = engine.step(pcm, pcm, ["monitor_left"], {"monitor_left": True}, {})
    assert out2["monitor_left"].should_send is False

    # Changing to a genuinely DIFFERENT palette DOES trigger immediate refresh
    new_pal = [(0, 255, 120), (255, 0, 180), (40, 90, 255), (255, 255, 255)]
    engine.set_dynamic_palette(new_pal)
    out3 = engine.step(pcm, pcm, ["monitor_left"], {"monitor_left": True}, {})
    assert out3["monitor_left"].should_send is True


@pytest.mark.asyncio
async def test_music_no_effects_mode_and_global_realtime_ha_status(tmp_path: Path) -> None:
    # 1) MusicSyncEngine no_effects disables strobe, hold_strobe, on_off_fx, and trigger rules
    cfg = default_music_config()
    cfg["palette"] = "neon_club"
    cfg["no_effects"] = True
    cfg["lights"]["pokoj_lsc_moodlight"] = {
        "role": "strobe",
        "lock_brightness": False,
        "min_brightness": 0,
        "max_brightness": 220,
        "attack": 1.0,
        "release": 0.35,
        "max_hz": 10.0,
        "disable_transition": True,
        "on_off_fx": True,
        "custom_color": None,
    }
    cfg["rules"] = [
        {
            "id": "r1",
            "name": "Bass Red",
            "enabled": True,
            "source": "bass",
            "light_id": "all",
            "color": [255, 0, 0],
            "behavior": "strobe",
            "threshold": 0.05,
            "min_brightness": 0,
            "max_brightness": 255,
            "priority": 10,
        }
    ]
    engine = MusicSyncEngine(cfg, ColorConfig().model_dump())
    engine.live_hold_strobe = True
    t = np.linspace(0.0, 2048 / 48000.0, 2048, dtype=np.float32)
    loud = 0.5 * np.sin(2.0 * np.pi * 65.0 * t).astype(np.float32)
    outs = engine.step(
        loud,
        loud,
        ["monitor_left", "pokoj_lsc_moodlight"],
        {"monitor_left": True, "pokoj_lsc_moodlight": True},
        {},
    )
    assert engine.telemetry["no_effects"] is True
    assert engine.telemetry["strobe_firing"] is False
    assert engine.telemetry["live_hold_strobe"] is False
    assert outs["pokoj_lsc_moodlight"].on_off_only is False
    assert outs["pokoj_lsc_moodlight"].state.brightness > 0
    assert outs["monitor_left"].state.brightness > 0

    # 2) Global real-time HA light status propagation into AmbientController snapshot
    cfg_path = tmp_path / "config.yaml"
    atomic_save_config(cfg_path, AppConfig())
    ctrl = AmbientController(cfg_path, token=secrets.token_hex(16))
    ctrl.enabled = False

    left_ent = ctrl.app_cfg.lights[0].entity_id
    right_ent = ctrl.app_cfg.lights[1].entity_id
    third_ent = ctrl.app_cfg.lights[2].entity_id

    # Simulate real-time HA WS state_changed events
    await ctrl.ha._dispatch_entity_state(
        left_ent,
        {
            "state": "on",
            "attributes": {"brightness": 180, "rgb_color": [255, 120, 40], "color_mode": "hs"},
            "last_updated": "2026-12-09T12:45:00Z",
        },
        is_initial=False,
    )
    await ctrl.ha._dispatch_entity_state(
        right_ent,
        {
            "state": "on",
            "attributes": {
                "brightness": 140,
                "color_temp_kelvin": 3200,
                "color_mode": "color_temp",
            },
            "last_updated": "2026-12-09T12:45:01Z",
        },
        is_initial=False,
    )
    await ctrl.ha._dispatch_entity_state(
        third_ent,
        {"state": "unavailable", "attributes": {}},
        is_initial=False,
    )

    snap = ctrl.get_snapshot()
    by_ent = {item["entity_id"]: item for item in snap["lights"]}
    assert by_ent[left_ent]["is_on"] is True
    assert by_ent[left_ent]["brightness"] == 180
    assert by_ent[left_ent]["rgb"] == [255, 120, 40]
    assert by_ent[left_ent]["ha_state"]["state"] == "on"

    assert by_ent[right_ent]["is_on"] is True
    assert by_ent[right_ent]["brightness"] == 140
    assert by_ent[right_ent]["ha_state"]["color_temp_kelvin"] == 3200
    assert any(c > 0 for c in by_ent[right_ent]["rgb"])

    assert by_ent[third_ent]["available"] is False
    assert by_ent[third_ent]["is_on"] is False
    assert by_ent[third_ent]["brightness"] == 0

    summary = snap["lights_summary"]
    assert summary["total"] == len(ctrl.app_cfg.lights)
    assert summary["offline"] >= 1
    assert summary["on"] >= 2

    # Controller update_music_settings toggles no_effects cleanly
    ctrl.update_music_settings({"no_effects": True})
    assert ctrl.music_cfg["no_effects"] is True
    ctrl.update_music_settings({"no_effects": False})
    assert ctrl.music_cfg["no_effects"] is False


@pytest.mark.asyncio
async def test_lights_hub_color_temp_fallback_and_manual_state_preservation(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.yaml"
    cfg = AppConfig()
    # Disable sync on monitor_left and enable sync on monitor_right
    cfg.lights[0].enabled = False
    cfg.lights[1].enabled = True
    atomic_save_config(cfg_path, cfg)

    ctrl = AmbientController(cfg_path, token=secrets.token_hex(16))
    ctrl.ha.connected = True
    ctrl.enabled = True
    ctrl.mode = "bias"

    sent: list[tuple[str, dict[str, Any]]] = []

    async def fake_call(
        domain: str, service: str, service_data: dict[str, Any], max_wait: float = 2.5
    ) -> bool:
        sent.append((f"{domain}.{service}", dict(service_data)))
        return True

    ctrl.ha.call_service_wait = fake_call  # type: ignore[method-assign]

    left_ent = ctrl.app_cfg.lights[0].entity_id
    right_ent = ctrl.app_cfg.lights[1].entity_id

    # AmbientL only supports hs + white (no color_temp); AmbientR supports color_temp + hs
    await ctrl.ha._dispatch_entity_state(
        left_ent,
        {
            "state": "on",
            "attributes": {
                "supported_color_modes": ["hs", "white"],
                "color_mode": "hs",
                "brightness": 88,
                "rgb_color": [255, 41, 109],
            },
        },
        is_initial=False,
    )
    await ctrl.ha._dispatch_entity_state(
        right_ent,
        {
            "state": "on",
            "attributes": {
                "supported_color_modes": ["color_temp", "hs"],
                "color_mode": "hs",
                "brightness": 120,
                "rgb_color": [40, 120, 255],
            },
        },
        is_initial=False,
    )

    # 1) Kelvin on HS-only light must fall back to rgb_color (not ignored color_temp_kelvin)
    await ctrl.manual_control_light(ctrl.app_cfg.lights[0].id, on=True, kelvin=2700)
    assert sent[-1][0] == "light.turn_on"
    assert "color_temp_kelvin" not in sent[-1][1]
    assert "rgb_color" in sent[-1][1]
    assert sent[-1][1]["brightness"] == 88  # preserved existing HA brightness

    # Kelvin on light that DOES support color_temp uses native color_temp_kelvin
    await ctrl.manual_control_light(ctrl.app_cfg.lights[1].id, on=True, kelvin=2700)
    assert sent[-1][0] == "light.turn_on"
    assert sent[-1][1]["color_temp_kelvin"] == 2700
    assert "rgb_color" not in sent[-1][1]
    assert ctrl._is_overridden(ctrl.app_cfg.lights[1].id) is True

    # 2) Sync step must NOT wipe disabled light state; changing brightness preserves color
    await ctrl.ha._dispatch_entity_state(
        left_ent,
        {
            "state": "on",
            "attributes": {
                "supported_color_modes": ["hs", "white"],
                "color_mode": "hs",
                "brightness": 190,
                "rgb_color": [255, 41, 109],
            },
        },
        is_initial=False,
    )
    await ctrl._run_bias_step()
    await ctrl.manual_control_light(ctrl.app_cfg.lights[0].id, on=True, brightness=128)
    assert sent[-1][1]["rgb_color"] == [255, 41, 109]
    assert sent[-1][1]["brightness"] == 128
    # Disabled light must NOT trigger spurious manual override
    assert ctrl._is_overridden(ctrl.app_cfg.lights[0].id) is False

    # 3) Immediate snapshot reflects optimistic color without snapping back to stale ha_st
    await ctrl.manual_control_light(ctrl.app_cfg.lights[0].id, on=True, rgb="#00c2ff")
    snap = ctrl.get_snapshot()
    left_snap = next(x for x in snap["lights"] if x["id"] == ctrl.app_cfg.lights[0].id)
    assert left_snap["rgb"] == [0, 194, 255]
    assert left_snap["brightness"] == 128

    # 4) Plain power-ON on an enabled light clears manual override so sync can drive colors
    assert ctrl._is_overridden(ctrl.app_cfg.lights[1].id) is True
    await ctrl.manual_control_light(ctrl.app_cfg.lights[1].id, on=True)
    assert ctrl._is_overridden(ctrl.app_cfg.lights[1].id) is False


@pytest.mark.asyncio
async def test_activate_mode_auto_enables_lit_lights_and_closes_capture_on_bias(
    tmp_path: Path,
) -> None:
    cfg_path = tmp_path / "config.yaml"
    cfg = AppConfig()
    for lt in cfg.lights:
        lt.enabled = False
    cfg.mode = "bias"
    cfg.autostart = False
    atomic_save_config(cfg_path, cfg)

    ctrl = AmbientController(cfg_path, token=secrets.token_hex(16))
    ctrl.ha.connected = True

    async def fake_call(
        domain: str, service: str, service_data: dict[str, Any], max_wait: float = 2.5
    ) -> bool:
        return True

    ctrl.ha.call_service_wait = fake_call  # type: ignore[method-assign]

    # Only monitor_left and monitor_right are currently ON in HA
    await ctrl.ha._dispatch_entity_state(
        ctrl.app_cfg.lights[0].entity_id,
        {"state": "on", "attributes": {"brightness": 190, "rgb_color": [255, 236, 214]}},
        is_initial=False,
    )
    await ctrl.ha._dispatch_entity_state(
        ctrl.app_cfg.lights[1].entity_id,
        {"state": "on", "attributes": {"brightness": 190, "rgb_color": [255, 236, 214]}},
        is_initial=False,
    )
    await ctrl.ha._dispatch_entity_state(
        ctrl.app_cfg.lights[2].entity_id,
        {"state": "off", "attributes": {}},
        is_initial=False,
    )

    closed_count = 0

    async def fake_close() -> None:
        nonlocal closed_count
        closed_count += 1

    ctrl.capture.close = fake_close  # type: ignore[method-assign]

    await ctrl.activate_mode("ambient")
    assert ctrl.enabled is True
    assert ctrl.mode == "ambient"
    assert [lt.id for lt in ctrl.app_cfg.lights if lt.enabled] == [
        ctrl.app_cfg.lights[0].id,
        ctrl.app_cfg.lights[1].id,
    ]
    assert "capture_status" in ctrl.get_snapshot()

    # Leaving ambient for bias closes screen capture cleanly
    await ctrl.set_mode("bias")
    assert closed_count == 1


@pytest.mark.asyncio
async def test_audio_stream_3815_does_not_stick_in_dashboard_error(tmp_path: Path) -> None:
    from macambient.macos.audio_capture import MacStereoAudioCapture

    cap = MacStereoAudioCapture()
    cap.running = True
    # Transient SCStream -3815 (no capture source / display sleep) should not pin raw NSError
    cap._on_stream_stopped(
        'Error Domain=com.apple.ScreenCaptureKit.SCStreamErrorDomain Code=-3815 '
        '"Nie można znaleźć ekranów ani okien do przechwycenia"'
    )
    assert cap.running is False
    assert cap.last_error is None
    assert cap.can_retry() is False

    # Other stream errors are still recorded, and stop() clears them even when not running
    cap._on_stream_stopped("Unexpected audio failure")
    assert cap.last_error == "Audio stream stopped: Unexpected audio failure"
    await cap.stop()
    assert cap.last_error is None
    assert cap.can_retry() is True

    # Controller does not leak audio_capture.last_error outside music mode and clears on mode switch
    cfg_path = tmp_path / "config.yaml"
    cfg = AppConfig()
    cfg.mode = "music"
    cfg.autostart = False
    atomic_save_config(cfg_path, cfg)

    ctrl = AmbientController(cfg_path, token=secrets.token_hex(16))
    ctrl.audio_capture.last_error = (
        "Audio capture paused: no active display available (retrying...)"
    )
    assert ctrl.get_snapshot()["error"] == ctrl.audio_capture.last_error

    await ctrl.set_mode("scenes")
    assert ctrl.audio_capture.last_error is None
    assert ctrl.get_snapshot()["error"] is None


@pytest.mark.asyncio
async def test_webui_language_setting_and_i18n_script(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.yaml"
    cfg = AppConfig()
    atomic_save_config(cfg_path, cfg)

    ctrl = AmbientController(cfg_path, token=secrets.token_hex(16))
    assert ctrl.app_cfg.webui.language == "en"
    assert ctrl.get_snapshot()["app_settings"]["webui_language"] == "en"

    await ctrl.update_app_settings({"webui_language": "pl"})
    assert str(ctrl.app_cfg.webui.language) == "pl"
    assert ctrl.get_snapshot()["app_settings"]["webui_language"] == "pl"
    ctrl.save_config()
    assert load_config(cfg_path).webui.language == "pl"

    app = create_webui_app(ctrl)
    route = next(r for r in app.routes if getattr(r, "path", None) == "/i18n.js")
    resp = await route.endpoint()  # type: ignore[attr-defined]
    assert resp.status_code == 200
    body = resp.body.decode("utf-8")
    assert "MacAmbientI18n" in body
    assert "Ustawienia" in body


@pytest.mark.asyncio
async def test_spotify_api_hybrid_fallback_and_oauth(tmp_path: Path) -> None:
    from macambient.integrations.cover_art import CoverArtService
    from macambient.integrations.spotify_api import SpotifyWebAPIClient

    sp = SpotifyWebAPIClient(
        client_id="cid_1234567890",
        client_secret="sec_abcdef",
        refresh_token="rtok_xyz",
    )
    assert sp.configured is True
    assert sp.connected is True
    auth_url = sp.build_authorize_url("http://127.0.0.1:8765/api/spotify/callback", "st123")
    assert "accounts.spotify.com/authorize" in auth_url
    assert "state=st123" in auth_url

    # Simulate Spotify Connect playing on a TV while local Mac Spotify/Music is idle
    remote_cmds: list[tuple[str, float | None]] = []

    async def fake_poll(force: bool = False) -> dict[str, Any] | None:
        sp.playback = {
            "track_id": "trk1",
            "artist": "Daft Punk",
            "track": "Around the World",
            "album": "Homework",
            "artwork_url": "",
            "duration_sec": 429.0,
            "is_playing": True,
            "position_sec": 42.0,
            "shuffle": True,
            "repeat": "context",
            "device": {"id": "tv1", "name": "Salon TV", "type": "TV", "volume_percent": 65},
            "updated_ts": time.time(),
        }
        return sp.playback

    async def fake_media_cmd(cmd: str, position_sec: float | None = None) -> bool:
        remote_cmds.append((cmd, position_sec))
        return True

    sp.poll_playback = fake_poll  # type: ignore[method-assign]
    sp.media_command = fake_media_cmd  # type: ignore[method-assign]

    svc = CoverArtService(poll_interval_sec=0.0, spotify_api=sp)
    svc._query_now_playing_sync = lambda: None  # type: ignore[method-assign]

    await svc.poll_if_due(force=True)
    assert svc.telemetry["source"] == "spotify_connect:Salon TV"
    assert svc.telemetry["artist"] == "Daft Punk"
    assert svc.telemetry["track"] == "Around the World"
    assert svc.telemetry["is_playing"] is True

    # Media commands route automatically to Spotify Web API when playing remotely
    ok = await svc.media_command("next")
    assert ok is True
    assert remote_cmds == [("next", None)]

    # When local Mac Spotify IS playing, local Mac takes priority
    svc._query_now_playing_sync = lambda: (  # type: ignore[method-assign]
        "spotify",
        "Local Artist",
        "Local Track",
        "",
        True,
        10.0,
        180.0,
    )
    await svc.poll_if_due(force=True)
    assert svc.telemetry["source"] == "spotify"
    assert svc.telemetry["track"] == "Local Track"


@pytest.mark.asyncio
async def test_tunnel_same_origin_and_github_webhook(tmp_path: Path) -> None:
    import hashlib
    import hmac
    import json

    from fastapi import HTTPException
    from starlette.requests import Request

    from macambient.app import save_env_var
    from macambient.web.webui import create_webui_app, is_allowed_ws_origin

    # 1) Same-origin behind Cloudflare Tunnel passes even when webui.host is 127.0.0.1
    assert is_allowed_ws_origin("https://mac.skawiskawi.pl", "127.0.0.1", "mac.skawiskawi.pl")
    assert not is_allowed_ws_origin("https://evil.example", "127.0.0.1", "mac.skawiskawi.pl")

    # 2) GitHub Webhook HMAC signature verification & main branch push trigger
    cfg_path = tmp_path / "config.yaml"
    env_path = tmp_path / ".env"
    atomic_save_config(cfg_path, AppConfig())
    webhook_secret = "whsec_" + secrets.token_hex(16)
    save_env_var("GITHUB_WEBHOOK_SECRET", webhook_secret, env_path)

    ctrl = AmbientController(cfg_path, token=secrets.token_hex(16))
    update_calls = 0

    async def fake_update() -> dict[str, Any]:
        nonlocal update_calls
        update_calls += 1
        return {"ok": True, "updated": False}

    ctrl.trigger_git_update = fake_update  # type: ignore[method-assign]
    app = create_webui_app(ctrl)
    route = next(r for r in app.routes if getattr(r, "path", None) == "/api/github/webhook")
    endpoint = route.endpoint  # type: ignore[attr-defined]

    def make_req(body_bytes: bytes, headers: dict[str, str]) -> Request:
        raw_headers = [
            (k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in headers.items()
        ]
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/api/github/webhook",
            "headers": raw_headers,
        }
        sent = False

        async def receive() -> dict[str, Any]:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body_bytes, "more_body": False}
            return {"type": "http.disconnect"}

        return Request(scope, receive)

    body = json.dumps({"ref": "refs/heads/main"}).encode("utf-8")
    with pytest.raises(HTTPException) as exc_info:
        await endpoint(
            make_req(body, {"X-GitHub-Event": "push", "X-Hub-Signature-256": "sha256=deadbeef"})
        )
    assert exc_info.value.status_code == 403

    sig = "sha256=" + hmac.new(
        webhook_secret.encode("utf-8"), body, hashlib.sha256
    ).hexdigest()
    ping_res = await endpoint(
        make_req(body, {"X-GitHub-Event": "ping", "X-Hub-Signature-256": sig})
    )
    assert ping_res.status_code == 200 and json.loads(ping_res.body)["pong"] is True

    push_res = await endpoint(
        make_req(body, {"X-GitHub-Event": "push", "X-Hub-Signature-256": sig})
    )
    assert push_res.status_code == 200 and json.loads(push_res.body)["updating"] is True
    await asyncio.sleep(0.05)
    assert update_calls == 1


@pytest.mark.asyncio
async def test_webui_theme_and_accent_settings(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.yaml"
    cfg = AppConfig()
    assert cfg.webui.theme == "glass"
    assert cfg.webui.accent_color == "#D14BFF"
    atomic_save_config(cfg_path, cfg)

    ctrl = AmbientController(cfg_path)
    await ctrl.update_app_settings(
        {
            "webui_theme": "minimalist",
            "webui_accent": "#ffffff",
        }
    )
    assert ctrl.app_cfg.webui.theme == "minimalist"
    assert ctrl.app_cfg.webui.accent_color == "#FFFFFF"

    # Invalid values should be ignored
    await ctrl.update_app_settings(
        {
            "webui_theme": "neon-invalid",
            "webui_accent": "not-a-hex",
        }
    )
    assert ctrl.app_cfg.webui.theme == "minimalist"
    assert ctrl.app_cfg.webui.accent_color == "#FFFFFF"

    payload = ctrl.get_snapshot()
    assert payload["app_settings"]["webui_theme"] == "minimalist"
    assert payload["app_settings"]["webui_accent"] == "#FFFFFF"




