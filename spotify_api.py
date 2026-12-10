from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

SPOTIFY_ACCOUNTS_URL = "https://accounts.spotify.com"
SPOTIFY_API_URL = "https://api.spotify.com/v1"
SPOTIFY_SCOPES = (
    "user-read-playback-state "
    "user-modify-playback-state "
    "user-read-currently-playing "
    "user-library-read "
    "user-library-modify"
)


class SpotifyWebAPIClient:
    """Async Spotify Web API client (stdlib urllib via asyncio.to_thread)."""

    def __init__(
        self,
        client_id: str = "",
        client_secret: str = "",
        refresh_token: str = "",
        on_refresh_token: Callable[[str], None] | None = None,
    ) -> None:
        self.client_id = client_id.strip()
        self.client_secret = client_secret.strip()
        self.refresh_token = refresh_token.strip()
        self._on_refresh_token = on_refresh_token

        self._access_token: str = ""
        self._expires_at_mono: float = 0.0
        self._backoff_until_mono: float = 0.0
        self._last_poll_mono: float = 0.0
        self._last_meta_poll_mono: float = 0.0
        self._liked_cache: dict[str, bool] = {}

        self.last_error: str | None = None
        self.playback: dict[str, Any] | None = None
        self.devices: list[dict[str, Any]] = []
        self.queue: list[dict[str, Any]] = []
        self.is_liked: bool | None = None

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.client_secret)

    @property
    def connected(self) -> bool:
        return bool(self.client_id and self.client_secret and self.refresh_token)

    def update_credentials(
        self,
        *,
        client_id: str | None = None,
        client_secret: str | None = None,
        refresh_token: str | None = None,
    ) -> None:
        if client_id is not None:
            self.client_id = client_id.strip()
        if client_secret is not None:
            self.client_secret = client_secret.strip()
        if refresh_token is not None:
            self.refresh_token = refresh_token.strip()
            self._access_token = ""
            self._expires_at_mono = 0.0
        if not self.connected:
            self.playback = None
            self.devices = []
            self.queue = []
            self.is_liked = None
            self.last_error = None

    def disconnect(self) -> None:
        self.refresh_token = ""
        self._access_token = ""
        self._expires_at_mono = 0.0
        self.playback = None
        self.devices = []
        self.queue = []
        self.is_liked = None
        self.last_error = None
        self._liked_cache.clear()

    def build_authorize_url(self, redirect_uri: str, state: str) -> str:
        params = urllib.parse.urlencode(
            {
                "response_type": "code",
                "client_id": self.client_id,
                "scope": SPOTIFY_SCOPES,
                "redirect_uri": redirect_uri,
                "state": state,
                "show_dialog": "true",
            }
        )
        return f"{SPOTIFY_ACCOUNTS_URL}/authorize?{params}"

    def _basic_auth_header(self) -> str:
        raw = f"{self.client_id}:{self.client_secret}".encode()
        return "Basic " + base64.b64encode(raw).decode("ascii")

    def _token_request_sync(self, form_data: dict[str, str]) -> dict[str, Any]:
        body = urllib.parse.urlencode(form_data).encode("utf-8")
        req = urllib.request.Request(
            f"{SPOTIFY_ACCOUNTS_URL}/api/token",
            data=body,
            headers={
                "Authorization": self._basic_auth_header(),
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": "MacAmbientLight/3.3",
            },
            method="POST",
        )
        try:
            with contextlib.closing(urllib.request.urlopen(req, timeout=8.0)) as resp:
                return dict(json.loads(resp.read().decode("utf-8")))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore")
            raise RuntimeError(f"Spotify auth HTTP {exc.code}: {detail[:240]}") from exc
        except Exception as exc:
            raise RuntimeError(f"Spotify auth failed: {exc}") from exc

    async def exchange_code(self, code: str, redirect_uri: str) -> dict[str, Any]:
        if not self.configured:
            raise RuntimeError("Spotify Client ID and Client Secret must be configured first.")
        data = await asyncio.to_thread(
            self._token_request_sync,
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
            },
        )
        access = str(data.get("access_token") or "")
        refresh = str(data.get("refresh_token") or "")
        expires_in = int(data.get("expires_in") or 3600)
        if not access:
            raise RuntimeError("Spotify did not return an access_token.")
        self._access_token = access
        self._expires_at_mono = time.monotonic() + max(60, expires_in - 60)
        if refresh:
            self.refresh_token = refresh
            if self._on_refresh_token is not None:
                self._on_refresh_token(refresh)
        self.last_error = None
        return data

    async def _ensure_access_token(self) -> str | None:
        if not self.connected:
            return None
        now = time.monotonic()
        if self._access_token and now < self._expires_at_mono:
            return self._access_token
        try:
            data = await asyncio.to_thread(
                self._token_request_sync,
                {
                    "grant_type": "refresh_token",
                    "refresh_token": self.refresh_token,
                },
            )
            access = str(data.get("access_token") or "")
            expires_in = int(data.get("expires_in") or 3600)
            new_refresh = str(data.get("refresh_token") or "")
            if not access:
                self.last_error = "Spotify token refresh returned empty token"
                return None
            self._access_token = access
            self._expires_at_mono = time.monotonic() + max(60, expires_in - 60)
            if new_refresh and new_refresh != self.refresh_token:
                self.refresh_token = new_refresh
                if self._on_refresh_token is not None:
                    self._on_refresh_token(new_refresh)
            self.last_error = None
            return self._access_token
        except Exception as exc:
            self.last_error = str(exc)
            self._backoff_until_mono = time.monotonic() + 15.0
            logger.warning("Spotify token refresh failed: %s", exc)
            return None

    def _api_request_sync(
        self,
        method: str,
        path: str,
        token: str,
        payload: dict[str, Any] | None = None,
    ) -> tuple[int, Any]:
        url = f"{SPOTIFY_API_URL}{path}"
        headers = {
            "Authorization": f"Bearer {token}",
            "User-Agent": "MacAmbientLight/3.3",
        }
        data: bytes | None = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with contextlib.closing(urllib.request.urlopen(req, timeout=6.0)) as resp:
                status = int(getattr(resp, "status", 200))
                raw = resp.read()
                if not raw:
                    return status, None
                return status, json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            if exc.code == 429:
                wait = max(2.0, min(60.0, float(retry_after or 5.0)))
                self._backoff_until_mono = time.monotonic() + wait
            body = exc.read().decode("utf-8", errors="ignore")
            return int(exc.code), body
        except Exception as exc:
            return 0, str(exc)

    async def _api_call(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> tuple[int, Any]:
        token = await self._ensure_access_token()
        if not token:
            return 0, "Not connected"
        status, body = await asyncio.to_thread(
            self._api_request_sync, method, path, token, payload
        )
        if status == 401:
            self._access_token = ""
            self._expires_at_mono = 0.0
            token = await self._ensure_access_token()
            if token:
                status, body = await asyncio.to_thread(
                    self._api_request_sync, method, path, token, payload
                )
        return status, body

    @staticmethod
    def _parse_track_item(item: dict[str, Any]) -> dict[str, Any]:
        artists = ", ".join(
            str(a.get("name") or "") for a in (item.get("artists") or []) if a.get("name")
        )
        album_obj = item.get("album") or {}
        images = album_obj.get("images") or []
        art_url = str(images[0].get("url") or "") if images else ""
        return {
            "track_id": str(item.get("id") or ""),
            "artist": artists,
            "track": str(item.get("name") or ""),
            "album": str(album_obj.get("name") or ""),
            "artwork_url": art_url,
            "duration_sec": round(float(item.get("duration_ms") or 0) / 1000.0, 2),
        }

    async def poll_playback(self, force: bool = False) -> dict[str, Any] | None:
        if not self.connected:
            return None
        now = time.monotonic()
        if not force and now < self._backoff_until_mono:
            return self.playback
        if not force and (now - self._last_poll_mono) < 2.5:
            return self.playback
        self._last_poll_mono = now

        status, data = await self._api_call("GET", "/me/player")
        if status == 204 or (status == 200 and not isinstance(data, dict)):
            self.playback = None
            self.is_liked = None
            self.last_error = None
        elif status == 200 and isinstance(data, dict):
            self.last_error = None
            item = data.get("item") if isinstance(data.get("item"), dict) else None
            dev = data.get("device") if isinstance(data.get("device"), dict) else None
            if item:
                parsed = self._parse_track_item(item)
                self.playback = {
                    **parsed,
                    "is_playing": bool(data.get("is_playing")),
                    "position_sec": round(float(data.get("progress_ms") or 0) / 1000.0, 2),
                    "shuffle": bool(data.get("shuffle_state")),
                    "repeat": str(data.get("repeat_state") or "off"),
                    "device": (
                        {
                            "id": str(dev.get("id") or ""),
                            "name": str(dev.get("name") or "Spotify Connect"),
                            "type": str(dev.get("type") or ""),
                            "volume_percent": dev.get("volume_percent"),
                            "is_active": bool(dev.get("is_active", True)),
                        }
                        if dev
                        else None
                    ),
                    "updated_ts": time.time(),
                }
                tid = parsed["track_id"]
                if tid:
                    if tid in self._liked_cache:
                        self.is_liked = self._liked_cache[tid]
                    else:
                        lk_st, lk_data = await self._api_call(
                            "GET", f"/me/tracks/contains?ids={urllib.parse.quote(tid)}"
                        )
                        if lk_st == 200 and isinstance(lk_data, list) and lk_data:
                            liked = bool(lk_data[0])
                            self._liked_cache[tid] = liked
                            self.is_liked = liked
            else:
                self.playback = None
                self.is_liked = None
        elif status not in (0, 429):
            self.last_error = f"Spotify API HTTP {status}"

        # Refresh devices & queue at a gentler cadence (~10s) or on force
        if force or (now - self._last_meta_poll_mono) >= 10.0:
            self._last_meta_poll_mono = now
            d_st, d_data = await self._api_call("GET", "/me/player/devices")
            if d_st == 200 and isinstance(d_data, dict):
                self.devices = [
                    {
                        "id": str(d.get("id") or ""),
                        "name": str(d.get("name") or "Device"),
                        "type": str(d.get("type") or ""),
                        "is_active": bool(d.get("is_active")),
                        "volume_percent": d.get("volume_percent"),
                    }
                    for d in (d_data.get("devices") or [])
                    if d.get("id")
                ]
            q_st, q_data = await self._api_call("GET", "/me/player/queue")
            if q_st == 200 and isinstance(q_data, dict):
                raw_q = q_data.get("queue") or []
                self.queue = [
                    self._parse_track_item(it)
                    for it in raw_q[:4]
                    if isinstance(it, dict) and it.get("name")
                ]

        return self.playback

    async def media_command(self, cmd: str, position_sec: float | None = None) -> bool:
        if not self.connected:
            return False
        if cmd == "play_pause":
            is_playing = bool((self.playback or {}).get("is_playing"))
            path = "/me/player/pause" if is_playing else "/me/player/play"
            st, _ = await self._api_call("PUT", path)
            ok = st in (200, 202, 204)
        elif cmd == "next":
            st, _ = await self._api_call("POST", "/me/player/next")
            ok = st in (200, 202, 204)
        elif cmd == "prev":
            st, _ = await self._api_call("POST", "/me/player/previous")
            ok = st in (200, 202, 204)
        elif cmd == "seek" and position_sec is not None:
            ms = max(0, int(round(float(position_sec) * 1000.0)))
            st, _ = await self._api_call("PUT", f"/me/player/seek?position_ms={ms}")
            ok = st in (200, 202, 204)
        else:
            return False
        if ok:
            await asyncio.sleep(0.15)
            await self.poll_playback(force=True)
        return ok

    async def set_volume(self, volume_pct: int) -> bool:
        if not self.connected:
            return False
        pct = max(0, min(100, int(volume_pct)))
        st, _ = await self._api_call("PUT", f"/me/player/volume?volume_percent={pct}")
        if st in (200, 202, 204):
            if self.playback and isinstance(self.playback.get("device"), dict):
                self.playback["device"]["volume_percent"] = pct
            return True
        return False

    async def set_shuffle(self, state: bool) -> bool:
        if not self.connected:
            return False
        val = "true" if state else "false"
        st, _ = await self._api_call("PUT", f"/me/player/shuffle?state={val}")
        if st in (200, 202, 204):
            if self.playback:
                self.playback["shuffle"] = bool(state)
            return True
        return False

    async def set_repeat(self, mode: str) -> bool:
        if not self.connected or mode not in ("off", "context", "track"):
            return False
        st, _ = await self._api_call("PUT", f"/me/player/repeat?state={mode}")
        if st in (200, 202, 204):
            if self.playback:
                self.playback["repeat"] = mode
            return True
        return False

    async def set_liked(self, track_id: str, liked: bool) -> bool:
        if not self.connected or not track_id:
            return False
        method = "PUT" if liked else "DELETE"
        st, _ = await self._api_call(
            method, f"/me/tracks?ids={urllib.parse.quote(track_id)}"
        )
        if st in (200, 202, 204):
            self._liked_cache[track_id] = bool(liked)
            if self.playback and self.playback.get("track_id") == track_id:
                self.is_liked = bool(liked)
            return True
        return False

    async def transfer_playback(self, device_id: str) -> bool:
        if not self.connected or not device_id:
            return False
        st, _ = await self._api_call(
            "PUT", "/me/player", payload={"device_ids": [device_id], "play": True}
        )
        if st in (200, 202, 204):
            await asyncio.sleep(0.25)
            await self.poll_playback(force=True)
            return True
        return False

    def status(self) -> dict[str, Any]:
        pb = self.playback or {}
        dev = pb.get("device") if isinstance(pb.get("device"), dict) else None
        cid_hint = (
            f"{self.client_id[:4]}…{self.client_id[-4:]}"
            if len(self.client_id) >= 10
            else ("configured" if self.client_id else "")
        )
        return {
            "configured": self.configured,
            "connected": self.connected,
            "client_id_hint": cid_hint,
            "secret_configured": bool(self.client_secret),
            "active": bool(self.playback),
            "device": dev,
            "devices": list(self.devices),
            "shuffle": bool(pb.get("shuffle", False)),
            "repeat": str(pb.get("repeat") or "off"),
            "volume_percent": dev.get("volume_percent") if dev else None,
            "track_id": str(pb.get("track_id") or ""),
            "album": str(pb.get("album") or ""),
            "is_liked": self.is_liked,
            "queue": list(self.queue),
            "error": self.last_error,
        }
