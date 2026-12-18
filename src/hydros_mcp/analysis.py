"""Turn raw HYDROS data into compact summaries an AI assistant can reason about.

Log points are arrays. Current API docs say timestamps are epoch milliseconds
and come first; the value follows, and some series (events, enum labels) add
a string. These helpers read points defensively because the exact layout is
not spelled out in the public reference.

On/off series need care. The reference says a point is logged when the state
changes, but a real controller also logs each input's unchanged value about
once an hour (outputs log changes only). So a point is not a change: every
count here goes through real_changes, which keeps only the points whose value
differs from the one before.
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
        return _num(ts), _num(val), text if isinstance(text, str) and text else None
    if not isinstance(point, (list, tuple)) or not point:
        return None, None, None
    ts = _num(point[0])
    value = None
    text = None
    for item in point[1:]:
        if isinstance(item, str):
            if text is None and item:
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
    since_ms: float | None = None,
) -> dict[str, Any]:
    """Stats plus an evenly thinned sample of points for one series.

    Points before since_ms (fetched to learn what an on/off series was showing
    when the window opened) are not reported. For an on/off series the points
    listed are its real changes, not its hourly repeats.
    """
    stype = series.get("sensorType", "unknown")
    ftype = series.get("type")
    raw = series.get("points") or []
    fetched = [split_point(p) for p in raw]
    fetched = [p for p in fetched if p[0] is not None]
    pts = [p for p in fetched if since_ms is None or p[0] >= since_ms]
    out: dict[str, Any] = {
        "name": name,
        "type": ftype,
        "unit": UNITS.get(str(ftype)),
        "sensorType": stype,
        "pointCount": len(pts),
    }
    if series.get("loggedAs"):
        out["loggedAs"] = series["loggedAs"]
    if not pts:
        return out
    out["first"] = fmt_ts(pts[0][0], tz)
    out["last"] = fmt_ts(pts[-1][0], tz)
    values = [p[1] for p in pts if p[1] is not None]
    shown = pts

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
        shown = real_changes(fetched, since_ms)
        out["stateChanges"] = len(shown)
        if shown:
            out["lastChange"] = fmt_ts(shown[-1][0], tz)
            out["changedTo"] = {str(_clean(k)): v for k, v in Counter(c[1] for c in shown).most_common(10)}
        labels = {str(_clean(p[1])): p[2] for p in pts if p[2] and p[1] is not None}
        if labels:
            out["labels"] = labels
        out["latest"] = _clean(values[-1])

    sample = thin(shown, max_points)
    out["points"] = [
        {k: v for k, v in (("time", fmt_ts(t, tz)), ("value", _clean(v)), ("text", s)) if v is not None}
        for t, v, s in sample
    ]
    if stype in ("bool", "enum") and values:
        out["pointsNote"] = (
            f"the {len(shown)} real changes" if len(sample) == len(shown)
            else f"showing {len(sample)} of {len(shown)} real changes, evenly spaced"
        ) + f"; {len(pts)} reports in all (inputs repeat their unchanged value about hourly)"
    elif len(sample) < len(shown):
        out["pointsNote"] = f"showing {len(sample)} of {len(shown)} points, evenly spaced"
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


def _parsed(points: Iterable[Any]) -> list[tuple[float, float, str | None]]:
    """Points as (time, value, text), leaving out any without a time or a value."""
    out = []
    for p in points:
        ts, val, text = p if isinstance(p, tuple) and len(p) == 3 else split_point(p)
        if ts is not None and val is not None:
            out.append((ts, val, text))
    return out


def real_changes(points: Iterable[Any], since_ms: float | None = None) -> list[tuple[float, float, str | None]]:
    """The points where an on/off or enum series changed value, at or after since_ms.

    A point with the same value as the one before is the controller repeating
    itself (inputs do, about hourly) and is skipped. Points before since_ms
    only tell what the series was showing when the window opened. A series'
    very first point has nothing before it; it counts as a change, as the API
    reference says a logged point is one.
    """
    out = []
    previous: float | None = None
    for ts, val, text in _parsed(points):
        if val != previous and (since_ms is None or ts >= since_ms):
            out.append((ts, val, text))
        previous = val
    return out


def runs(points: Iterable[Any], end_ms: float) -> list[dict[str, Any]]:
    """Group a bool/enum series into consecutive runs of the same value.

    A run starts at the first point with its value and lasts until the value
    changes (or end_ms for the final, still-open run). Repeats of the same
    value extend the run they are in.
    """
    parsed = _parsed(points)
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
               max_runs: int = 40, since_ms: float | None = None) -> dict[str, Any]:
    """How long each 'on' period lasted, plus flapping indicators.

    'On' means value > on_threshold (outputs use 0..10000, sensors 0/1).
    With since_ms, the points before it only set the scene: periods that ended
    before it are left out, and a period already under way when the data
    begins is marked, since its true start is not known.
    """
    points = series.get("points") or []
    rs = runs(points, end_ms)
    for i, r in enumerate(rs):
        r["early"] = since_ms is not None and i == 0 and r["start"] < since_ms
    if since_ms is not None:
        rs = [r for r in rs if r["end"] > since_ms]
    on = [r for r in rs if r["value"] is not None and r["value"] > on_threshold]
    durations = [(r["end"] - r["start"]) / 1000 for r in on if not r["open"] and not r["early"]]
    report: dict[str, Any] = {
        "name": name,
        "sensorType": series.get("sensorType"),
        "changes": len(real_changes(points, since_ms)),
        "onPeriods": len(on),
    }
    if series.get("loggedAs"):
        report["loggedAs"] = series["loggedAs"]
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
        if rs[-1]["early"]:
            report["currentSinceNote"] = "at or before this time; no change since the data fetched begins"
    report["recentOnPeriods"] = [
        {
            "start": fmt_ts(r["start"], tz),
            "end": None if r["open"] else fmt_ts(r["end"], tz),
            "duration": fmt_duration((r["end"] - r["start"]) / 1000),
            "stillOn": r["open"] or None,
            "startedEarlier": r["early"] or None,
            "value": _clean(r["value"]),
        }
        for r in on[-max_runs:]
    ]
    for item in report["recentOnPeriods"]:
        for key in ("stillOn", "end", "startedEarlier"):
            if item[key] is None:
                item.pop(key)
    return report


def flapping_score(series: dict[str, Any], window_ms: float = 600_000, since_ms: float | None = None,
                   tz: str = "UTC") -> dict[str, Any]:
    """Count real changes, and those within window_ms of the previous one.

    A float or optical level sensor that bounces (wet/dry/wet within a few
    minutes) shows many quick changes; a stuck sensor shows none. 'reports'
    counts every point in the window, repeats included: a sensor with reports
    but no changes is alive and steady, one with neither has stopped reporting.
    """
    points = _parsed(series.get("points") or [])
    times = [c[0] for c in real_changes(points, since_ms)]
    quick = sum(1 for a, b in zip(times, times[1:]) if b - a < window_ms)
    per_day: Counter[str] = Counter()
    zone = ZoneInfo(tz)
    for t in times:
        per_day[datetime.fromtimestamp(t / 1000, tz=timezone.utc).astimezone(zone).strftime("%Y-%m-%d")] += 1
    return {
        "changes": len(times),
        "changesWithin10MinOfPrevious": quick,
        "reports": sum(1 for p in points if since_ms is None or p[0] >= since_ms),
        "busiestDays": dict(per_day.most_common(5)),
        "lastChange": times[-1] if times else None,
    }


def merge_spellings(parts: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    """One series from the same series logged under several spellings of its name.

    HYDROS files points under the name the input or output had at the time, so
    a renamed one has its history in two places. The points are put in time
    order; type and the rest come from the spelling with the newest point.
    """
    def newest(part: tuple[str, dict[str, Any]]) -> float:
        times = [split_point(p)[0] for p in part[1].get("points") or []]
        return max((t for t in times if t is not None), default=float("-inf"))

    parts = [(spelling, entry) for spelling, entry in parts if isinstance(entry, dict)]
    if not parts:
        return {}
    ordered = sorted(parts, key=newest)
    points = [p for _, entry in ordered for p in entry.get("points") or [] if split_point(p)[0] is not None]
    points.sort(key=lambda p: split_point(p)[0])
    return {**ordered[-1][1], "points": points, "loggedAs": [spelling for spelling, _ in ordered]}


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
