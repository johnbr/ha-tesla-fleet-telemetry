"""Decoding of the vehicle's ``errors`` telemetry topic.

Besides ``V`` (signal data) the car streams a few other topics. ``errors`` is
the one a user needs to see: the vehicle reports there when it cannot do what
the pushed telemetry config asks (an unsupported field, a stream problem), and
until this module existed the frame was acked and dropped with only its size
logged at DEBUG (issue #72).

The payload is ``telemetry.vehicle_error.VehicleErrors`` from
``proto/vehicle_error.proto``. Each error becomes one log line. Lines end up
in public issues, so the VIN is masked wherever it appears and every
vehicle-supplied string is stripped of CR/LF and length-capped.

A car can repeat the same error on every reconnect, so each distinct error
(name and tags, per VIN) is logged at WARNING at most once per
:data:`WARN_INTERVAL_S`; the repeats go to DEBUG and the next WARNING says how
many there were. The tags are part of the key because they carry what the
user needs (which field, which setting): two errors with the same name but
different tags are two problems. Payloads that cannot be decoded are limited
the same way.

Kept free of Home Assistant imports so the tests can load it on its own.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from .proto import vehicle_error_pb2 as vep

_LOGGER = logging.getLogger(__name__.rsplit(".", 1)[0] + ".receiver")

WARN_INTERVAL_S = 3600.0
_NAME_LIMIT = 64
_TEXT_LIMIT = 512
_MAX_TAGS = 16
# Past this many remembered errors, ones not warned about within the interval
# are forgotten, so a car that invents names cannot grow the table forever.
_MAX_KEYS = 256


@dataclass(frozen=True)
class DecodedError:
    """One vehicle error, already sanitised for a log line."""

    name: str
    tags: dict[str, str]
    body: str


def _clean(value: str, vin: str, limit: int) -> str:
    """``value`` with CR/LF removed, the VIN masked and the length capped."""
    text = value.replace("\r", " ").replace("\n", " ")
    if vin:
        text = text.replace(vin, "**VIN**")
    if len(text) > limit:
        text = text[:limit] + "…"
    return text


def decode_errors(inner: bytes, vin: str) -> list[DecodedError]:
    """Decode an ``errors`` payload. Raises on a malformed protobuf."""
    msg = vep.VehicleErrors()
    msg.ParseFromString(inner)
    decoded: list[DecodedError] = []
    for err in msg.errors:
        tags = {
            _clean(k, vin, _NAME_LIMIT): _clean(v, vin, _NAME_LIMIT)
            for k, v in sorted(err.tags.items())[:_MAX_TAGS]
        }
        decoded.append(
            DecodedError(
                name=_clean(err.name, vin, _NAME_LIMIT) or "(unnamed)",
                tags=tags,
                body=_clean(err.body, vin, _TEXT_LIMIT),
            )
        )
    return decoded


_Key = tuple[str, str, tuple[tuple[str, str], ...]]


class ErrorLogger:
    """Logs decoded errors, WARNING once per error per interval, else DEBUG."""

    def __init__(
        self,
        interval_s: float = WARN_INTERVAL_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._interval = interval_s
        self._clock = clock
        # (vin, name, tags) -> (monotonic time of the last WARNING, repeats since)
        self._last: dict[_Key, tuple[float, int]] = {}

    def _admit(self, key: _Key, now: float) -> int | None:
        """Repeats since the last WARNING if ``key`` should warn now, else None."""
        last = self._last.get(key)
        if last is not None and now - last[0] < self._interval:
            self._last[key] = (last[0], last[1] + 1)
            return None
        if last is None and len(self._last) >= _MAX_KEYS:
            self._last = {
                k: v for k, v in self._last.items() if now - v[0] < self._interval
            }
        self._last[key] = (now, 0)
        return last[1] if last is not None else 0

    @staticmethod
    def _repeats(count: int) -> str:
        return f" ({count} repeat(s) since the last warning)" if count else ""

    def handle(self, inner: bytes, vin: str) -> None:
        now = self._clock()
        try:
            errors = decode_errors(inner, vin)
        except Exception as err:  # noqa: BLE001 — never raise from the WS loop
            repeats = self._admit((vin, "(undecodable)", ()), now)
            _LOGGER.log(
                logging.DEBUG if repeats is None else logging.WARNING,
                "tesla_telemetry: undecodable errors payload (size=%d): %s%s",
                len(inner),
                err,
                self._repeats(repeats or 0),
            )
            return
        if not errors:
            _LOGGER.debug("tesla_telemetry: empty errors payload")
            return
        for err in errors:
            repeats = self._admit((vin, err.name, tuple(err.tags.items())), now)
            if repeats is None:
                _LOGGER.debug(
                    "tesla_telemetry: vehicle error %s (repeat) tags=%s body=%s",
                    err.name,
                    err.tags,
                    err.body,
                )
                continue
            _LOGGER.warning(
                "tesla_telemetry: vehicle reported error %s tags=%s body=%s%s",
                err.name,
                err.tags,
                err.body or "(empty)",
                self._repeats(repeats),
            )
