from __future__ import annotations

import asyncio
import logging
import struct
import time
from collections.abc import Sequence

from macambient.core.models import LightTelemetry, TransportType

logger = logging.getLogger(__name__)

_DDP_MAX_LEDS_PER_PACKET = 480  # 1440 bytes payload fits cleanly inside Ethernet MTU
_WLED_DRGB_MAX_LEDS = 490


def scale_pixels_by_brightness(
    pixels: Sequence[tuple[int, int, int]],
    brightness: int,
    reverse: bool = False,
) -> bytes:
    """Packs RGB pixel sequence into 8-bit RGB bytes scaled by brightness [0..255]."""
    scale = max(0.0, min(1.0, float(brightness) / 255.0))
    ordered = reversed(pixels) if reverse else pixels
    out = bytearray(len(pixels) * 3)
    idx = 0
    for r, g, b in ordered:
        out[idx] = int(max(0, min(255, round(r * scale))))
        out[idx + 1] = int(max(0, min(255, round(g * scale))))
        out[idx + 2] = int(max(0, min(255, round(b * scale))))
        idx += 3
    return bytes(out)


def build_ddp_packets(
    pixels: Sequence[tuple[int, int, int]],
    brightness: int,
    seq: int = 1,
    reverse: bool = False,
) -> list[bytes]:
    """Builds 1..N DDP v1 packets with Push flag set on the final chunk."""
    rgb_bytes = scale_pixels_by_brightness(pixels, brightness, reverse=reverse)
    if not rgb_bytes:
        return []
    chunk_bytes = _DDP_MAX_LEDS_PER_PACKET * 3
    total = len(rgb_bytes)
    packets: list[bytes] = []
    seq_val = ((seq - 1) % 15) + 1
    for offset in range(0, total, chunk_bytes):
        chunk = rgb_bytes[offset : offset + chunk_bytes]
        is_last = (offset + len(chunk)) >= total
        flags = 0x41 if is_last else 0x40  # Version 1 (0x40) | Push (0x01)
        header = struct.pack("!BBBBIH", flags, seq_val, 0x01, 0x01, offset, len(chunk))
        packets.append(header + chunk)
    return packets


def build_wled_drgb_packet(
    pixels: Sequence[tuple[int, int, int]],
    brightness: int,
    timeout_sec: int = 2,
    reverse: bool = False,
) -> bytes:
    """Builds a WLED Realtime DRGB packet (protocol 2, up to 490 RGB LEDs)."""
    trimmed = pixels[:_WLED_DRGB_MAX_LEDS]
    rgb_bytes = scale_pixels_by_brightness(trimmed, brightness, reverse=reverse)
    header = bytes((2, max(1, min(255, int(timeout_sec)))))
    return header + rgb_bytes


class _UdpProtocol(asyncio.DatagramProtocol):
    def error_received(self, exc: Exception) -> None:
        logger.debug("UDP transport error received: %s", exc)


class UdpLightTransport:
    """Non-blocking asyncio UDP sender for DDP and WLED Realtime addressable LEDs."""

    def __init__(self) -> None:
        self._transport: asyncio.DatagramTransport | None = None
        self._seq: dict[str, int] = {}
        self._sent_count: dict[str, int] = {}
        self._dropped_count: dict[str, int] = {}
        self._latency_ms: dict[str, float] = {}

    async def start(self) -> None:
        if self._transport is not None and not self._transport.is_closing():
            return
        loop = asyncio.get_running_loop()
        transport, _ = await loop.create_datagram_endpoint(_UdpProtocol, local_addr=("0.0.0.0", 0))
        self._transport = transport
        logger.info("Direct UDP lighting transport (DDP / WLED) ready.")

    async def stop(self) -> None:
        if self._transport is not None and not self._transport.is_closing():
            self._transport.close()
        self._transport = None

    def send_light(
        self,
        key: str,
        protocol: TransportType,
        host: str,
        port: int,
        pixels: Sequence[tuple[int, int, int]],
        brightness: int,
        reverse: bool = False,
    ) -> bool:
        if self._transport is None or self._transport.is_closing() or not host:
            self._dropped_count[key] = self._dropped_count.get(key, 0) + 1
            return False

        t0 = time.perf_counter()
        try:
            if protocol == "udp_wled":
                pkt = build_wled_drgb_packet(pixels, brightness, timeout_sec=2, reverse=reverse)
                self._transport.sendto(pkt, (host, port))
            else:
                seq = (self._seq.get(key, 0) % 15) + 1
                self._seq[key] = seq
                for pkt in build_ddp_packets(pixels, brightness, seq=seq, reverse=reverse):
                    self._transport.sendto(pkt, (host, port))
        except OSError as exc:
            logger.debug("UDP send failed for %s (%s:%d): %s", key, host, port, exc)
            self._dropped_count[key] = self._dropped_count.get(key, 0) + 1
            return False

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self._sent_count[key] = self._sent_count.get(key, 0) + 1
        prev = self._latency_ms.get(key, 0.0)
        self._latency_ms[key] = elapsed_ms if prev <= 0.0 else (0.25 * elapsed_ms + 0.75 * prev)
        return True

    def get_telemetry(self) -> dict[str, dict[str, float | int]]:
        keys = set(self._sent_count) | set(self._dropped_count)
        result: dict[str, dict[str, float | int]] = {}
        for k in keys:
            tel = LightTelemetry(
                latency_ms=round(self._latency_ms.get(k, 0.0), 2),
                sent_count=self._sent_count.get(k, 0),
                dropped_count=self._dropped_count.get(k, 0),
            )
            result[k] = {
                "latency_ms": tel.latency_ms,
                "sent_count": tel.sent_count,
                "dropped_count": tel.dropped_count,
            }
        return result
