"""Turn raw HYDROS data into compact summaries Claude can reason about.

Log points are arrays. Current API docs say timestamps are epoch milliseconds
and come first; the value follows, and some series (events, enum labels) add
a string. These helpers read points defensively because the exact layout is
not spelled out in the public reference.
"""

from __future__ import annotations

import math
from collections import Counter
from datetime import datetime, timezone
from statistics import mean
from typing import Any, Iterable
from zoneinfo import ZoneInfo

UNITS = {"Tmp": "°C", "pH": "pH", "ORP": "mV", "DKH": "dKH", "Sal": "PSU", "Flo": "L/h"}

WIFI_STATE = {0: "unknown", 1: "not configured", 2: "not connected", 3: "no cloud", 4: "normal"}
COLLECTIVE_STATUS = {
    0: "standalone",
    1: "ok",
    2: "configuration mismatch",
    3: "broken (a member is not reporting)",
    4: "firmware mismatch",
}
STATE_EPOCH_OFFSET_MS = 1_577_836_800_000  # 'millis' = uptime ms + this offset


# ----------------------------------------------------------------- time utils


def fmt_ts(ms: float | int | None, tz: str) -> str | None:
    if ms is None:
        return None
    try:
        return datetime.fromtimestamp(float(ms) / 1000, tz=timezone.utc).astimezone(ZoneInfo(tz)).isoformat(
            timespec="seconds"
        )
    except (ValueError, OverflowError, OSError):
        return None


def fmt_duration(seconds: float | None) -> str | None:
    if seconds is None:
        return None
    seconds = int(round(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m}m"
    if m:
        return f"{m}m {s}s"
    return f"{s}s"


# --------------------------------------------------------------- log points


def split_point(point: Any) -> tuple[float | None, float | None, str | None]:
    """Return (timestamp_ms, numeric_value, text) from one log point."""
    if isinstance(point, dict):
        ts = point.get("t") or point.get("time") or point.get("timestamp")
        val = point.get("v", point.get("value"))
        text = point.get("s") or point.get("text") or point.get("message")
        return _num(ts), _num(val), text if isinstance(text, str) else None
    if not isinstance(point, (list, tuple)) or not point:
        return None, None, None
    ts = _num(point[0])
    value = None
    text = None
    for item in point[1:]:
        if isinstance(item, str) and text is None:
            text = item
        elif value is None and _num(item) is not None:
            value = _num(item)
    return ts, value, text


def _num(x: Any) -> float | None:
    if isinstance(x, bool):
        return float(x)
    if isinstance(x, (int, float)) and not (isinstance(x, float) and math.isnan(x)):
        return float(x)
    return None


def summarize_series(
    name: str,
    series: dict[str, Any],
    tz: str,
    max_points: int = 60,
    expected_interval_ms: int | None = None,
) -> dict[str, Any]:
    """Stats plus an evenly thinned sample of points for one series."""
    stype = series.get("sensorType", "unknown")
    ftype = series.get("type")
    raw = series.get("points") or []
    pts = [split_point(p) for p in raw]
    pts = [p for p in pts if p[0] is not None]
    out: dict[str, Any] = {
        "name": name,
        "type": ftype,
        "unit": UNITS.get(str(ftype)),
        "sensorType": stype,
        "pointCount": len(pts),
    }
    if not pts:
        return out
    out["first"] = fmt_ts(pts[0][0], tz)
    out["last"] = fmt_ts(pts[-1][0], tz)
    values = [p[1] for p in pts if p[1] is not None]

    if stype == "analog" and values:
        out["min"] = round(min(values), 4)
        out["max"] = round(max(values), 4)
        out["mean"] = round(mean(values), 4)
        out["latest"] = values[-1]
        if expected_interval_ms:
            gaps = find_gaps([p[0] for p in pts], expected_interval_ms * 3)
            if gaps:
                out["gaps"] = [
                    {"from": fmt_ts(a, tz), "to": fmt_ts(b, tz), "length": fmt_duration((b - a) / 1000)}
                    for a, b in gaps[:20]
                ]
    elif stype in ("bool", "enum") and values:
        out["stateChanges"] = len(pts)
        out["valuesSeen"] = {str(_clean(k)): v for k, v in Counter(values).most_common(10)}
        labels = {str(_clean(p[1])): p[2] for p in pts if p[2]}
        if labels:
            out["labels"] = labels
        out["latest"] = _clean(values[-1])

    sample = thin(pts, max_points)
    out["points"] = [
        {k: v for k, v in (("time", fmt_ts(t, tz)), ("value", _clean(v)), ("text", s)) if v is not None}
        for t, v, s in sample
    ]
    if len(sample) < len(pts):
        out["pointsNote"] = f"showing {len(sample)} of {len(pts)} points, evenly spaced"
    return out


def _clean(v: float | None) -> float | int | None:
    if v is None:
        return None
    return int(v) if float(v).is_integer() else round(v, 4)


def thin(points: list[Any], limit: int) -> list[Any]:
    if limit <= 0 or len(points) <= limit:
        return points
    step = (len(points) - 1) / (limit - 1) if limit > 1 else len(points)
    idx = sorted({round(i * step) for i in range(limit)})
    return [points[i] for i in idx]


def find_gaps(times: list[float], threshold_ms: float) -> list[tuple[float, float]]:
    return [(a, b) for a, b in zip(times, times[1:]) if b - a > threshold_ms]


# ------------------------------------------------------------ state changes


def runs(points: Iterable[Any], end_ms: float) -> list[dict[str, Any]]:
    """Group a bool/enum series into consecutive runs of the same value.

    Each point marks the moment the value changed. A run lasts until the next
    point (or end_ms for the final, still-open run).
    """
    parsed = [split_point(p) for p in points]
    parsed = [p for p in parsed if p[0] is not None and p[1] is not None]
    result: list[dict[str, Any]] = []
    for i, (ts, val, text) in enumerate(parsed):
        nxt = parsed[i + 1][0] if i + 1 < len(parsed) else end_ms
        if result and result[-1]["value"] == val:
            result[-1]["end"] = nxt
            continue
        result.append({"value": val, "start": ts, "end": nxt, "label": text, "open": i + 1 == len(parsed)})
    if result:
        for r in result[:-1]:
            r["open"] = False
        result[-1]["open"] = True
    return result


def run_report(name: str, series: dict[str, Any], end_ms: float, tz: str, on_threshold: float = 0.0,
               max_runs: int = 40) -> dict[str, Any]:
    """How long each 'on' period lasted, plus flapping indicators.

    'On' means value > on_threshold (outputs use 0..10000, sensors 0/1).
    """
    rs = runs(series.get("points") or [], end_ms)
    on = [r for r in rs if r["value"] is not None and r["value"] > on_threshold]
    durations = [(r["end"] - r["start"]) / 1000 for r in on if not r["open"]]
    report: dict[str, Any] = {
        "name": name,
        "sensorType": series.get("sensorType"),
        "changes": len(rs),
        "onPeriods": len(on),
    }
    if durations:
        report["onDuration"] = {
            "shortest": fmt_duration(min(durations)),
            "longest": fmt_duration(max(durations)),
            "average": fmt_duration(mean(durations)),
            "median": fmt_duration(sorted(durations)[len(durations) // 2]),
        }
        short = [d for d in durations if d < 60]
        if short:
            report["onPeriodsUnder1Minute"] = len(short)
    if rs:
        report["currentValue"] = _clean(rs[-1]["value"])
        report["currentSince"] = fmt_ts(rs[-1]["start"], tz)
    report["recentOnPeriods"] = [
        {
            "start": fmt_ts(r["start"], tz),
            "end": None if r["open"] else fmt_ts(r["end"], tz),
            "duration": fmt_duration((r["end"] - r["start"]) / 1000),
            "stillOn": r["open"] or None,
            "value": _clean(r["value"]),
        }
        for r in on[-max_runs:]
    ]
    for item in report["recentOnPeriods"]:
        if item["stillOn"] is None:
            item.pop("stillOn")
        if item["end"] is None:
            item.pop("end")
    return report


def flapping_score(series: dict[str, Any], window_ms: float = 600_000) -> dict[str, Any]:
    """Count changes that happen within window_ms of the previous change.

    A float or optical level sensor that bounces (wet/dry/wet within a few
    minutes) shows many quick changes; a stuck sensor shows none.
    """
    pts = [split_point(p) for p in series.get("points") or []]
    pts = [p for p in pts if p[0] is not None]
    times = [p[0] for p in pts]
    quick = sum(1 for a, b in zip(times, times[1:]) if b - a < window_ms)
    per_day: Counter[str] = Counter()
    for t in times:
        per_day[datetime.fromtimestamp(t / 1000, tz=timezone.utc).strftime("%Y-%m-%d")] += 1
    return {
        "changes": len(times),
        "changesWithin10MinOfPrevious": quick,
        "busiestDays": dict(per_day.most_common(5)),
        "lastChange": times[-1] if times else None,
    }


# ------------------------------------------------------------------- state


def summarize_state(doc: dict[str, Any], tz: str, section: str = "all") -> dict[str, Any]:
    """Readable digest of the live state document (shape varies by firmware)."""
    out: dict[str, Any] = {}
    if section in ("all", "summary"):
        status = doc.get("collectiveStatus")
        out["summary"] = {
            "mode": doc.get("mode"),
            "controllerTime": doc.get("time"),
            "bootTime": doc.get("bootTime"),
            "firmware": doc.get("version"),
            "configRevision": doc.get("configNum"),
            "collectiveStatus": COLLECTIVE_STATUS.get(status, status) if status is not None else None,
            "controllerTemperatureC": _eighths(doc.get("temperatureI")),
        }
        out["summary"] = {k: v for k, v in out["summary"].items() if v is not None}

    if section in ("all", "inputs"):
        inputs = doc.get("Input") or {}
        out["inputs"] = {}
        for name, entry in inputs.items() if isinstance(inputs, dict) else []:
            if not isinstance(entry, dict):
                continue
            item: dict[str, Any] = {}
            for key in ("value", "probeValue", "senseValue", "i10Value"):
                if key in entry:
                    item["reading"] = entry[key]
                    item["field"] = key
                    break
            if entry.get("alert"):
                item["alert"] = entry["alert"]
            if isinstance(entry.get("time"), (int, float)):
                item["readingTime"] = fmt_ts(entry["time"] * 1000, tz)
            extra = {k: v for k, v in entry.items() if k not in ("value", "probeValue", "senseValue", "i10Value",
                                                                     "alert", "time")}
            if extra:
                item["other"] = extra
            out["inputs"][name] = item

    if section in ("all", "outputs"):
        outputs = doc.get("Output") or {}
        out["outputs"] = {}
        for name, entry in outputs.items() if isinstance(outputs, dict) else []:
            if isinstance(entry, dict):
                out["outputs"][name] = _summarize_output(entry)

    if section in ("all", "health"):
        health = doc.get("health") or {}
        out["health"] = {}
        for dev, h in health.items() if isinstance(health, dict) else []:
            if not isinstance(h, dict):
                continue
            item = {
                "wifi": WIFI_STATE.get(h.get("wifiState"), h.get("wifiState")),
                "temperatureC": _eighths(h.get("temperatureI")),
                "bootTime": h.get("bootTime"),
                "sdCardStatus": h.get("sdCardStatus"),
                "selfTests": f"{h.get('selfTestPassCount')}/{h.get('selfTestRunCount')} passed"
                if h.get("selfTestRunCount") is not None
                else None,
            }
            bus = h.get("busPower")
            if isinstance(bus, dict):
                item["busVolts"] = _hundredths(bus.get("voltageI"))
                item["busmA"] = bus.get("current")
            out["health"][dev] = {k: v for k, v in item.items() if v is not None}
    return out


def _summarize_output(entry: dict[str, Any]) -> dict[str, Any]:
    item: dict[str, Any] = {}
    if "valueState" in entry:
        item["levelPercent"] = _pct(entry["valueState"])
    for key, label in (("override", "overridden"), ("waiting", "waitingMinMax")):
        if entry.get(key):
            item[label] = True
    if entry.get("alert"):
        item["alert"] = entry["alert"]
    if entry.get("schedule"):
        item["schedule"] = entry["schedule"]
    if "powerI" in entry:
        item["watts"] = _tenths(entry["powerI"])
    if "rpm" in entry:
        item["rpm"] = entry["rpm"]
    # Multi-channel outputs (AWC: drain/fill, kalk: stirrer...) prefix fields.
    channels: dict[str, dict[str, Any]] = {}
    for key, val in entry.items():
        for suffix in ("valueState", "override", "alert", "waiting"):
            if key.endswith(suffix) and key != suffix:
                ch = key[: -len(suffix)]
                c = channels.setdefault(ch, {})
                if suffix == "valueState":
                    c["levelPercent"] = _pct(val)
                elif val:
                    c[{"override": "overridden", "waiting": "waitingMinMax"}.get(suffix, suffix)] = val
    if channels:
        item["channels"] = channels
    return item


def _pct(v: Any) -> float | None:
    return round(v / 100, 1) if isinstance(v, (int, float)) else None


def _eighths(v: Any) -> float | None:
    return round(v / 8, 2) if isinstance(v, (int, float)) else None


def _hundredths(v: Any) -> float | None:
    return round(v / 100, 2) if isinstance(v, (int, float)) else None


def _tenths(v: Any) -> float | None:
    return round(v / 10, 1) if isinstance(v, (int, float)) else None


def find_alerts(doc: dict[str, Any]) -> list[dict[str, str]]:
    alerts: list[dict[str, str]] = []
    for kind, block in (("input", doc.get("Input")), ("output", doc.get("Output"))):
        if not isinstance(block, dict):
            continue
        for name, entry in block.items():
            if not isinstance(entry, dict):
                continue
            for key, val in entry.items():
                if key.endswith("alert") and isinstance(val, str) and val.strip():
                    channel = key[: -len("alert")]
                    alerts.append({"kind": kind, "name": name + (f" ({channel})" if channel else ""), "alert": val})
    return alerts
