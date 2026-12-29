#!/usr/bin/env python3
"""haas_sync — HAAS automations live in git AND stay editable in HA's GUI.

HA's automation editor only edits /config/automations.yaml. HAAS keeps one
automation per file in config/automations/ and merges them into that file on
deploy, leaving every non-HAAS (UI-made) automation exactly where it was.

  merge      live + repo -> automations.yaml to deploy    (make deploy)
             exits 3 if a HAAS automation was changed in the GUI since the
             last deploy and that change isn't in git yet: run `make pull`
  pull       live -> repo files, GUI edits only           (make pull)
  dashboard  repo files -> the Manage view (Alerts dashboard → Manage)
  schedule   repo files, or the live automations.yaml -> schedule.jinja for the
             Board. On HA, shell_command.haas_schedule runs it with --live after
             every automation reload, so GUI edits reach the Board without a deploy.

Managed = id starts with ID_PREFIXES, or alias starts with ALIAS_PREFIXES.
So an alert created in the GUI and named "HAAS: feed the fish" gets adopted
by the next pull, keeping the id HA gave it.
"""
import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

import yaml

ID_PREFIXES = ("haas_",)
ALIAS_PREFIXES = ("HAAS:",)


# ---- YAML in/out ----------------------------------------------------------
class Tagged:
    """!secret, !input and friends pass through untouched."""

    def __init__(self, tag, value):
        self.tag, self.value = tag, value

    def __eq__(self, other):
        return isinstance(other, Tagged) and (self.tag, self.value) == (other.tag, other.value)


class Loader(yaml.SafeLoader):
    pass


def _tagged_in(loader, _suffix, node):
    if isinstance(node, yaml.ScalarNode):
        return Tagged(node.tag, loader.construct_scalar(node))
    if isinstance(node, yaml.SequenceNode):
        return Tagged(node.tag, loader.construct_sequence(node, deep=True))
    return Tagged(node.tag, loader.construct_mapping(node, deep=True))


Loader.add_multi_constructor("!", _tagged_in)


class Dumper(yaml.SafeDumper):
    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow, False)  # lists indented under their key


def _str_out(dumper, s):
    # Multi-line templates stay readable as | blocks.
    return dumper.represent_scalar("tag:yaml.org,2002:str", s, style="|" if "\n" in s else None)


def _tagged_out(dumper, t):
    if isinstance(t.value, list):
        return dumper.represent_sequence(t.tag, t.value)
    if isinstance(t.value, dict):
        return dumper.represent_mapping(t.tag, t.value)
    return dumper.represent_scalar(t.tag, t.value)


Dumper.add_representer(str, _str_out)
Dumper.add_representer(Tagged, _tagged_out)


def load(path):
    p = Path(path)
    if not p.exists() or not p.read_text().strip():
        return None
    return yaml.load(p.read_text(), Loader=Loader)


def dump(data):
    return yaml.dump(data, Dumper=Dumper, sort_keys=False, allow_unicode=True, width=1000)


def write(path, data):
    Path(path).write_text(dump(data))


# ---- what HAAS owns ---------------------------------------------------------
def key(a):
    return str(a.get("id", ""))


def managed(a):
    return isinstance(a, dict) and "id" in a and (
        key(a).startswith(ID_PREFIXES) or str(a.get("alias", "")).startswith(ALIAS_PREFIXES)
    )


def by_id(items):
    return {key(a): a for a in (items or []) if managed(a)}


def repo_files(repo):
    """id -> (path, automation) for every file in config/automations/."""
    out = {}
    for p in sorted(Path(repo).glob("*.yaml")):
        a = load(p)
        if not isinstance(a, dict) or "id" not in a:
            sys.exit(f"{p}: expected one automation (a mapping) with an id")
        if not managed(a):
            sys.exit(f"{p}: id/alias doesn't match the HAAS prefixes, so merge would drop it")
        if key(a) in out:
            sys.exit(f"duplicate id {key(a)}: {out[key(a)][0]} and {p}")
        out[key(a)] = (p, a)
    return out


def slug(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_") or "automation"


# ---- commands -------------------------------------------------------------
def norm(a):
    """What an automation means, minus what HA's editor stamps on when it rewrites
    automations.yaml (empty description, default mode)."""
    if not isinstance(a, dict):
        return a
    out = dict(a)
    if not out.get("description"):
        out.pop("description", None)
    if out.get("mode") == "single":
        out.pop("mode")
    return out


def same(a, b):
    return norm(a) == norm(b)


def fields_differ(a, b):
    a, b = norm(a) or {}, norm(b) or {}
    return sorted(f for f in set(a) | set(b) if a.get(f) != b.get(f))


def gui_drift(live_m, snap, repo):
    """HAAS automations the GUI changed since the last deploy that git doesn't have."""
    drift = []
    for k, x in live_m.items():
        if not same(x, repo.get(k)) and not same(x, snap.get(k)):
            if k in snap:
                what = "vs last deploy: " + ", ".join(fields_differ(x, snap[k]))
            elif k in repo:
                what = "no snapshot; differs from git in: " + ", ".join(fields_differ(x, repo[k]))
            else:
                what = "new in GUI"
            drift.append(f"  changed in GUI: {x.get('alias', k)}  [{k}]  ({what})")
    for k, x in snap.items():
        if k not in live_m and same(repo.get(k), x):
            drift.append(f"  deleted in GUI: {x.get('alias', k)}  [{k}]")
    return drift


def cmd_merge(a):
    live = load(a.live) or []
    snap = by_id(load(a.snapshot))
    repo = {k: auto for k, (_, auto) in repo_files(a.repo).items()}
    drift = gui_drift(by_id(live), snap, repo)
    if not snap:
        print(f"note: deploy snapshot {a.snapshot} is empty or missing; GUI edits can't be told "
              "from git edits, so any HAAS automation that differs from git is held back.")
    if drift and not a.force:
        print("GUI edits to HAAS automations aren't in git yet, refusing to overwrite them:")
        print("\n".join(drift))
        print("Run `make pull`, then deploy again. (Or --force to let git win.)")
        sys.exit(3)
    # UI-made automations keep their place; HAAS ones follow, in repo order.
    out = [x for x in live if not managed(x)] + list(repo.values())
    write(a.out, out)
    write(a.snapshot_out, list(repo.values()))
    print(f"merged: {len(repo)} HAAS + {len(out) - len(repo)} other automations")


def cmd_pull(a):
    live_m = by_id(load(a.live))
    snap = by_id(load(a.snapshot))
    files = repo_files(a.repo)
    taken = {p.name for p, _ in files.values()}
    for k, x in live_m.items():
        if same(x, snap.get(k)):
            continue  # untouched in the GUI since deploy; git's copy stands
        if k in files:
            path = files[k][0]
            if same(files[k][1], x):
                continue
        else:
            name = f"{slug(x.get('alias') or k)}.yaml"
            path = Path(a.repo) / (name if name not in taken else f"{slug(k)}.yaml")
            taken.add(path.name)
        write(path, x)
        print(f"  pulled: {path}")
    for k, (path, x) in files.items():
        if k in snap and k not in live_m and same(snap[k], x):
            if a.prune:
                path.unlink()
                print(f"  removed (deleted in GUI): {path}")
            else:
                print(f"  deleted in GUI, still in git: {path}  (rerun with --prune)")


def short(auto):
    alias = str(auto.get("alias", key(auto)))
    return alias.split(":", 1)[-1].strip() if alias.startswith("HAAS:") else alias


def _hm(t):
    return str(t)[:5] if re.match(r"^\d\d:\d\d", str(t)) else str(t)


def when(auto):
    """Human summary of an automation's triggers."""
    out = []
    for t in auto.get("triggers") or []:
        kind = t.get("trigger") or t.get("platform")
        if kind == "time":
            out += [_hm(x) for x in (t["at"] if isinstance(t["at"], list) else [t["at"]])]
        elif kind == "sun":
            m = re.match(r"^([+-])?(\d+):(\d+)", str(t.get("offset", "")))
            mins = (int(m[2]) * 60 + int(m[3])) * (-1 if m and m[1] == "-" else 1) if m else 0
            out.append(f"{t.get('event')}" + (f" {mins:+d} min" if mins else ""))
        elif kind == "conversation":
            cmd = t["command"] if isinstance(t["command"], list) else [t["command"]]
            out.append(f"“{cmd[0]}”")
        elif kind == "state":
            ents = t["entity_id"] if isinstance(t["entity_id"], list) else [t["entity_id"]]
            out.append(" / ".join(e.split(".", 1)[-1].replace("_", " ") for e in ents) + " changes")
        elif kind == "event":
            ev = t.get("event_type", "")
            names = {"timer.finished": "timer ends", "alert_cleared": "alert ticked",
                     "alert_raised": "alert raised"}
            out.append(names.get(ev, "button press" if ev.endswith("button_press") else ev.replace("_", " ")))
        else:
            out.append(str(kind))
    seen = []
    for w in out:
        if w not in seen:
            seen.append(w)
    days = [c["weekday"] for c in auto.get("conditions") or [] if isinstance(c, dict) and "weekday" in c]
    tail = f" ({', '.join(d if isinstance(d, str) else '/'.join(d) for d in days)})" if days else ""
    return ", ".join(seen) + tail


def toggles(heading, items, ids):
    """One card per group: each row is the on/off switch, named with its trigger,
    last-triggered underneath, tap opens HA's editor (description lives there).
    `ids` maps automation id -> entity_id; one HA hasn't met yet gets HA's own rule,
    automation.<slug of alias>."""
    rows = []
    for x in sorted(items, key=lambda x: short(x).lower()):
        eid = ids.get(key(x)) or "automation." + slug(str(x.get("alias", key(x))))
        rows.append({"entity": eid, "name": f"{short(x)} · {when(x)}",
                     "secondary_info": "last-triggered",
                     "tap_action": {"action": "navigate",
                                    "navigation_path": f"/config/automation/edit/{key(x)}"}})
    return {"type": "entities", "title": heading, "state_color": True,
            "show_header_toggle": False, "entities": rows, "grid_options": {"columns": "full"}}


def cmd_dashboard(a):
    autos = [auto for _, auto in repo_files(a.repo).values()]
    ids = json.loads(a.ids)
    sections = [{"type": "grid", "column_span": 2, "cards": [toggles("Alerts", autos, ids)]}]
    sections[0]["cards"].append({
        "type": "button", "name": "New alert", "icon": "mdi:plus",
        "show_state": False, "grid_options": {"columns": 6, "rows": 1},
        "tap_action": {"action": "navigate", "navigation_path": "/config/automation/edit/new"},
    })
    view = {"title": "Manage", "path": "manage", "icon": "mdi:tune-variant",
            "type": "sections", "max_columns": 2, "sections": sections}
    Path(a.out).write_text("# GENERATED by tools/haas_sync.py dashboard. Edit config/automations/, not this.\n" + dump(view))


# ---- schedule: what's coming, for the departures board -----------------------
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _as_list(v):
    return v if isinstance(v, list) else [v]


def _trigger_ids(conds):
    """Trigger ids a condition block tests for (recurses into and/or)."""
    out = set()
    for c in _as_list(conds or []):
        if not isinstance(c, dict):
            continue
        if c.get("condition") == "trigger":
            out |= {str(i) for i in _as_list(c.get("id"))}
        out |= _trigger_ids(c.get("conditions"))
    return out


def _weekdays(conds):
    """Weekdays a condition block allows (None = any day). Recurses into and."""
    allowed = None
    for c in _as_list(conds or []):
        if not isinstance(c, dict):
            continue
        if "weekday" in c:
            d = set(_as_list(c["weekday"]))
            allowed = d if allowed is None else allowed & d
        if c.get("condition") == "and":
            d = _weekdays(c.get("conditions"))
            if d is not None:
                allowed = d if allowed is None else allowed & d
    return allowed


def days_for(auto, tid):
    """Weekdays on which trigger `tid` makes it past the conditions (None = every day).
    Top level is an implicit AND. An `or` block passes on the union of its options
    that apply to this trigger (options testing a different trigger id don't)."""
    allowed = None
    for c in auto.get("conditions") or []:
        if not isinstance(c, dict):
            continue
        if c.get("condition") == "or":
            union, any_day = set(), False
            for opt in c.get("conditions") or []:
                ids = _trigger_ids(opt)
                if ids and tid not in ids:
                    continue
                d = _weekdays(opt)
                if d is None:
                    any_day = True
                else:
                    union |= d
            d = None if any_day else union
        else:
            d = _weekdays(c)
        if d is not None:
            allowed = d if allowed is None else allowed & d
    return allowed


def first_raise(actions, tid):
    """The first script.alert_raise this trigger reaches, following if/choose by trigger id."""
    for a in _as_list(actions or []):
        if not isinstance(a, dict):
            continue
        if a.get("action") == "script.alert_raise":
            return a.get("data") or {}
        if "if" in a:
            ids = _trigger_ids(a["if"])
            branch = a.get("then") if (not ids or tid in ids) else a.get("else")
            r = first_raise(branch, tid)
            if r:
                return r
        if "choose" in a:
            for opt in a["choose"] or []:
                ids = _trigger_ids(opt.get("conditions"))
                if not ids or tid in ids:
                    r = first_raise(opt.get("sequence"), tid)
                    if r:
                        return r
            r = first_raise(a.get("default"), tid)
            if r:
                return r
        for k in ("sequence", "parallel", "then"):
            if k in a and "if" not in a:
                r = first_raise(a[k], tid)
                if r:
                    return r
    return None


def _clock(v):
    """'07:30:00' / 27000 (YAML 1.1 sexagesimal) -> '07:30', else None (entity refs etc.)."""
    if isinstance(v, int):
        return f"{v // 3600:02d}:{v % 3600 // 60:02d}"
    m = re.match(r"^(\d{1,2}):(\d\d)", str(v))
    return f"{int(m[1]):02d}:{m[2]}" if m else None


def schedule(autos):
    """One entry per (automation, trigger) that raises an alert on the clock or the sun."""
    out = []
    for auto in autos:
        for n, t in enumerate(auto.get("triggers") or []):
            kind = t.get("trigger") or t.get("platform")
            if kind not in ("time", "sun"):
                continue
            tid = str(t.get("id", n))
            data = first_raise(auto.get("actions"), tid)
            if not data or "{" in str(data.get("title", "")) or not data.get("type"):
                continue
            days = days_for(auto, tid)
            if days is not None and not days:
                continue
            title = str(data["title"])
            e = {"id": key(auto), "type": data["type"], "title": title[:1].upper() + title[1:],
                 "days": [d for d in DAYS if d in days] if days is not None else [],
                 "at": [], "sun": None}
            if kind == "time":
                e["at"] = [c for c in (_clock(x) for x in _as_list(t.get("at"))) if c]
                if not e["at"]:
                    continue
            else:
                m = re.match(r"^([+-])?(\d+):(\d+)", str(t.get("offset", "")))
                mins = (int(m[2]) * 60 + int(m[3])) * (-1 if m[1] == "-" else 1) if m else 0
                e["sun"] = {"event": t.get("event", "sunset"), "offset": mins}
            out.append(e)
    return out


def cmd_schedule(a):
    if a.live:
        autos = [x for x in (load(a.live) or []) if managed(x)]
        src = a.live
    else:
        autos = [auto for _, auto in repo_files(a.repo).values()]
        src = "config/automations/"
    body = json.dumps(schedule(autos), ensure_ascii=False)
    text = ("{#- GENERATED by tools/haas_sync.py schedule from " + src + ". Don't edit. -#}\n"
            "{%- macro schedule() -%}{% raw %}" + body + "{% endraw %}{%- endmacro -%}\n")
    out = Path(a.out)
    if out.exists() and out.read_text() == text:
        return  # unchanged: let the caller skip the template reload
    tmp = out.with_suffix(".tmp")
    tmp.write_text(text)
    tmp.replace(out)  # atomic: HA never reads half a file
    print("schedule updated")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("merge")
    for f in ("--live", "--snapshot", "--repo", "--out", "--snapshot-out"):
        m.add_argument(f, required=True)
    m.add_argument("--force", action="store_true")
    p = sub.add_parser("pull")
    for f in ("--live", "--snapshot", "--repo"):
        p.add_argument(f, required=True)
    p.add_argument("--prune", action="store_true")
    d = sub.add_parser("dashboard")
    d.add_argument("--repo", required=True)
    d.add_argument("--out", required=True)
    d.add_argument("--ids", default="{}", help="JSON {automation id: entity_id}, for ones renamed in HA")
    s = sub.add_parser("schedule")
    src = s.add_mutually_exclusive_group(required=True)
    src.add_argument("--repo")
    src.add_argument("--live", help="an automations.yaml; only HAAS-owned entries are read")
    s.add_argument("--out", required=True)
    a = ap.parse_args()
    {"merge": cmd_merge, "pull": cmd_pull, "dashboard": cmd_dashboard,
     "schedule": cmd_schedule}[a.cmd](a)


if __name__ == "__main__":
    main()
