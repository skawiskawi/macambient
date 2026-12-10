from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any

from macambient.core.models import FlashPattern


def parse_color_input(color: Any) -> tuple[int, int, int]:
    """Parses [r, g, b] sequence or '#RRGGBB' hex string into clamped 8-bit RGB tuple."""
    if isinstance(color, str):
        cleaned = color.strip().lstrip("#")
        if len(cleaned) == 6:
            return (
                int(cleaned[0:2], 16),
                int(cleaned[2:4], 16),
                int(cleaned[4:6], 16),
            )
        raise ValueError(f"Unsupported hex color: {color}")
    if isinstance(color, (list, tuple)) and len(color) == 3:
        return (
            max(0, min(255, int(color[0]))),
            max(0, min(255, int(color[1]))),
            max(0, min(255, int(color[2]))),
        )
    raise ValueError(f"Unsupported RGB color: {color}")


@dataclass(slots=True)
class ActiveFlash:
    rgb: tuple[int, int, int]
    brightness: int
    pattern: FlashPattern
    started_mono: float
    duration_sec: float
    target_ids: set[str] | None  # None => all enabled lights


class AlertOverlay:
    """Non-destructive visual alert overlay (pulse / breathe / double_blink)."""

    def __init__(self) -> None:
        self._active: ActiveFlash | None = None

    def trigger(
        self,
        rgb: tuple[int, int, int],
        pattern: FlashPattern = "pulse",
        duration_ms: int = 1400,
        brightness: int = 230,
        light_ids: list[str] | None = None,
        now_mono: float | None = None,
    ) -> None:
        now = time.monotonic() if now_mono is None else now_mono
        dur_sec = max(0.25, min(15.0, float(duration_ms) / 1000.0))
        targets = {lid for lid in light_ids if lid} if light_ids else None
        self._active = ActiveFlash(
            rgb=(
                max(0, min(255, int(rgb[0]))),
                max(0, min(255, int(rgb[1]))),
                max(0, min(255, int(rgb[2]))),
            ),
            brightness=max(1, min(255, int(brightness))),
            pattern=pattern,
            started_mono=now,
            duration_sec=dur_sec,
            target_ids=targets,
        )

    def clear(self) -> None:
        self._active = None

    def is_active(self, now_mono: float | None = None) -> bool:
        if self._active is None:
            return False
        now = time.monotonic() if now_mono is None else now_mono
        if (now - self._active.started_mono) >= self._active.duration_sec:
            self._active = None
            return False
        return True

    def sample(
        self, light_id: str, now_mono: float | None = None
    ) -> tuple[tuple[int, int, int], int] | None:
        """Returns (rgb, brightness) if this light is currently overridden by an alert."""
        if not self.is_active(now_mono=now_mono) or self._active is None:
            return None
        flash = self._active
        if flash.target_ids is not None and light_id not in flash.target_ids:
            return None

        now = time.monotonic() if now_mono is None else now_mono
        progress = max(0.0, min(1.0, (now - flash.started_mono) / flash.duration_sec))

        if flash.pattern == "breathe":
            envelope = math.sin(math.pi * progress) ** 1.4
        elif flash.pattern == "double_blink":
            # Two crisp pulses within [0..0.42] and [0.54..0.96]
            if progress < 0.42:
                envelope = math.sin(math.pi * (progress / 0.42))
            elif 0.54 <= progress <= 0.96:
                envelope = math.sin(math.pi * ((progress - 0.54) / 0.42))
            else:
                envelope = 0.05
        else:
            # pulse: fast attack, smooth exponential tail
            envelope = (
                progress / 0.15
                if progress < 0.15
                else math.exp(-3.2 * (progress - 0.15))
            )

        bri = int(max(1, min(255, round(flash.brightness * max(0.05, min(1.0, envelope))))))
        return flash.rgb, bri

    def telemetry(self, now_mono: float | None = None) -> dict[str, Any]:
        if not self.is_active(now_mono=now_mono) or self._active is None:
            return {"active": False, "pattern": None, "rgb": None}
        return {
            "active": True,
            "pattern": self._active.pattern,
            "rgb": list(self._active.rgb),
        }


class PomodoroManager:
    """Focus timer that triggers gentle ambient alerts on work/break phase transitions."""

    def __init__(self, work_min: int = 25, break_min: int = 5) -> None:
        self.work_min = max(1, min(120, work_min))
        self.break_min = max(1, min(60, break_min))
        self.phase: str = "idle"  # idle | work | break
        self.running: bool = False
        self._remaining_sec: float = float(self.work_min * 60)
        self._last_tick: float | None = None
        self.completed_cycles: int = 0

    def configure(self, work_min: int | None = None, break_min: int | None = None) -> None:
        if work_min is not None:
            self.work_min = max(1, min(120, int(work_min)))
        if break_min is not None:
            self.break_min = max(1, min(60, int(break_min)))
        if self.phase == "idle":
            self._remaining_sec = float(self.work_min * 60)

    def start(self, now_mono: float | None = None) -> None:
        now = time.monotonic() if now_mono is None else now_mono
        if self.phase == "idle":
            self.phase = "work"
            self._remaining_sec = float(self.work_min * 60)
        self.running = True
        self._last_tick = now

    def pause(self, now_mono: float | None = None) -> None:
        self.tick(now_mono=now_mono)
        self.running = False
        self._last_tick = None

    def reset(self) -> None:
        self.phase = "idle"
        self.running = False
        self._remaining_sec = float(self.work_min * 60)
        self._last_tick = None

    def tick(self, now_mono: float | None = None) -> str | None:
        """Advances timer; returns 'break_started' or 'work_started' on phase transition."""
        if not self.running or self.phase == "idle":
            return None
        now = time.monotonic() if now_mono is None else now_mono
        if self._last_tick is None:
            self._last_tick = now
            return None
        dt = max(0.0, now - self._last_tick)
        self._last_tick = now
        self._remaining_sec -= dt
        if self._remaining_sec > 0.0:
            return None

        if self.phase == "work":
            self.completed_cycles += 1
            self.phase = "break"
            self._remaining_sec = float(self.break_min * 60)
            return "break_started"
        self.phase = "work"
        self._remaining_sec = float(self.work_min * 60)
        return "work_started"

    def telemetry(self, now_mono: float | None = None) -> dict[str, Any]:
        if self.running:
            self.tick(now_mono=now_mono)
        rem = max(0, int(math.ceil(self._remaining_sec)))
        return {
            "phase": self.phase,
            "running": self.running,
            "remaining_sec": rem,
            "work_min": self.work_min,
            "break_min": self.break_min,
            "completed_cycles": self.completed_cycles,
        }
