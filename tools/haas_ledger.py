#!/usr/bin/env python3
"""HAAS ledger: every alert raise and clear as one JSON line, kept forever.

    /config/haas/ledger.jsonl   append-only; the long memory of the house

HA keeps a day of this in sensors; the to-do list keeps ticked items with no outcome.
The ledger is the durable record, in a format grep, jq and pandas all read.

    append   <b64 json>   one event row (HA calls this on alert_raised / alert_cleared)
    tally                 summary JSON for sensor.haas_ledger (14 days by day, 7 by type)
    count    <b64 json>   {"type","outcome","contains","days"} → how often, for voice
    backfill              copy anything the to-do list holds that the ledger lacks

Arguments travel as base64 JSON so titles with quotes, commas and emoji survive
HA's shell_command untouched. Standard library only: it runs inside HA's container.
Rows are only ever appended, so order in the file is arrival order; readers sort by ts.
"""
import argparse
import base64
import fcntl
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

LEDGER = Path("/config/haas/ledger.jsonl")
ICS = Path("/config/.storage/local_todo.alerts.ics")
TYPES = Path("/config/custom_templates/haas/alerts.jinja")
CORE = Path("/config/.storage/core.config")


def house_tz():
    """The time zone Home Assistant is set to; TZ, then UTC, if that can't be read."""
    try:
        return json.loads(CORE.read_text(encoding="utf-8"))["data"]["time_zone"]
    except (OSError, ValueError, KeyError):
        return os.environ.get("TZ") or "UTC"


def unb64(arg):
    return json.loads(base64.b64decode(arg).decode("utf-8")) if arg else {}


def when(ts):
    d = datetime.fromisoformat(ts)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def read(path):
    rows = []
    if path.exists():
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                print(f"ledger: line {n} unreadable, skipped", file=sys.stderr)
    return rows


def append(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
        f.flush()
        os.fsync(f.fileno())


def cleared_since(rows, start):
    return [r for r in rows if r.get("kind") == "cleared" and when(r["ts"]) >= start]


def tally(rows, now):
    out = {"events": len(rows), "first": "", "last": "", "week": {}, "days": []}
    if rows:
        stamps = sorted(r["ts"] for r in rows if r.get("ts"))
        out["first"], out["last"] = stamps[0], stamps[-1]
    for r in cleared_since(rows, now - timedelta(days=7)):
        t = out["week"].setdefault(r.get("type", "unknown"), {})
        t[r.get("outcome", "served")] = t.get(r.get("outcome", "served"), 0) + 1
    days = {}
    for r in cleared_since(rows, now - timedelta(days=14)):
        d = days.setdefault(when(r["ts"]).astimezone(now.tzinfo).date().isoformat(), {})
        d[r.get("outcome", "served")] = d.get(r.get("outcome", "served"), 0) + 1
    out["days"] = [dict(day=k, **v) for k, v in sorted(days.items())]
    return out


def count(rows, q, now):
    days = int(q.get("days", 7))
    want = q.get("outcome", "served")
    needle = (q.get("contains") or "").lower().strip()
    pool = [r for r in cleared_since(rows, now - timedelta(days=days))
            if not q.get("type") or r.get("type") == q["type"]]
    hits = [r for r in pool if r.get("outcome", "served") == want
            and needle in (r.get("title", "") + " " + r.get("detail", "")).lower()]
    return {"count": len(hits), "of": len(pool), "days": days,
            "last": max((r["ts"] for r in hits), default="")}


# ---- backfill: the to-do list's own file → ledger rows ---------------------------

def alert_types(path):
    """emoji → (type key, mode), read straight from the alert_types() dict."""
    pat = re.compile(r"'(\w+)':\s*\{'emoji':\s*'([^']+)'.*?'mode':\s*'(\w+)'")
    return {m[2]: (m[1], m[3]) for m in pat.finditer(path.read_text(encoding="utf-8"))}


def vtodos(text):
    lines = []
    for raw in text.splitlines():  # RFC 5545: a leading space continues the line above
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    item = None
    for line in lines:
        if line == "BEGIN:VTODO":
            item = {}
        elif line == "END:VTODO" and item is not None:
            yield item
            item = None
        elif item is not None and ":" in line:
            head, value = line.split(":", 1)
            name, _, params = head.partition(";")
            item[name] = (value, params)


def unescape(s):
    return re.sub(r"\\([,;\\nN])", lambda m: "\n" if m[1] in "nN" else m[1], s)


def ics_time(value, params, fallback):
    m = re.search(r"TZID=([^;:]+)", params or "")
    try:
        if value.endswith("Z"):
            return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        return datetime.strptime(value, "%Y%m%dT%H%M%S").replace(tzinfo=ZoneInfo(m[1]) if m else fallback)
    except ValueError:
        return None  # date-only or malformed: no usable instant


def backfill(ledger, ics, types_path, tz):
    types = alert_types(types_path)
    have = {(r.get("uid"), r.get("kind")) for r in read(ledger)}
    new, done = [], set()
    for v in vtodos(ics.read_text(encoding="utf-8")):
        summary = unescape(v.get("SUMMARY", ("", ""))[0])
        key = types.get(summary.split(" ", 1)[0])
        uid = v.get("UID", ("", ""))[0]
        if not key or not uid:
            continue  # a hand-added to-do, not an alert
        base = {"uid": uid, "type": key[0], "title": summary, "src": "backfill",
                "detail": unescape(v.get("DESCRIPTION", ("", ""))[0])}
        made = ics_time(*v["CREATED"], tz) if "CREATED" in v else None
        if made and (uid, "raised") not in have:
            new.append(dict(base, kind="raised", ts=made.astimezone(tz).isoformat()))
        if v.get("STATUS", ("", ""))[0] != "COMPLETED" or "COMPLETED" not in v:
            continue
        done.add(uid)
        if (uid, "cleared") in have:
            continue
        at = ics_time(*v["COMPLETED"], tz)
        due = ics_time(*v["DUE"], tz) if "DUE" in v else None
        # Past-due items are cleared by the sweeper, so a completion at or after the
        # due time was the house giving up; one before it was a person.
        swept = bool(at and due and at >= due)
        outcome = ("missed" if key[1] == "persist" else "expired") if swept else "served"
        new.append(dict(base, kind="cleared", outcome=outcome, inferred=True,
                        ts=(at or datetime.now(tz)).astimezone(tz).isoformat()))
    if new:
        append(ledger, sorted(new, key=lambda r: r["ts"]))
    after = {r.get("uid") for r in read(ledger) if r.get("kind") == "cleared"}
    return {"added": len(new), "ticked": len(done), "unledgered": len(done - after)}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["append", "tally", "count", "backfill"])
    ap.add_argument("arg", nargs="?", default="")
    ap.add_argument("--ledger", type=Path, default=LEDGER)
    ap.add_argument("--ics", type=Path, default=ICS)
    ap.add_argument("--types", type=Path, default=TYPES)
    ap.add_argument("--tz", default=house_tz())
    ap.add_argument("--now", help="ISO time to treat as now (tests)")
    a = ap.parse_args()
    tz = ZoneInfo(a.tz)
    now = when(a.now).astimezone(tz) if a.now else datetime.now(tz)

    if a.cmd == "append":
        row = unb64(a.arg)
        if row.get("kind") not in ("raised", "cleared"):
            sys.exit("append: row needs kind raised|cleared")
        row.setdefault("ts", now.isoformat())
        append(a.ledger, [row])
        out = {"ok": True}
    elif a.cmd == "tally":
        out = tally(read(a.ledger), now)
    elif a.cmd == "count":
        out = count(read(a.ledger), unb64(a.arg), now)
    else:
        out = backfill(a.ledger, a.ics, a.types, tz)
        print(json.dumps(out))
        sys.exit(1 if out["unledgered"] else 0)  # nonzero = keep the to-do items
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
