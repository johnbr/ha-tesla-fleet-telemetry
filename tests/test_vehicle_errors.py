"""Tests for decoding the vehicle's ``errors`` topic (issue #72).

``vehicle_errors.py`` imports only the vendored protobuf module, so it is
loaded by path under a synthetic package, as in the other tests.
"""
from __future__ import annotations

import importlib.util
import logging
import sys
from pathlib import Path
from types import ModuleType

import pytest

_PKG = "tesla_telemetry_isolated"
_DIR = (
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "tesla_telemetry"
)
VIN = "7SAXCCE51RF445019"


def _load(name: str) -> ModuleType:
    full = f"{_PKG}.{name}"
    if full in sys.modules:
        return sys.modules[full]
    pkg = sys.modules.get(_PKG) or ModuleType(_PKG)
    pkg.__path__ = [str(_DIR)]
    sys.modules[_PKG] = pkg
    path = _DIR / (name.replace(".", "/") + ".py")
    spec = importlib.util.spec_from_file_location(full, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


if f"{_PKG}.proto" not in sys.modules:
    proto_pkg = ModuleType(f"{_PKG}.proto")
    proto_pkg.__path__ = [str(_DIR / "proto")]
    sys.modules[f"{_PKG}.proto"] = proto_pkg
vep = _load("proto.vehicle_error_pb2")
ve = _load("vehicle_errors")

LOGGER_NAME = f"{_PKG}.receiver"


def _payload(*errors: tuple[str, dict[str, str], str]) -> bytes:
    msg = vep.VehicleErrors(vin=VIN)
    for name, tags, body in errors:
        err = msg.errors.add()
        err.name = name
        err.tags.update(tags)
        err.body = body
    return msg.SerializeToString()


def test_decode_masks_vin_and_strips_newlines() -> None:
    inner = _payload(
        ("unsupported_field", {"field": "ChargeAmps", "vin": VIN}, f"bad\nline {VIN}")
    )
    [err] = ve.decode_errors(inner, VIN)
    assert err.name == "unsupported_field"
    assert err.tags == {"field": "ChargeAmps", "vin": "**VIN**"}
    assert "\n" not in err.body
    assert VIN not in err.body


def test_decode_caps_length() -> None:
    [err] = ve.decode_errors(_payload(("x" * 500, {}, "y" * 5000)), VIN)
    assert len(err.name) <= 65
    assert len(err.body) <= 513


def test_unnamed_error_gets_placeholder() -> None:
    [err] = ve.decode_errors(_payload(("", {}, "")), VIN)
    assert err.name == "(unnamed)"


def test_warns_once_per_interval_then_debug(caplog: pytest.LogCaptureFixture) -> None:
    now = [1000.0]
    logger = ve.ErrorLogger(interval_s=3600, clock=lambda: now[0])
    inner = _payload(("stream_error", {"k": "v"}, "boom"))
    caplog.set_level(logging.DEBUG, logger=LOGGER_NAME)

    logger.handle(inner, VIN)
    logger.handle(inner, VIN)
    logger.handle(inner, VIN)
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "stream_error" in warnings[0].getMessage()
    assert "boom" in warnings[0].getMessage()

    caplog.clear()
    now[0] += 3601
    logger.handle(inner, VIN)
    [warning] = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert "2 repeat(s)" in warning.getMessage()


def test_distinct_names_each_warn(caplog: pytest.LogCaptureFixture) -> None:
    logger = ve.ErrorLogger(clock=lambda: 0.0)
    caplog.set_level(logging.DEBUG, logger=LOGGER_NAME)
    logger.handle(_payload(("a", {}, ""), ("b", {}, "")), VIN)
    assert sum(r.levelno == logging.WARNING for r in caplog.records) == 2


def test_garbage_payload_warns_and_does_not_raise(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger=LOGGER_NAME)
    ve.ErrorLogger().handle(b"\xff\xff\xff\xff", VIN)
    assert any("undecodable" in r.getMessage() for r in caplog.records)


def test_same_name_different_tags_each_warn(
    caplog: pytest.LogCaptureFixture,
) -> None:
    logger = ve.ErrorLogger(clock=lambda: 0.0)
    caplog.set_level(logging.DEBUG, logger=LOGGER_NAME)
    logger.handle(
        _payload(
            ("unsupported_field", {"field": "ChargeAmps"}, ""),
            ("unsupported_field", {"field": "DiStatorTempR"}, ""),
        ),
        VIN,
    )
    warnings = [
        r.getMessage() for r in caplog.records if r.levelno == logging.WARNING
    ]
    assert len(warnings) == 2
    assert any("ChargeAmps" in m for m in warnings)
    assert any("DiStatorTempR" in m for m in warnings)


def test_garbage_payload_is_rate_limited(caplog: pytest.LogCaptureFixture) -> None:
    now = [0.0]
    logger = ve.ErrorLogger(interval_s=3600, clock=lambda: now[0])
    caplog.set_level(logging.DEBUG, logger=LOGGER_NAME)
    for _ in range(3):
        logger.handle(b"\xff\xff\xff\xff", VIN)
    assert sum(r.levelno == logging.WARNING for r in caplog.records) == 1

    caplog.clear()
    now[0] += 3601
    logger.handle(b"\xff\xff\xff\xff", VIN)
    [warning] = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert "2 repeat(s)" in warning.getMessage()


def test_forgets_stale_errors_past_the_cap() -> None:
    now = [0.0]
    logger = ve.ErrorLogger(interval_s=10, clock=lambda: now[0])
    for i in range(ve._MAX_KEYS):
        logger.handle(_payload((f"e{i}", {}, "")), VIN)
    now[0] += 11
    logger.handle(_payload(("fresh", {}, "")), VIN)
    assert len(logger._last) == 1


def _unsupported(field: str) -> bytes:
    return _payload(
        ("unsupported_field", {"field_name": field, "name": "client-id"}, "")
    )


def test_unsupported_but_streamed_field_is_info_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # A 2016 Model S reports RouteLine unsupported on every config push while
    # streaming it; that report must not warn.
    logger = ve.ErrorLogger(clock=lambda: 0.0)
    caplog.set_level(logging.DEBUG, logger=LOGGER_NAME)
    for _ in range(3):
        logger.handle(_unsupported("RouteLine"), VIN, {"RouteLine"})
    levels = [r.levelno for r in caplog.records]
    assert logging.WARNING not in levels
    assert levels.count(logging.INFO) == 1
    [info] = [r for r in caplog.records if r.levelno == logging.INFO]
    assert "RouteLine" in info.getMessage()
    assert "streaming" in info.getMessage()


def test_unsupported_field_never_received_still_warns(
    caplog: pytest.LogCaptureFixture,
) -> None:
    logger = ve.ErrorLogger(clock=lambda: 0.0)
    caplog.set_level(logging.DEBUG, logger=LOGGER_NAME)
    logger.handle(_unsupported("ChargeAmps"), VIN, {"RouteLine"})
    [warning] = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert "ChargeAmps" in warning.getMessage()


def test_unsupported_field_warns_until_it_streams(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # After a restart the error can beat the first sample; once the field
    # arrives, later reports drop to INFO.
    logger = ve.ErrorLogger(clock=lambda: 0.0)
    caplog.set_level(logging.DEBUG, logger=LOGGER_NAME)
    received: set[str] = set()
    logger.handle(_unsupported("RouteLine"), VIN, received)
    received.add("RouteLine")
    logger.handle(_unsupported("RouteLine"), VIN, received)
    levels = [r.levelno for r in caplog.records]
    assert levels.count(logging.WARNING) == 1
    assert levels.count(logging.INFO) == 1


def test_streamed_note_is_per_vehicle(caplog: pytest.LogCaptureFixture) -> None:
    logger = ve.ErrorLogger(clock=lambda: 0.0)
    caplog.set_level(logging.DEBUG, logger=LOGGER_NAME)
    logger.handle(_unsupported("RouteLine"), VIN, {"RouteLine"})
    logger.handle(_unsupported("RouteLine"), "5YJSA1E40GF000002", {"RouteLine"})
    assert sum(r.levelno == logging.INFO for r in caplog.records) == 2


def test_other_errors_on_streamed_field_still_warn(
    caplog: pytest.LogCaptureFixture,
) -> None:
    logger = ve.ErrorLogger(clock=lambda: 0.0)
    caplog.set_level(logging.DEBUG, logger=LOGGER_NAME)
    logger.handle(
        _payload(("stream_error", {"field_name": "RouteLine"}, "")),
        VIN,
        {"RouteLine"},
    )
    assert sum(r.levelno == logging.WARNING for r in caplog.records) == 1
