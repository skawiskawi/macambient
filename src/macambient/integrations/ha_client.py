from __future__ import annotations

import asyncio
import colorsys
import contextlib
import json
import logging
import random
import time
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

import websockets
from websockets.asyncio.client import ClientConnection
from websockets.exceptions import ConnectionClosed, WebSocketException

from macambient.core.models import ColorCapability, LightTelemetry
from macambient.engines.color_engine import estimate_kelvin_from_rgb, kelvin_to_srgb_unit

logger = logging.getLogger(__name__)
_JITTER_RNG = random.SystemRandom()
_RGB_MODES = frozenset({"rgb", "rgbw", "rgbww", "hs", "xy"})


def resolve_color_capability(supported_modes: Sequence[str] | None) -> ColorCapability:
    """Maps Home Assistant light supported_color_modes to normalized capability."""
    modes = {str(m).lower() for m in (supported_modes or [])}
    if modes & _RGB_MODES:
        return "rgb"
    if "color_temp" in modes:
        return "color_temp"
    if "brightness" in modes or "white" in modes:
        return "brightness"
    return "onoff"


@dataclass(slots=True, frozen=True)
class LightCommand:
    entity_id: str
    rgb: tuple[int, int, int]
    brightness: int
    transition: float = 0.0
    turn_off: bool = False
    color_temp_kelvin: int | None = None
    capability: ColorCapability = "rgb"
    hs_no_brightness: bool = False
    on_off_only: bool = False
    min_kelvin: int = 2000
    max_kelvin: int = 6500


class _EntityLightWorker:
    """Latest-wins per-entity sender preventing queue buildup on Tuya Local / Zigbee."""

    def __init__(
        self,
        entity_id: str,
        sender: Callable[[LightCommand], Awaitable[bool]],
    ) -> None:
        self.entity_id = entity_id
        self._sender = sender
        self._latest: LightCommand | None = None
        self._event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self.latency_ms: float = 0.0
        self.sent_count: int = 0
        self.dropped_count: int = 0

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name=f"ha_worker_{self.entity_id}")

    def enqueue(self, cmd: LightCommand) -> None:
        self.start()
        if self._latest is not None:
            self.dropped_count += 1
        self._latest = cmd
        self._event.set()

    def clear_pending(self) -> None:
        self._latest = None
        self._event.clear()

    async def stop(self) -> None:
        self.clear_pending()
        if self._task is not None and not self._task.done():
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        self._task = None

    def telemetry(self) -> LightTelemetry:
        return LightTelemetry(
            latency_ms=round(self.latency_ms, 1),
            sent_count=self.sent_count,
            dropped_count=self.dropped_count,
        )

    async def _run(self) -> None:
        while True:
            await self._event.wait()
            cmd = self._latest
            self._latest = None
            self._event.clear()
            if cmd is None:
                continue
            t0 = time.perf_counter()
            try:
                ok = await self._sender(cmd)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Light command worker failed for %s", self.entity_id)
                ok = False
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            if ok:
                self.sent_count += 1
                self.latency_ms = (
                    elapsed_ms
                    if self.latency_ms <= 0.0
                    else (0.25 * elapsed_ms + 0.75 * self.latency_ms)
                )


class HomeAssistantClient:
    def __init__(
        self,
        url: str,
        token: str,
        sync_switch: str | None = None,
        mode_select: str | None = None,
        preset_select: str | None = None,
        managed_lights: Sequence[str] | None = None,
        on_remote_toggle: Callable[[bool], Awaitable[None]] | None = None,
        on_remote_mode: Callable[[str], Awaitable[None]] | None = None,
        on_remote_preset: Callable[[str], Awaitable[None]] | None = None,
        on_sun_elevation: Callable[[float | None], Awaitable[None]] | None = None,
        on_external_light_change: Callable[[str, dict[str, Any]], Awaitable[None]] | None = None,
        on_light_available: Callable[[str], Awaitable[None]] | None = None,
        on_light_state_changed: Callable[[str, dict[str, Any]], Awaitable[None]] | None = None,
        on_connected: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self.ws_url = self._build_ws_url(url)
        self.token = token
        self.sync_switch = sync_switch or None
        self.mode_select = mode_select or None
        self.preset_select = preset_select or None
        self._managed_lights: set[str] = {e for e in (managed_lights or []) if e}
        self.on_remote_toggle = on_remote_toggle
        self.on_remote_mode = on_remote_mode
        self.on_remote_preset = on_remote_preset
        self.on_sun_elevation = on_sun_elevation
        self.on_external_light_change = on_external_light_change
        self.on_light_available = on_light_available
        self.on_light_state_changed = on_light_state_changed
        self.on_connected = on_connected

        self._ws: ClientConnection | None = None
        self._send_lock = asyncio.Lock()
        self._stop_event = asyncio.Event()
        self._reconnect_now = asyncio.Event()
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._workers: dict[str, _EntityLightWorker] = {}
        self._trigger_sub_id: int | None = None
        self._own_contexts: dict[str, float] = {}
        self._own_user_id: str | None = None
        self._inflight_counts: dict[str, int] = {}
        self._inflight_done: dict[str, asyncio.Event] = {}
        self._deferred_override_tasks: set[asyncio.Task[None]] = set()
        self._recent_commands: dict[str, tuple[float, LightCommand]] = {}
        self._recent_history: dict[str, deque[tuple[float, LightCommand]]] = {}
        self._entity_supports_transition: dict[str, bool] = {}
        self._entity_supports_color_temp: dict[str, bool] = {}
        self._entity_available: dict[str, bool] = {}
        self._entity_states: dict[str, dict[str, Any]] = {}
        self._tracking_entities: dict[str, dict[str, Any]] = {}
        self._suppress_override_until: float = 0.0
        self._msg_id: int = 1
        self.connected: bool = False
        self.last_error: str | None = None

    @staticmethod
    def _build_ws_url(url: str) -> str:
        clean = url.strip().rstrip("/")
        if clean.startswith("https://"):
            clean = "wss://" + clean[len("https://") :]
        elif clean.startswith("http://"):
            clean = "ws://" + clean[len("http://") :]
        elif not clean.startswith(("ws://", "wss://")):
            clean = "ws://" + clean
        if not clean.endswith("/api/websocket"):
            clean += "/api/websocket"
        return clean

    def _next_id(self) -> int:
        self._msg_id += 1
        return self._msg_id

    def _fail_pending(self) -> None:
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_result({"success": False})
        self._pending.clear()

    def _watched_entities(self) -> list[str]:
        entities = ["sun.sun"]
        for ent in (self.sync_switch, self.mode_select, self.preset_select):
            if ent and ent not in entities:
                entities.append(ent)
        for ent in sorted(self._managed_lights):
            if ent not in entities:
                entities.append(ent)
        for ent in sorted(self._tracking_entities):
            if ent not in entities:
                entities.append(ent)
        return entities

    async def set_managed_lights(self, entities: Sequence[str]) -> None:
        new_set = {e for e in entities if e}
        if new_set == self._managed_lights:
            return
        self._managed_lights = new_set
        if self.connected:
            await self._subscribe_entity_triggers()

    def suppress_override_briefly(self, duration_sec: float = 2.5) -> None:
        """Temporarily ignores external-change detection during scene restore/identify."""
        self._suppress_override_until = max(
            self._suppress_override_until, time.monotonic() + duration_sec
        )

    async def run_forever(self) -> None:
        self._stop_event.clear()
        attempt = 0
        while not self._stop_event.is_set():
            try:
                async with websockets.connect(
                    self.ws_url,
                    max_size=16 * 1024 * 1024,
                    open_timeout=10.0,
                    close_timeout=5.0,
                    ping_interval=20.0,
                    ping_timeout=20.0,
                ) as ws:
                    self._ws = ws
                    await self._authenticate(ws)
                    self.connected = True
                    self.last_error = None
                    attempt = 0
                    logger.info("Connected to Home Assistant WebSocket: %s", self.ws_url)

                    reader = asyncio.create_task(self._read_loop(ws), name="ha_ws_reader")
                    try:
                        await self._bootstrap_connection()
                        await reader
                    finally:
                        if not reader.done():
                            reader.cancel()
                            with contextlib.suppress(asyncio.CancelledError):
                                await reader
            except asyncio.CancelledError:
                break
            except (WebSocketException, OSError, TimeoutError, RuntimeError, ValueError) as exc:
                self.last_error = str(exc)
                logger.warning("Home Assistant connection lost: %s", exc)
            finally:
                self.connected = False
                self._ws = None
                self._trigger_sub_id = None
                self._fail_pending()

            if self._stop_event.is_set():
                break
            if self._reconnect_now.is_set():
                self._reconnect_now.clear()
                attempt = 0
                continue
            attempt += 1
            base_delay = min(30.0, 1.0 * (2 ** min(attempt - 1, 5)))
            delay = base_delay * _JITTER_RNG.uniform(0.8, 1.2)
            logger.debug("Reconnecting to HA in %.2fs (attempt %d)", delay, attempt)
            stop_wait = asyncio.create_task(self._stop_event.wait())
            reconn_wait = asyncio.create_task(self._reconnect_now.wait())
            try:
                done, pending = await asyncio.wait(
                    {stop_wait, reconn_wait},
                    timeout=delay,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task
                if reconn_wait in done:
                    self._reconnect_now.clear()
                    attempt = 0
            except asyncio.CancelledError:
                stop_wait.cancel()
                reconn_wait.cancel()
                raise

        await self._stop_workers()

    async def _read_loop(self, ws: ClientConnection) -> None:
        async for raw_msg in ws:
            try:
                payload = json.loads(raw_msg)
            except json.JSONDecodeError as exc:
                logger.debug("Invalid JSON from HA: %s", exc)
                continue
            if isinstance(payload, dict):
                await self._handle_message(payload)

    async def _bootstrap_connection(self) -> None:
        await self._subscribe_entity_triggers()
        await self._fetch_initial_states()
        if self.on_connected is not None:
            await self.on_connected()

    async def stop(self) -> None:
        self._stop_event.set()
        await self._stop_workers()
        if self._ws is not None:
            with contextlib.suppress(WebSocketException, OSError):
                await self._ws.close()

    async def reconfigure(
        self,
        *,
        url: str | None = None,
        token: str | None = None,
        sync_switch: str | None = None,
        mode_select: str | None = None,
        preset_select: str | None = None,
        update_helpers: bool = False,
        force_reconnect: bool = False,
    ) -> None:
        """Updates HA connection parameters and reconnects immediately if needed."""
        need_reconnect = force_reconnect
        if url is not None:
            new_ws_url = self._build_ws_url(url)
            if new_ws_url != self.ws_url:
                self.ws_url = new_ws_url
                need_reconnect = True
        if token is not None and token != self.token:
            self.token = token
            need_reconnect = True

        helpers_changed = False
        if update_helpers:
            new_sync = sync_switch or None
            new_mode = mode_select or None
            new_preset = preset_select or None
            if (
                new_sync != self.sync_switch
                or new_mode != self.mode_select
                or new_preset != self.preset_select
            ):
                self.sync_switch = new_sync
                self.mode_select = new_mode
                self.preset_select = new_preset
                helpers_changed = True

        if need_reconnect:
            self.last_error = None
            self._reconnect_now.set()
            if self._ws is not None:
                with contextlib.suppress(WebSocketException, OSError):
                    await self._ws.close()
        elif helpers_changed and self.connected:
            await self._subscribe_entity_triggers()

    async def _stop_workers(self) -> None:
        for task in list(self._deferred_override_tasks):
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self._deferred_override_tasks.clear()
        for worker in list(self._workers.values()):
            await worker.stop()
        self._workers.clear()

    async def remove_entity_worker(self, entity_id: str) -> None:
        worker = self._workers.pop(entity_id, None)
        self._recent_commands.pop(entity_id, None)
        self._recent_history.pop(entity_id, None)
        if worker is not None:
            await worker.stop()

    def clear_light_queues(self) -> None:
        for worker in self._workers.values():
            worker.clear_pending()

    def get_telemetry(self) -> dict[str, dict[str, float | int]]:
        result: dict[str, dict[str, float | int]] = {}
        for entity_id, worker in self._workers.items():
            t = worker.telemetry()
            result[entity_id] = {
                "latency_ms": t.latency_ms,
                "sent_count": t.sent_count,
                "dropped_count": t.dropped_count,
            }
        return result

    async def _authenticate(self, ws: ClientConnection) -> None:
        async with asyncio.timeout(10.0):
            raw_hello = await ws.recv()
        hello = json.loads(raw_hello)
        if hello.get("type") != "auth_required":
            raise RuntimeError(f"Unexpected HA greeting: {hello}")

        async with asyncio.timeout(10.0):
            await ws.send(json.dumps({"type": "auth", "access_token": self.token}))
            raw_reply = await ws.recv()
        reply = json.loads(raw_reply)
        if reply.get("type") != "auth_ok":
            raise RuntimeError(f"HA authentication failed: {reply.get('message', reply)}")

    async def _subscribe_entity_triggers(self) -> None:
        if self._trigger_sub_id is not None:
            await self._send_wait(
                {"type": "unsubscribe_events", "subscription": self._trigger_sub_id},
                max_wait=2.0,
            )
            self._trigger_sub_id = None

        entities = self._watched_entities()
        res = await self._send_wait(
            {
                "type": "subscribe_trigger",
                "trigger": {"trigger": "state", "entity_id": entities},
            },
            max_wait=5.0,
        )
        if not res.get("success", False):
            logger.warning("subscribe_trigger rejected (%s); retrying legacy key.", res)
            res = await self._send_wait(
                {
                    "type": "subscribe_trigger",
                    "trigger": {"platform": "state", "entity_id": entities},
                },
                max_wait=5.0,
            )
        if res.get("success", False) and isinstance(res.get("id"), int):
            self._trigger_sub_id = int(res["id"])

    def is_entity_available(self, entity_id: str) -> bool:
        if not entity_id:
            return False
        return self._entity_available.get(entity_id, True)

    def supports_color_temp(self, entity_id: str) -> bool:
        if not entity_id:
            return False
        return self._entity_supports_color_temp.get(entity_id, True)

    def get_entity_state(self, entity_id: str) -> dict[str, Any] | None:
        if not entity_id:
            return None
        st = self._entity_states.get(entity_id)
        return dict(st) if st is not None else None

    def get_all_light_states(self) -> dict[str, dict[str, Any]]:
        return {k: dict(v) for k, v in self._entity_states.items()}

    @classmethod
    def _normalize_ha_light_state(cls, state_obj: dict[str, Any]) -> dict[str, Any]:
        raw_state = state_obj.get("state")
        state_str = str(raw_state).lower() if raw_state is not None else "unavailable"
        available = state_str not in ("", "unavailable", "unknown")
        is_on = state_str == "on"
        attrs_raw = state_obj.get("attributes")
        attrs = attrs_raw if isinstance(attrs_raw, dict) else {}

        color_mode_raw = attrs.get("color_mode")
        color_mode = str(color_mode_raw) if isinstance(color_mode_raw, str) else None
        kelvin_raw = attrs.get("color_temp_kelvin")
        kelvin = int(round(float(kelvin_raw))) if isinstance(kelvin_raw, (int, float)) else None

        if is_on:
            bri_raw = attrs.get("brightness")
            brightness = (
                max(0, min(255, int(round(float(bri_raw)))))
                if isinstance(bri_raw, (int, float))
                else 255
            )
            rep_rgb = cls._extract_reported_rgb(attrs)
            if rep_rgb is not None:
                rgb = [
                    max(0, min(255, rep_rgb[0])),
                    max(0, min(255, rep_rgb[1])),
                    max(0, min(255, rep_rgb[2])),
                ]
            elif kelvin is not None:
                ur, ug, ub = kelvin_to_srgb_unit(float(kelvin))
                rgb = [
                    max(0, min(255, int(round(ur * 255.0)))),
                    max(0, min(255, int(round(ug * 255.0)))),
                    max(0, min(255, int(round(ub * 255.0)))),
                ]
            else:
                rgb = [255, 244, 228]
        else:
            brightness = 0
            rgb = [0, 0, 0]

        last_updated = str(
            state_obj.get("last_updated") or state_obj.get("last_changed") or ""
        )
        return {
            "state": state_str,
            "is_on": is_on,
            "available": available,
            "brightness": brightness,
            "rgb": rgb,
            "color_temp_kelvin": kelvin,
            "color_mode": color_mode,
            "last_updated": last_updated or None,
        }

    def _cache_light_state(
        self, entity_id: str, state_obj: dict[str, Any]
    ) -> dict[str, Any] | None:
        if not entity_id.startswith("light."):
            return None
        norm = self._normalize_ha_light_state(state_obj)
        self._entity_states[entity_id] = norm
        return norm

    def _update_entity_availability(self, entity_id: str, state_obj: dict[str, Any]) -> bool:
        """Tracks HA entity availability and clears queued commands when unavailable."""
        if not entity_id.startswith("light."):
            return True
        state_val = state_obj.get("state")
        is_avail = state_val not in (None, "unavailable", "unknown")
        prev = self._entity_available.get(entity_id)
        self._entity_available[entity_id] = is_avail
        if not is_avail:
            worker = self._workers.get(entity_id)
            if worker is not None:
                worker.clear_pending()
            if prev is not False:
                logger.info(
                    "Light %s is %s in Home Assistant; pausing commands until it recovers.",
                    entity_id,
                    state_val or "missing",
                )
        elif prev is False:
            logger.info(
                "Light %s is available again in Home Assistant; resuming commands.", entity_id
            )
            return True
        return False

    @staticmethod
    def _is_tracking_domain(entity_id: str) -> bool:
        return entity_id.startswith(("person.", "device_tracker.", "zone.", "automation."))

    def _cache_tracking_entity(self, entity_id: str, state_obj: dict[str, Any]) -> None:
        if not self._is_tracking_domain(entity_id):
            return
        attrs_raw = state_obj.get("attributes")
        attrs = attrs_raw if isinstance(attrs_raw, dict) else {}
        domain = entity_id.split(".", 1)[0]
        raw_lat = attrs.get("latitude")
        raw_lon = attrs.get("longitude")
        lat = float(raw_lat) if isinstance(raw_lat, (int, float)) else None
        lon = float(raw_lon) if isinstance(raw_lon, (int, float)) else None
        raw_acc = attrs.get("gps_accuracy")
        acc = float(raw_acc) if isinstance(raw_acc, (int, float)) else None
        raw_rad = attrs.get("radius")
        rad = float(raw_rad) if isinstance(raw_rad, (int, float)) else None
        self._tracking_entities[entity_id] = {
            "entity_id": entity_id,
            "domain": domain,
            "name": str(attrs.get("friendly_name") or entity_id),
            "state": str(state_obj.get("state") or "unknown"),
            "latitude": lat,
            "longitude": lon,
            "gps_accuracy": acc,
            "radius": rad,
            "source": str(attrs.get("source") or "") or None,
            "last_changed": state_obj.get("last_changed") or state_obj.get("last_updated"),
            "last_triggered": attrs.get("last_triggered"),
        }

    def get_tracking_snapshot(self) -> dict[str, list[dict[str, Any]]]:
        trackers: list[dict[str, Any]] = []
        zones: list[dict[str, Any]] = []
        automations: list[dict[str, Any]] = []
        for item in self._tracking_entities.values():
            dom = item["domain"]
            if dom in ("device_tracker", "person"):
                trackers.append(dict(item))
            elif dom == "zone":
                zones.append(dict(item))
            elif dom == "automation":
                automations.append(dict(item))
        trackers.sort(
            key=lambda x: (
                0 if (x["latitude"] is not None and x["longitude"] is not None) else 1,
                0 if x["domain"] == "device_tracker" else 1,
                x["name"].lower(),
            )
        )
        zones.sort(key=lambda x: x["name"].lower())
        automations.sort(key=lambda x: x["name"].lower())
        return {
            "trackers": trackers,
            "zones": zones,
            "automations": automations,
        }

    def _cache_entity_features(self, entity_id: str, state_obj: dict[str, Any]) -> None:
        if not entity_id.startswith("light."):
            return
        attrs = state_obj.get("attributes")
        if not isinstance(attrs, dict):
            return
        features = attrs.get("supported_features")
        if isinstance(features, (int, float)):
            # Home Assistant LightEntityFeature.TRANSITION == 32
            self._entity_supports_transition[entity_id] = bool(int(features) & 32)
        modes_raw = attrs.get("supported_color_modes")
        if isinstance(modes_raw, list) and modes_raw:
            modes = {str(m).lower() for m in modes_raw}
            self._entity_supports_color_temp[entity_id] = "color_temp" in modes

    async def _fetch_initial_states(self) -> None:
        res = await self._send_wait({"type": "get_states"}, max_wait=5.0)
        states = res.get("result")
        if not isinstance(states, list):
            return
        seen_lights: set[str] = set()
        non_light = {
            e for e in ("sun.sun", self.sync_switch, self.mode_select, self.preset_select) if e
        }
        for item in states:
            if not isinstance(item, dict):
                continue
            entity_id = item.get("entity_id")
            if isinstance(entity_id, str):
                if entity_id.startswith("light."):
                    seen_lights.add(entity_id)
                    self._update_entity_availability(entity_id, item)
                    live = self._cache_light_state(entity_id, item)
                    if (
                        live is not None
                        and entity_id in self._managed_lights
                        and self.on_light_state_changed is not None
                    ):
                        await self.on_light_state_changed(entity_id, dict(live))
                elif self._is_tracking_domain(entity_id):
                    self._cache_tracking_entity(entity_id, item)
                self._cache_entity_features(entity_id, item)
            if entity_id in non_light:
                await self._dispatch_entity_state(str(entity_id), item, is_initial=True)
        for ent in self._managed_lights:
            if ent.startswith("light.") and ent not in seen_lights:
                self._update_entity_availability(ent, {"state": None})
                live = self._cache_light_state(ent, {"state": None})
                if live is not None and self.on_light_state_changed is not None:
                    await self.on_light_state_changed(ent, dict(live))

    async def discover_lights(self) -> list[dict[str, Any]]:
        """Queries HA for all light.* entities with friendly names and color capabilities."""
        res = await self._send_wait({"type": "get_states"}, max_wait=5.0)
        states = res.get("result")
        if not isinstance(states, list):
            return []

        discovered: list[dict[str, Any]] = []
        for item in states:
            if not isinstance(item, dict):
                continue
            entity_id = item.get("entity_id")
            if not isinstance(entity_id, str) or not entity_id.startswith("light."):
                continue
            attrs = item.get("attributes")
            attr_map = attrs if isinstance(attrs, dict) else {}
            state_val = str(item.get("state") or "unknown")
            self._update_entity_availability(entity_id, item)
            self._cache_light_state(entity_id, item)
            self._cache_entity_features(entity_id, item)
            modes_raw = attr_map.get("supported_color_modes")
            modes = [str(m) for m in modes_raw] if isinstance(modes_raw, list) else []
            capability = resolve_color_capability(modes)
            min_k = attr_map.get("min_color_temp_kelvin")
            max_k = attr_map.get("max_color_temp_kelvin")
            discovered.append(
                {
                    "entity_id": entity_id,
                    "name": str(attr_map.get("friendly_name") or entity_id),
                    "state": state_val,
                    "available": state_val not in ("unavailable", "unknown"),
                    "supported_color_modes": modes,
                    "color_capability": capability,
                    "min_kelvin": int(min_k) if isinstance(min_k, (int, float)) else 2000,
                    "max_kelvin": int(max_k) if isinstance(max_k, (int, float)) else 6500,
                }
            )
        discovered.sort(key=lambda d: str(d["name"]).lower())
        return discovered

    async def identify_light(
        self,
        entity_id: str,
        capability: ColorCapability = "rgb",
    ) -> bool:
        """Flashes a single light twice and restores its previous state."""
        if not entity_id or not self.connected or not self.is_entity_available(entity_id):
            return False
        self.suppress_override_briefly(3.5)
        scene_id = "mac_ambient_identify"
        snap_ok = await self.snapshot_lights([entity_id], scene_id=scene_id)
        try:
            for _ in range(2):
                await self.set_light_immediate(
                    entity_id, (255, 255, 255), 255, transition=0.0, capability=capability
                )
                await asyncio.sleep(0.38)
                await self.set_light_immediate(
                    entity_id, (0, 0, 0), 0, transition=0.0, turn_off=True, capability=capability
                )
                await asyncio.sleep(0.32)
        finally:
            if snap_ok:
                await self.restore_lights(scene_id=scene_id, transition=0.2)
        return True

    @staticmethod
    def _normalize_rgb_full_value(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
        """Normalizes RGB to max(R, G, B) == 255 to match HA's hs/xy rgb_color reporting."""
        r, g, b = int(rgb[0]), int(rgb[1]), int(rgb[2])
        peak = max(r, g, b)
        if peak <= 0:
            return (0, 0, 0)
        scale = 255.0 / float(peak)
        return (
            min(255, int(round(r * scale))),
            min(255, int(round(g * scale))),
            min(255, int(round(b * scale))),
        )

    @staticmethod
    def _extract_reported_rgb(attrs: dict[str, Any]) -> tuple[int, int, int] | None:
        rep_rgb = attrs.get("rgb_color")
        if isinstance(rep_rgb, (list, tuple)) and len(rep_rgb) == 3:
            try:
                return (int(rep_rgb[0]), int(rep_rgb[1]), int(rep_rgb[2]))
            except (TypeError, ValueError):
                pass
        rep_hs = attrs.get("hs_color")
        if isinstance(rep_hs, (list, tuple)) and len(rep_hs) == 2:
            try:
                h = float(rep_hs[0]) % 360.0
                s = max(0.0, min(100.0, float(rep_hs[1])))
                r, g, b = colorsys.hsv_to_rgb(h / 360.0, s / 100.0, 1.0)
                return (int(round(r * 255.0)), int(round(g * 255.0)), int(round(b * 255.0)))
            except (TypeError, ValueError):
                pass
        return None

    @staticmethod
    def _visual_signature(state_obj: dict[str, Any] | None) -> tuple[Any, ...] | None:
        if not isinstance(state_obj, dict):
            return None
        state_val = state_obj.get("state")
        attrs_raw = state_obj.get("attributes")
        attrs = attrs_raw if isinstance(attrs_raw, dict) else {}
        bri = attrs.get("brightness")
        rgb = attrs.get("rgb_color")
        hs = attrs.get("hs_color")
        kelvin = attrs.get("color_temp_kelvin")
        return (
            state_val,
            int(bri) if isinstance(bri, (int, float)) else None,
            (
                tuple(int(x) for x in rgb)
                if isinstance(rgb, (list, tuple)) and len(rgb) == 3
                else None
            ),
            (
                (round(float(hs[0]), 1), round(float(hs[1]), 1))
                if isinstance(hs, (list, tuple)) and len(hs) == 2
                else None
            ),
            int(kelvin) if isinstance(kelvin, (int, float)) else None,
        )

    @classmethod
    def _brightness_matches_command(cls, cmd: LightCommand, attrs: dict[str, Any]) -> bool:
        if cmd.on_off_only or cmd.hs_no_brightness or cmd.capability == "onoff":
            return True
        rep_bri = attrs.get("brightness")
        if not isinstance(rep_bri, (int, float)):
            return True
        actual_bri = int(rep_bri)
        # Tuya bulbs commonly clamp low brightness values (1..25) to ~10% (26)
        if cmd.brightness <= 25 and actual_bri <= 38:
            return True
        return abs(actual_bri - cmd.brightness) <= 42

    @classmethod
    def _color_matches_command(cls, cmd: LightCommand, attrs: dict[str, Any]) -> bool:
        if cmd.on_off_only or cmd.capability in ("onoff", "brightness"):
            return True
        if cmd.color_temp_kelvin is not None or cmd.capability == "color_temp":
            rep_k = attrs.get("color_temp_kelvin")
            if isinstance(rep_k, (int, float)):
                target_k = (
                    int(cmd.color_temp_kelvin)
                    if cmd.color_temp_kelvin is not None
                    else estimate_kelvin_from_rgb(cmd.rgb, cmd.min_kelvin, cmd.max_kelvin)
                )
                return abs(int(rep_k) - target_k) <= 500
            return True

        rep_rgb = cls._extract_reported_rgb(attrs)
        if rep_rgb is None:
            return True
        raw_diff = max(abs(rep_rgb[i] - cmd.rgb[i]) for i in range(3))
        if raw_diff <= 55:
            return True
        # Home Assistant normalizes rgb_color to V=100% (max channel = 255) in hs/xy color modes
        norm_rep = cls._normalize_rgb_full_value(rep_rgb)
        norm_cmd = cls._normalize_rgb_full_value(cmd.rgb)
        norm_diff = max(abs(norm_rep[i] - norm_cmd[i]) for i in range(3))
        return norm_diff <= 65

    @classmethod
    def _state_matches_command(
        cls, cmd: LightCommand, actual_on: bool, attrs: dict[str, Any] | None
    ) -> bool:
        expected_on = not (cmd.turn_off or cmd.brightness <= 0)
        if actual_on != expected_on:
            return False
        if not actual_on or cmd.on_off_only or not isinstance(attrs, dict):
            return True
        return cls._brightness_matches_command(cmd, attrs) and cls._color_matches_command(
            cmd, attrs
        )

    @classmethod
    def _state_matches_split_history(
        cls, cmds: Sequence[LightCommand], actual_on: bool, attrs: dict[str, Any] | None
    ) -> bool:
        """Matches Tuya Local split-DPS packets (brightness from cmd N + color from cmd N-1)."""
        matching_power = [
            c for c in cmds if (not (c.turn_off or c.brightness <= 0)) == actual_on
        ]
        if not matching_power:
            return False
        if not actual_on or not isinstance(attrs, dict):
            return True
        bri_ok = any(cls._brightness_matches_command(c, attrs) for c in matching_power)
        col_ok = any(cls._color_matches_command(c, attrs) for c in matching_power)
        return bri_ok and col_ok

    def _is_external_light_change(
        self,
        entity_id: str,
        state_obj: dict[str, Any],
        now: float | None = None,
        from_state: dict[str, Any] | None = None,
    ) -> bool:
        """Distinguishes user-initiated HA/device changes from our own commands & Tuya echoes."""
        ts = time.monotonic() if now is None else now
        if ts < self._suppress_override_until:
            return False

        expired = [cid for cid, exp in self._own_contexts.items() if exp < ts]
        for cid in expired:
            self._own_contexts.pop(cid, None)

        ctx = state_obj.get("context")
        ctx_id = ctx.get("id") if isinstance(ctx, dict) else None
        ctx_parent_id = ctx.get("parent_id") if isinstance(ctx, dict) else None
        ctx_user_id = ctx.get("user_id") if isinstance(ctx, dict) else None

        # 1) Exact match against our own WS call_service context (or child context)
        if isinstance(ctx_id, str) and ctx_id in self._own_contexts:
            return False
        if isinstance(ctx_parent_id, str) and ctx_parent_id in self._own_contexts:
            return False

        new_state = state_obj.get("state")
        if new_state in (None, "unavailable", "unknown"):
            return False

        # 2) Ignore reconnection recovery (unavailable/unknown -> on/off) and no-op metadata updates
        if isinstance(from_state, dict):
            prev_state = from_state.get("state")
            if prev_state in (None, "unavailable", "unknown"):
                return False
            if self._visual_signature(from_state) == self._visual_signature(state_obj):
                return False

        hist = list(self._recent_history.get(entity_id, ()))
        if not hist:
            recent = self._recent_commands.get(entity_id)
            if recent is None:
                return False
            hist = [recent]

        actual_on = new_state == "on"
        attrs_raw = state_obj.get("attributes")
        attrs = attrs_raw if isinstance(attrs_raw, dict) else None

        has_ha_actor = bool(
            (isinstance(ctx_user_id, str) and ctx_user_id)
            or (isinstance(ctx_parent_id, str) and ctx_parent_id)
        )

        # 3) Explicit HA actor (HA UI, Mobile App, Voice, Automation, Script, Scene)
        if has_ha_actor:
            # Safety net: if the same token user sent an identical command in the last 1.5s
            # and the RPC result timed out before recording ctx_id, don't false-positive.
            if isinstance(ctx_user_id, str) and ctx_user_id == self._own_user_id:
                very_recent = [c_cmd for c_ts, c_cmd in hist if (ts - c_ts) <= 1.5]
                if very_recent and any(
                    self._state_matches_command(c_cmd, actual_on, attrs)
                    for c_cmd in reversed(very_recent)
                ):
                    return False
            return True

        # 4) Device-originated push (user_id=None, parent_id=None):
        #    Tuya Local / Zigbee async DPS feedback, polling heartbeats, or physical switch.
        recent_cmds = [c_cmd for c_ts, c_cmd in hist if (ts - c_ts) <= 8.0]
        if recent_cmds:
            for c_cmd in reversed(recent_cmds):
                if self._state_matches_command(c_cmd, actual_on, attrs):
                    return False
            if self._state_matches_split_history(recent_cmds, actual_on, attrs):
                return False

            # Physical switch turned OFF while we only sent ON commands -> genuine manual override
            if not actual_on:
                return True

            # Light is STILL ON while we are actively streaming commands within the last 8.0s.
            # Tuya Local frequently pushes intermediate transition, color-mode, and quantized
            # DPS telemetry frames with user_id=None; treat those as device feedback, not override.
            has_recent_on = any(not (c.turn_off or c.brightness <= 0) for c in recent_cmds)
            return not has_recent_on

        # 5) Settled state (> 8.0s since last command): periodic heartbeat matching our last
        #    command is ignored; genuine divergence (e.g. physical dimmer / Tuya app) triggers.
        _latest_ts, latest_cmd = hist[-1]
        return not self._state_matches_command(latest_cmd, actual_on, attrs)

    async def _verify_external_change_after_inflight(
        self,
        entity_id: str,
        state_obj: dict[str, Any],
        from_state: dict[str, Any] | None,
        event_ts: float,
    ) -> None:
        """Waits for any in-flight call_service on entity_id so its context.id is recorded first."""
        done_evt = self._inflight_done.get(entity_id)
        if done_evt is not None and self._inflight_counts.get(entity_id, 0) > 0:
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(1.5):
                    await done_evt.wait()
        if (
            entity_id in self._managed_lights
            and self.on_external_light_change is not None
            and self._is_external_light_change(
                entity_id, state_obj, now=event_ts, from_state=from_state
            )
        ):
            await self.on_external_light_change(entity_id, state_obj)

    async def _handle_message(self, msg: dict[str, Any]) -> None:
        msg_type = msg.get("type")
        if msg_type == "result":
            # Record context.id synchronously BEFORE yielding to avoid event/result race
            self._record_response_context(msg)
            msg_id = msg.get("id")
            if isinstance(msg_id, int):
                fut = self._pending.pop(msg_id, None)
                if fut is not None and not fut.done():
                    fut.set_result(msg)
            return

        if msg_type != "event":
            return
        event = msg.get("event")
        if not isinstance(event, dict):
            return
        variables = event.get("variables")
        if not isinstance(variables, dict):
            return
        trigger = variables.get("trigger")
        if not isinstance(trigger, dict):
            return

        entity_id = trigger.get("entity_id")
        to_state = trigger.get("to_state")
        from_state = trigger.get("from_state")
        if isinstance(entity_id, str) and isinstance(to_state, dict):
            await self._dispatch_entity_state(
                entity_id,
                to_state,
                from_state=from_state if isinstance(from_state, dict) else None,
                is_initial=False,
            )

    async def _dispatch_entity_state(
        self,
        entity_id: str,
        state_obj: dict[str, Any],
        is_initial: bool = False,
        from_state: dict[str, Any] | None = None,
    ) -> None:
        recovered = self._update_entity_availability(entity_id, state_obj)
        live_state = self._cache_light_state(entity_id, state_obj)
        self._cache_tracking_entity(entity_id, state_obj)
        self._cache_entity_features(entity_id, state_obj)
        if (
            live_state is not None
            and entity_id in self._managed_lights
            and self.on_light_state_changed is not None
        ):
            await self.on_light_state_changed(entity_id, dict(live_state))
        if recovered and not is_initial and self.on_light_available is not None:
            await self.on_light_available(entity_id)
        state_val = state_obj.get("state")
        if state_val in (None, "unavailable", "unknown"):
            if entity_id == "sun.sun" and self.on_sun_elevation is not None:
                await self.on_sun_elevation(None)
            return

        if entity_id == "sun.sun" and self.on_sun_elevation is not None:
            attrs = state_obj.get("attributes")
            elev = attrs.get("elevation") if isinstance(attrs, dict) else None
            try:
                parsed = float(elev) if elev is not None else None
            except (TypeError, ValueError):
                parsed = None
            await self.on_sun_elevation(parsed)
            return

        if self.sync_switch and entity_id == self.sync_switch and self.on_remote_toggle:
            if not is_initial and state_val in ("on", "off"):
                await self.on_remote_toggle(state_val == "on")
            return

        if self.mode_select and entity_id == self.mode_select and self.on_remote_mode:
            if (
                not is_initial
                and isinstance(state_val, str)
                and state_val
                in (
                    "ambient",
                    "bias",
                    "music",
                    "accent",
                    "scenes",
                )
            ):
                await self.on_remote_mode(state_val)
            return

        if (
            self.preset_select
            and entity_id == self.preset_select
            and self.on_remote_preset
            and not is_initial
            and isinstance(state_val, str)
        ):
            await self.on_remote_preset(state_val)
            return

        if (
            not is_initial
            and entity_id in self._managed_lights
            and self.on_external_light_change is not None
        ):
            ctx = state_obj.get("context")
            ctx_id = ctx.get("id") if isinstance(ctx, dict) else None
            if (
                self._inflight_counts.get(entity_id, 0) > 0
                and not (isinstance(ctx_id, str) and ctx_id in self._own_contexts)
            ):
                event_ts = time.monotonic()
                task = asyncio.create_task(
                    self._verify_external_change_after_inflight(
                        entity_id, state_obj, from_state, event_ts
                    ),
                    name=f"ha_verify_override_{entity_id}",
                )
                self._deferred_override_tasks.add(task)
                task.add_done_callback(self._deferred_override_tasks.discard)
                return

            if self._is_external_light_change(entity_id, state_obj, from_state=from_state):
                await self.on_external_light_change(entity_id, state_obj)

    async def _send_raw(self, payload: dict[str, Any]) -> bool:
        ws = self._ws
        if ws is None or not self.connected:
            return False
        async with self._send_lock:
            try:
                async with asyncio.timeout(3.0):
                    await ws.send(json.dumps(payload))
                return True
            except (ConnectionClosed, WebSocketException, OSError, TimeoutError) as exc:
                logger.warning("WS send failed: %s", exc)
                self.connected = False
                with contextlib.suppress(WebSocketException, OSError):
                    await ws.close()
                return False

    async def _send_wait(self, payload: dict[str, Any], max_wait: float = 2.5) -> dict[str, Any]:
        if self._ws is None or not self.connected:
            return {"success": False}

        msg_id = self._next_id()
        full_payload = {**payload, "id": msg_id}
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[msg_id] = fut

        sent = await self._send_raw(full_payload)
        if not sent:
            self._pending.pop(msg_id, None)
            return {"success": False}

        try:
            async with asyncio.timeout(max_wait):
                res = await fut
                self._record_response_context(res)
                return res
        except TimeoutError:
            self._pending.pop(msg_id, None)
            return {"success": False}

    def _record_response_context(self, res: dict[str, Any]) -> None:
        result_obj = res.get("result")
        if not isinstance(result_obj, dict):
            return
        ctx = result_obj.get("context")
        if not isinstance(ctx, dict):
            return
        ctx_id = ctx.get("id")
        if isinstance(ctx_id, str) and ctx_id:
            self._own_contexts[ctx_id] = time.monotonic() + 60.0
        ctx_user_id = ctx.get("user_id")
        if isinstance(ctx_user_id, str) and ctx_user_id:
            self._own_user_id = ctx_user_id

    async def call_service_wait(
        self,
        domain: str,
        service: str,
        service_data: dict[str, Any],
        max_wait: float = 2.5,
    ) -> bool:
        res = await self._send_wait(
            {
                "type": "call_service",
                "domain": domain,
                "service": service,
                "service_data": service_data,
            },
            max_wait=max_wait,
        )
        return bool(res.get("success", False))

    async def snapshot_lights(
        self, entities: Sequence[str], scene_id: str = "mac_ambient_snapshot"
    ) -> bool:
        valid = [e for e in entities if e and self.is_entity_available(e)]
        if not valid:
            return False
        return await self.call_service_wait(
            "scene",
            "create",
            {"scene_id": scene_id, "snapshot_entities": valid},
            max_wait=3.0,
        )

    async def restore_lights(
        self, scene_id: str = "mac_ambient_snapshot", transition: float = 0.4
    ) -> bool:
        self.suppress_override_briefly(3.0)
        self.clear_light_queues()
        data: dict[str, Any] = {"entity_id": f"scene.{scene_id}"}
        if transition > 0:
            data["transition"] = transition
        return await self.call_service_wait("scene", "turn_on", data, max_wait=3.0)

    def enqueue_light(
        self,
        entity_id: str,
        rgb: tuple[int, int, int],
        brightness: int,
        transition: float = 0.0,
        turn_off: bool = False,
        color_temp_kelvin: int | None = None,
        capability: ColorCapability = "rgb",
        hs_no_brightness: bool = False,
        on_off_only: bool = False,
        min_kelvin: int = 2000,
        max_kelvin: int = 6500,
    ) -> None:
        if not entity_id or not self.connected or not self.is_entity_available(entity_id):
            return
        worker = self._workers.get(entity_id)
        if worker is None:
            worker = _EntityLightWorker(entity_id, self._execute_light_command)
            self._workers[entity_id] = worker
        worker.enqueue(
            LightCommand(
                entity_id=entity_id,
                rgb=rgb,
                brightness=brightness,
                transition=transition,
                turn_off=turn_off,
                color_temp_kelvin=color_temp_kelvin,
                capability=capability,
                hs_no_brightness=hs_no_brightness,
                on_off_only=on_off_only,
                min_kelvin=min_kelvin,
                max_kelvin=max_kelvin,
            )
        )

    async def set_light_immediate(
        self,
        entity_id: str,
        rgb: tuple[int, int, int],
        brightness: int,
        transition: float = 0.0,
        turn_off: bool = False,
        color_temp_kelvin: int | None = None,
        capability: ColorCapability = "rgb",
        hs_no_brightness: bool = False,
        on_off_only: bool = False,
        min_kelvin: int = 2000,
        max_kelvin: int = 6500,
    ) -> bool:
        if entity_id in self._workers:
            self._workers[entity_id].clear_pending()
        return await self._execute_light_command(
            LightCommand(
                entity_id=entity_id,
                rgb=rgb,
                brightness=brightness,
                transition=transition,
                turn_off=turn_off,
                color_temp_kelvin=color_temp_kelvin,
                capability=capability,
                hs_no_brightness=hs_no_brightness,
                on_off_only=on_off_only,
                min_kelvin=min_kelvin,
                max_kelvin=max_kelvin,
            )
        )

    async def _execute_light_command(self, cmd: LightCommand) -> bool:
        if not cmd.entity_id or not self.connected or not self.is_entity_available(cmd.entity_id):
            return False
        now_ts = time.monotonic()
        self._recent_commands[cmd.entity_id] = (now_ts, cmd)
        hist = self._recent_history.setdefault(cmd.entity_id, deque(maxlen=64))
        hist.append((now_ts, cmd))

        self._inflight_counts[cmd.entity_id] = self._inflight_counts.get(cmd.entity_id, 0) + 1
        done_evt = self._inflight_done.get(cmd.entity_id)
        if done_evt is None:
            done_evt = asyncio.Event()
            self._inflight_done[cmd.entity_id] = done_evt
        done_evt.clear()

        try:
            supports_trans = self._entity_supports_transition.get(cmd.entity_id, True)
            if cmd.turn_off or cmd.brightness <= 0:
                data: dict[str, Any] = {"entity_id": cmd.entity_id}
                if (
                    cmd.transition > 0
                    and cmd.capability != "onoff"
                    and not cmd.on_off_only
                    and supports_trans
                ):
                    data["transition"] = cmd.transition
                return await self.call_service_wait("light", "turn_off", data, max_wait=2.0)

            data = {"entity_id": cmd.entity_id}
            if cmd.on_off_only:
                return await self.call_service_wait("light", "turn_on", data, max_wait=2.0)
            if cmd.capability != "onoff":
                data["brightness"] = max(1, min(255, cmd.brightness))
                if cmd.transition > 0 and supports_trans:
                    data["transition"] = cmd.transition

            if cmd.capability == "rgb":
                use_native_ct = (
                    cmd.color_temp_kelvin is not None
                    and self._entity_supports_color_temp.get(cmd.entity_id, True)
                )
                if use_native_ct and cmd.color_temp_kelvin is not None:
                    clamped_k = max(cmd.min_kelvin, min(cmd.max_kelvin, int(cmd.color_temp_kelvin)))
                    data["color_temp_kelvin"] = clamped_k
                else:
                    eff_rgb = cmd.rgb
                    if cmd.color_temp_kelvin is not None and not any(eff_rgb):
                        ur, ug, ub = kelvin_to_srgb_unit(float(cmd.color_temp_kelvin))
                        eff_rgb = (
                            max(0, min(255, int(round(ur * 255.0)))),
                            max(0, min(255, int(round(ug * 255.0)))),
                            max(0, min(255, int(round(ub * 255.0)))),
                        )
                    if cmd.hs_no_brightness:
                        hue, sat, _ = colorsys.rgb_to_hsv(
                            eff_rgb[0] / 255.0, eff_rgb[1] / 255.0, eff_rgb[2] / 255.0
                        )
                        data.pop("brightness", None)
                        data["hs_color"] = [round(hue * 360.0, 1), round(sat * 100.0, 1)]
                    else:
                        data["rgb_color"] = [eff_rgb[0], eff_rgb[1], eff_rgb[2]]
            elif cmd.capability == "color_temp":
                kelvin = (
                    int(cmd.color_temp_kelvin)
                    if cmd.color_temp_kelvin is not None
                    else estimate_kelvin_from_rgb(cmd.rgb, cmd.min_kelvin, cmd.max_kelvin)
                )
                data["color_temp_kelvin"] = max(cmd.min_kelvin, min(cmd.max_kelvin, kelvin))

            return await self.call_service_wait("light", "turn_on", data, max_wait=2.0)
        finally:
            remaining = max(0, self._inflight_counts.get(cmd.entity_id, 1) - 1)
            self._inflight_counts[cmd.entity_id] = remaining
            if remaining == 0:
                done_evt.set()

    async def refresh_tracking_states(self) -> None:
        if not self.connected:
            return
        prev_keys = set(self._tracking_entities)
        await self._fetch_initial_states()
        if set(self._tracking_entities) != prev_keys:
            await self._subscribe_entity_triggers()

    async def set_automation_enabled(self, entity_id: str, enabled: bool) -> bool:
        if not self.connected or not entity_id.startswith("automation."):
            return False
        service = "turn_on" if enabled else "turn_off"
        return await self.call_service_wait("automation", service, {"entity_id": entity_id})

    async def trigger_automation(self, entity_id: str) -> bool:
        if not self.connected or not entity_id.startswith("automation."):
            return False
        return await self.call_service_wait("automation", "trigger", {"entity_id": entity_id})

    async def set_sync_switch(self, enabled: bool) -> None:
        if not self.sync_switch or not self.connected:
            return
        domain = self.sync_switch.split(".", 1)[0]
        await self.call_service_wait(
            domain,
            "turn_on" if enabled else "turn_off",
            {"entity_id": self.sync_switch},
            max_wait=2.0,
        )

    async def set_select_option(self, entity_id: str | None, option: str) -> None:
        if not entity_id or not self.connected:
            return
        domain = entity_id.split(".", 1)[0]
        await self.call_service_wait(
            domain,
            "select_option",
            {"entity_id": entity_id, "option": option},
            max_wait=2.0,
        )
