from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import AppKit
import Foundation
import objc

logger = logging.getLogger(__name__)

HOTKEY_LEGEND: list[dict[str, str]] = [
    {"combo": "⌥⌘A", "action": "mode:ambient", "label": "Tryb Ambient (Ekran)"},
    {"combo": "⌥⌘B", "action": "mode:bias", "label": "Tryb Bias Lighting"},
    {"combo": "⌥⌘M", "action": "mode:music", "label": "Tryb Music Sync FFT"},
    {"combo": "⌥⌘K", "action": "mode:accent", "label": "Tryb Motyw Wiodący"},
    {"combo": "⌥⌘S", "action": "mode:scenes", "label": "Tryb Sceny OKLCH"},
    {"combo": "⌥⌘F", "action": "freeze_accent", "label": "Zamroź / Odmroź motyw"},
    {"combo": "⌥⌘P", "action": "toggle", "label": "Włącz / Wstrzymaj synchronizację"},
]

_HOTKEY_CHAR_MAP: dict[str, str] = {
    "a": "mode:ambient",
    "b": "mode:bias",
    "m": "mode:music",
    "k": "mode:accent",
    "s": "mode:scenes",
    "f": "freeze_accent",
    "p": "toggle",
}


def list_running_macos_apps() -> list[dict[str, str]]:
    """Returns regular GUI applications currently running on macOS."""
    apps: list[dict[str, str]] = []
    seen: set[str] = set()
    try:
        with objc.autorelease_pool():
            ws = AppKit.NSWorkspace.sharedWorkspace()
            for app in ws.runningApplications() or []:
                if int(app.activationPolicy()) != 0:
                    continue
                bundle_id = str(app.bundleIdentifier() or "").strip()
                name = str(app.localizedName() or "").strip()
                if not name or not bundle_id or bundle_id in seen:
                    continue
                seen.add(bundle_id)
                apps.append({"bundle_id": bundle_id, "name": name})
    except Exception as exc:
        logger.debug("Failed to enumerate running macOS apps: %s", exc)
    apps.sort(key=lambda item: item["name"].lower())
    return apps


class _WorkspaceObserver(Foundation.NSObject):  # type: ignore[misc]
    """Bridges macOS sleep/wake/lock and frontmost-app notifications to Python callbacks."""

    def initWithCallbacks_onApp_(
        self,
        on_sleep_change: Callable[[bool], None],
        on_app_change: Callable[[str, str], None],
    ) -> Any:
        self = objc.super(_WorkspaceObserver, self).init()
        if self is None:
            return None
        self._on_sleep_change = on_sleep_change
        self._on_app_change = on_app_change
        return self

    def handleSleep_(self, _notification: Any) -> None:
        logger.info("macOS sleep/screen-lock detected.")
        self._on_sleep_change(True)

    def handleWake_(self, _notification: Any) -> None:
        logger.info("macOS wake/unlock detected.")
        self._on_sleep_change(False)

    def handleAppActivate_(self, notification: Any) -> None:
        info = notification.userInfo()
        if info is None:
            return
        app = info.get(AppKit.NSWorkspaceApplicationKey)
        if app is None:
            return
        bundle_id = str(app.bundleIdentifier() or "")
        app_name = str(app.localizedName() or "")
        self._on_app_change(bundle_id, app_name)


class MacSystemMonitor:
    """Must be started and stopped on the macOS main thread (rumps RunLoop)."""

    def __init__(
        self,
        on_sleep_change: Callable[[bool], None],
        on_app_change: Callable[[str, str], None],
    ) -> None:
        self._on_sleep_change = on_sleep_change
        self._on_app_change = on_app_change
        self._observer: Any = None
        self._started = False

    def start(self) -> None:
        if self._started:
            return
        with objc.autorelease_pool():
            obs = _WorkspaceObserver.alloc().initWithCallbacks_onApp_(
                self._on_sleep_change, self._on_app_change
            )
            ws = AppKit.NSWorkspace.sharedWorkspace()
            ws_nc = ws.notificationCenter()

            for notif in (
                AppKit.NSWorkspaceWillSleepNotification,
                AppKit.NSWorkspaceScreensDidSleepNotification,
            ):
                ws_nc.addObserver_selector_name_object_(obs, "handleSleep:", notif, None)

            for notif in (
                AppKit.NSWorkspaceDidWakeNotification,
                AppKit.NSWorkspaceScreensDidWakeNotification,
            ):
                ws_nc.addObserver_selector_name_object_(obs, "handleWake:", notif, None)

            ws_nc.addObserver_selector_name_object_(
                obs,
                "handleAppActivate:",
                AppKit.NSWorkspaceDidActivateApplicationNotification,
                None,
            )

            dist_nc = Foundation.NSDistributedNotificationCenter.defaultCenter()
            dist_nc.addObserver_selector_name_object_(
                obs, "handleSleep:", "com.apple.screenIsLocked", None
            )
            dist_nc.addObserver_selector_name_object_(
                obs, "handleWake:", "com.apple.screenIsUnlocked", None
            )

            self._observer = obs
            self._started = True

            front = ws.frontmostApplication()
            if front is not None:
                self._on_app_change(
                    str(front.bundleIdentifier() or ""),
                    str(front.localizedName() or ""),
                )

    def stop(self) -> None:
        if not self._started or self._observer is None:
            return
        with objc.autorelease_pool():
            AppKit.NSWorkspace.sharedWorkspace().notificationCenter().removeObserver_(
                self._observer
            )
            Foundation.NSDistributedNotificationCenter.defaultCenter().removeObserver_(
                self._observer
            )
        self._observer = None
        self._started = False


class GlobalHotkeyMonitor:
    """Listens for Option+Command (⌥⌘) shortcuts across macOS on the AppKit RunLoop."""

    def __init__(self, on_action: Callable[[str], None]) -> None:
        self._on_action = on_action
        self._global_monitor: Any = None
        self._local_monitor: Any = None
        self.active: bool = False

    def _match_action(self, event: Any) -> str | None:
        try:
            flags = int(event.modifierFlags())
            req_mask = int(
                AppKit.NSEventModifierFlagOption | AppKit.NSEventModifierFlagCommand
            )
            forbidden_mask = int(
                AppKit.NSEventModifierFlagControl | AppKit.NSEventModifierFlagShift
            )
            if (flags & req_mask) != req_mask or (flags & forbidden_mask) != 0:
                return None
            chars = str(event.charactersIgnoringModifiers() or "").lower()
            return _HOTKEY_CHAR_MAP.get(chars)
        except Exception:
            return None

    def start(self) -> None:
        if self.active:
            return
        try:
            with objc.autorelease_pool():
                mask = int(AppKit.NSEventMaskKeyDown)

                def on_global(event: Any) -> None:
                    action = self._match_action(event)
                    if action is not None:
                        self._on_action(action)

                def on_local(event: Any) -> Any:
                    action = self._match_action(event)
                    if action is not None:
                        self._on_action(action)
                        return None
                    return event

                self._global_monitor = (
                    AppKit.NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(
                        mask, on_global
                    )
                )
                self._local_monitor = (
                    AppKit.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
                        mask, on_local
                    )
                )
                self.active = True
                logger.info("macOS global hotkeys (⌥⌘A/B/M/K/S/F/P) initialized.")
        except Exception as exc:
            logger.warning("Could not register macOS global hotkeys: %s", exc)
            self.active = False

    def stop(self) -> None:
        if not self.active:
            return
        with objc.autorelease_pool():
            if self._global_monitor is not None:
                AppKit.NSEvent.removeMonitor_(self._global_monitor)
                self._global_monitor = None
            if self._local_monitor is not None:
                AppKit.NSEvent.removeMonitor_(self._local_monitor)
                self._local_monitor = None
        self.active = False
