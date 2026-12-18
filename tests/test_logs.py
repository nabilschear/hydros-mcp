"""What the server logs: enough to see trouble, nothing about a person or a tank."""

from __future__ import annotations

import json
import logging

import httpx2 as httpx
import pytest
from fastmcp import Client

from hydros_mcp import logs
from hydros_mcp.config import Settings
from hydros_mcp.hydros import HydrosClient
from hydros_mcp.server import _failure_reason, _tool_name, create_server

from test_server import DEVICE, FAKE, PROVIDER, make_server, reset_fake


@pytest.fixture(autouse=True)
def fresh():
    reset_fake()
    yield
    reset_fake()


def events(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == "hydros_mcp" and r.msg.startswith("tool_")]


async def call(server, name: str, args: dict | None = None) -> dict:
    async with Client(server) as c:
        res = await c.call_tool(name, args or {}, raise_on_error=False)
    return json.loads(res.content[0].text)


# ------------------------------------------------------------------ format

def test_json_lines_carry_a_severity_and_the_fields():
    record = logging.LogRecord("hydros_mcp", logging.WARNING, __file__, 1, "tool_error", None, None)
    record.fields = {"tool": "hydros_history", "status": 429, "reason": "hydros_refused", "ms": 12, "skip": None}
    line = json.loads(logs.JsonFormatter().format(record))
    assert line["severity"] == "WARNING" and line["message"] == "tool_error"
    assert line["tool"] == "hydros_history" and line["status"] == 429 and line["ms"] == 12
    assert "skip" not in line and line["logger"] == "hydros_mcp" and line["time"].endswith("+00:00")


def test_a_field_cannot_replace_the_severity_or_the_message():
    record = logging.LogRecord("hydros_mcp", logging.INFO, __file__, 1, "tool_ok", None, None)
    record.fields = {"severity": "CRITICAL", "message": "something else"}
    line = json.loads(logs.JsonFormatter().format(record))
    assert line["severity"] == "INFO" and line["message"] == "tool_ok"


def test_an_error_line_carries_its_stack_trace():
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        import sys
        record = logging.LogRecord("hydros_mcp", logging.ERROR, __file__, 1, "tool_crash", None, sys.exc_info())
    line = json.loads(logs.JsonFormatter().format(record))
    assert line["severity"] == "ERROR"
    assert line["message"].startswith("tool_crash\n") and "RuntimeError: boom" in line["message"]


def test_plain_lines_show_the_fields():
    record = logging.LogRecord("hydros_mcp", logging.INFO, __file__, 1, "tool_ok", None, None)
    record.fields = {"tool": "hydros_events", "ms": 3}
    assert logs.PlainFormatter().format(record) == "INFO hydros_mcp: tool_ok tool=hydros_events ms=3"


def test_json_only_on_cloud_run_unless_asked(monkeypatch):
    monkeypatch.delenv("K_SERVICE", raising=False)
    monkeypatch.delenv("LOG_FORMAT", raising=False)
    assert logs.wants_json() is False
    monkeypatch.setenv("K_SERVICE", "hydros-mcp")
    assert logs.wants_json() is True
    monkeypatch.setenv("LOG_FORMAT", "text")
    assert logs.wants_json() is False
    monkeypatch.delenv("K_SERVICE")
    monkeypatch.setenv("LOG_FORMAT", "json")
    assert logs.wants_json() is True


def test_setup_keeps_request_addresses_out_of_the_logs():
    root = logging.getLogger()
    before, level = list(root.handlers), root.level
    try:
        for name in ("httpx2", "httpx", "httpcore2"):
            logging.getLogger(name).setLevel(logging.NOTSET)
        assert logs.setup(json_lines=True) is True
        assert isinstance(root.handlers[0].formatter, logs.JsonFormatter)
        # The HTTP client logs every address it calls at INFO; history
        # addresses carry sensor names, so those lines must not be written.
        for name in ("httpx2", "httpx", "httpcore2"):
            assert not logging.getLogger(name).isEnabledFor(logging.INFO)
        for name in ("fastmcp", "uvicorn", "uvicorn.access"):
            assert logging.getLogger(name).handlers == [] and logging.getLogger(name).propagate
    finally:
        root.handlers[:] = before
        root.setLevel(level)


# --------------------------------------------------------------- tool calls

def test_tool_name_comes_from_where_run_was_defined():
    def hydros_example():
        async def run():
            return None
        return run

    assert _tool_name(hydros_example()) == "hydros_example"
    assert _tool_name(object()) == "unknown"


async def test_a_good_call_logs_the_tool_and_how_long_it_took(caplog):
    caplog.set_level(logging.INFO, logger="hydros_mcp")
    out = await call(make_server(), "hydros_device_info")
    assert "error" not in out
    (record,) = events(caplog)
    assert record.msg == "tool_ok" and record.levelno == logging.INFO
    assert record.fields["tool"] == "hydros_device_info" and record.fields["ms"] >= 0


async def test_a_hydros_refusal_is_logged_with_its_status_and_no_message_text(caplog):
    caplog.set_level(logging.INFO, logger="hydros_mcp")
    FAKE["write_error"] = 429
    out = await call(make_server(), "hydros_set_override", {"output": "Return", "value": 5000})
    assert out["status"] == 429
    (record,) = events(caplog)
    assert record.msg == "tool_error" and record.levelno == logging.WARNING
    assert record.fields == {"tool": "hydros_set_override", "status": 429, "reason": "hydros_refused",
                             "ms": record.fields["ms"]}
    # Nothing from the tank or the request is in the line.
    assert "Return" not in json.dumps(record.fields) and "5000" not in record.getMessage()


async def test_a_request_refused_before_sending_is_only_information(caplog):
    caplog.set_level(logging.INFO, logger="hydros_mcp")
    out = await call(make_server(), "hydros_set_override", {"output": "No Such Pump", "value": True})
    assert "no controllable output" in out["error"]
    (record,) = events(caplog)
    assert record.levelno == logging.INFO
    assert record.fields["reason"] == "not_sent" and record.fields["status"] is None
    assert "No Such Pump" not in json.dumps(record.fields)


async def test_an_unreachable_hydros_is_a_warning_that_names_the_kind_of_failure(caplog):
    caplog.set_level(logging.INFO, logger="hydros_mcp")

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    settings = Settings(provider_key=PROVIDER, device_key=DEVICE, transport="http", auth_mode="none",
                        host="127.0.0.1", storage="memory")
    server = create_server(settings, hydros=HydrosClient(PROVIDER, DEVICE, transport=httpx.MockTransport(down)))
    out = await call(server, "hydros_device_info")
    assert "Could not reach the HYDROS API" in out["error"]
    (record,) = events(caplog)
    assert record.levelno == logging.WARNING and record.fields["reason"] == "unreachable:ConnectError"


def test_failure_reason_follows_the_chain_of_causes():
    from hydros_mcp.hydros import HydrosError

    assert _failure_reason(HydrosError(503, "down")) == "hydros_error"
    assert _failure_reason(HydrosError(403, "no")) == "hydros_refused"
    assert _failure_reason(HydrosError(None, "bad value")) == "not_sent"
    inner = HydrosError(None, "Could not reach the HYDROS API: ReadTimeout")
    inner.__cause__ = httpx.ReadTimeout("slow")
    outer = HydrosError(None, "may or may not have reached the controller")
    outer.__cause__ = inner
    assert _failure_reason(outer) == "unreachable:ReadTimeout"


async def test_a_bug_gives_a_plain_answer_with_a_reference_and_logs_the_trace(caplog):
    caplog.set_level(logging.INFO, logger="hydros_mcp")
    secret_detail = "projects/some-project/databases/(default)/documents/x"

    def broken(request: httpx.Request) -> httpx.Response:
        raise LookupError(secret_detail)  # not a network error: stands in for a bug

    settings = Settings(provider_key=PROVIDER, device_key=DEVICE, transport="http", auth_mode="none",
                        host="127.0.0.1", storage="memory")
    server = create_server(settings, hydros=HydrosClient(PROVIDER, DEVICE, transport=httpx.MockTransport(broken)))
    out = await call(server, "hydros_device_info")
    # The AI assistant gets a plain message and a reference, never the raw error text.
    assert out["status"] is None and "unexpected problem" in out["error"]
    assert secret_detail not in out["error"] and "LookupError" not in out["error"]
    (record,) = events(caplog)
    assert record.msg == "tool_crash" and record.levelno == logging.ERROR
    assert record.fields["tool"] == "hydros_device_info"
    assert record.fields["ref"] in out["error"] and len(record.fields["ref"]) == 8
    # The owner can find the cause in the logs under that reference.
    assert record.exc_info and record.exc_info[0] is LookupError
