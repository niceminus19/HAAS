#!/usr/bin/env python3
"""haas_deploy — put this repo's alert system into your Home Assistant.

    python3 tools/haas_deploy.py [--dry-run] [--force]     deploy
    python3 tools/haas_deploy.py pull [--prune]            GUI edits → this repo

What it touches, and nothing else:
    packages/haas/  custom_templates/haas/  dashboards/haas/    replaced whole
    automations.yaml    merged: only entries whose id starts with haas_ (or whose
                        alias starts with "HAAS:") change; yours stay as they are
    haas/               its own tools, the ledger, and the last version for rollback

Home Assistant checks the new files before anything reloads, and every script and
alert is confirmed running after. If either fails, the previous files go back.
Stops if an alert was edited in the GUI since the last deploy: pull first, or --force.
"""
import argparse
import io
import json
import re
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

import yaml

from ha import ROOT, Box, api, services, states
from haas_sync import load as load_yaml

TOOLS = ROOT / "tools"
REPO = ROOT / "config" / "automations"
DIRS = ("packages", "custom_templates", "dashboards")
RELOAD = ("homeassistant.reload_custom_templates", "template.reload", "script.reload", "automation.reload")

SWAP = """set -e
rm -rf haas/previous; mkdir -p haas/previous
for d in packages custom_templates dashboards; do
  mkdir -p "$d"
  if [ -d "$d/haas" ]; then mkdir -p "haas/previous/$d"; mv "$d/haas" "haas/previous/$d/haas"; fi
  mv "haas/incoming/$d/haas" "$d/haas"
done
if [ -f automations.yaml ]; then cp automations.yaml haas/previous/automations.yaml; fi
if [ -f haas/deployed.yaml ]; then cp haas/deployed.yaml haas/previous/deployed.yaml; fi
if [ -f haas/incoming/automations.yaml ]; then
  cp haas/incoming/automations.yaml automations.yaml.haas-new; mv automations.yaml.haas-new automations.yaml; fi
cp haas/incoming/haas/* haas/
rm -rf haas/incoming"""

BACK = """set -e
for d in packages custom_templates dashboards; do
  rm -rf "$d/haas"
  if [ -d "haas/previous/$d/haas" ]; then mv "haas/previous/$d/haas" "$d/haas"; fi
done
if [ -f haas/previous/automations.yaml ]; then cp haas/previous/automations.yaml automations.yaml; fi
if [ -f haas/previous/deployed.yaml ]; then cp haas/previous/deployed.yaml haas/deployed.yaml; else rm -f haas/deployed.yaml; fi"""


def sync(*args):
    r = subprocess.run([sys.executable, str(TOOLS / "haas_sync.py"), *map(str, args)])
    if r.returncode:
        sys.exit(r.returncode)


def fetch(box, t):
    """The live automations and the last deploy's copy, into t."""
    live = box.read("automations.yaml")
    (t / "live.yaml").write_text(live or "[]\n", encoding="utf-8")
    if not isinstance(load_yaml(t / "live.yaml") or [], list):
        sys.exit("automations.yaml isn't a list of automations; leaving it alone.")
    (t / "snap.yaml").write_text(box.read("haas/deployed.yaml") or "[]\n", encoding="utf-8")


def hints(box):
    """configuration.yaml lines that only a person should add."""
    text = "\n".join(x.split("#", 1)[0] for x in (box.read("configuration.yaml") or "").splitlines())
    out = []
    if not re.search(r"packages:\s*!include_dir_named\s+packages\b", text):
        out.append("homeassistant:\n  packages: !include_dir_named packages")
    if not re.search(r"^automation[^:]*:\s*!include\s+automations\.yaml", text, re.M):
        out.append("automation: !include automations.yaml")
    if "dashboards/haas/alerts.yaml" not in text:
        out.append("lovelace:\n  dashboards:\n    haas-alerts:\n      mode: yaml\n      title: Alerts\n"
                   "      icon: mdi:bell-ring\n      show_in_sidebar: true\n"
                   "      filename: dashboards/haas/alerts.yaml")
    return out


def stage(t, force, ids):
    """Everything that ships, laid out as it will sit in the config folder.
    ids: automation id -> entity_id, as Home Assistant has them now."""
    s = t / "stage"
    for d in DIRS:
        for f in (ROOT / "config" / d / "haas").rglob("*"):
            if f.is_file():
                to = s / f.relative_to(ROOT / "config")
                to.parent.mkdir(parents=True, exist_ok=True)
                to.write_bytes(f.read_bytes())
    (s / "haas").mkdir()
    sync("merge", "--live", t / "live.yaml", "--snapshot", t / "snap.yaml", "--repo", REPO,
         "--out", t / "merged.yaml", "--snapshot-out", s / "haas" / "deployed.yaml", *(["--force"] if force else []))
    sync("dashboard", "--repo", REPO, "--out", s / "dashboards" / "haas" / "manage.yaml", "--ids", json.dumps(ids))
    sync("schedule", "--repo", REPO, "--out", s / "custom_templates" / "haas" / "schedule.jinja")
    # Rewriting the file drops a person's comments, so only do it when it changes something.
    changed = (load_yaml(t / "merged.yaml") or []) != (load_yaml(t / "live.yaml") or [])
    if changed:
        (s / "automations.yaml").write_bytes((t / "merged.yaml").read_bytes())
    for name in ("haas_sync.py", "haas_ledger.py"):
        (s / "haas" / name).write_bytes((TOOLS / name).read_bytes())
    return s, changed


def tarball(s):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as z:
        for f in sorted(s.rglob("*")):
            if f.is_file():
                z.add(f, arcname=str(f.relative_to(s)))
    return buf.getvalue()


def verdict():
    r = api("POST", "/api/config/core/check_config", timeout=180)
    bad = r.get("errors") or ""
    # A broken package can come back as a warning, with the block silently dropped.
    if re.search(r"haas", r.get("warnings") or "", re.I):
        bad += "\n" + r["warnings"]
    return bad.strip() if (bad.strip() or r.get("result") != "valid") else ""


def reload():
    have = services()
    for svc in RELOAD:
        if svc in have:
            api("POST", "/api/services/" + svc.replace(".", "/"), {})


def broken():
    """Scripts and alerts Home Assistant turned off. It calls a config with one bad
    script "valid" and just disables that script, so look at what is really running."""
    now = states()
    scripts = [f"script.{k}" for f in (ROOT / "config" / "packages" / "haas").glob("*.yaml")
               for k in (load_yaml(f).get("script") or {})]
    autos = {s["attributes"].get("id"): s["state"] for e, s in now.items() if e.startswith("automation.")}
    wanted = [load_yaml(f)["id"] for f in REPO.glob("*.yaml")]
    wanted += [x["id"] for f in (ROOT / "config" / "packages" / "haas").glob("*.yaml")
               for x in (load_yaml(f).get("automation") or [])]
    return ([s for s in scripts if s not in now or now[s]["state"] == "unavailable"]
            + [i for i in wanted if autos.get(str(i), "unavailable") == "unavailable"])


def deploy(a):
    box = Box()
    todo = hints(box)
    now = {} if a.dry_run else states()
    running = "sensor.haas_ledger" in now
    ids = {s["attributes"]["id"]: e for e, s in now.items() if e.startswith("automation.") and s["attributes"].get("id")}
    with tempfile.TemporaryDirectory() as d:
        t = Path(d)
        fetch(box, t)
        s, changed = stage(t, a.force, ids)
        print(f"{'would install' if a.dry_run else 'installing'} into {box.where}:")
        for f in sorted(s.rglob("*")):
            if f.is_file() and f.name != "automations.yaml":
                print("  ", f.relative_to(s))
        print("   automations.yaml", "(merged)" if changed else "(no change needed)")
        if a.dry_run:
            show(todo)
            return
        box.run("set -e; rm -rf haas/incoming; mkdir -p haas/incoming; tar xzf - -C haas/incoming", stdin=tarball(s))
        box.run(SWAP)

    bad = verdict()
    if bad:
        box.run(BACK)
        sys.exit(f"Home Assistant rejected the new config, so the previous files are back:\n{bad}")
    reload()
    if running:
        for _ in range(10):  # a reload settles within a second or two
            off = broken()
            if not off:
                break
            time.sleep(1)
        else:
            box.run(BACK)
            reload()
            sys.exit("Home Assistant disabled these, so the previous files are back "
                     "(Settings → System → Logs says why):\n  " + "\n  ".join(off))
    show(todo)
    now = states()
    if todo:
        return
    if "todo.alerts" not in now:
        print("Next: add the Local To-do integration and name the list Alerts (→ todo.alerts).")
    if "sensor.haas_ledger" not in now or "script.alert_raise" not in now:
        print("Next: restart Home Assistant once. After that, deploys only reload.")
    else:
        print("Deployed and reloaded.")


def show(todo):
    if todo:
        print("\nconfiguration.yaml still needs these lines (merge them with what's there, then restart once):\n")
        print("\n".join(todo) + "\n")


def pull(a):
    with tempfile.TemporaryDirectory() as d:
        t = Path(d)
        fetch(Box(), t)
        sync("pull", "--live", t / "live.yaml", "--snapshot", t / "snap.yaml", "--repo", REPO,
             *(["--prune"] if a.prune else []))
    print("Pulled. Review with git diff.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", choices=["deploy", "pull"], default="deploy")
    ap.add_argument("--dry-run", action="store_true", help="show what would be installed, change nothing")
    ap.add_argument("--force", action="store_true", help="let this repo win over GUI edits")
    ap.add_argument("--prune", action="store_true", help="pull: also delete files for alerts deleted in the GUI")
    a = ap.parse_args()
    try:
        {"deploy": deploy, "pull": pull}[a.cmd](a)
    except yaml.YAMLError as e:
        sys.exit(f"YAML problem, nothing was installed: {e}")


if __name__ == "__main__":
    main()
