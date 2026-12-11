from __future__ import annotations

import asyncio
import contextlib
import copy
import logging
import os
import resource
import secrets
import subprocess
import sys
import threading
import time
import webbrowser
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from pathlib import Path
from typing import Any, Literal, cast, get_args

import AppKit
import objc
import Quartz
import rumps
import uvicorn
from dotenv import dotenv_values

from macambient.core.alerts import AlertOverlay, PomodoroManager, parse_color_input
from macambient.core.color_math import kelvin_to_srgb_unit
from macambient.core.models import (
    AppConfig,
    AppProfileRule,
    ColorCapability,
    CustomMusicPalette,
    FlashPattern,
    LightFixtureConfig,
    MusicConfig,
    MusicLightConfig,
    MusicSongProfile,
    MusicTriggerRule,
    OperationMode,
    SceneName,
    ZoneState,
    atomic_save_config,
    load_config,
    normalize_song_key,
)
from macambient.core.spatial_mapper import apply_spatial_layout, pick_primary_monitor_pair
from macambient.engines.accent_engine import AccentEngine, AccentSettings
from macambient.engines.audio_engine import AudioAnalyzer
from macambient.engines.color_engine import ColorEngine
from macambient.engines.music_engine import PALETTE_CATALOG, TRIGGER_SOURCES, MusicSyncEngine
from macambient.engines.scenes_engine import SceneEngine
from macambient.integrations.cover_art import CoverArtService
from macambient.integrations.ha_client import HomeAssistantClient
from macambient.integrations.spotify_api import SpotifyWebAPIClient
from macambient.integrations.udp_transport import UdpLightTransport
from macambient.macos.audio_capture import MacStereoAudioCapture
from macambient.macos.capture import MacScreenCapture
from macambient.macos.mac_integration import (
    HOTKEY_LEGEND,
    GlobalHotkeyMonitor,
    MacSystemMonitor,
    list_running_macos_apps,
)
from macambient.web.webui import create_webui_app

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parents[2]
CONFIG_PATH = BASE_DIR / "config.yaml"
ENV_PATH = BASE_DIR / ".env"

VALID_MODES: tuple[OperationMode, ...] = ("ambient", "bias", "music", "accent", "scenes")
VALID_SCENES: tuple[SceneName, ...] = cast(tuple[SceneName, ...], get_args(SceneName))
VALID_PATTERNS: tuple[FlashPattern, ...] = ("pulse", "breathe", "double_blink")

TEST_PATTERNS: dict[str, tuple[tuple[int, int, int], int]] = {
    "dark_blue": ((15, 55, 255), 35),
    "dark_grey": ((255, 255, 255), 25),
    "pure_blue": ((0, 0, 255), 140),
    "white": ((255, 255, 255), 160),
}


def load_env_var(key: str, env_path: Path = ENV_PATH) -> str:
    """Loads a variable from the .env file or process environment."""
    if env_path.exists():
        values = dotenv_values(env_path)
        for k, val in values.items():
            if val is not None:
                os.environ.setdefault(k, val)
        file_val = values.get(key)
        if file_val:
            return str(file_val)
    return str(os.environ.get(key) or "")


def save_env_var(key: str, value: str, env_path: Path = ENV_PATH) -> None:
    """Atomically persists a key=value entry to .env with 0600 permissions."""
    clean = value.strip().replace("\r", "").replace("\n", "")
    lines: list[str] = []
    if env_path.exists():
        lines = env_path.read_text(encoding="utf-8").splitlines()

    prefix = f"{key}="
    export_prefix = f"export {key}="
    new_lines: list[str] = []
    replaced = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(prefix) or stripped.startswith(export_prefix):
            if clean and not replaced:
                new_lines.append(f"{key}={clean}")
                replaced = True
            continue
        new_lines.append(line)

    if clean and not replaced:
        new_lines.append(f"{key}={clean}")

    content = ("\n".join(new_lines) + "\n") if new_lines else ""
    tmp_path = env_path.with_name(f".env.{secrets.token_hex(4)}.tmp")
    tmp_path.write_text(content, encoding="utf-8")
    with contextlib.suppress(OSError):
        os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, env_path)
    with contextlib.suppress(OSError):
        os.chmod(env_path, 0o600)

    if clean:
        os.environ[key] = clean
    else:
        os.environ.pop(key, None)


def load_ha_token(env_path: Path = ENV_PATH) -> str:
    """Loads HA_TOKEN from the .env file or environment variables."""
    return load_env_var("HA_TOKEN", env_path=env_path)


def save_ha_token(token: str, env_path: Path = ENV_PATH) -> None:
    """Atomically persists HA_TOKEN to .env with 0600 permissions, preserving other keys."""
    save_env_var("HA_TOKEN", token, env_path=env_path)


def build_dual_dot_nsimage(
    left_rgb: tuple[int, int, int],
    right_rgb: tuple[int, int, int],
    left_active: bool,
    right_active: bool,
) -> AppKit.NSImage:
    """Generates a crisp 2x Retina menu bar icon with dual dots for monitor lights."""
    pt_w, pt_h = 34.0, 18.0
    scale = 2
    px_w, px_h = int(pt_w * scale), int(pt_h * scale)

    with objc.autorelease_pool():
        cs = (
            Quartz.CGColorSpaceCreateWithName(Quartz.kCGColorSpaceSRGB)
            or Quartz.CGColorSpaceCreateDeviceRGB()
        )
        bitmap_info = (
            Quartz.kCGImageAlphaPremultipliedLast | Quartz.kCGBitmapByteOrder32Big
        )
        ctx = Quartz.CGBitmapContextCreate(None, px_w, px_h, 8, px_w * 4, cs, bitmap_info)
        Quartz.CGContextSetAllowsAntialiasing(ctx, True)
        Quartz.CGContextSetShouldAntialias(ctx, True)

        dot_d = 10.5 * scale
        y = (px_h - dot_d) / 2.0
        dots = [
            (3.5 * scale, left_rgb, left_active),
            (20.0 * scale, right_rgb, right_active),
        ]

        for x, rgb, active in dots:
            rect = Quartz.CGRectMake(x, y, dot_d, dot_d)
            if active:
                Quartz.CGContextSetRGBFillColor(
                    ctx, rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0, 1.0
                )
                Quartz.CGContextFillEllipseInRect(ctx, rect)
                Quartz.CGContextSetRGBStrokeColor(ctx, 0.55, 0.55, 0.55, 0.65)
                Quartz.CGContextSetLineWidth(ctx, 1.0 * scale)
                Quartz.CGContextStrokeEllipseInRect(ctx, rect)
            else:
                Quartz.CGContextSetRGBStrokeColor(ctx, 0.65, 0.65, 0.65, 0.80)
                Quartz.CGContextSetLineWidth(ctx, 1.4 * scale)
                Quartz.CGContextStrokeEllipseInRect(ctx, rect)

        cg_img = Quartz.CGBitmapContextCreateImage(ctx)
        ns_img = AppKit.NSImage.alloc().initWithCGImage_size_(
            cg_img, AppKit.NSMakeSize(pt_w, pt_h)
        )
        ns_img.setTemplate_(False)
        return ns_img


class NoSignalUvicornServer(uvicorn.Server):
    def install_signal_handlers(self) -> None:
        pass


class AmbientController:
    def __init__(self, config_path: Path, token: str | None = None) -> None:
        self.config_path = config_path
        self.env_path = ENV_PATH
        self.app_cfg: AppConfig = load_config(config_path)

        apply_spatial_layout(
            self.app_cfg.lights,
            self.app_cfg.room_layout,
            monitor_zone_width=self.app_cfg.color.zone_width,
        )

        self.music_cfg: dict[str, Any] = self.app_cfg.music.model_dump(mode="python")
        self.accent_settings = AccentSettings.from_config(self.app_cfg.accent)
        self.accent_engine = AccentEngine(self.accent_settings)
        self.scene_engine = SceneEngine(self.app_cfg.scenes, self.app_cfg.color)
        self._spotify_oauth_states: dict[str, float] = {}
        self.spotify_api = SpotifyWebAPIClient(
            client_id=load_env_var("SPOTIFY_CLIENT_ID", self.env_path),
            client_secret=load_env_var("SPOTIFY_CLIENT_SECRET", self.env_path),
            refresh_token=load_env_var("SPOTIFY_REFRESH_TOKEN", self.env_path),
            on_refresh_token=lambda tok: save_env_var(
                "SPOTIFY_REFRESH_TOKEN", tok, self.env_path
            ),
        )
        self.cover_art = CoverArtService(poll_interval_sec=3.0, spotify_api=self.spotify_api)
        self.alert_overlay = AlertOverlay()
        self.pomodoro = PomodoroManager()

        self.enabled: bool = bool(self.app_cfg.autostart)
        self.system_sleeping: bool = False
        self.mode: OperationMode = (
            self.app_cfg.mode if self.app_cfg.mode in VALID_MODES else "ambient"
        )
        self.test_mode: str | None = None
        self.current_preset: str = str(self.app_cfg.current_preset or "natural")
        self.active_app_profile: str | None = None

        self.light_states: dict[str, ZoneState] = {
            lt.id: ZoneState() for lt in self.app_cfg.lights
        }
        self.left_state = ZoneState()
        self.right_state = ZoneState()

        self.actual_fps: float = 0.0
        self.bias_active_kelvin: int = int(self.app_cfg.bias.kelvin)
        self.sun_elevation: float | None = None
        self.last_error: str | None = None
        self.app_build_id: str = self._read_git_head_short()
        self._git_update_lock = asyncio.Lock()

        self._has_snapshot: bool = False
        self._last_bias_sent: dict[str, tuple[Any, ...]] = {}
        self._last_accent_sent: dict[str, tuple[tuple[int, int, int], int]] = {}
        self._last_alert_sent: dict[str, tuple[tuple[int, int, int], int]] = {}
        self._was_alert_active: bool = False
        self._last_test_sig: tuple[Any, ...] | None = None
        self._manual_overrides: dict[str, float] = {}
        self._manual_optimistic_until: dict[str, float] = {}
        self._cpu_last_wall: float = time.monotonic()
        _ru0 = resource.getrusage(resource.RUSAGE_SELF)
        self._cpu_last_proc: float = float(_ru0.ru_utime + _ru0.ru_stime)
        self._cpu_pct_cached: float = 0.0
        _rss_div0 = (1024 * 1024) if sys.platform == "darwin" else 1024
        self._process_stats_cache: dict[str, Any] = {
            "cpu_pct": 0.0,
            "rss_mb": round(float(_ru0.ru_maxrss) / _rss_div0, 1),
            "threads": threading.active_count(),
        }

        self.audio_analyzer = AudioAnalyzer(self.app_cfg.audio)
        cap_cfg = self.app_cfg.capture
        self.capture = MacScreenCapture(
            display_index=cap_cfg.display_index,
            width=cap_cfg.width,
            height=cap_cfg.height,
            fps=cap_cfg.fps,
            prefer_stream=cap_cfg.prefer_stream,
            capture_audio=self._wants_cinema_hybrid_audio(),
            sample_rate=self.app_cfg.audio.sample_rate,
            on_audio_samples=self.audio_analyzer.push_pcm_float32,
        )
        self.color_engine = ColorEngine(self.app_cfg.color)
        self.audio_capture = MacStereoAudioCapture(
            sample_rate=self.app_cfg.audio.sample_rate, buffer_size=4096
        )
        self.music_engine = MusicSyncEngine(
            self.music_cfg,
            self.app_cfg.color.model_dump(),
            sample_rate=self.app_cfg.audio.sample_rate,
        )
        self.udp = UdpLightTransport()

        ha_cfg = self.app_cfg.home_assistant
        resolved_token = load_ha_token() if token is None else token
        managed_entities = [
            lt.entity_id for lt in self.app_cfg.lights if lt.transport == "ha" and lt.entity_id
        ]
        self.ha = HomeAssistantClient(
            url=ha_cfg.url,
            token=resolved_token,
            sync_switch=ha_cfg.sync_switch,
            mode_select=ha_cfg.mode_select,
            preset_select=ha_cfg.preset_select,
            managed_lights=managed_entities,
            on_remote_toggle=self._on_ha_remote_toggle,
            on_remote_mode=self._on_ha_remote_mode,
            on_remote_preset=self._on_ha_remote_preset,
            on_sun_elevation=self._on_sun_elevation,
            on_external_light_change=self._on_external_light_change,
            on_light_available=self._on_ha_light_available,
            on_light_state_changed=self._on_ha_light_state_changed,
            on_connected=self._on_ha_connected,
        )

        self.loop: asyncio.AbstractEventLoop | None = None
        self._stop_event = asyncio.Event()
        self._light_io_lock = asyncio.Lock()
        self._uvicorn_server: NoSignalUvicornServer | None = None
        self._autosave_handle: asyncio.TimerHandle | None = None
        self._active_song_key: str = ""
        self._active_song_profile_key: str | None = None
        self._music_baseline: dict[str, Any] | None = None
        self._music_settings_rev: int = 1

    def _read_git_head_short(self) -> str:
        repo_dir = BASE_DIR
        try:
            res = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=repo_dir,
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            sha = res.stdout.strip()
            if res.returncode == 0 and sha:
                return sha
        except Exception:
            pass
        return "dev"

    def _pull_git_main_sync(self) -> dict[str, Any]:
        repo_dir = BASE_DIR
        old_head = self._read_git_head_short()
        fetch = subprocess.run(
            ["git", "fetch", "origin", "main"],
            cwd=repo_dir,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if fetch.returncode != 0:
            return {"ok": False, "updated": False, "error": fetch.stderr.strip() or "fetch failed"}

        pull = subprocess.run(
            ["git", "pull", "--ff-only", "origin", "main"],
            cwd=repo_dir,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if pull.returncode != 0:
            return {"ok": False, "updated": False, "error": pull.stderr.strip() or "pull failed"}

        new_head = self._read_git_head_short()
        changed = new_head != old_head
        if changed:
            diff_res = subprocess.run(
                ["git", "diff", "--name-only", f"{old_head}..{new_head}"],
                cwd=repo_dir,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if "requirements.txt" in diff_res.stdout.splitlines():
                subprocess.run(
                    [sys.executable, "-m", "pip", "install", "-r", "requirements.txt"],
                    cwd=repo_dir,
                    capture_output=True,
                    text=True,
                    timeout=120,
                    check=False,
                )
        return {"ok": True, "updated": changed, "old_head": old_head, "new_head": new_head}

    async def trigger_git_update(self) -> dict[str, Any]:
        async with self._git_update_lock:
            res = await asyncio.to_thread(self._pull_git_main_sync)
            if not res.get("ok"):
                logger.warning("GitHub auto-update failed: %s", res.get("error"))
                return res
            if not res.get("updated"):
                logger.info("GitHub webhook: already up to date (%s).", res.get("new_head"))
                return res

            logger.info(
                "GitHub auto-update pulled %s -> %s; restarting process...",
                res.get("old_head"),
                res.get("new_head"),
            )
            self._schedule_coro(self._restart_after_update())
            return res

    async def _restart_after_update(self) -> None:
        await asyncio.sleep(0.5)
        self._flush_autosave()
        self._stop_event.set()
        with contextlib.suppress(Exception):
            if self.audio_capture.running:
                await self.audio_capture.stop()
        with contextlib.suppress(Exception):
            await self.capture.close()
        with contextlib.suppress(Exception):
            await self.udp.stop()
        with contextlib.suppress(Exception):
            await self.ha.stop()
        if self._uvicorn_server:
            self._uvicorn_server.should_exit = True
        await asyncio.sleep(0.35)
        os.execv(sys.executable, [sys.executable, *sys.argv])

    def _schedule_autosave(self, delay_sec: float = 0.5) -> None:
        if self._autosave_handle is not None:
            self._autosave_handle.cancel()
            self._autosave_handle = None
        loop: asyncio.AbstractEventLoop | None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = self.loop
        if loop is not None and loop.is_running():
            self._autosave_handle = loop.call_later(delay_sec, self._flush_autosave)

    def _flush_autosave(self) -> None:
        if self._autosave_handle is not None:
            self._autosave_handle.cancel()
            self._autosave_handle = None
        try:
            self.save_config()
        except Exception as exc:
            logger.warning("Autosave config failed: %s", exc)

    def _wants_cinema_hybrid_audio(self) -> bool:
        return bool(
            self.mode == "ambient"
            and self.app_cfg.audio.enabled
            and self.app_cfg.audio.cinema_hybrid_boost > 0.01
        )

    def _find_light(self, light_id: str) -> LightFixtureConfig | None:
        for lt in self.app_cfg.lights:
            if lt.id == light_id:
                return lt
        return None

    def _find_light_by_entity(self, entity_id: str) -> LightFixtureConfig | None:
        for lt in self.app_cfg.lights:
            if lt.transport == "ha" and lt.entity_id == entity_id:
                return lt
        return None

    def _monitor_lights(
        self,
    ) -> tuple[LightFixtureConfig | None, LightFixtureConfig | None]:
        left = self._find_light("monitor_left")
        right = self._find_light("monitor_right")
        if left is not None or right is not None:
            return left, right
        return pick_primary_monitor_pair(self.app_cfg.lights, self.app_cfg.room_layout)

    def _room_lights(self) -> list[LightFixtureConfig]:
        left_l, right_l = self._monitor_lights()
        mon_ids = {lt.id for lt in (left_l, right_l) if lt is not None}
        return [lt for lt in self.app_cfg.lights if lt.id not in mon_ids]

    def _has_active_udp_lights(self) -> bool:
        return any(lt.enabled and lt.transport != "ha" for lt in self.app_cfg.lights)

    def _invalidate_all_outputs(self, light_id: str | None = None) -> None:
        if light_id is None:
            self.color_engine.invalidate_all_sent()
            self.music_engine.invalidate_light()
            self.scene_engine.invalidate_light()
            self._last_bias_sent.clear()
            self._last_accent_sent.clear()
            self._last_test_sig = None
        else:
            self.color_engine.invalidate_light(light_id)
            self.music_engine.invalidate_light(light_id)
            self.scene_engine.invalidate_light(light_id)
            self._last_bias_sent.pop(light_id, None)
            self._last_accent_sent.pop(light_id, None)
            self._last_test_sig = None

    def _is_overridden(self, light_id: str, now: float | None = None) -> bool:
        if not self.app_cfg.home_assistant.manual_override_enabled:
            self._manual_overrides.clear()
            return False
        exp = self._manual_overrides.get(light_id)
        if exp is None:
            return False
        ts = time.monotonic() if now is None else now
        if ts >= exp:
            self._manual_overrides.pop(light_id, None)
            self._invalidate_all_outputs(light_id)
            return False
        return True

    def clear_manual_override(self, light_id: str | None = None) -> None:
        if light_id is None:
            self._manual_overrides.clear()
            self._invalidate_all_outputs()
        else:
            self._manual_overrides.pop(light_id, None)
            self._invalidate_all_outputs(light_id)

    def _sync_monitor_preview_states(self) -> None:
        left_l, right_l = self._monitor_lights()
        if left_l:
            self.left_state = self.light_states.get(left_l.id, ZoneState())
        if right_l:
            self.right_state = self.light_states.get(right_l.id, ZoneState())

    async def _send_fixture(
        self,
        light: LightFixtureConfig,
        rgb: tuple[int, int, int],
        brightness: int,
        transition: float = 0.0,
        turn_off: bool = False,
        color_temp_kelvin: int | None = None,
        immediate: bool = False,
        strip_rgb: tuple[tuple[int, int, int], ...] | None = None,
        on_off_only: bool = False,
    ) -> None:
        if light.transport in ("udp_ddp", "udp_wled"):
            if not light.udp_host:
                return
            eff_bri = 0 if turn_off else max(0, min(255, brightness))
            led_n = max(1, int(light.led_count))
            if eff_bri <= 0:
                pixels: list[tuple[int, int, int]] = [(0, 0, 0)] * led_n
            elif strip_rgb and len(strip_rgb) > 0:
                pixels = list(strip_rgb)
            else:
                pixels = [rgb] * led_n
            self.udp.send_light(
                key=light.id,
                protocol=light.transport,
                host=light.udp_host,
                port=int(light.udp_port),
                pixels=pixels,
                brightness=eff_bri,
                reverse=bool(light.udp_reverse),
            )
            return

        if immediate:
            await self.ha.set_light_immediate(
                entity_id=light.entity_id,
                rgb=rgb,
                brightness=brightness,
                transition=transition,
                turn_off=turn_off,
                color_temp_kelvin=color_temp_kelvin,
                capability=light.color_capability,
                hs_no_brightness=light.hs_no_brightness,
                on_off_only=on_off_only,
                min_kelvin=int(light.min_kelvin),
                max_kelvin=int(light.max_kelvin),
            )
        else:
            self.ha.enqueue_light(
                entity_id=light.entity_id,
                rgb=rgb,
                brightness=brightness,
                transition=transition,
                turn_off=turn_off,
                color_temp_kelvin=color_temp_kelvin,
                capability=light.color_capability,
                hs_no_brightness=light.hs_no_brightness,
                on_off_only=on_off_only,
                min_kelvin=int(light.min_kelvin),
                max_kelvin=int(light.max_kelvin),
            )

    async def _on_ha_connected(self) -> None:
        entities = [
            lt.entity_id for lt in self.app_cfg.lights if lt.transport == "ha" and lt.entity_id
        ]
        if entities:
            await self.ha.set_managed_lights(entities)
        if self.ha.sync_switch:
            await self.ha.set_sync_switch(self.enabled)

    async def _on_ha_remote_toggle(self, state: bool) -> None:
        if self.enabled != state:
            await self.set_enabled(state, sync_ha=False)

    async def _on_ha_remote_mode(self, mode: str) -> None:
        if mode in VALID_MODES:
            await self.set_mode(mode, sync_ha=False)

    async def _on_ha_remote_preset(self, preset_name: str) -> None:
        if preset_name in self.app_cfg.presets:
            self.apply_preset(preset_name)

    async def _on_sun_elevation(self, elevation: float | None) -> None:
        self.sun_elevation = elevation
        self._last_bias_sent.clear()

    async def _on_ha_light_available(self, entity_id: str) -> None:
        light = self._find_light_by_entity(entity_id)
        if light is not None:
            self._invalidate_all_outputs(light.id)

    async def _on_ha_light_state_changed(
        self, entity_id: str, ha_state: dict[str, Any]
    ) -> None:
        light = self._find_light_by_entity(entity_id)
        if light is None:
            return
        self._manual_optimistic_until.pop(light.id, None)
        is_driven = (
            self.enabled
            and light.enabled
            and not self._is_overridden(light.id)
            and bool(ha_state.get("available", False))
            and bool(ha_state.get("is_on", False))
        )
        if not is_driven:
            raw_rgb = ha_state.get("rgb") or [0, 0, 0]
            rgb_t = (
                int(raw_rgb[0]) if len(raw_rgb) > 0 else 0,
                int(raw_rgb[1]) if len(raw_rgb) > 1 else 0,
                int(raw_rgb[2]) if len(raw_rgb) > 2 else 0,
            )
            bri = int(ha_state.get("brightness", 0))
            self.light_states[light.id] = ZoneState(
                rgb=rgb_t, brightness=bri, is_black=(bri <= 0)
            )
            self._sync_monitor_preview_states()

    async def _on_external_light_change(
        self, entity_id: str, state_obj: dict[str, Any]
    ) -> None:
        if not self.enabled or not self.app_cfg.home_assistant.manual_override_enabled:
            return
        light = self._find_light_by_entity(entity_id)
        if light is None or not light.enabled:
            return
        timeout = float(self.app_cfg.home_assistant.manual_override_timeout_sec)
        if timeout <= 0.0:
            return
        self._manual_overrides[light.id] = time.monotonic() + timeout
        ctx = state_obj.get("context") if isinstance(state_obj, dict) else None
        attrs = state_obj.get("attributes") if isinstance(state_obj, dict) else None
        logger.info(
            "Manual override detected on %s for %.0fs "
            "(state=%s, bri=%s, rgb=%s, user_id=%s, parent_id=%s).",
            entity_id,
            timeout,
            state_obj.get("state") if isinstance(state_obj, dict) else None,
            attrs.get("brightness") if isinstance(attrs, dict) else None,
            attrs.get("rgb_color") if isinstance(attrs, dict) else None,
            ctx.get("user_id") if isinstance(ctx, dict) else None,
            ctx.get("parent_id") if isinstance(ctx, dict) else None,
        )

    async def set_system_sleeping(self, sleeping: bool) -> None:
        if self.system_sleeping == sleeping:
            return
        self.system_sleeping = sleeping
        if sleeping:
            await self.audio_capture.stop()
            await self.capture.close()
            self.last_error = None
            if self.enabled:
                async with self._light_io_lock:
                    await self._restore_if_needed()
        else:
            self.color_engine.reset()
            self.music_engine.reset()
            self.accent_engine.reset()
            self.scene_engine.reset()
            self._invalidate_all_outputs()

    async def apply_frontmost_app(self, bundle_id: str, app_name: str) -> None:
        if not self.app_cfg.auto_profile_enabled:
            self.active_app_profile = None
            return
        b_low = bundle_id.strip().lower()
        n_low = app_name.strip().lower()
        for rule in self.app_cfg.app_rules:
            if not rule.enabled:
                continue
            bundle_match = any(b_low == m.lower() for m in rule.match_bundle_ids if m)
            name_match = any(n_low == m.lower() for m in rule.match_app_names if m)
            if bundle_match or name_match:
                self.active_app_profile = rule.name
                if rule.mode is not None and rule.mode != self.mode:
                    await self.set_mode(rule.mode)
                if rule.preset and rule.preset in self.app_cfg.presets:
                    self.apply_preset(rule.preset)
                return
        self.active_app_profile = None

    async def _ensure_snapshot(self) -> None:
        if self._has_snapshot or not self.app_cfg.home_assistant.restore_on_stop:
            return
        if not self.ha.connected:
            return
        entities = [
            lt.entity_id for lt in self.app_cfg.lights if lt.transport == "ha" and lt.entity_id
        ]
        if not entities:
            return
        ok = await self.ha.snapshot_lights(entities)
        if ok:
            self._has_snapshot = True

    async def _restore_if_needed(self) -> None:
        if not self._has_snapshot:
            return
        self._has_snapshot = False
        if self.app_cfg.home_assistant.restore_on_stop and self.ha.connected:
            await self.ha.restore_lights()

    def _ensure_any_light_enabled(self) -> bool:
        """Auto-enables currently-lit available lights (or all available) if none are enabled."""
        if not self.app_cfg.lights or any(lt.enabled for lt in self.app_cfg.lights):
            return False

        lit_avail: list[LightFixtureConfig] = []
        avail_all: list[LightFixtureConfig] = []
        for lt in self.app_cfg.lights:
            if lt.transport == "ha":
                ha_st = self.ha.get_entity_state(lt.entity_id)
                is_avail = (
                    bool(ha_st.get("available", True))
                    if ha_st is not None
                    else self.ha.is_entity_available(lt.entity_id)
                )
                is_on = bool(ha_st.get("is_on", False)) if ha_st is not None else False
            else:
                is_avail = True
                is_on = False
            if is_avail:
                avail_all.append(lt)
                if is_on:
                    lit_avail.append(lt)

        targets = lit_avail or avail_all or list(self.app_cfg.lights)
        for lt in targets:
            lt.enabled = True
            self._manual_overrides.pop(lt.id, None)
            self.color_engine.reset_light(lt.id)
            self._invalidate_all_outputs(lt.id)
        return True

    async def set_enabled(self, state: bool, sync_ha: bool = True) -> None:
        self.enabled = bool(state)
        self.app_cfg.autostart = self.enabled
        self.test_mode = None
        self._last_test_sig = None

        if self.enabled:
            self._ensure_any_light_enabled()
            self.clear_manual_override()
            self.color_engine.reset()
            self.music_engine.reset()
            self.accent_engine.reset()
            self.scene_engine.reset()
            self._invalidate_all_outputs()
        else:
            await self.audio_capture.stop()
            await self.capture.close()
            self.last_error = None
            async with self._light_io_lock:
                await self._restore_if_needed()
                for lt in self.app_cfg.lights:
                    if lt.enabled and lt.transport in ("udp_ddp", "udp_wled"):
                        await self._send_fixture(lt, (0, 0, 0), 0, turn_off=True)

        if sync_ha:
            await self.ha.set_sync_switch(self.enabled)
        self._schedule_autosave(0.2)

    def _sample_process_stats(self) -> dict[str, Any]:
        now = time.monotonic()
        dt_wall = now - self._cpu_last_wall
        if dt_wall >= 1.5:
            ru = resource.getrusage(resource.RUSAGE_SELF)
            proc_t = float(ru.ru_utime + ru.ru_stime)
            dt_proc = max(0.0, proc_t - self._cpu_last_proc)
            self._cpu_pct_cached = round(max(0.0, min(999.0, (dt_proc / dt_wall) * 100.0)), 1)
            self._cpu_last_wall = now
            self._cpu_last_proc = proc_t
            rss_div = (1024 * 1024) if sys.platform == "darwin" else 1024
            self._process_stats_cache = {
                "cpu_pct": self._cpu_pct_cached,
                "rss_mb": round(float(ru.ru_maxrss) / rss_div, 1),
                "threads": threading.active_count(),
            }
        return self._process_stats_cache

    async def activate_mode(self, mode: str) -> None:
        self.test_mode = None
        self._last_test_sig = None
        auto_enabled = self._ensure_any_light_enabled()
        if mode in VALID_MODES and self.mode != mode:
            await self.set_mode(mode, sync_ha=True)
        if not self.enabled:
            await self.set_enabled(True, sync_ha=True)
        elif auto_enabled:
            self._schedule_autosave(0.2)

    async def set_mode(self, mode: str, sync_ha: bool = True) -> None:
        if mode not in VALID_MODES:
            return
        if self.mode == mode:
            return
        prev_mode = self.mode
        if prev_mode == "music" and mode != "music":
            await self.audio_capture.stop()
        self.last_error = None
        if prev_mode in ("ambient", "accent") and mode not in ("ambient", "accent"):
            await self.capture.close()
        self.test_mode = None
        self._last_test_sig = None
        self.mode = mode
        self.app_cfg.mode = mode
        if self.enabled:
            self._ensure_any_light_enabled()
        self.color_engine.reset()
        self.music_engine.reset()
        self.accent_engine.reset()
        self.scene_engine.reset()
        self._invalidate_all_outputs()
        await self.capture.set_audio_capture(self._wants_cinema_hybrid_audio())
        if mode == "music":
            self._schedule_coro(self.refresh_cover_art())
        if sync_ha and self.app_cfg.home_assistant.mode_select:
            await self.ha.set_select_option(self.app_cfg.home_assistant.mode_select, mode)
        self._schedule_autosave(0.2)

    async def set_test_mode(self, name: str | None) -> None:
        if name in TEST_PATTERNS:
            await self.audio_capture.stop()
            self.test_mode = name
            self._last_test_sig = None
        else:
            self.test_mode = None
            self._last_test_sig = None
            self.color_engine.reset()
            self.music_engine.reset()
            self.accent_engine.reset()
            self.scene_engine.reset()
            self._invalidate_all_outputs()

    async def set_light_enabled(self, light_id: str, enabled: bool) -> None:
        light = self._find_light(light_id)
        if light is None:
            return
        light.enabled = bool(enabled)
        self.clear_manual_override(light_id)
        self.color_engine.reset_light(light_id)
        self._invalidate_all_outputs(light_id)

        if not enabled:
            self.light_states[light_id] = ZoneState()
            self._sync_monitor_preview_states()
            async with self._light_io_lock:
                await self._ensure_snapshot()
                await self._send_fixture(
                    light, (0, 0, 0), 0, transition=0.2, turn_off=True, immediate=True
                )
        self._schedule_autosave(0.2)

    async def set_lights_enabled_batch(self, enabled_ids: Sequence[str]) -> None:
        wanted = {str(lid) for lid in enabled_ids if lid}
        turned_off: list[LightFixtureConfig] = []
        changed = False
        for lt in self.app_cfg.lights:
            want = lt.id in wanted
            if want and lt.id in self._manual_overrides:
                self.clear_manual_override(lt.id)
            if lt.enabled != want:
                changed = True
                lt.enabled = want
                self.clear_manual_override(lt.id)
                self.color_engine.reset_light(lt.id)
                self._invalidate_all_outputs(lt.id)
                if not want:
                    self.light_states[lt.id] = ZoneState()
                    turned_off.append(lt)

        if not changed:
            return

        self._sync_monitor_preview_states()
        if turned_off and self.enabled:
            async with self._light_io_lock:
                await self._ensure_snapshot()
                for lt in turned_off:
                    await self._send_fixture(
                        lt, (0, 0, 0), 0, transition=0.2, turn_off=True, immediate=True
                    )
        self._schedule_autosave(0.2)

    async def set_monitor_enabled(self, side: str, enabled: bool) -> None:
        if side in ("left", "right"):
            await self.set_light_enabled(f"monitor_{side}", enabled)

    def update_monitor_brightness(self, side: str, brightness_scale: float) -> None:
        light = self._find_light(f"monitor_{side}")
        if light is None:
            return
        light.brightness_scale = round(max(0.0, min(1.0, float(brightness_scale))), 2)
        self._invalidate_all_outputs(light.id)
        self._schedule_autosave()

    async def set_room_enabled(self, light_id: str, enabled: bool) -> None:
        await self.set_light_enabled(light_id, enabled)

    def update_room_light(self, light_id: str, patch: dict[str, Any]) -> None:
        self.update_light_config(light_id, patch)

    def update_light_config(self, light_id: str, patch: dict[str, Any]) -> None:
        light = self._find_light(light_id)
        if light is None:
            return
        recompute_spatial = False
        layout = self.app_cfg.room_layout

        if "brightness_scale" in patch and patch["brightness_scale"] is not None:
            light.brightness_scale = round(
                max(0.0, min(1.0, float(patch["brightness_scale"]))), 2
            )
        if "smoothing_scale" in patch and patch["smoothing_scale"] is not None:
            light.smoothing_scale = round(
                max(0.05, min(1.0, float(patch["smoothing_scale"]))), 2
            )
        if "saturation_scale" in patch and patch["saturation_scale"] is not None:
            light.saturation_scale = round(
                max(0.3, min(1.8, float(patch["saturation_scale"]))), 2
            )
        if "x_cm" in patch and patch["x_cm"] is not None:
            light.x_cm = round(max(0.0, min(layout.width_cm, float(patch["x_cm"]))), 1)
            recompute_spatial = True
        if "y_cm" in patch and patch["y_cm"] is not None:
            light.y_cm = round(max(0.0, min(layout.height_cm, float(patch["y_cm"]))), 1)
            recompute_spatial = True
        if "height_z" in patch and patch["height_z"] is not None:
            light.height_z = round(max(0.0, min(1.0, float(patch["height_z"]))), 2)
            recompute_spatial = True
        if "spatial_auto" in patch:
            light.spatial_auto = bool(patch["spatial_auto"])
            recompute_spatial = True
        if "zone" in patch and isinstance(patch["zone"], (list, tuple)) and len(patch["zone"]) == 4:
            x1 = max(0.0, min(0.95, float(patch["zone"][0])))
            y1 = max(0.0, min(0.95, float(patch["zone"][1])))
            x2 = max(x1 + 0.05, min(1.0, float(patch["zone"][2])))
            y2 = max(y1 + 0.05, min(1.0, float(patch["zone"][3])))
            light.zone = (round(x1, 3), round(y1, 3), round(x2, 3), round(y2, 3))
            light.spatial_auto = False
        if "hs_no_brightness" in patch:
            light.hs_no_brightness = bool(patch["hs_no_brightness"])
        for gkey in ("gain_r", "gain_g", "gain_b"):
            if gkey in patch:
                gval = patch[gkey]
                if gval is None or gval == "":
                    setattr(light, gkey, None)
                else:
                    setattr(light, gkey, round(max(0.2, min(1.5, float(gval))), 2))

        if recompute_spatial and light.spatial_auto:
            apply_spatial_layout(
                self.app_cfg.lights,
                self.app_cfg.room_layout,
                monitor_zone_width=self.app_cfg.color.zone_width,
            )

        self._invalidate_all_outputs(light_id)
        self._schedule_autosave()

    def update_room_element(self, target: str, patch: dict[str, Any]) -> None:
        layout = self.app_cfg.room_layout
        if target == "screen":
            if "x_cm" in patch and patch["x_cm"] is not None:
                layout.screen.x_cm = round(
                    max(0.0, min(layout.width_cm, float(patch["x_cm"]))), 1
                )
            if "y_cm" in patch and patch["y_cm"] is not None:
                layout.screen.y_cm = round(
                    max(0.0, min(layout.height_cm, float(patch["y_cm"]))), 1
                )
            if "angle_deg" in patch and patch["angle_deg"] is not None:
                layout.screen.angle_deg = round(
                    max(-180.0, min(180.0, float(patch["angle_deg"]))), 1
                )
        elif target == "viewer":
            if "x_cm" in patch and patch["x_cm"] is not None:
                layout.viewer.x_cm = round(
                    max(0.0, min(layout.width_cm, float(patch["x_cm"]))), 1
                )
            if "y_cm" in patch and patch["y_cm"] is not None:
                layout.viewer.y_cm = round(
                    max(0.0, min(layout.height_cm, float(patch["y_cm"]))), 1
                )
        else:
            return
        apply_spatial_layout(
            self.app_cfg.lights, layout, monitor_zone_width=self.app_cfg.color.zone_width
        )
        self._invalidate_all_outputs()
        self._schedule_autosave()

    def set_auto_profile_enabled(self, enabled: bool) -> None:
        self.app_cfg.auto_profile_enabled = bool(enabled)
        if not self.app_cfg.auto_profile_enabled:
            self.active_app_profile = None
        self._schedule_autosave(0.2)

    def upsert_app_rule(self, index: int | None, data: dict[str, Any]) -> None:
        rule = AppProfileRule.model_validate(data)
        if index is not None and 0 <= index < len(self.app_cfg.app_rules):
            self.app_cfg.app_rules[index] = rule
        else:
            self.app_cfg.app_rules.append(rule)
        self._schedule_autosave(0.2)

    def delete_app_rule(self, index: int) -> None:
        if 0 <= index < len(self.app_cfg.app_rules):
            self.app_cfg.app_rules.pop(index)
            self._schedule_autosave(0.2)

    def get_running_apps(self) -> list[dict[str, str]]:
        return list_running_macos_apps()

    def _current_song_info(self) -> tuple[str, str, str]:
        artist = str(self.cover_art.telemetry.get("artist") or "").strip()
        track = str(self.cover_art.telemetry.get("track") or "").strip()
        return normalize_song_key(artist, track), artist, track

    def _extract_music_profile_fields(self) -> dict[str, Any]:
        m = self.music_cfg
        return {
            "palette": str(m.get("palette", "pure_white")),
            "scene": str(m.get("scene", "club_strobe")),
            "sensitivity": float(m.get("sensitivity", 1.7)),
            "color_change_beats": int(m.get("color_change_beats", 8)),
            "strobe_enabled": bool(m.get("strobe_enabled", True)),
            "strobe_threshold": float(m.get("strobe_threshold", 0.62)),
            "strobe_cooldown_ms": int(m.get("strobe_cooldown_ms", 280)),
            "strobe_duration_ms": int(m.get("strobe_duration_ms", 115)),
            "contrast_amount": float(m.get("contrast_amount", 0.65)),
            "peak_white_boost": float(m.get("peak_white_boost", 0.35)),
            "lights": copy.deepcopy(m.get("lights") or {}),
            "rules": copy.deepcopy(m.get("rules") or []),
        }

    def _apply_music_profile_fields(self, data: dict[str, Any]) -> None:
        m = self.music_cfg
        for key in (
            "palette",
            "scene",
            "sensitivity",
            "color_change_beats",
            "strobe_enabled",
            "strobe_threshold",
            "strobe_cooldown_ms",
            "strobe_duration_ms",
            "contrast_amount",
            "peak_white_boost",
        ):
            if key in data:
                m[key] = copy.deepcopy(data[key])
        if isinstance(data.get("lights"), dict) and data["lights"]:
            m["lights"] = copy.deepcopy(data["lights"])
        if isinstance(data.get("rules"), list):
            m["rules"] = copy.deepcopy(data["rules"])
        self._music_settings_rev += 1
        self.music_engine.invalidate_light()

    def _capture_baseline_before_song_edit(self) -> None:
        song_key, _artist, _track = self._current_song_info()
        if song_key and self._active_song_profile_key is None and self._music_baseline is None:
            self._music_baseline = self._extract_music_profile_fields()

    def _record_active_song_profile_if_playing(self) -> None:
        song_key, artist, track = self._current_song_info()
        if not song_key:
            return
        self._active_song_key = song_key
        self.save_song_profile(song_key=song_key, artist=artist, track=track)

    def _sync_song_profile_for_current_track(self) -> bool:
        song_key, _artist, _track = self._current_song_info()
        if not song_key or song_key == self._active_song_key:
            return False
        self._active_song_key = song_key
        profiles = self.music_cfg.setdefault("song_profiles", {})
        if isinstance(profiles, dict) and song_key in profiles:
            if self._active_song_profile_key is None and self._music_baseline is None:
                self._music_baseline = self._extract_music_profile_fields()
            self._apply_music_profile_fields(profiles[song_key])
            self._active_song_profile_key = song_key
            logger.info("Loaded Music Sync profile for song: %s", song_key)
            return True
        if self._active_song_profile_key is not None and self._music_baseline is not None:
            self._apply_music_profile_fields(self._music_baseline)
            self._music_baseline = None
        self._active_song_profile_key = None
        return False

    def save_song_profile(
        self,
        song_key: str | None = None,
        artist: str | None = None,
        track: str | None = None,
    ) -> bool:
        cur_key, cur_artist, cur_track = self._current_song_info()
        eff_artist = cur_artist if artist is None else artist.strip()
        eff_track = cur_track if track is None else track.strip()
        eff_key = song_key.strip() if song_key else (
            normalize_song_key(eff_artist, eff_track) or cur_key
        )
        if not eff_key or not eff_track:
            return False
        payload = {
            "song_key": eff_key,
            "artist": eff_artist,
            "track": eff_track,
            **self._extract_music_profile_fields(),
        }
        validated = MusicSongProfile.model_validate(payload)
        dumped = validated.model_dump(mode="json")
        profiles: dict[str, dict[str, Any]] = self.music_cfg.setdefault("song_profiles", {})
        profiles[eff_key] = dumped
        self._active_song_profile_key = eff_key
        self._schedule_autosave(0.2)
        return True

    def load_song_profile(self, song_key: str) -> bool:
        profiles = self.music_cfg.get("song_profiles")
        if not isinstance(profiles, dict) or song_key not in profiles:
            return False
        if self._active_song_profile_key is None and self._music_baseline is None:
            self._music_baseline = self._extract_music_profile_fields()
        self._apply_music_profile_fields(profiles[song_key])
        self._active_song_profile_key = song_key
        self._schedule_autosave(0.2)
        return True

    def delete_song_profile(self, song_key: str) -> bool:
        profiles = self.music_cfg.get("song_profiles")
        if not isinstance(profiles, dict) or song_key not in profiles:
            return False
        profiles.pop(song_key, None)
        if self._active_song_profile_key == song_key:
            if self._music_baseline is not None:
                self._apply_music_profile_fields(self._music_baseline)
                self._music_baseline = None
            else:
                self._music_settings_rev += 1
            self._active_song_profile_key = None
        self._schedule_autosave(0.2)
        return True

    def update_music_settings(self, patch: dict[str, Any]) -> None:
        only_no_effects = set(patch.keys()) == {"no_effects"}
        if not only_no_effects:
            self._capture_baseline_before_song_edit()
        m = self.music_cfg
        for k in ("capture_system_audio", "strobe_enabled", "no_effects"):
            if k in patch:
                m[k] = bool(patch[k])
        if "palette" in patch:
            m["palette"] = patch["palette"]
        for k in ("sensitivity", "strobe_threshold", "contrast_amount", "peak_white_boost"):
            if k in patch:
                m[k] = float(patch[k])
        for k in ("color_change_beats", "strobe_cooldown_ms", "strobe_duration_ms"):
            if k in patch:
                m[k] = int(patch[k])
        if patch.get("palette") == "cover_art":
            self._schedule_coro(self.refresh_cover_art())
        self.music_engine.invalidate_light()
        if not only_no_effects:
            self._record_active_song_profile_if_playing()
        self._schedule_autosave()

    def update_music_light(self, light_id: str, patch: dict[str, Any]) -> None:
        self._capture_baseline_before_song_edit()
        lights_dict: dict[str, dict[str, Any]] = self.music_cfg.setdefault("lights", {})
        lcfg = lights_dict.setdefault(light_id, {})
        for k, v in patch.items():
            if k in ("min_brightness", "max_brightness"):
                lcfg[k] = int(v)
            elif k in ("attack", "release", "max_hz"):
                lcfg[k] = float(v)
            elif k in ("lock_brightness", "disable_transition", "on_off_fx"):
                lcfg[k] = bool(v)
            elif k == "role":
                lcfg[k] = str(v)
            elif k == "custom_color":
                if v is None or v == "":
                    lcfg["custom_color"] = None
                else:
                    lcfg["custom_color"] = list(parse_color_input(v))
        self.music_engine.invalidate_light(light_id)
        self._record_active_song_profile_if_playing()
        self._schedule_autosave()

    def save_custom_music_palette(self, data: dict[str, Any], activate: bool = True) -> None:
        if activate:
            self._capture_baseline_before_song_edit()
        raw = dict(data)
        if not raw.get("id"):
            raw["id"] = f"custom_{secrets.token_hex(4)}"
        if isinstance(raw.get("colors"), list):
            raw["colors"] = [list(parse_color_input(c)) for c in raw["colors"]]
        if isinstance(raw.get("light_colors"), dict):
            raw["light_colors"] = {
                str(k): list(parse_color_input(v))
                for k, v in raw["light_colors"].items()
                if v not in (None, "")
            }
        validated = CustomMusicPalette.model_validate(raw)
        dumped = {
            "id": validated.id,
            "name": validated.name,
            "colors": [list(c) for c in validated.colors],
            "light_colors": {k: list(v) for k, v in validated.light_colors.items()},
        }
        palettes: list[dict[str, Any]] = self.music_cfg.setdefault("custom_palettes", [])
        for idx, existing in enumerate(palettes):
            if isinstance(existing, dict) and existing.get("id") == dumped["id"]:
                palettes[idx] = dumped
                break
        else:
            palettes.append(dumped)
        if activate:
            self.music_cfg["palette"] = dumped["id"]
            self._record_active_song_profile_if_playing()
        self.music_engine.invalidate_light()
        self._schedule_autosave(0.2)

    def delete_custom_music_palette(self, palette_id: str) -> None:
        palettes: list[dict[str, Any]] = self.music_cfg.setdefault("custom_palettes", [])
        self.music_cfg["custom_palettes"] = [
            p for p in palettes if not (isinstance(p, dict) and p.get("id") == palette_id)
        ]
        if self.music_cfg.get("palette") == palette_id:
            self.music_cfg["palette"] = "pure_white"
        self.music_engine.invalidate_light()
        self._schedule_autosave(0.2)

    def save_music_rule(self, data: dict[str, Any]) -> None:
        self._capture_baseline_before_song_edit()
        raw = dict(data)
        if not raw.get("id"):
            raw["id"] = f"rule_{secrets.token_hex(4)}"
        if "color" in raw:
            raw["color"] = list(parse_color_input(raw["color"]))
        validated = MusicTriggerRule.model_validate(raw)
        dumped = validated.model_dump(mode="python")
        dumped["color"] = list(validated.color)
        rules: list[dict[str, Any]] = self.music_cfg.setdefault("rules", [])
        for idx, existing in enumerate(rules):
            if isinstance(existing, dict) and existing.get("id") == dumped["id"]:
                rules[idx] = dumped
                break
        else:
            rules.append(dumped)
        self.music_engine.invalidate_light()
        self._record_active_song_profile_if_playing()
        self._schedule_autosave(0.2)

    def delete_music_rule(self, rule_id: str) -> None:
        self._capture_baseline_before_song_edit()
        rules: list[dict[str, Any]] = self.music_cfg.setdefault("rules", [])
        self.music_cfg["rules"] = [
            r for r in rules if not (isinstance(r, dict) and r.get("id") == rule_id)
        ]
        self.music_engine.invalidate_light()
        self._record_active_song_profile_if_playing()
        self._schedule_autosave(0.2)

    def toggle_music_rule(self, rule_id: str, enabled: bool) -> None:
        self._capture_baseline_before_song_edit()
        rules: list[dict[str, Any]] = self.music_cfg.setdefault("rules", [])
        for rule in rules:
            if isinstance(rule, dict) and rule.get("id") == rule_id:
                rule["enabled"] = bool(enabled)
                break
        self.music_engine.invalidate_light()
        self._record_active_song_profile_if_playing()
        self._schedule_autosave(0.2)

    def apply_music_scene(self, scene_name: str) -> None:
        self._capture_baseline_before_song_edit()
        self.music_engine.apply_scene(scene_name)
        self._music_settings_rev += 1
        self._record_active_song_profile_if_playing()
        self._schedule_autosave(0.2)

    def set_music_live_fx(self, fx: str, value: Any = None) -> None:
        if fx == "hold_strobe":
            self.music_engine.live_hold_strobe = bool(value)
        elif fx == "blackout":
            self.music_engine.live_blackout = not self.music_engine.live_blackout
        elif fx == "next_color":
            self.music_engine.trigger_next_color()

    async def refresh_cover_art(self) -> list[tuple[int, int, int]] | None:
        palette = await self.cover_art.poll_if_due(force=True)
        if palette:
            self.music_engine.set_dynamic_palette(palette)
        self._sync_song_profile_for_current_track()
        return palette

    async def media_control(self, cmd: str, position_sec: float | None = None) -> bool:
        ok = await self.cover_art.media_command(cmd, position_sec=position_sec)
        if ok:
            if self.cover_art.palette:
                self.music_engine.set_dynamic_palette(self.cover_art.palette)
            self._sync_song_profile_for_current_track()
        return ok

    def get_cover_artwork(self) -> tuple[bytes, str] | None:
        if not self.cover_art.artwork_bytes:
            return None
        return self.cover_art.artwork_bytes, self.cover_art.artwork_mime

    def update_scene_settings(self, patch: dict[str, Any]) -> None:
        sc = self.app_cfg.scenes
        raw_scene = patch.get("active_scene")
        if isinstance(raw_scene, str) and raw_scene in VALID_SCENES:
            sc.active_scene = raw_scene
        if "speed" in patch and patch["speed"] is not None:
            sc.speed = round(max(0.2, min(3.0, float(patch["speed"]))), 2)
        if "brightness" in patch and patch["brightness"] is not None:
            sc.brightness = max(15, min(255, int(patch["brightness"])))
        if "saturation" in patch and patch["saturation"] is not None:
            sc.saturation = round(max(0.4, min(1.5, float(patch["saturation"]))), 2)
        self.scene_engine.update_config(sc, self.app_cfg.color)
        self._schedule_autosave()
        self.scene_engine.invalidate_light()

    def trigger_flash(
        self,
        color: Any,
        pattern: str = "pulse",
        duration_ms: int = 1400,
        brightness: int = 230,
        light_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        rgb = parse_color_input(color)
        pat: FlashPattern = pattern if pattern in VALID_PATTERNS else "pulse"
        self.alert_overlay.trigger(
            rgb=rgb,
            pattern=pat,
            duration_ms=duration_ms,
            brightness=brightness,
            light_ids=light_ids,
        )
        self._last_alert_sent.clear()
        return {
            "ok": True,
            "rgb": list(rgb),
            "pattern": pat,
            "duration_ms": duration_ms,
            "brightness": brightness,
            "lamps": light_ids,
        }

    def pomodoro_action(
        self,
        action: str,
        work_min: int | None = None,
        break_min: int | None = None,
    ) -> None:
        if work_min is not None or break_min is not None:
            self.pomodoro.configure(work_min=work_min, break_min=break_min)
        if action == "start":
            self.pomodoro.start()
        elif action == "pause":
            self.pomodoro.pause()
        elif action == "reset":
            self.pomodoro.reset()

    async def identify_light(self, light_id: str) -> bool:
        light = self._find_light(light_id)
        if light is None:
            return False
        if light.transport == "ha" and light.entity_id and self.ha.connected:
            return await self.ha.identify_light(
                light.entity_id, capability=light.color_capability
            )
        self.trigger_flash(
            (255, 255, 255),
            pattern="double_blink",
            duration_ms=1100,
            brightness=255,
            light_ids=[light.id],
        )
        return True

    async def manual_control_light(
        self,
        light_id: str,
        *,
        on: bool | None = None,
        rgb: Any = None,
        brightness: int | None = None,
        kelvin: int | None = None,
        immediate: bool = True,
    ) -> bool:
        light = self._find_light(light_id)
        if light is None:
            return False
        now_mono = time.monotonic()
        cur = self.light_states.get(light_id, ZoneState())
        optimistic_active = now_mono < self._manual_optimistic_until.get(light_id, 0.0)
        ha_st = self.ha.get_entity_state(light.entity_id) if light.transport == "ha" else None
        ha_is_on = bool(ha_st and ha_st.get("available") and ha_st.get("is_on"))
        ha_rgb: tuple[int, int, int] = (0, 0, 0)
        ha_bri = 0
        ha_ct_k: int | None = None
        if ha_is_on and ha_st is not None:
            raw_rgb = ha_st.get("rgb")
            if isinstance(raw_rgb, (list, tuple)) and len(raw_rgb) >= 3:
                ha_rgb = (
                    max(0, min(255, int(raw_rgb[0]))),
                    max(0, min(255, int(raw_rgb[1]))),
                    max(0, min(255, int(raw_rgb[2]))),
                )
            ha_bri = max(0, min(255, int(ha_st.get("brightness", 0))))
            raw_k = ha_st.get("color_temp_kelvin")
            if ha_st.get("color_mode") == "color_temp" and isinstance(raw_k, (int, float)):
                ha_ct_k = int(round(float(raw_k)))

        kelvin_val: int | None = None
        if kelvin is not None:
            kelvin_val = max(int(light.min_kelvin), min(int(light.max_kelvin), int(kelvin)))
            ur, ug, ub = kelvin_to_srgb_unit(float(kelvin_val))
            rgb_val = (
                max(0, min(255, int(round(ur * 255.0)))),
                max(0, min(255, int(round(ug * 255.0)))),
                max(0, min(255, int(round(ub * 255.0)))),
            )
        elif rgb is not None:
            rgb_val = parse_color_input(rgb)
        else:
            if optimistic_active and any(cur.rgb):
                rgb_val = cur.rgb
            elif any(ha_rgb):
                rgb_val = ha_rgb
                if ha_ct_k is not None:
                    kelvin_val = ha_ct_k
            elif any(cur.rgb):
                rgb_val = cur.rgb
            else:
                rgb_val = (255, 236, 214)

        if on is False:
            bri_val = 0
            turn_off = True
        elif brightness is not None:
            bri_val = max(0, min(255, int(brightness)))
            turn_off = bri_val <= 0
        else:
            if optimistic_active and cur.brightness > 0:
                bri_val = cur.brightness
            elif ha_bri > 0:
                bri_val = ha_bri
            elif cur.brightness > 0:
                bri_val = cur.brightness
            else:
                bri_val = 190
            turn_off = False

        self.light_states[light_id] = ZoneState(rgb=rgb_val, brightness=bri_val, is_black=turn_off)
        self._sync_monitor_preview_states()

        is_plain_power_on = (
            on is True and rgb is None and brightness is None and kelvin is None
        )
        if (
            self.enabled
            and light.enabled
            and self.app_cfg.home_assistant.manual_override_enabled
        ):
            if is_plain_power_on:
                self._manual_overrides.pop(light_id, None)
                self._invalidate_all_outputs(light_id)
            else:
                timeout = max(60.0, float(self.app_cfg.home_assistant.manual_override_timeout_sec))
                self._manual_overrides[light_id] = now_mono + timeout

        self._manual_optimistic_until[light_id] = now_mono + 1.2
        async with self._light_io_lock:
            await self._send_fixture(
                light,
                rgb_val,
                bri_val,
                transition=0.25 if immediate else 0.12,
                turn_off=turn_off,
                color_temp_kelvin=kelvin_val if not turn_off else None,
                immediate=immediate,
            )
        return True

    async def manual_all_lights_power(self, on: bool) -> None:
        if not on:
            was_enabled = self.enabled
            if self.enabled:
                self.enabled = False
                self.app_cfg.autostart = False
                self.test_mode = None
                self._last_test_sig = None
                self._has_snapshot = False
                if self.audio_capture.running:
                    await self.audio_capture.stop()
                self._schedule_autosave(0.2)
            self.clear_manual_override()
            if was_enabled:
                await self.ha.set_sync_switch(False)
        tasks = [self.manual_control_light(lt.id, on=bool(on)) for lt in self.app_cfg.lights]
        if tasks:
            await asyncio.gather(*tasks)

    async def manual_apply_mood(self, mood: str) -> None:
        neon_palette = [
            (203, 60, 255),
            (0, 194, 255),
            (255, 35, 130),
            (95, 75, 255),
            (0, 230, 180),
        ]
        tasks: list[Awaitable[bool]] = []
        for idx, lt in enumerate(self.app_cfg.lights):
            if mood == "warm_relax":
                tasks.append(self.manual_control_light(lt.id, on=True, kelvin=2700, brightness=145))
            elif mood == "work_neutral":
                tasks.append(self.manual_control_light(lt.id, on=True, kelvin=4200, brightness=205))
            elif mood == "studio_d65":
                tasks.append(self.manual_control_light(lt.id, on=True, kelvin=6500, brightness=235))
            elif mood == "neon_chill":
                col = neon_palette[idx % len(neon_palette)]
                tasks.append(self.manual_control_light(lt.id, on=True, rgb=col, brightness=190))
        if tasks:
            await asyncio.gather(*tasks)

    def _make_unique_light_id(self, entity_id: str) -> str:
        raw = entity_id.split(".", 1)[-1]
        base = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in raw).strip("_")
        if not base:
            base = "ha_light"
        existing = {lt.id for lt in self.app_cfg.lights}
        if base not in existing:
            return base
        idx = 2
        while f"{base}_{idx}" in existing:
            idx += 1
        return f"{base}_{idx}"

    async def discover_ha_lights(self) -> dict[str, Any]:
        if not self.ha.connected:
            return {"connected": False, "lights": []}
        discovered = await self.ha.discover_lights()
        existing_entities = {
            lt.entity_id for lt in self.app_cfg.lights if lt.transport == "ha" and lt.entity_id
        }
        enriched: list[dict[str, Any]] = []
        for item in discovered:
            eid = str(item.get("entity_id") or "")
            enriched.append({**item, "already_imported": eid in existing_entities})
        return {"connected": True, "lights": enriched}

    async def import_ha_lights(self, items: Sequence[Any]) -> list[dict[str, Any]]:
        if not items:
            return []
        existing_entities = {
            lt.entity_id for lt in self.app_cfg.lights if lt.transport == "ha" and lt.entity_id
        }
        discovered_by_id: dict[str, dict[str, Any]] = {}
        if self.ha.connected:
            with contextlib.suppress(Exception):
                for entry in await self.ha.discover_lights():
                    eid = str(entry.get("entity_id") or "")
                    if eid:
                        discovered_by_id[eid] = entry

        added: list[dict[str, Any]] = []
        layout = self.app_cfg.room_layout
        for raw_item in items:
            if isinstance(raw_item, str):
                entity_id = raw_item.strip()
                item_dict: dict[str, Any] = {}
            elif isinstance(raw_item, dict):
                entity_id = str(raw_item.get("entity_id") or "").strip()
                item_dict = raw_item
            else:
                continue

            if not entity_id.startswith("light.") or entity_id in existing_entities:
                continue

            meta = discovered_by_id.get(entity_id, {})
            friendly = str(item_dict.get("name") or meta.get("name") or entity_id).strip()
            raw_role = str(item_dict.get("role") or "ambient").strip().lower()
            role: Literal["monitor", "ambient"] = (
                "monitor" if raw_role == "monitor" else "ambient"
            )
            raw_cap = str(
                item_dict.get("color_capability") or meta.get("color_capability") or "rgb"
            )
            cap: ColorCapability = (
                raw_cap  # type: ignore[assignment]
                if raw_cap in ("rgb", "color_temp", "brightness", "onoff")
                else "rgb"
            )
            min_k_raw = item_dict.get("min_kelvin", meta.get("min_kelvin", 2000))
            max_k_raw = item_dict.get("max_kelvin", meta.get("max_kelvin", 6500))
            min_k = max(1500, min(6500, int(min_k_raw)))
            max_k = max(min_k, min(9000, int(max_k_raw)))

            new_id = self._make_unique_light_id(entity_id)
            offset_idx = len(self.app_cfg.lights)
            x_cm = round(
                min(layout.width_cm - 25.0, max(25.0, 70.0 + (offset_idx % 5) * 60.0)), 1
            )
            y_cm = round(
                min(layout.height_cm - 25.0, max(25.0, 95.0 + (offset_idx // 5) * 45.0)), 1
            )

            fixture = LightFixtureConfig(
                id=new_id,
                name=friendly[:64],
                entity_id=entity_id,
                transport="ha",
                role=role,
                role_label="Screen" if role == "monitor" else "Room",
                enabled=True,
                x_cm=x_cm,
                y_cm=y_cm,
                height_z=0.55,
                spatial_auto=True,
                brightness_scale=1.0 if role == "monitor" else 0.70,
                smoothing_scale=1.0 if role == "monitor" else 0.50,
                min_interval=0.0 if role == "monitor" else 0.20,
                transition_mult=1.0 if role == "monitor" else 1.5,
                extraction_mode="average" if role == "monitor" else "accent",
                color_capability=cap,
                min_kelvin=min_k,
                max_kelvin=max_k,
            )
            self.app_cfg.lights.append(fixture)
            existing_entities.add(entity_id)
            self.light_states[new_id] = ZoneState()
            default_ml = MusicLightConfig()
            self.app_cfg.music.lights[new_id] = default_ml
            self.music_cfg.setdefault("lights", {})[new_id] = default_ml.model_dump(mode="python")
            added.append({"id": new_id, "entity_id": entity_id, "name": fixture.name})

        if not added:
            return []

        apply_spatial_layout(
            self.app_cfg.lights,
            self.app_cfg.room_layout,
            monitor_zone_width=self.app_cfg.color.zone_width,
        )
        managed = [
            lt.entity_id for lt in self.app_cfg.lights if lt.transport == "ha" and lt.entity_id
        ]
        await self.ha.set_managed_lights(managed)
        self._music_settings_rev += 1
        self._sync_monitor_preview_states()
        self._invalidate_all_outputs()
        self._schedule_autosave(0.1)
        return added

    async def delete_light(self, light_id: str) -> bool:
        target = self._find_light(light_id)
        if target is None:
            return False
        self.app_cfg.lights = [lt for lt in self.app_cfg.lights if lt.id != light_id]
        self.light_states.pop(light_id, None)
        self._manual_overrides.pop(light_id, None)
        self._manual_optimistic_until.pop(light_id, None)
        self._last_bias_sent.pop(light_id, None)
        self._last_accent_sent.pop(light_id, None)
        self._last_alert_sent.pop(light_id, None)
        self.app_cfg.music.lights.pop(light_id, None)
        ml_map = self.music_cfg.get("lights")
        if isinstance(ml_map, dict):
            ml_map.pop(light_id, None)
        managed = [
            lt.entity_id for lt in self.app_cfg.lights if lt.transport == "ha" and lt.entity_id
        ]
        await self.ha.set_managed_lights(managed)
        self._music_settings_rev += 1
        self._sync_monitor_preview_states()
        self._invalidate_all_outputs()
        self._schedule_autosave(0.1)
        return True

    def toggle_accent_freeze_current(self) -> None:
        if self.accent_settings.frozen_rgb is not None:
            self.set_accent_freeze(None)
        else:
            pri = self.accent_engine.telemetry.get("primary_rgb")
            if isinstance(pri, list) and len(pri) == 3:
                self.set_accent_freeze([int(pri[0]), int(pri[1]), int(pri[2])])

    def _schedule_coro(self, coro: Any) -> None:
        if self.loop is not None and self.loop.is_running():
            try:
                running_loop = asyncio.get_running_loop()
            except RuntimeError:
                running_loop = None
            if running_loop is self.loop:
                self.loop.create_task(coro)
            else:
                asyncio.run_coroutine_threadsafe(coro, self.loop)
        else:
            coro.close()

    def _masked_token_hint(self) -> str:
        tok = self.ha.token.strip()
        if not tok:
            return ""
        if len(tok) >= 8:
            return f"••••{tok[-4:]}"
        return "••••"

    async def update_app_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        ha_cfg = self.app_cfg.home_assistant
        nc_cfg = self.app_cfg.color.night_cap
        ui_cfg = self.app_cfg.webui

        new_url: str | None = None
        new_token: str | None = None
        helpers_updated = False
        force_reconnect = bool(patch.get("reconnect_ha", False))
        restart_required = False

        if "ha_url" in patch and isinstance(patch["ha_url"], str):
            raw_url = patch["ha_url"].strip()
            if raw_url:
                if not raw_url.startswith(("http://", "https://", "ws://", "wss://")):
                    raw_url = "http://" + raw_url
                ha_cfg.url = raw_url
                new_url = raw_url

        if patch.get("clear_ha_token") is True:
            save_ha_token("", self.env_path)
            new_token = ""
        elif "ha_token" in patch and isinstance(patch["ha_token"], str):
            raw_tok = patch["ha_token"].strip()
            if raw_tok:
                save_ha_token(raw_tok, self.env_path)
                new_token = raw_tok

        for patch_key, attr in (
            ("ha_sync_switch", "sync_switch"),
            ("ha_mode_select", "mode_select"),
            ("ha_preset_select", "preset_select"),
        ):
            if patch_key in patch:
                val = str(patch[patch_key] or "").strip() or None
                setattr(ha_cfg, attr, val)
                helpers_updated = True

        if "ha_transition" in patch and patch["ha_transition"] is not None:
            ha_cfg.transition = round(max(0.0, min(5.0, float(patch["ha_transition"]))), 2)
        if "restore_on_stop" in patch:
            ha_cfg.restore_on_stop = bool(patch["restore_on_stop"])
        if "manual_override_enabled" in patch:
            ha_cfg.manual_override_enabled = bool(patch["manual_override_enabled"])
            if not ha_cfg.manual_override_enabled:
                self._manual_overrides.clear()
        if (
            "manual_override_timeout_sec" in patch
            and patch["manual_override_timeout_sec"] is not None
        ):
            ha_cfg.manual_override_timeout_sec = round(
                max(0.0, min(86400.0, float(patch["manual_override_timeout_sec"]))), 1
            )

        if "autostart" in patch:
            self.app_cfg.autostart = bool(patch["autostart"])
        if "hotkeys_enabled" in patch:
            self.app_cfg.hotkeys.enabled = bool(patch["hotkeys_enabled"])

        nc_changed = False
        if "night_cap_enabled" in patch:
            nc_cfg.enabled = bool(patch["night_cap_enabled"])
            nc_changed = True
        if "night_cap_start_hour" in patch and patch["night_cap_start_hour"] is not None:
            nc_cfg.start_hour = max(0, min(23, int(patch["night_cap_start_hour"])))
            nc_changed = True
        if "night_cap_end_hour" in patch and patch["night_cap_end_hour"] is not None:
            nc_cfg.end_hour = max(0, min(23, int(patch["night_cap_end_hour"])))
            nc_changed = True
        if "night_cap_max_brightness" in patch and patch["night_cap_max_brightness"] is not None:
            nc_cfg.max_brightness = max(10, min(255, int(patch["night_cap_max_brightness"])))
            nc_changed = True
        if nc_changed:
            self.color_engine.update_config(self.app_cfg.color)

        if "webui_host" in patch and isinstance(patch["webui_host"], str):
            clean_host = patch["webui_host"].strip()
            if clean_host and clean_host != ui_cfg.host:
                ui_cfg.host = clean_host
                restart_required = True
        if "webui_port" in patch and patch["webui_port"] is not None:
            clean_port = max(1024, min(65535, int(patch["webui_port"])))
            if clean_port != ui_cfg.port:
                ui_cfg.port = clean_port
                restart_required = True
        if "webui_language" in patch and isinstance(patch["webui_language"], str):
            clean_lang = patch["webui_language"].strip().lower()
            if clean_lang in ("en", "pl"):
                ui_cfg.language = "pl" if clean_lang == "pl" else "en"
        if "webui_theme" in patch and isinstance(patch["webui_theme"], str):
            clean_theme = patch["webui_theme"].strip().lower()
            if clean_theme in ("glass", "minimalist"):
                ui_cfg.theme = "minimalist" if clean_theme == "minimalist" else "glass"
        if "webui_accent" in patch and isinstance(patch["webui_accent"], str):
            clean_accent = patch["webui_accent"].strip()
            if (
                len(clean_accent) == 7
                and clean_accent.startswith("#")
                and all(ch in "0123456789abcdefABCDEF" for ch in clean_accent[1:])
            ):
                ui_cfg.accent_color = clean_accent.upper()

        if patch.get("clear_google_maps_api_key") is True:
            save_env_var("GOOGLE_MAPS_API_KEY", "", self.env_path)
        elif "google_maps_api_key" in patch and isinstance(patch["google_maps_api_key"], str):
            clean_gmaps = patch["google_maps_api_key"].strip()
            if clean_gmaps:
                save_env_var("GOOGLE_MAPS_API_KEY", clean_gmaps, self.env_path)

        if "spotify_client_id" in patch and isinstance(patch["spotify_client_id"], str):
            clean_cid = patch["spotify_client_id"].strip()
            if clean_cid:
                save_env_var("SPOTIFY_CLIENT_ID", clean_cid, self.env_path)
                self.spotify_api.update_credentials(client_id=clean_cid)
        if "spotify_client_secret" in patch and isinstance(patch["spotify_client_secret"], str):
            clean_sec = patch["spotify_client_secret"].strip()
            if clean_sec:
                save_env_var("SPOTIFY_CLIENT_SECRET", clean_sec, self.env_path)
                self.spotify_api.update_credentials(client_secret=clean_sec)
        if patch.get("spotify_disconnect"):
            save_env_var("SPOTIFY_REFRESH_TOKEN", "", self.env_path)
            self.spotify_api.disconnect()
        if patch.get("spotify_clear_credentials"):
            save_env_var("SPOTIFY_CLIENT_ID", "", self.env_path)
            save_env_var("SPOTIFY_CLIENT_SECRET", "", self.env_path)
            save_env_var("SPOTIFY_REFRESH_TOKEN", "", self.env_path)
            self.spotify_api.update_credentials(client_id="", client_secret="", refresh_token="")

        if (
            new_url is not None
            or new_token is not None
            or helpers_updated
            or force_reconnect
        ):
            await self.ha.reconfigure(
                url=new_url,
                token=new_token,
                sync_switch=ha_cfg.sync_switch,
                mode_select=ha_cfg.mode_select,
                preset_select=ha_cfg.preset_select,
                update_helpers=helpers_updated,
                force_reconnect=force_reconnect,
            )

        self._schedule_autosave(0.1)
        return {
            "ok": True,
            "restart_required": restart_required,
            "ha_token_configured": bool(self.ha.token),
        }

    def spotify_redirect_uri(self) -> str:
        return f"http://127.0.0.1:{int(self.app_cfg.webui.port)}/api/spotify/callback"

    def spotify_begin_oauth(self) -> str:
        if not self.spotify_api.configured:
            raise ValueError("Spotify Client ID and Client Secret are required first.")
        now = time.monotonic()
        self._spotify_oauth_states = {
            st: ts for st, ts in self._spotify_oauth_states.items() if (now - ts) < 600.0
        }
        state = secrets.token_urlsafe(24)
        self._spotify_oauth_states[state] = now
        return self.spotify_api.build_authorize_url(self.spotify_redirect_uri(), state)

    async def spotify_finish_oauth(self, code: str, state: str) -> None:
        ts = self._spotify_oauth_states.pop(state, None)
        if ts is None or (time.monotonic() - ts) > 600.0:
            raise ValueError("Invalid or expired Spotify OAuth state.")
        await self.spotify_api.exchange_code(code, self.spotify_redirect_uri())
        await self.cover_art.poll_if_due(force=True)

    async def spotify_control(self, action: str, value: Any = None) -> bool:
        if action == "disconnect":
            save_env_var("SPOTIFY_REFRESH_TOKEN", "", self.env_path)
            self.spotify_api.disconnect()
            return True
        if not self.spotify_api.connected:
            return False
        if action == "volume" and value is not None:
            return await self.spotify_api.set_volume(int(value))
        if action == "shuffle":
            cur = bool((self.spotify_api.playback or {}).get("shuffle", False))
            target = (not cur) if value is None else bool(value)
            return await self.spotify_api.set_shuffle(target)
        if action == "repeat":
            modes = ("off", "context", "track")
            cur_mode = str((self.spotify_api.playback or {}).get("repeat") or "off")
            next_mode = (
                str(value)
                if isinstance(value, str) and value in modes
                else modes[(modes.index(cur_mode) + 1) % len(modes) if cur_mode in modes else 0]
            )
            return await self.spotify_api.set_repeat(next_mode)
        if action == "like":
            tid = str((self.spotify_api.playback or {}).get("track_id") or "")
            if not tid:
                return False
            target_like = (not bool(self.spotify_api.is_liked)) if value is None else bool(value)
            return await self.spotify_api.set_liked(tid, target_like)
        if action == "transfer_device" and isinstance(value, str) and value:
            ok = await self.spotify_api.transfer_playback(value)
            if ok:
                await self.cover_art.poll_if_due(force=True)
            return ok
        return False

    def update_settings(self, settings: dict[str, Any]) -> None:
        if "fps" in settings:
            new_fps = max(0.5, min(60.0, float(settings["fps"])))
            self.app_cfg.capture.fps = new_fps
            self._schedule_coro(self.capture.set_fps(new_fps))
        if "restore_on_stop" in settings:
            self.app_cfg.home_assistant.restore_on_stop = bool(settings["restore_on_stop"])
        if "cinema_hybrid_boost" in settings and settings["cinema_hybrid_boost"] is not None:
            self.app_cfg.audio.cinema_hybrid_boost = max(
                0.0, min(1.5, float(settings["cinema_hybrid_boost"]))
            )
            self.audio_analyzer.update_config(self.app_cfg.audio)
            self._schedule_coro(self.capture.set_audio_capture(self._wants_cinema_hybrid_audio()))

        c = self.app_cfg.color
        if "smoothing_mode" in settings and settings["smoothing_mode"] in ("ema", "inertia"):
            c.smoothing_mode = settings["smoothing_mode"]
        if "luma_mode" in settings and settings["luma_mode"] in ("mean", "accent_peak"):
            c.luma_mode = settings["luma_mode"]
        if (
            "monitor_extraction_mode" in settings
            and settings["monitor_extraction_mode"] in ("average", "accent")
        ):
            ext_mode = settings["monitor_extraction_mode"]
            for mon_l in self._monitor_lights():
                if mon_l is not None:
                    mon_l.extraction_mode = ext_mode

        for key in (
            "auto_crop_black_bars",
            "smoothing",
            "saturation_boost",
            "gamma",
            "brightness_gamma",
            "shadow_neutral_threshold",
            "low_bri_red_cut",
            "zone_width",
            "min_non_black_ratio",
            "accent_luma_percentile",
            "deadband",
            "min_brightness",
            "max_brightness",
            "gain_r",
            "gain_g",
            "gain_b",
        ):
            if key in settings and settings[key] is not None and hasattr(c, key):
                val = settings[key]
                if key == "auto_crop_black_bars":
                    setattr(c, key, bool(val))
                elif key in ("deadband", "min_brightness", "max_brightness"):
                    setattr(c, key, int(val))
                else:
                    setattr(c, key, float(val))

        if c.min_brightness > c.max_brightness:
            c.min_brightness = c.max_brightness

        if "zone_width" in settings:
            zw = max(0.05, min(0.50, float(c.zone_width)))
            c.zone_width = zw
            apply_spatial_layout(
                self.app_cfg.lights, self.app_cfg.room_layout, monitor_zone_width=zw
            )
            left_l, right_l = self._monitor_lights()
            if left_l is not None and not left_l.spatial_auto:
                _, y1, _, y2 = left_l.zone
                left_l.zone = (0.0, y1, round(zw, 3), y2)
            if right_l is not None and not right_l.spatial_auto:
                _, y1, _, y2 = right_l.zone
                right_l.zone = (round(1.0 - zw, 3), y1, 1.0, y2)

        b = self.app_cfg.bias
        if "bias_adaptive" in settings:
            b.adaptive = bool(settings["bias_adaptive"])
            self._last_bias_sent.clear()
        if "bias_use_native_kelvin" in settings:
            b.use_native_kelvin = bool(settings["bias_use_native_kelvin"])
            self._last_bias_sent.clear()
        if "bias_kelvin" in settings:
            b.kelvin = int(settings["bias_kelvin"])
            self._last_bias_sent.clear()
        if "bias_brightness" in settings:
            b.brightness = int(settings["bias_brightness"])
            self._last_bias_sent.clear()

        self.color_engine.update_config(c)
        self.scene_engine.update_config(self.app_cfg.scenes, c)
        self.music_engine.color_cfg.update(c.model_dump())

        if any(
            k in settings
            for k in (
                "gain_r",
                "gain_g",
                "gain_b",
                "low_bri_red_cut",
                "brightness_gamma",
                "shadow_neutral_threshold",
                "zone_width",
            )
        ):
            self._invalidate_all_outputs()
        self._schedule_autosave()

    def apply_preset(self, name: str) -> None:
        if name not in self.app_cfg.presets:
            return
        self.current_preset = name
        self.app_cfg.current_preset = name
        preset = self.app_cfg.presets[name]
        self.update_settings(preset.model_dump())
        if self.app_cfg.home_assistant.preset_select:
            self._schedule_coro(
                self.ha.set_select_option(self.app_cfg.home_assistant.preset_select, name)
            )
        self._schedule_autosave(0.2)

    def update_accent_settings(self, patch: dict[str, Any]) -> None:
        self.accent_settings.update(patch or {})
        self._last_accent_sent.clear()
        self._schedule_autosave()

    def set_accent_freeze(self, rgb: list[int] | None) -> None:
        self.accent_settings.update({"frozen_rgb": rgb})
        self._last_accent_sent.clear()
        self._schedule_autosave(0.2)

    def save_config(self) -> None:
        if self._autosave_handle is not None:
            self._autosave_handle.cancel()
            self._autosave_handle = None
        self.app_cfg.music = MusicConfig.model_validate(self.music_cfg)
        self.app_cfg.accent = self.accent_settings.to_config()
        atomic_save_config(self.config_path, self.app_cfg)

    def _fixture_telemetry(
        self,
        lt: LightFixtureConfig,
        ha_tel: dict[str, dict[str, float | int]],
        udp_tel: dict[str, dict[str, float | int]],
    ) -> dict[str, float | int]:
        default_tel: dict[str, float | int] = {
            "latency_ms": 0.0,
            "sent_count": 0,
            "dropped_count": 0,
        }
        if lt.transport == "ha":
            return ha_tel.get(lt.entity_id, default_tel)
        return udp_tel.get(lt.id, default_tel)

    async def toggle_ha_automation(self, entity_id: str, enabled: bool) -> bool:
        ok = await self.ha.set_automation_enabled(entity_id, enabled)
        if ok:
            await self.ha.refresh_tracking_states()
        return ok

    async def trigger_ha_automation(self, entity_id: str) -> bool:
        ok = await self.ha.trigger_automation(entity_id)
        if ok:
            await self.ha.refresh_tracking_states()
        return ok

    def sync_all_lights_timing(self) -> None:
        for lt in self.app_cfg.lights:
            lt.smoothing_scale = 1.0
            lt.transition_mult = 1.0
            lt.min_interval = 0.0 if lt.role == "monitor" else 0.05
        self._invalidate_all_outputs()
        self._schedule_autosave(0.2)

    async def refresh_ha_tracking(self) -> None:
        await self.ha.refresh_tracking_states()

    def get_snapshot(self) -> dict[str, Any]:
        c = self.app_cfg.color
        b = self.app_cfg.bias
        left_l, right_l = self._monitor_lights()
        now_mono = time.monotonic()
        ha_tel = self.ha.get_telemetry()
        udp_tel = self.udp.get_telemetry()

        all_lights_snap: list[dict[str, Any]] = []
        rooms_snap: list[dict[str, Any]] = []
        mon_ids = {lt.id for lt in (left_l, right_l) if lt is not None}
        snap_by_id: dict[str, dict[str, Any]] = {}
        online_count = 0
        offline_count = 0
        on_count = 0

        for lt in self.app_cfg.lights:
            st = self.light_states.get(lt.id, ZoneState())
            tel = self._fixture_telemetry(lt, ha_tel, udp_tel)
            avail = (
                self.ha.is_entity_available(lt.entity_id) if lt.transport == "ha" else True
            )
            overridden = self._is_overridden(lt.id, now_mono)
            ha_st = self.ha.get_entity_state(lt.entity_id) if lt.transport == "ha" else None

            if ha_st is not None:
                avail = bool(ha_st.get("available", avail))
                ha_is_on = bool(ha_st.get("is_on", False))
                optimistic_manual = now_mono < self._manual_optimistic_until.get(lt.id, 0.0)
                # Use real-time HA color/brightness whenever the fixture isn't actively
                # being streamed by sync (or when offline/overridden/off), except during
                # the brief optimistic window right after a manual command in #lights.
                actively_driven = (
                    self.enabled and bool(lt.enabled) and not overridden and avail
                )
                if not avail:
                    disp_rgb = [0, 0, 0]
                    disp_bri = 0
                    is_lit_now = False
                elif actively_driven or optimistic_manual:
                    disp_rgb = list(st.rgb)
                    disp_bri = int(st.brightness)
                    is_lit_now = disp_bri > 0
                else:
                    disp_rgb = list(ha_st.get("rgb", [0, 0, 0]))
                    disp_bri = int(ha_st.get("brightness", 0))
                    is_lit_now = ha_is_on
            else:
                disp_rgb = list(st.rgb)
                disp_bri = int(st.brightness)
                ha_is_on = disp_bri > 0
                is_lit_now = avail and disp_bri > 0

            if avail:
                online_count += 1
            else:
                offline_count += 1
            if is_lit_now:
                on_count += 1

            item: dict[str, Any] = {
                "id": lt.id,
                "name": lt.name,
                "entity_id": lt.entity_id or (lt.udp_host or lt.transport),
                "transport": lt.transport,
                "role": lt.role,
                "role_label": lt.role_label,
                "enabled": bool(lt.enabled),
                "available": avail,
                "is_on": is_lit_now,
                "ha_state": ha_st,
                "overridden": overridden,
                "x_cm": float(lt.x_cm),
                "y_cm": float(lt.y_cm),
                "height_z": float(lt.height_z),
                "spatial_auto": bool(lt.spatial_auto),
                "zone": [float(v) for v in lt.zone],
                "brightness_scale": float(lt.brightness_scale),
                "smoothing_scale": float(lt.smoothing_scale),
                "gain_r": lt.gain_r,
                "gain_g": lt.gain_g,
                "gain_b": lt.gain_b,
                "hs_no_brightness": bool(lt.hs_no_brightness),
                "rgb": disp_rgb,
                "brightness": disp_bri,
                "telemetry": tel,
            }
            all_lights_snap.append(item)
            snap_by_id[lt.id] = item
            if lt.id not in mon_ids:
                rooms_snap.append(item)

        active_overrides = [
            lid for lid in list(self._manual_overrides) if self._is_overridden(lid, now_mono)
        ]

        left_item = snap_by_id.get(left_l.id) if left_l else None
        right_item = snap_by_id.get(right_l.id) if right_l else None
        left_tel = (
            self._fixture_telemetry(left_l, ha_tel, udp_tel)
            if left_l
            else {"latency_ms": 0.0, "sent_count": 0, "dropped_count": 0}
        )
        right_tel = (
            self._fixture_telemetry(right_l, ha_tel, udp_tel)
            if right_l
            else {"latency_ms": 0.0, "sent_count": 0, "dropped_count": 0}
        )

        return {
            "app_version": self.app_build_id,
            "enabled": self.enabled,
            "sleeping": self.system_sleeping,
            "mode": self.mode,
            "current_preset": self.current_preset,
            "active_app_profile": self.active_app_profile,
            "auto_profile_enabled": bool(self.app_cfg.auto_profile_enabled),
            "app_rules": [r.model_dump(mode="python") for r in self.app_cfg.app_rules],
            "sun_elevation": self.sun_elevation,
            "manual_overrides": active_overrides,
            "test_mode": self.test_mode,
            "ha_connected": self.ha.connected,
            "actual_fps": self.actual_fps,
            "process_stats": self._sample_process_stats(),
            "capture_status": self.capture.status(),
            "bias_active_kelvin": self.bias_active_kelvin,
            "crop_pct": dict(self.color_engine.crop_pct),
            "room_layout": self.app_cfg.room_layout.model_dump(mode="python"),
            "lights_summary": {
                "total": len(all_lights_snap),
                "online": online_count,
                "offline": offline_count,
                "on": on_count,
                "off": max(0, online_count - on_count),
            },
            "lights": all_lights_snap,
            "left": {
                "id": left_l.id if left_l else "monitor_left",
                "entity_id": left_l.entity_id if left_l else "light.pokoj_ambientl",
                "enabled": bool(left_l.enabled) if left_l else False,
                "available": bool(left_item["available"]) if left_item else True,
                "is_on": bool(left_item["is_on"]) if left_item else False,
                "ha_state": left_item["ha_state"] if left_item else None,
                "overridden": self._is_overridden(left_l.id, now_mono) if left_l else False,
                "brightness_scale": float(left_l.brightness_scale) if left_l else 1.0,
                "gain_r": left_l.gain_r if left_l else None,
                "gain_g": left_l.gain_g if left_l else None,
                "gain_b": left_l.gain_b if left_l else None,
                "hs_no_brightness": bool(left_l.hs_no_brightness) if left_l else False,
                "rgb": list(left_item["rgb"]) if left_item else list(self.left_state.rgb),
                "brightness": (
                    int(left_item["brightness"]) if left_item else self.left_state.brightness
                ),
                "telemetry": left_tel,
            },
            "right": {
                "id": right_l.id if right_l else "monitor_right",
                "entity_id": right_l.entity_id if right_l else "light.pokoj_ambientr",
                "enabled": bool(right_l.enabled) if right_l else False,
                "available": bool(right_item["available"]) if right_item else True,
                "is_on": bool(right_item["is_on"]) if right_item else False,
                "ha_state": right_item["ha_state"] if right_item else None,
                "overridden": self._is_overridden(right_l.id, now_mono) if right_l else False,
                "brightness_scale": float(right_l.brightness_scale) if right_l else 1.0,
                "gain_r": right_l.gain_r if right_l else None,
                "gain_g": right_l.gain_g if right_l else None,
                "gain_b": right_l.gain_b if right_l else None,
                "hs_no_brightness": bool(right_l.hs_no_brightness) if right_l else False,
                "rgb": list(right_item["rgb"]) if right_item else list(self.right_state.rgb),
                "brightness": (
                    int(right_item["brightness"]) if right_item else self.right_state.brightness
                ),
                "telemetry": right_tel,
            },
            "room_lights": rooms_snap,
            "music_telemetry": self.music_engine.telemetry,
            "music_settings": self.music_cfg,
            "music_settings_rev": self._music_settings_rev,
            "active_song_profile": {
                "song_key": self._current_song_info()[0],
                "artist": self._current_song_info()[1],
                "track": self._current_song_info()[2],
                "has_profile": bool(
                    self._current_song_info()[0]
                    and self._current_song_info()[0]
                    in (self.music_cfg.get("song_profiles") or {})
                ),
                "is_loaded": bool(
                    self._active_song_profile_key
                    and self._active_song_profile_key == self._current_song_info()[0]
                ),
            },
            "music_palette_catalog": PALETTE_CATALOG,
            "music_trigger_sources": TRIGGER_SOURCES,
            "cover_art": self.cover_art.telemetry,
            "accent_telemetry": self.accent_engine.telemetry,
            "accent_settings": self.accent_settings.to_dict(),
            "scene_settings": self.scene_engine.telemetry(),
            "alert": self.alert_overlay.telemetry(now_mono=now_mono),
            "pomodoro": self.pomodoro.telemetry(now_mono=now_mono),
            "hotkeys": HOTKEY_LEGEND,
            "settings": {
                "fps": float(self.app_cfg.capture.fps),
                "smoothing": float(c.smoothing),
                "saturation_boost": float(c.saturation_boost),
                "brightness_gamma": float(c.brightness_gamma),
                "shadow_neutral_threshold": float(c.shadow_neutral_threshold),
                "low_bri_red_cut": float(c.low_bri_red_cut),
                "zone_width": float(c.zone_width),
                "deadband": int(c.deadband),
                "min_brightness": int(c.min_brightness),
                "max_brightness": int(c.max_brightness),
                "gain_r": float(c.gain_r),
                "gain_g": float(c.gain_g),
                "gain_b": float(c.gain_b),
                "auto_crop_black_bars": bool(c.auto_crop_black_bars),
                "restore_on_stop": bool(self.app_cfg.home_assistant.restore_on_stop),
                "cinema_hybrid_boost": float(self.app_cfg.audio.cinema_hybrid_boost),
                "bias_adaptive": bool(b.adaptive),
                "bias_kelvin": int(b.kelvin),
                "bias_brightness": int(b.brightness),
                "bias_use_native_kelvin": bool(b.use_native_kelvin),
            },
            "app_settings": {
                "ha_url": self.app_cfg.home_assistant.url,
                "ha_token_configured": bool(self.ha.token.strip()),
                "ha_token_hint": self._masked_token_hint(),
                "ha_sync_switch": self.app_cfg.home_assistant.sync_switch or "",
                "ha_mode_select": self.app_cfg.home_assistant.mode_select or "",
                "ha_preset_select": self.app_cfg.home_assistant.preset_select or "",
                "ha_transition": float(self.app_cfg.home_assistant.transition),
                "restore_on_stop": bool(self.app_cfg.home_assistant.restore_on_stop),
                "manual_override_enabled": bool(
                    self.app_cfg.home_assistant.manual_override_enabled
                ),
                "manual_override_timeout_sec": float(
                    self.app_cfg.home_assistant.manual_override_timeout_sec
                ),
                "autostart": bool(self.app_cfg.autostart),
                "hotkeys_enabled": bool(self.app_cfg.hotkeys.enabled),
                "night_cap_enabled": bool(self.app_cfg.color.night_cap.enabled),
                "night_cap_start_hour": int(self.app_cfg.color.night_cap.start_hour),
                "night_cap_end_hour": int(self.app_cfg.color.night_cap.end_hour),
                "night_cap_max_brightness": int(self.app_cfg.color.night_cap.max_brightness),
                "webui_host": self.app_cfg.webui.host,
                "webui_port": int(self.app_cfg.webui.port),
                "webui_language": str(self.app_cfg.webui.language or "en"),
                "webui_theme": str(self.app_cfg.webui.theme or "glass"),
                "webui_accent": str(self.app_cfg.webui.accent_color or "#D14BFF"),
                "google_maps_api_key": load_env_var("GOOGLE_MAPS_API_KEY", self.env_path),
                "spotify_redirect_uri": self.spotify_redirect_uri(),
            },
            "spotify_api": self.spotify_api.status(),
            "tracking": self.ha.get_tracking_snapshot(),
            "error": (
                self.last_error
                or (
                    self.audio_capture.last_error
                    if (
                        self.mode == "music"
                        and bool(self.music_cfg.get("capture_system_audio", True))
                    )
                    else None
                )
                or self.ha.last_error
            ),
        }

    def _compute_bias_for_light(self, light: LightFixtureConfig) -> tuple[ZoneState, int]:
        return self.color_engine.compute_bias_state(
            self.app_cfg.bias,
            brightness_scale=float(light.brightness_scale),
            gain_r=light.gain_r,
            gain_g=light.gain_g,
            gain_b=light.gain_b,
            sun_elevation=self.sun_elevation,
        )

    async def _run_alert_step(self) -> None:
        now_mono = time.monotonic()
        updates: list[tuple[LightFixtureConfig, tuple[int, int, int], int]] = []
        for light in self.app_cfg.lights:
            if not light.enabled:
                continue
            sample = self.alert_overlay.sample(light.id, now_mono=now_mono)
            if sample is None:
                continue
            rgb, bri = sample
            self.light_states[light.id] = ZoneState(rgb=rgb, brightness=bri, is_black=(bri <= 0))
            prev = self._last_alert_sent.get(light.id)
            if prev is None or abs(bri - prev[1]) >= 8 or rgb != prev[0]:
                updates.append((light, rgb, bri))
                self._last_alert_sent[light.id] = (rgb, bri)

        self._sync_monitor_preview_states()
        if updates:
            async with self._light_io_lock:
                await self._ensure_snapshot()
                for light, rgb, bri in updates:
                    await self._send_fixture(light, rgb, bri, transition=0.05)

    async def _run_test_step(self) -> None:
        if self.test_mode is None or self.test_mode not in TEST_PATTERNS:
            return
        base_rgb, bri = TEST_PATTERNS[self.test_mode]
        c = self.app_cfg.color
        r = base_rgb[0] * float(c.gain_r)
        g = base_rgb[1] * float(c.gain_g)
        b = base_rgb[2] * float(c.gain_b)

        red_cut = float(c.low_bri_red_cut)
        if red_cut > 0.0 and bri < 95:
            non_red = max(g, b) / max(r, g, b, 1e-6)
            dim_f = ((95.0 - bri) / 95.0) ** 1.3
            r *= 1.0 - (red_cut * dim_f * non_red)

        peak = max(r, g, b, 1e-6)
        rgb = (
            int(round((r / peak) * 255)),
            int(round((g / peak) * 255)),
            int(round((b / peak) * 255)),
        )
        st = ZoneState(rgb=rgb, brightness=bri, is_black=False)
        for lt in self.app_cfg.lights:
            if lt.enabled:
                self.light_states[lt.id] = st
        self._sync_monitor_preview_states()
        self.actual_fps = 0.0

        sig = (self.test_mode, rgb, bri)
        if sig != self._last_test_sig:
            async with self._light_io_lock:
                await self._ensure_snapshot()
                for lt in self.app_cfg.lights:
                    if lt.enabled:
                        await self._send_fixture(lt, rgb, bri, transition=0.1, immediate=True)
                self._last_test_sig = sig

    async def _run_bias_step(self) -> None:
        use_native_k = bool(self.app_cfg.bias.use_native_kelvin)
        self.actual_fps = 0.0
        now_mono = time.monotonic()
        updates: list[tuple[LightFixtureConfig, ZoneState, int, tuple[Any, ...]]] = []

        for light in self.app_cfg.lights:
            if not light.enabled or self._is_overridden(light.id, now_mono):
                continue
            state, kelvin = self._compute_bias_for_light(light)
            self.bias_active_kelvin = kelvin
            self.light_states[light.id] = state
            sig = (state.rgb, state.brightness, kelvin if use_native_k else None)
            if sig != self._last_bias_sent.get(light.id):
                updates.append((light, state, kelvin, sig))

        self._sync_monitor_preview_states()

        if updates:
            async with self._light_io_lock:
                if not self.enabled or self.mode != "bias":
                    return
                await self._ensure_snapshot()
                for light, state, kelvin, sig in updates:
                    native_k = kelvin if (use_native_k and state.brightness > 0) else None
                    await self._send_fixture(
                        light,
                        state.rgb,
                        state.brightness,
                        transition=0.6,
                        turn_off=(state.brightness <= 0),
                        color_temp_kelvin=native_k,
                    )
                    self._last_bias_sent[light.id] = sig

    async def _run_scenes_step(self) -> None:
        now_mono = time.monotonic()
        processed = self.scene_engine.step(
            self.app_cfg.lights, self.app_cfg.room_layout, now_mono=now_mono
        )
        to_send: list[tuple[LightFixtureConfig, ZoneState]] = []
        for light in self.app_cfg.lights:
            if not light.enabled or light.id not in processed:
                continue
            if self._is_overridden(light.id, now_mono):
                continue
            st, should_send = processed[light.id]
            self.light_states[light.id] = st
            if should_send:
                to_send.append((light, st))

        self._sync_monitor_preview_states()
        if to_send:
            async with self._light_io_lock:
                if not self.enabled or self.mode != "scenes" or self.test_mode:
                    return
                await self._ensure_snapshot()
                base_trans = 0.08 if self.app_cfg.scenes.active_scene == "storm" else 0.45
                for light, st in to_send:
                    eff_trans = round(base_trans * max(0.3, float(light.transition_mult)), 2)
                    await self._send_fixture(
                        light,
                        st.rgb,
                        st.brightness,
                        transition=eff_trans,
                        turn_off=(st.brightness <= 0),
                        strip_rgb=st.strip_rgb,
                    )

    async def _run_music_step(self, send_to_lights: bool = True) -> None:
        want_audio = bool(self.music_cfg.get("capture_system_audio", True))
        if want_audio and not self.audio_capture.running:
            if self.audio_capture.can_retry():
                await self.audio_capture.start()
        elif not want_audio and (self.audio_capture.running or self.audio_capture.last_error):
            await self.audio_capture.stop()

        pal = await self.cover_art.poll_if_due(force=False)
        if pal:
            self.music_engine.set_dynamic_palette(pal)
        self._sync_song_profile_for_current_track()

        pcm_l, pcm_r = self.audio_capture.get_latest(2048)
        now_mono = time.monotonic()

        light_ids = [lt.id for lt in self.app_cfg.lights]
        light_map = {lt.id: lt for lt in self.app_cfg.lights}
        enabled_map = {
            lt.id: bool(
                lt.enabled
                and not self._is_overridden(lt.id, now_mono)
                and (lt.transport != "ha" or self.ha.is_entity_available(lt.entity_id))
            )
            for lt in self.app_cfg.lights
        }
        gain_map: dict[str, dict[str, float]] = {}
        for lt in self.app_cfg.lights:
            ov = {
                k: float(v)
                for k, v in (
                    ("gain_r", lt.gain_r),
                    ("gain_g", lt.gain_g),
                    ("gain_b", lt.gain_b),
                )
                if v is not None
            }
            if ov:
                gain_map[lt.id] = ov

        outputs = self.music_engine.step(pcm_l, pcm_r, light_ids, enabled_map, gain_map)
        if not send_to_lights:
            return

        telemetry_states = self.music_engine.telemetry.get("light_states")
        for lid, out in outputs.items():
            light = light_map.get(lid)
            if (
                light is not None
                and not out.on_off_only
                and out.state.brightness > 0
                and light.brightness_scale < 0.999
            ):
                raw_scaled = int(round(out.state.brightness * float(light.brightness_scale)))
                scaled_bri = 0 if light.brightness_scale <= 0.005 else max(1, min(255, raw_scaled))
                out.state = ZoneState(
                    rgb=out.state.rgb,
                    brightness=scaled_bri,
                    is_black=(scaled_bri <= 0),
                    strip_rgb=out.state.strip_rgb,
                )
                if isinstance(telemetry_states, dict) and lid in telemetry_states:
                    telemetry_states[lid]["brightness"] = scaled_bri
            self.light_states[lid] = out.state
        self._sync_monitor_preview_states()

        to_send = [(lid, out) for lid, out in outputs.items() if out.should_send]
        if to_send:
            async with self._light_io_lock:
                if not self.enabled or self.mode != "music" or self.test_mode:
                    return
                await self._ensure_snapshot()
                for lid, out in to_send:
                    light = light_map.get(lid)
                    if light and light.enabled and not self._is_overridden(lid):
                        await self._send_fixture(
                            light,
                            out.state.rgb,
                            out.state.brightness,
                            transition=out.transition,
                            turn_off=(out.state.brightness <= 0),
                            on_off_only=out.on_off_only,
                        )

    async def _run_accent_step(self) -> bool:
        frame = await self.capture.grab_frame()
        if frame is None:
            if self.capture.last_error:
                self.last_error = self.capture.last_error
            return False
        if not self.enabled or self.mode != "accent" or self.test_mode:
            return False
        self.last_error = None

        c = self.app_cfg.color
        res = self.accent_engine.process_frame(
            frame,
            min_brightness=int(c.min_brightness),
            max_brightness=int(c.max_brightness),
            gain=(1.0, 1.0, 1.0),
            is_bgr=False,
        )

        pri_raw = res["primary_rgb"]
        sec_raw = res["secondary_rgb"]
        base_bri = int(res["brightness"])
        scene_cut = bool(res["telemetry"].get("scene_cut", False))
        deadband = int(c.deadband)
        now_mono = time.monotonic()

        left_l, right_l = self._monitor_lights()
        monitor_ids = {lt.id for lt in (left_l, right_l) if lt is not None}

        to_send: list[tuple[LightFixtureConfig, ZoneState]] = []
        for light in self.app_cfg.lights:
            if not light.enabled or self._is_overridden(light.id, now_mono):
                continue

            src = pri_raw if light.id in monitor_ids else sec_raw
            gr = float(light.gain_r if light.gain_r is not None else c.gain_r)
            gg = float(light.gain_g if light.gain_g is not None else c.gain_g)
            gb = float(light.gain_b if light.gain_b is not None else c.gain_b)

            rgb = (
                max(0, min(255, int(round(src[0] * gr)))),
                max(0, min(255, int(round(src[1] * gg)))),
                max(0, min(255, int(round(src[2] * gb)))),
            )
            scale = max(0.0, min(1.0, float(light.brightness_scale)))
            bri = int(round(base_bri * scale)) if scale > 0.005 else 0
            st = ZoneState(rgb=rgb, brightness=bri, is_black=(bri <= 0))
            self.light_states[light.id] = st

            prev = self._last_accent_sent.get(light.id)
            if (
                scene_cut
                or prev is None
                or max(
                    abs(rgb[0] - prev[0][0]),
                    abs(rgb[1] - prev[0][1]),
                    abs(rgb[2] - prev[0][2]),
                    abs(bri - prev[1]),
                )
                >= deadband
            ):
                to_send.append((light, st))

        self._sync_monitor_preview_states()

        if to_send:
            async with self._light_io_lock:
                if not self.enabled or self.mode != "accent" or self.test_mode:
                    return False
                await self._ensure_snapshot()
                base_trans = float(self.app_cfg.home_assistant.transition)
                for light, st in to_send:
                    eff_trans = (
                        0.15 if scene_cut else round(base_trans * float(light.transition_mult), 2)
                    )
                    await self._send_fixture(
                        light,
                        st.rgb,
                        st.brightness,
                        transition=eff_trans,
                        turn_off=(st.brightness <= 0),
                    )
                    self._last_accent_sent[light.id] = (st.rgb, st.brightness)
        return True

    async def _run_ambient_step(self) -> bool:
        frame = await self.capture.grab_frame()
        if frame is None:
            if self.capture.last_error:
                self.last_error = self.capture.last_error
            return False
        if not self.enabled or self.mode != "ambient" or self.test_mode:
            return False

        self.last_error = None
        now_mono = time.monotonic()
        processed = self.color_engine.process_frame(frame, self.app_cfg.lights, now_mono=now_mono)
        hybrid_boost = float(self.app_cfg.audio.cinema_hybrid_boost)
        audio_metrics = (
            self.audio_analyzer.analyze(now_mono=now_mono)
            if (self.app_cfg.audio.enabled and hybrid_boost > 0.01)
            else None
        )

        to_send: list[tuple[LightFixtureConfig, ZoneState]] = []
        for light in self.app_cfg.lights:
            if not light.enabled or light.id not in processed:
                continue
            if self._is_overridden(light.id, now_mono):
                continue
            st, should_send = processed[light.id]
            if audio_metrics is not None and audio_metrics.active:
                boosted = AudioAnalyzer.apply_cinema_hybrid_boost(
                    st, audio_metrics, hybrid_boost, self.app_cfg.color.max_brightness
                )
                if boosted.brightness != st.brightness:
                    st = boosted
                    should_send = True
            self.light_states[light.id] = st
            if should_send:
                to_send.append((light, st))

        self._sync_monitor_preview_states()

        if to_send:
            async with self._light_io_lock:
                if not self.enabled or self.mode != "ambient" or self.test_mode:
                    return False
                await self._ensure_snapshot()
                base_trans = (
                    0.0
                    if self.app_cfg.color.smoothing >= 0.85
                    else float(self.app_cfg.home_assistant.transition)
                )
                turn_off_black = bool(self.app_cfg.color.turn_off_on_black)
                scene_cut = self.color_engine.last_scene_cut

                for light, st in to_send:
                    if base_trans <= 0.0:
                        eff_trans = 0.0
                    elif scene_cut:
                        eff_trans = 0.08
                    else:
                        eff_trans = round(base_trans * float(light.transition_mult), 2)
                    await self._send_fixture(
                        light,
                        st.rgb,
                        st.brightness,
                        transition=eff_trans,
                        turn_off=(st.brightness <= 0) or (turn_off_black and st.is_black),
                        strip_rgb=st.strip_rgb,
                    )
        return True

    async def _capture_loop(self) -> None:
        while not self._stop_event.is_set():
            pomo_ev = self.pomodoro.tick()
            if pomo_ev == "break_started":
                self.trigger_flash(
                    (20, 202, 116), pattern="breathe", duration_ms=2600, brightness=220
                )
            elif pomo_ev == "work_started":
                self.trigger_flash(
                    (0, 194, 255), pattern="double_blink", duration_ms=1600, brightness=230
                )

            can_output = self.ha.connected or self._has_active_udp_lights()
            if self.alert_overlay.is_active() and can_output and not self.system_sleeping:
                self._was_alert_active = True
                try:
                    await self._run_alert_step()
                except Exception as exc:
                    self.last_error = str(exc)
                await asyncio.sleep(0.06)
                continue
            if self._was_alert_active:
                self._was_alert_active = False
                self._last_alert_sent.clear()
                self._invalidate_all_outputs()

            if (
                self.mode == "music"
                and not self.system_sleeping
                and self.test_mode not in TEST_PATTERNS
            ):
                send_lights = bool(self.enabled and can_output)
                t0 = time.perf_counter()
                try:
                    await self._run_music_step(send_to_lights=send_lights)
                    self.last_error = None
                except Exception as exc:
                    self.last_error = str(exc)
                    await asyncio.sleep(0.8)
                    continue
                elapsed = time.perf_counter() - t0
                sleep_time = max(0.008, (1.0 / 24.0) - elapsed)
                self.actual_fps = (1.0 / (elapsed + sleep_time)) if send_lights else 0.0
                await asyncio.sleep(sleep_time)
                continue

            if self.audio_capture.running or self.audio_capture.last_error:
                await self.audio_capture.stop()

            if not self.enabled or self.system_sleeping or not can_output:
                self.actual_fps = 0.0
                await asyncio.sleep(0.35)
                continue

            if self.test_mode in TEST_PATTERNS:
                try:
                    await self._run_test_step()
                    self.last_error = None
                except Exception as exc:
                    self.last_error = str(exc)
                await asyncio.sleep(0.2)
                continue

            if self.mode == "bias":
                try:
                    await self._run_bias_step()
                    self.last_error = None
                except Exception as exc:
                    self.last_error = str(exc)
                await asyncio.sleep(0.35)
                continue

            if self.mode == "scenes":
                t0 = time.perf_counter()
                try:
                    await self._run_scenes_step()
                    self.last_error = None
                except Exception as exc:
                    self.last_error = str(exc)
                    await asyncio.sleep(0.5)
                    continue
                elapsed = time.perf_counter() - t0
                sleep_time = max(0.02, (1.0 / 10.0) - elapsed)
                self.actual_fps = 1.0 / (elapsed + sleep_time)
                await asyncio.sleep(sleep_time)
                continue

            t0 = time.perf_counter()
            captured_frame = False
            try:
                if self.mode == "accent":
                    captured_frame = await self._run_accent_step()
                else:
                    captured_frame = await self._run_ambient_step()
            except Exception as exc:
                self.last_error = str(exc)
                await asyncio.sleep(0.5)

            target_fps = max(0.5, float(self.app_cfg.capture.fps))
            elapsed = time.perf_counter() - t0
            sleep_time = max(0.0, (1.0 / target_fps) - elapsed)
            total = elapsed + sleep_time
            self.actual_fps = (1.0 / total if total > 0 else 0.0) if captured_frame else 0.0
            if sleep_time > 0:
                await asyncio.sleep(sleep_time)

    async def start_async(self) -> None:
        self.loop = asyncio.get_running_loop()
        self._stop_event.clear()

        await self.udp.start()

        webui_app = create_webui_app(self)
        web_cfg = self.app_cfg.webui
        uv_config = uvicorn.Config(
            webui_app,
            host=str(web_cfg.host),
            port=int(web_cfg.port),
            log_level="warning",
        )
        self._uvicorn_server = NoSignalUvicornServer(uv_config)

        await asyncio.gather(
            self.ha.run_forever(),
            self._capture_loop(),
            self._uvicorn_server.serve(),
            return_exceptions=True,
        )

    def run_in_background_thread(self) -> threading.Thread:
        def runner() -> None:
            asyncio.run(self.start_async())

        t = threading.Thread(target=runner, daemon=True)
        t.start()
        return t

    def _submit_coro(self, coro: Coroutine[Any, Any, Any]) -> None:
        loop = self.loop
        if loop is not None and loop.is_running() and not loop.is_closed():
            with contextlib.suppress(RuntimeError):
                asyncio.run_coroutine_threadsafe(coro, loop)
                return
        coro.close()

    def _submit_call(self, fn: Callable[..., Any], *args: Any) -> bool:
        loop = self.loop
        if loop is not None and loop.is_running() and not loop.is_closed():
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(fn, *args)
                return True
        return False

    def request_toggle(self) -> None:
        self._submit_coro(self.set_enabled(not self.enabled, sync_ha=True))

    def request_mode(self, mode: str) -> None:
        self._submit_coro(self.set_mode(mode))

    def request_preset(self, name: str) -> None:
        if not self._submit_call(self.apply_preset, name):
            self.apply_preset(name)

    def request_light_toggle(self, light_id: str) -> None:
        light = self._find_light(light_id)
        if light is not None:
            self._submit_coro(self.set_light_enabled(light_id, not light.enabled))

    def request_sleep_change(self, sleeping: bool) -> None:
        self._submit_coro(self.set_system_sleeping(sleeping))

    def request_app_change(self, bundle_id: str, app_name: str) -> None:
        self._submit_coro(self.apply_frontmost_app(bundle_id, app_name))

    def request_hotkey_action(self, action: str) -> None:
        if action == "toggle":
            self.request_toggle()
        elif action == "freeze_accent":
            if not self._submit_call(self.toggle_accent_freeze_current):
                self.toggle_accent_freeze_current()
        elif action.startswith("mode:"):
            self.request_mode(action.split(":", 1)[1])

    def shutdown(self) -> None:
        loop = self.loop
        if loop is not None and loop.is_running() and not loop.is_closed():

            async def _stop() -> None:
                self._flush_autosave()
                self.enabled = False
                self._stop_event.set()
                if self.audio_capture.running:
                    await self.audio_capture.stop()
                await self.capture.close()
                async with self._light_io_lock:
                    await self._restore_if_needed()
                await self.udp.stop()
                await self.ha.stop()
                if self._uvicorn_server:
                    self._uvicorn_server.should_exit = True

            with contextlib.suppress(Exception):
                fut = asyncio.run_coroutine_threadsafe(_stop(), loop)
                fut.result(timeout=3.0)


class AmbientMenuBarApp(rumps.App):  # type: ignore[misc]
    def __init__(self, controller: AmbientController) -> None:
        super().__init__(" ", quit_button=None)
        self.ctrl = controller
        self._last_icon_sig: tuple[Any, ...] | None = None

        self.sys_monitor = MacSystemMonitor(
            on_sleep_change=self.ctrl.request_sleep_change,
            on_app_change=self.ctrl.request_app_change,
        )
        self.sys_monitor.start()

        self.hotkey_monitor = GlobalHotkeyMonitor(
            on_action=self.ctrl.request_hotkey_action,
        )
        if self.ctrl.app_cfg.hotkeys.enabled:
            self.hotkey_monitor.start()

        self.toggle_item = rumps.MenuItem("Active", callback=self.on_toggle)
        self.status_item = rumps.MenuItem("HA: connecting...", callback=None)

        self.mode_ambient = rumps.MenuItem(
            "Mode: Ambient (Screen)", callback=lambda _: self.ctrl.request_mode("ambient")
        )
        self.mode_bias = rumps.MenuItem(
            "Mode: Bias Lighting (Work)", callback=lambda _: self.ctrl.request_mode("bias")
        )
        self.mode_music = rumps.MenuItem(
            "Mode: Music Sync (Audio)", callback=lambda _: self.ctrl.request_mode("music")
        )
        self.mode_accent = rumps.MenuItem(
            "Mode: Dominant Accent (OKLCH)", callback=lambda _: self.ctrl.request_mode("accent")
        )
        self.mode_scenes = rumps.MenuItem(
            "Mode: Scenes (OKLCH)", callback=lambda _: self.ctrl.request_mode("scenes")
        )

        self.light_items: dict[str, rumps.MenuItem] = {}
        light_menu_list: list[rumps.MenuItem] = []
        for lt in self.ctrl.app_cfg.lights:
            lid = lt.id
            item = rumps.MenuItem(
                f"{lt.name} ({lt.role_label})",
                callback=lambda _, _lid=lid: self.ctrl.request_light_toggle(_lid),
            )
            self.light_items[lid] = item
            light_menu_list.append(item)

        preset_labels = {
            "natural": "Preset: Natural",
            "film": "Preset: Film",
            "cinema_accent": "Preset: Cinema Accent",
            "game": "Preset: Game",
            "relax": "Preset: Relax",
        }
        self.preset_items: dict[str, rumps.MenuItem] = {}
        for p_key in self.ctrl.app_cfg.presets:
            label = preset_labels.get(p_key, f"Preset: {p_key}")
            self.preset_items[p_key] = rumps.MenuItem(
                label,
                callback=lambda _, _pk=p_key: self.set_preset(_pk),
            )

        self.menu = [
            self.toggle_item,
            self.status_item,
            None,
            self.mode_ambient,
            self.mode_bias,
            self.mode_music,
            self.mode_accent,
            self.mode_scenes,
            None,
            *light_menu_list,
            None,
            *self.preset_items.values(),
            None,
            rumps.MenuItem("Open Control Panel (WebUI)", callback=self.open_webui),
            rumps.MenuItem("Open Mini Controller (/mini)", callback=self.open_mini),
            None,
            rumps.MenuItem("Quit", callback=self.on_quit),
        ]

        self._timer = rumps.Timer(self.sync_ui, 1.0)
        self._timer.start()

    def _update_dynamic_icon(self) -> None:
        left_l, right_l = self.ctrl._monitor_lights()
        l_active = bool(
            self.ctrl.enabled
            and not self.ctrl.system_sleeping
            and left_l is not None
            and left_l.enabled
            and self.ctrl.left_state.brightness > 0
        )
        r_active = bool(
            self.ctrl.enabled
            and not self.ctrl.system_sleeping
            and right_l is not None
            and right_l.enabled
            and self.ctrl.right_state.brightness > 0
        )

        sig = (l_active, r_active, self.ctrl.left_state.rgb, self.ctrl.right_state.rgb)
        if sig == self._last_icon_sig:
            return

        nsapp = getattr(self, "_nsapp", None)
        status_item = getattr(nsapp, "nsstatusitem", None) if nsapp else None
        if status_item is None:
            return

        ns_img = build_dual_dot_nsimage(
            self.ctrl.left_state.rgb,
            self.ctrl.right_state.rgb,
            l_active,
            r_active,
        )
        btn = status_item.button() if hasattr(status_item, "button") else None
        if btn is not None:
            btn.setImage_(ns_img)
        elif hasattr(status_item, "setImage_"):
            status_item.setImage_(ns_img)

        self.title = ""
        self._last_icon_sig = sig

    def sync_ui(self, _sender: Any) -> None:
        self._update_dynamic_icon()

        self.toggle_item.state = 1 if self.ctrl.enabled else 0
        ha_txt = "connected" if self.ctrl.ha.connected else "disconnected"
        if self.ctrl.system_sleeping:
            self.status_item.title = f"HA: {ha_txt} (Sleeping)"
        elif self.ctrl.test_mode:
            self.status_item.title = f"HA: {ha_txt} (Test: {self.ctrl.test_mode})"
        elif self.ctrl.mode == "music":
            sec = self.ctrl.music_engine.telemetry.get("section", "silence")
            bpm = self.ctrl.music_engine.telemetry.get("bpm", 0)
            bpm_str = f" {bpm} BPM" if bpm else ""
            self.status_item.title = f"HA: {ha_txt} (Music: {sec}{bpm_str})"
        elif self.ctrl.mode == "bias":
            self.status_item.title = f"HA: {ha_txt} (Bias {self.ctrl.bias_active_kelvin}K)"
        elif self.ctrl.mode == "accent":
            self.status_item.title = f"HA: {ha_txt} (Accent {self.ctrl.actual_fps:.1f} FPS)"
        elif self.ctrl.mode == "scenes":
            self.status_item.title = (
                f"HA: {ha_txt} (Scene: {self.ctrl.app_cfg.scenes.active_scene})"
            )
        else:
            self.status_item.title = f"HA: {ha_txt} ({self.ctrl.actual_fps:.1f} FPS)"

        self.mode_ambient.state = 1 if self.ctrl.mode == "ambient" else 0
        self.mode_bias.state = 1 if self.ctrl.mode == "bias" else 0
        self.mode_music.state = 1 if self.ctrl.mode == "music" else 0
        self.mode_accent.state = 1 if self.ctrl.mode == "accent" else 0
        self.mode_scenes.state = 1 if self.ctrl.mode == "scenes" else 0

        for lt in self.ctrl.app_cfg.lights:
            item = self.light_items.get(lt.id)
            if item is not None:
                item.state = 1 if lt.enabled else 0

        for p_key, item in self.preset_items.items():
            item.state = 1 if self.ctrl.current_preset == p_key else 0

    def on_toggle(self, _sender: Any) -> None:
        self.ctrl.request_toggle()

    def set_preset(self, name: str) -> None:
        self.ctrl.request_preset(name)

    def _webui_base_url(self) -> str:
        host = str(self.ctrl.app_cfg.webui.host or "127.0.0.1").strip()
        if host in ("0.0.0.0", "::", ""):
            host = "127.0.0.1"
        return f"http://{host}:{self.ctrl.app_cfg.webui.port}"

    def open_webui(self, _sender: Any) -> None:
        webbrowser.open(self._webui_base_url())

    def open_mini(self, _sender: Any) -> None:
        webbrowser.open(f"{self._webui_base_url()}/mini")

    def on_quit(self, _sender: Any) -> None:
        self.hotkey_monitor.stop()
        self.sys_monitor.stop()
        self.ctrl.shutdown()
        rumps.quit_application()


def main() -> None:
    ctrl = AmbientController(CONFIG_PATH)
    ctrl.run_in_background_thread()
    AmbientMenuBarApp(ctrl).run()


if __name__ == "__main__":
    main()
