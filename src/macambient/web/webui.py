from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import ipaddress
import json
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from macambient.core.models import AppConfig, FlashPattern

_FALLBACK_HTML = (
    "<!DOCTYPE html><html lang='en'><head><meta charset='UTF-8'>"
    "<title>Mac Ambient Light</title></head>"
    "<body><p>Missing index.html in application directory.</p></body></html>"
)


class FlashRequest(BaseModel):
    color: list[int] | str = "#00c2ff"
    pattern: FlashPattern = "pulse"
    duration_ms: int = Field(default=1400, ge=250, le=15000)
    brightness: int = Field(default=230, ge=1, le=255)
    lamps: list[str] | None = None


class ModeRequest(BaseModel):
    mode: str


class ControllerProtocol(Protocol):
    enabled: bool
    app_cfg: AppConfig
    env_path: Path

    def get_snapshot(self) -> dict[str, Any]: ...
    async def set_enabled(self, state: bool, sync_ha: bool = True) -> None: ...
    async def set_mode(self, mode: str, sync_ha: bool = True) -> None: ...
    async def activate_mode(self, mode: str) -> None: ...
    async def set_test_mode(self, name: str | None) -> None: ...
    async def set_monitor_enabled(self, side: str, enabled: bool) -> None: ...
    async def set_light_enabled(self, light_id: str, enabled: bool) -> None: ...
    async def set_lights_enabled_batch(self, enabled_ids: Sequence[str]) -> None: ...
    def update_monitor_brightness(self, side: str, brightness_scale: float) -> None: ...
    async def set_room_enabled(self, light_id: str, enabled: bool) -> None: ...
    def update_room_light(self, light_id: str, patch: dict[str, Any]) -> None: ...
    def update_light_config(self, light_id: str, patch: dict[str, Any]) -> None: ...
    def update_room_element(self, target: str, patch: dict[str, Any]) -> None: ...
    def set_auto_profile_enabled(self, enabled: bool) -> None: ...
    def upsert_app_rule(self, index: int | None, data: dict[str, Any]) -> None: ...
    def delete_app_rule(self, index: int) -> None: ...
    def get_running_apps(self) -> list[dict[str, str]]: ...
    def update_music_settings(self, patch: dict[str, Any]) -> None: ...
    def update_music_light(self, light_id: str, patch: dict[str, Any]) -> None: ...
    def save_custom_music_palette(self, data: dict[str, Any], activate: bool = True) -> None: ...
    def delete_custom_music_palette(self, palette_id: str) -> None: ...
    def save_music_rule(self, data: dict[str, Any]) -> None: ...
    def delete_music_rule(self, rule_id: str) -> None: ...
    def toggle_music_rule(self, rule_id: str, enabled: bool) -> None: ...
    def apply_music_scene(self, scene_name: str) -> None: ...
    def save_song_profile(
        self,
        song_key: str | None = None,
        artist: str | None = None,
        track: str | None = None,
    ) -> bool: ...
    def load_song_profile(self, song_key: str) -> bool: ...
    def delete_song_profile(self, song_key: str) -> bool: ...
    def set_music_live_fx(self, fx: str, value: Any = None) -> None: ...
    async def refresh_cover_art(self) -> list[tuple[int, int, int]] | None: ...
    async def media_control(self, cmd: str, position_sec: float | None = None) -> bool: ...
    def get_cover_artwork(self) -> tuple[bytes, str] | None: ...
    def update_accent_settings(self, patch: dict[str, Any]) -> None: ...
    def set_accent_freeze(self, rgb: list[int] | None) -> None: ...
    def toggle_accent_freeze_current(self) -> None: ...
    def update_scene_settings(self, patch: dict[str, Any]) -> None: ...
    def trigger_flash(
        self,
        color: Any,
        pattern: str = "pulse",
        duration_ms: int = 1400,
        brightness: int = 230,
        light_ids: list[str] | None = None,
    ) -> dict[str, Any]: ...
    def pomodoro_action(
        self,
        action: str,
        work_min: int | None = None,
        break_min: int | None = None,
    ) -> None: ...
    async def identify_light(self, light_id: str) -> bool: ...
    async def manual_control_light(
        self,
        light_id: str,
        *,
        on: bool | None = None,
        rgb: Any = None,
        brightness: int | None = None,
        kelvin: int | None = None,
        immediate: bool = True,
    ) -> bool: ...
    async def manual_all_lights_power(self, on: bool) -> None: ...
    async def manual_apply_mood(self, mood: str) -> None: ...
    async def discover_ha_lights(self) -> dict[str, Any]: ...
    async def import_ha_lights(self, items: Sequence[Any]) -> list[dict[str, Any]]: ...
    async def delete_light(self, light_id: str) -> bool: ...
    async def update_app_settings(self, patch: dict[str, Any]) -> dict[str, Any]: ...
    async def toggle_ha_automation(self, entity_id: str, enabled: bool) -> bool: ...
    async def trigger_ha_automation(self, entity_id: str) -> bool: ...
    async def refresh_ha_tracking(self) -> None: ...
    def sync_all_lights_timing(self) -> None: ...
    def spotify_begin_oauth(self) -> str: ...
    async def spotify_finish_oauth(self, code: str, state: str) -> None: ...
    async def spotify_control(self, action: str, value: Any = None) -> bool: ...
    def update_settings(self, settings: dict[str, Any]) -> None: ...
    def apply_preset(self, name: str) -> None: ...
    def clear_manual_override(self, light_id: str | None = None) -> None: ...
    def save_config(self) -> None: ...
    async def trigger_git_update(self) -> dict[str, Any]: ...


def is_allowed_ws_origin(
    origin: str | None,
    configured_host: str,
    request_host: str | None = None,
) -> bool:
    """Rejects cross-site browser requests while allowing local and same-origin LAN clients."""
    if not origin:
        return True
    parsed = urlparse(origin)
    if parsed.scheme not in ("http", "https"):
        return False
    allowed_hosts = {"127.0.0.1", "localhost", "::1", "[::1]", "testserver"}
    cfg = (configured_host or "").strip().lower()
    if cfg and cfg not in ("0.0.0.0", "::"):
        allowed_hosts.add(cfg)
    host = (parsed.hostname or "").lower()
    if host in allowed_hosts:
        return True
    if request_host:
        req_hostname = (urlparse(f"http://{request_host}").hostname or "").lower()
        return bool(req_hostname) and host == req_hostname
    if cfg in ("0.0.0.0", "::"):
        if host.endswith(".local"):
            return True
        try:
            ip = ipaddress.ip_address(host)
            return ip.is_private or ip.is_loopback or ip.is_link_local
        except ValueError:
            return False
    return False


def create_webui_app(controller: ControllerProtocol) -> FastAPI:
    app = FastAPI(title="Mac Ambient Light")
    static_dir = Path(__file__).with_name("static")
    html_file = static_dir / "index.html"
    mini_file = static_dir / "mini.html"
    i18n_file = static_dir / "i18n.js"

    @app.get("/", response_class=HTMLResponse)
    @app.get("/lights", response_class=HTMLResponse)
    @app.get("/music", response_class=HTMLResponse)
    @app.get("/accent", response_class=HTMLResponse)
    @app.get("/scenes", response_class=HTMLResponse)
    @app.get("/room", response_class=HTMLResponse)
    @app.get("/settings", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        content = (
            html_file.read_text(encoding="utf-8") if html_file.exists() else _FALLBACK_HTML
        )
        return HTMLResponse(content=content, headers={"Cache-Control": "no-store"})

    @app.get("/i18n.js")
    async def i18n_script() -> Response:
        content = i18n_file.read_text(encoding="utf-8") if i18n_file.exists() else ""
        return Response(
            content=content,
            media_type="application/javascript; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/mini", response_class=HTMLResponse)
    async def mini_view() -> HTMLResponse:
        content = (
            mini_file.read_text(encoding="utf-8") if mini_file.exists() else _FALLBACK_HTML
        )
        return HTMLResponse(content=content, headers={"Cache-Control": "no-store"})

    @app.get("/api/status")
    async def api_status() -> JSONResponse:
        return JSONResponse(controller.get_snapshot())

    @app.get("/api/apps")
    async def api_apps() -> JSONResponse:
        return JSONResponse({"apps": controller.get_running_apps()})

    @app.get("/api/ha/lights")
    async def api_ha_lights() -> JSONResponse:
        return JSONResponse(await controller.discover_ha_lights())

    @app.get("/api/cover")
    async def api_cover() -> Response:
        art = controller.get_cover_artwork()
        if art is None:
            raise HTTPException(status_code=404, detail="No cover artwork cached")
        raw_bytes, mime = art
        return Response(
            content=raw_bytes,
            media_type=mime,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/spotify/login")
    async def api_spotify_login() -> Response:
        try:
            url = controller.spotify_begin_oauth()
            return RedirectResponse(url=url, status_code=302)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/spotify/callback")
    async def api_spotify_callback(
        code: str | None = None,
        state: str | None = None,
        error: str | None = None,
    ) -> Response:
        if error or not code or not state:
            return RedirectResponse(url="/settings?spotify=error", status_code=302)
        try:
            await controller.spotify_finish_oauth(code, state)
            return RedirectResponse(url="/settings?spotify=connected", status_code=302)
        except Exception:
            return RedirectResponse(url="/settings?spotify=error", status_code=302)

    @app.post("/api/mode")
    async def api_mode(req: ModeRequest, request: Request) -> JSONResponse:
        origin = request.headers.get("origin")
        if not is_allowed_ws_origin(
            origin, controller.app_cfg.webui.host, request.headers.get("host")
        ):
            raise HTTPException(status_code=403, detail="Origin not allowed")
        await controller.set_mode(req.mode)
        return JSONResponse({"ok": True, "mode": req.mode})

    @app.post("/api/flash")
    async def api_flash(req: FlashRequest, request: Request) -> JSONResponse:
        origin = request.headers.get("origin")
        if not is_allowed_ws_origin(
            origin, controller.app_cfg.webui.host, request.headers.get("host")
        ):
            raise HTTPException(status_code=403, detail="Origin not allowed")
        try:
            res = controller.trigger_flash(
                color=req.color,
                pattern=req.pattern,
                duration_ms=req.duration_ms,
                brightness=req.brightness,
                light_ids=req.lamps,
            )
            return JSONResponse(res)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/github/webhook")
    async def api_github_webhook(request: Request) -> JSONResponse:
        import os

        from dotenv import dotenv_values

        secret = os.environ.get("GITHUB_WEBHOOK_SECRET", "").strip()
        if not secret and controller.env_path.exists():
            raw_val = dotenv_values(controller.env_path).get("GITHUB_WEBHOOK_SECRET")
            secret = str(raw_val or "").strip()
        if not secret:
            raise HTTPException(status_code=503, detail="Webhook secret not configured")
        sig_header = (request.headers.get("x-hub-signature-256") or "").strip()
        raw_body = await request.body()
        expected = "sha256=" + hmac.new(
            secret.encode("utf-8"), raw_body, hashlib.sha256
        ).hexdigest()
        if not sig_header or not hmac.compare_digest(sig_header, expected):
            raise HTTPException(status_code=403, detail="Invalid webhook signature")

        event_type = (request.headers.get("x-github-event") or "").strip().lower()
        if event_type == "ping":
            return JSONResponse({"ok": True, "pong": True})
        if event_type != "push":
            return JSONResponse({"ok": True, "ignored": event_type})

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON payload") from exc

        ref = str(payload.get("ref") or "")
        if ref != "refs/heads/main":
            return JSONResponse({"ok": True, "ignored_ref": ref})

        asyncio.create_task(controller.trigger_git_update(), name="github_auto_update")
        return JSONResponse({"ok": True, "updating": True, "ref": ref})

    @app.websocket("/ws")
    async def ws_endpoint(websocket: WebSocket) -> None:
        origin = websocket.headers.get("origin")
        req_host = websocket.headers.get("host")
        cfg_host = controller.app_cfg.webui.host
        if not is_allowed_ws_origin(origin, cfg_host, req_host):
            await websocket.close(code=1008)
            return

        await websocket.accept()
        push_now = asyncio.Event()
        push_now.set()

        async def sender() -> None:
            last_payload = ""
            last_sent_ts = 0.0
            while True:
                snap = controller.get_snapshot()
                serialized = json.dumps(snap, ensure_ascii=False, separators=(",", ":"))
                now = time.monotonic()
                force = push_now.is_set()
                push_now.clear()
                if force or serialized != last_payload or (now - last_sent_ts) >= 1.5:
                    await websocket.send_text(serialized)
                    last_payload = serialized
                    last_sent_ts = now

                music_live = snap.get("mode") == "music" and (
                    bool(snap.get("enabled"))
                    or bool((snap.get("music_telemetry") or {}).get("active"))
                )
                idle = not snap.get("enabled") or snap.get("mode") == "bias"
                wait_sec = 0.05 if music_live else (0.50 if idle else 0.14)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(push_now.wait(), timeout=wait_sec)

        send_task = asyncio.create_task(sender(), name="webui_ws_sender")
        try:
            while True:
                msg = await websocket.receive_json()
                if not isinstance(msg, dict):
                    continue
                action = msg.get("action")
                if action == "toggle":
                    await controller.set_enabled(not controller.enabled, sync_ha=True)
                elif action == "set_mode":
                    await controller.set_mode(str(msg.get("mode", "ambient")))
                elif action == "activate_mode":
                    await controller.activate_mode(str(msg.get("mode", "ambient")))
                elif action == "set_test":
                    raw_name = msg.get("name")
                    await controller.set_test_mode(
                        str(raw_name) if isinstance(raw_name, str) else None
                    )
                elif action == "toggle_monitor":
                    await controller.set_monitor_enabled(
                        str(msg.get("side", "")), bool(msg.get("enabled", True))
                    )
                elif action == "update_monitor":
                    controller.update_monitor_brightness(
                        str(msg.get("side", "")), float(msg.get("brightness_scale", 1.0))
                    )
                elif action == "toggle_room":
                    await controller.set_room_enabled(
                        str(msg.get("id", "")), bool(msg.get("enabled", True))
                    )
                elif action == "toggle_light":
                    await controller.set_light_enabled(
                        str(msg.get("id", "")), bool(msg.get("enabled", True))
                    )
                elif action == "set_lights_enabled":
                    raw_ids = msg.get("enabled_ids")
                    if isinstance(raw_ids, list):
                        await controller.set_lights_enabled_batch([str(x) for x in raw_ids])
                elif action == "update_room":
                    patch = msg.get("patch")
                    if isinstance(patch, dict):
                        controller.update_room_light(str(msg.get("id", "")), patch)
                elif action == "update_light":
                    patch = msg.get("patch")
                    if isinstance(patch, dict):
                        controller.update_light_config(str(msg.get("id", "")), patch)
                elif action == "update_room_element":
                    patch = msg.get("patch")
                    if isinstance(patch, dict):
                        controller.update_room_element(str(msg.get("target", "")), patch)
                elif action == "set_auto_profile":
                    controller.set_auto_profile_enabled(bool(msg.get("enabled", True)))
                elif action == "save_app_rule":
                    rule_data = msg.get("rule")
                    raw_idx = msg.get("index")
                    idx = int(raw_idx) if isinstance(raw_idx, int) else None
                    if isinstance(rule_data, dict):
                        with contextlib.suppress(Exception):
                            controller.upsert_app_rule(idx, rule_data)
                elif action == "delete_app_rule":
                    raw_idx = msg.get("index")
                    if isinstance(raw_idx, int):
                        controller.delete_app_rule(raw_idx)
                elif action == "music_update":
                    patch = msg.get("patch")
                    if isinstance(patch, dict):
                        controller.update_music_settings(patch)
                elif action == "music_light_update":
                    patch = msg.get("patch")
                    if isinstance(patch, dict):
                        controller.update_music_light(str(msg.get("id", "")), patch)
                elif action == "music_palette_save":
                    pal_data = msg.get("palette")
                    if isinstance(pal_data, dict):
                        with contextlib.suppress(Exception):
                            controller.save_custom_music_palette(
                                pal_data, activate=bool(msg.get("activate", True))
                            )
                elif action == "music_palette_delete":
                    controller.delete_custom_music_palette(str(msg.get("id", "")))
                elif action == "music_rule_save":
                    rule_data = msg.get("rule")
                    if isinstance(rule_data, dict):
                        with contextlib.suppress(Exception):
                            controller.save_music_rule(rule_data)
                elif action == "music_rule_delete":
                    controller.delete_music_rule(str(msg.get("id", "")))
                elif action == "music_rule_toggle":
                    controller.toggle_music_rule(
                        str(msg.get("id", "")), bool(msg.get("enabled", True))
                    )
                elif action == "music_scene":
                    controller.apply_music_scene(str(msg.get("scene", "club_strobe")))
                elif action == "music_song_profile_save":
                    controller.save_song_profile()
                elif action == "music_song_profile_load":
                    controller.load_song_profile(str(msg.get("song_key", "")))
                elif action == "music_song_profile_delete":
                    controller.delete_song_profile(str(msg.get("song_key", "")))
                elif action == "music_fx":
                    controller.set_music_live_fx(str(msg.get("fx", "")), msg.get("value"))
                elif action == "refresh_cover_art":
                    await controller.refresh_cover_art()
                elif action == "media_control":
                    raw_pos = msg.get("position_sec")
                    pos_val = float(raw_pos) if isinstance(raw_pos, (int, float)) else None
                    await controller.media_control(str(msg.get("cmd", "")), position_sec=pos_val)
                elif action == "accent_update":
                    patch = msg.get("patch")
                    if isinstance(patch, dict):
                        controller.update_accent_settings(patch)
                elif action == "accent_freeze":
                    raw_rgb = msg.get("rgb")
                    rgb_list = (
                        [int(c) for c in raw_rgb[:3]]
                        if isinstance(raw_rgb, list) and len(raw_rgb) >= 3
                        else None
                    )
                    controller.set_accent_freeze(rgb_list)
                elif action == "toggle_freeze_accent":
                    controller.toggle_accent_freeze_current()
                elif action == "scene_update":
                    patch = msg.get("patch")
                    if isinstance(patch, dict):
                        controller.update_scene_settings(patch)
                elif action == "flash_alert":
                    with contextlib.suppress(ValueError):
                        lamps_raw = msg.get("lamps")
                        lamps = (
                            [str(x) for x in lamps_raw]
                            if isinstance(lamps_raw, list)
                            else None
                        )
                        controller.trigger_flash(
                            color=msg.get("color", "#00c2ff"),
                            pattern=str(msg.get("pattern", "pulse")),
                            duration_ms=int(msg.get("duration_ms", 1400)),
                            brightness=int(msg.get("brightness", 230)),
                            light_ids=lamps,
                        )
                elif action == "pomodoro":
                    wm = msg.get("work_min")
                    bm = msg.get("break_min")
                    controller.pomodoro_action(
                        action=str(msg.get("cmd", "")),
                        work_min=int(wm) if isinstance(wm, (int, float)) else None,
                        break_min=int(bm) if isinstance(bm, (int, float)) else None,
                    )
                elif action == "identify_light":
                    asyncio.create_task(controller.identify_light(str(msg.get("id", ""))))
                elif action == "light_manual_control":
                    raw_on = msg.get("on")
                    raw_bri = msg.get("brightness")
                    raw_k = msg.get("kelvin")
                    raw_imm = msg.get("immediate", True)
                    with contextlib.suppress(ValueError):
                        await controller.manual_control_light(
                            str(msg.get("id", "")),
                            on=bool(raw_on) if isinstance(raw_on, bool) else None,
                            rgb=msg.get("rgb"),
                            brightness=int(raw_bri) if isinstance(raw_bri, (int, float)) else None,
                            kelvin=int(raw_k) if isinstance(raw_k, (int, float)) else None,
                            immediate=bool(raw_imm),
                        )
                elif action == "lights_all_power":
                    await controller.manual_all_lights_power(bool(msg.get("on", True)))
                elif action == "lights_manual_mood":
                    await controller.manual_apply_mood(str(msg.get("mood", "warm_relax")))
                elif action == "import_ha_lights":
                    raw_lights = msg.get("lights")
                    if isinstance(raw_lights, list):
                        await controller.import_ha_lights(raw_lights)
                elif action == "delete_light":
                    del_id = str(msg.get("id", "")).strip()
                    if del_id:
                        await controller.delete_light(del_id)
                elif action == "update_app_settings":
                    patch = msg.get("patch")
                    if isinstance(patch, dict):
                        await controller.update_app_settings(patch)
                elif action == "ha_automation_toggle":
                    eid = str(msg.get("entity_id", "")).strip()
                    if eid:
                        await controller.toggle_ha_automation(eid, bool(msg.get("enabled", True)))
                elif action == "ha_automation_trigger":
                    eid = str(msg.get("entity_id", "")).strip()
                    if eid:
                        await controller.trigger_ha_automation(eid)
                elif action == "refresh_tracking":
                    await controller.refresh_ha_tracking()
                elif action == "sync_lights_timing":
                    controller.sync_all_lights_timing()
                elif action == "spotify_control":
                    sp_cmd = str(msg.get("cmd", "")).strip()
                    if sp_cmd:
                        await controller.spotify_control(sp_cmd, msg.get("value"))
                elif action == "update_settings":
                    settings = msg.get("settings")
                    if isinstance(settings, dict):
                        controller.update_settings(settings)
                elif action == "preset":
                    controller.apply_preset(str(msg.get("name", "natural")))
                elif action == "clear_override":
                    raw_id = msg.get("id")
                    controller.clear_manual_override(
                        str(raw_id) if isinstance(raw_id, str) and raw_id else None
                    )
                elif action == "save":
                    controller.save_config()
                push_now.set()
        except WebSocketDisconnect:
            pass
        finally:
            send_task.cancel()

    return app
