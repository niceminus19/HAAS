"""Scenario test for haas_sync: python tools/test_haas_sync.py (needs pyyaml)."""
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from haas_sync import dump, load  # noqa: E402

TOOL = [sys.executable, str(Path(__file__).parent / "haas_sync.py")]
SRC = Path(__file__).resolve().parent.parent / "examples" / "automations"


def run(*args, ok=(0,)):
    r = subprocess.run(TOOL + list(args), capture_output=True, text=True)
    assert r.returncode in ok, f"{args[0]} exit {r.returncode}\n{r.stdout}{r.stderr}"
    return r


def deploy(t, repo):
    run("merge", "--live", t / "live.yaml", "--snapshot", t / "snap.yaml", "--repo", repo,
        "--out", t / "live.yaml", "--snapshot-out", t / "snap.yaml")


def edit_live(t, fn):
    live = load(t / "live.yaml")
    fn(live)
    (t / "live.yaml").write_text(dump(live))


def main():
    t = Path(tempfile.mkdtemp())
    repo = t / "automations"
    shutil.copytree(SRC, repo)
    ui = {"id": "1700000000001", "alias": "my own UI thing", "triggers": [], "actions": []}
    (t / "live.yaml").write_text(dump([ui]))
    (t / "snap.yaml").write_text("[]")

    # 1. first deploy: UI automation kept, every repo automation added
    deploy(t, repo)
    live = load(t / "live.yaml")
    assert live[0] == ui and len(live) == 1 + len(list(repo.glob("*.yaml")))
    deploy(t, repo)  # idempotent: no drift against itself

    # 1b. HA's editor rewrites the whole file on any save, stamping description: ''
    #     and mode: single onto automations that lacked them. That isn't an edit;
    #     a git-side description change must still deploy straight through.
    def ha_rewrite(live):
        for x in live:
            x.setdefault("description", "")
            x.setdefault("mode", "single")
    edit_live(t, ha_rewrite)
    a = load(repo / "haas_trash.yaml")
    a["description"] = "git-side wording"
    (repo / "haas_trash.yaml").write_text(dump(a))
    deploy(t, repo)
    assert next(x for x in load(t / "live.yaml") if x["id"] == "haas_trash")["description"] == "git-side wording"

    # 2. GUI edit (medicine moved to 08:15) → deploy refuses, nothing overwritten
    def medicine_later(live):
        next(a for a in live if a["id"] == "haas_medicine")["triggers"][0]["at"] = "08:15:00"
    edit_live(t, medicine_later)
    r = run("merge", "--live", t / "live.yaml", "--snapshot", t / "snap.yaml", "--repo", repo,
            "--out", t / "x.yaml", "--snapshot-out", t / "y.yaml", ok=(3,))
    assert "medicine" in r.stdout and "vs last deploy: triggers)" in r.stdout, r.stdout
    assert "trash" not in r.stdout, r.stdout  # only the real edit is reported

    # 3. pull brings the edit into git; deploy goes through and keeps it
    run("pull", "--live", t / "live.yaml", "--snapshot", t / "snap.yaml", "--repo", repo)
    assert load(repo / "haas_medicine.yaml")["triggers"][0]["at"] == "08:15:00"
    deploy(t, repo)


    # 4. an alert created in the GUI is adopted under its alias, HA's id kept
    movie = {"id": "1731000000000", "alias": "HAAS: movie night", "triggers": [], "actions": []}
    edit_live(t, lambda live: live.append(movie))
    run("merge", "--live", t / "live.yaml", "--snapshot", t / "snap.yaml", "--repo", repo,
        "--out", t / "x.yaml", "--snapshot-out", t / "y.yaml", ok=(3,))
    run("pull", "--live", t / "live.yaml", "--snapshot", t / "snap.yaml", "--repo", repo)
    assert load(repo / "haas_movie_night.yaml") == movie
    deploy(t, repo)

    # 5. a git-side edit with no GUI edit deploys straight through (git wins)
    a = load(repo / "haas_pet_meals.yaml")
    a["triggers"][0]["at"] = "06:45:00"
    (repo / "haas_pet_meals.yaml").write_text(dump(a))
    deploy(t, repo)
    assert next(x for x in load(t / "live.yaml") if x["id"] == "haas_pet_meals")["triggers"][0]["at"] == "06:45:00"

    # 6. dashboard: one switch card per section; each row names its trigger and opens HA's editor
    run("dashboard", "--repo", repo, "--out", t / "manage.yaml", "--ids", '{"haas_trash": "automation.renamed"}')
    view = load(t / "manage.yaml")
    rows = lambda i: next(c for c in view["sections"][i]["cards"] if c["type"] == "entities")["entities"]
    names = lambda i: [r["name"] for r in rows(i)]
    for name in ("trash", "medicine", "movie night"):
        assert any(n.startswith(name + " · ") for n in names(0)), names(0)
    medicine = next(r for r in rows(0) if r["tap_action"]["navigation_path"].endswith("/haas_medicine"))
    assert "08:15, 20:00" in medicine["name"] and medicine["secondary_info"] == "last-triggered", medicine
    lawn = next(r for r in rows(0) if r["tap_action"]["navigation_path"].endswith("/haas_lawn"))
    assert "sunset +30 min (tue/sat)" in lawn["name"], lawn
    assert not any(c["type"] == "markdown" for sec in view["sections"] for c in sec["cards"])
    trash = next(r for r in rows(0) if r["tap_action"]["navigation_path"].endswith("/haas_trash"))
    assert trash["entity"] == "automation.renamed" and lawn["entity"] == "automation.haas_lawn_watering", trash

    # 7. schedule: per-trigger days and titles feed the Board's "Next" lane
    run("schedule", "--repo", SRC, "--out", t / "schedule.jinja")
    body = re.search(r"\{% raw %\}(.*)\{% endraw %\}", (t / "schedule.jinja").read_text()).group(1)
    sched = {(e["id"], e["type"], tuple(e["at"])): e for e in json.loads(body)}
    assert sched[("haas_trash", "trash_out", ("19:00",))]["days"] == ["wed"], sched
    assert sched[("haas_trash", "trash_in", ("18:00",))]["days"] == ["thu"], sched
    assert sched[("haas_medicine", "medicine", ("08:00",))]["title"] == "Medicine", sched
    lawn = sched[("haas_lawn", "water_on", ())]
    assert lawn["sun"] == {"event": "sunset", "offset": 30} and lawn["days"] == ["tue", "sat"], lawn

    # 8. schedule --live reads HA's automations.yaml: GUI edits show, UI-only automations don't
    r = run("schedule", "--live", t / "live.yaml", "--out", t / "live_schedule.jinja")
    assert "schedule updated" in r.stdout, r.stdout
    body = re.search(r"\{% raw %\}(.*)\{% endraw %\}", (t / "live_schedule.jinja").read_text()).group(1)
    live_sched = json.loads(body)
    assert any(e["id"] == "haas_medicine" and e["at"] == ["08:15"] for e in live_sched), live_sched
    assert all(e["id"] != "1700000000001" for e in live_sched)
    r = run("schedule", "--live", t / "live.yaml", "--out", t / "live_schedule.jinja")
    assert "schedule updated" not in r.stdout, "unchanged schedule must not rewrite"

    print("haas_sync: all scenarios pass")


if __name__ == "__main__":
    main()
