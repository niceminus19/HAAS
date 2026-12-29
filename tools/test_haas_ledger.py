"""Scenario test for haas_ledger: python tools/test_haas_ledger.py (stdlib + tzdata)."""
import base64
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = [sys.executable, str(HERE / "haas_ledger.py")]
# Its own types, so renaming or removing yours can't break this test.
TYPES = """
  'pet_food': {'emoji': '🐕', 'title': 'Pet food', 'hs': [50, 100], 'mode': 'persist'},
  'water_on': {'emoji': '🚿', 'title': 'Water on', 'hs': [90, 100], 'mode': 'flash'},
  'medicine': {'emoji': '💊', 'title': 'Medicine', 'hs': [270, 80], 'mode': 'persist'},
"""

ICS = """BEGIN:VCALENDAR
BEGIN:VTODO
UID:served-1
CREATED:20261116T153000Z
COMPLETED:20261116T184922Z
DESCRIPTION:kibble\\, 1 egg each\\, and gravy\\, plus water
DUE;TZID=Etc/GMT+8:20261116T120000
STATUS:COMPLETED
SUMMARY:🐕 The pets' breakfast
END:VTODO
BEGIN:VTODO
UID:missed-1
CREATED:20261110T153000Z
COMPLETED:20261110T200000Z
DESCRIPTION:wet food\\, 1 egg each\\, and gravy\\, plus a very long line that the calendar
  folds onto a second line
DUE;TZID=Etc/GMT+8:20261110T120000
STATUS:COMPLETED
SUMMARY:🐕 The pets' breakfast
END:VTODO
BEGIN:VTODO
UID:flash-1
CREATED:20261117T014438Z
COMPLETED:20261117T014941Z
DUE;TZID=Etc/GMT+8:20261116T174938
STATUS:COMPLETED
SUMMARY:🚿 Water the lawn · 1/3
END:VTODO
BEGIN:VTODO
UID:pending-1
CREATED:20261117T020000Z
DUE;TZID=Etc/GMT+8:20261116T200000
STATUS:NEEDS-ACTION
SUMMARY:💊 Morning medicine
END:VTODO
BEGIN:VTODO
UID:by-hand
CREATED:20261117T020000Z
STATUS:COMPLETED
COMPLETED:20261117T020500Z
SUMMARY:buy more kibble
END:VTODO
END:VCALENDAR
"""


def b64(obj):
    return base64.b64encode(json.dumps(obj, ensure_ascii=False).encode()).decode()


def main():
    t = Path(tempfile.mkdtemp())
    led, ics = t / "haas" / "ledger.jsonl", t / "alerts.ics"
    ics.write_text(ICS, encoding="utf-8")
    (t / "alerts.jinja").write_text(TYPES, encoding="utf-8")
    base = ["--ledger", led, "--ics", ics, "--types", t / "alerts.jinja", "--tz", "Etc/GMT+8", "--now", "2026-11-16T19:00:00-08:00"]

    def run(*args, ok=(0,)):
        r = subprocess.run(TOOL + [str(x) for x in args + tuple(base)], capture_output=True, text=True)
        assert r.returncode in ok, f"{args[0]} exit {r.returncode}\n{r.stdout}{r.stderr}"
        return json.loads(r.stdout) if r.stdout.strip() else {}

    def rows():
        return [json.loads(x) for x in led.read_text(encoding="utf-8").splitlines()]

    # 1. live events append verbatim, quotes and emoji intact
    run("append", b64({"kind": "raised", "uid": "live-1", "type": "pet_food", "ts": "2026-11-16T16:30:00-08:00",
                       "title": "🐕 The pets' dinner", "detail": 'wet food, "2 biscuits" each'}))
    run("append", b64({"kind": "cleared", "uid": "live-1", "type": "pet_food", "outcome": "served",
                       "ts": "2026-11-16T17:32:00-08:00",
                       "title": "🐕 The pets' dinner", "detail": 'wet food, "2 biscuits" each'}))
    assert rows()[1]["detail"] == 'wet food, "2 biscuits" each', rows()
    run("append", b64({"uid": "x"}), ok=(1,))  # a row with no kind is refused
    assert len(rows()) == 2

    # 2. backfill: outcomes inferred from tick time against due; hand-made to-dos ignored
    r = run("backfill")
    assert r == {"added": 7, "ticked": 3, "unledgered": 0}, r
    by = {(x["uid"], x["kind"]): x for x in rows()}
    assert by[("served-1", "cleared")]["outcome"] == "served"
    assert by[("missed-1", "cleared")]["outcome"] == "missed"        # ticked at its due time: swept
    assert by[("flash-1", "cleared")]["outcome"] == "expired"        # flash types expire
    assert by[("served-1", "cleared")]["inferred"] is True
    assert by[("served-1", "raised")]["ts"] == "2026-11-16T07:30:00-08:00", by[("served-1", "raised")]
    assert "folds onto a second line" in by[("missed-1", "cleared")]["detail"]
    assert ("pending-1", "raised") in by and ("pending-1", "cleared") not in by
    assert not any(u == "by-hand" for u, _ in by)

    # 3. backfill again adds nothing; live rows are never duplicated
    assert run("backfill")["added"] == 0
    assert len(rows()) == 9

    # 4. tally: week by type and outcome, days by outcome
    tl = run("tally")
    assert tl["events"] == 9 and tl["first"].startswith("2026-11-10"), tl
    assert tl["week"]["pet_food"] == {"served": 2, "missed": 1}, tl
    assert {"day": "2026-11-16", "served": 2, "expired": 1} in tl["days"], tl

    # 5. the README question: did the pets get eggs this week?
    c = run("count", b64({"type": "pet_food", "contains": "egg", "days": 7}))
    assert (c["count"], c["of"]) == (1, 3), c
    c = run("count", b64({"type": "pet_food", "contains": "egg", "outcome": "missed", "days": 7}))
    assert c["count"] == 1, c
    assert run("count", b64({"type": "pet_food", "contains": "biscuit", "days": 1}))["count"] == 1

    # 6. a damaged line is skipped, the rest still read
    with open(led, "a", encoding="utf-8") as f:
        f.write("{half a row\n")
    assert run("tally")["events"] == 9

    print("haas_ledger: all scenarios pass")


if __name__ == "__main__":
    main()
