#!/usr/bin/env python3
"""haas_house — match HAAS to a house, whatever brands are in it. Read-only.

    python3 tools/haas_house.py discover   what this house has, by what it can do
    python3 tools/haas_house.py check      every device the config names exists
"""
import re
import sys

import yaml

from ha import ROOT, macro, services, states

EID = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")
COLOR = {"hs", "rgb", "rgbw", "rgbww", "xy"}
APPLIANCE = re.compile(r"washer|dryer|laundry|dishwasher|oven|cycle|appliance|fridge|freezer")
OPENING = {"door", "garage_door", "window", "opening", "moisture", "smoke", "gas", "carbon_monoxide", "problem"}
LIMITS = {"speak_via": {"", "tts", "announce", "satellite", "script"}, "lamp_mode": {"newest", "cycle"}}
NEEDS = {"tts": ("tts", "speaker"), "announce": ("tts", "speaker"), "satellite": ("satellite",), "script": ("script",)}


def name(s):
    return s["attributes"].get("friendly_name", "")


def discover():
    st, sv = states(), services()

    def show(title, rows):
        print(f"\n## {title}")
        print("\n".join(f"  {e:<52} {note}" for e, note in rows) if rows else "  (none)")

    def of(domain, note=name, keep=lambda e, s: True):
        return [(e, note(s)) for e, s in sorted(st.items()) if e.startswith(domain + ".") and keep(e, s)]

    def light(s):
        modes = set(s["attributes"].get("supported_color_modes") or [])
        kind = "color" if modes & COLOR else "white" if modes - {"onoff"} else "on/off"
        n = len(s["attributes"].get("entity_id") or [])
        return f"{kind:<7}{f'group of {n}  ' if n else ''}{name(s)}"

    show("Lamp: any of these (color shows which alert it is)", of("light", light))
    show("Voice engines (tts)", of("tts"))
    show("Speakers", of("media_player"))
    show("Voice satellites", of("assist_satellite"))
    show("Phones (notify)", [(x, "") for x in sorted(sv) if x.startswith("notify.mobile_app_")])
    show("Could raise alerts: appliances",
         [r for d in ("binary_sensor", "sensor") for r in of(d, keep=lambda e, s: APPLIANCE.search(e + name(s).lower()))])
    show("Could raise alerts: doors, leaks, smoke",
         of("binary_sensor", lambda s: f"{s['attributes'].get('device_class')}  {name(s)}",
            lambda e, s: s["attributes"].get("device_class") in OPENING))
    show("Could raise alerts: power (any appliance on a metering plug)",
         of("sensor", keep=lambda e, s: s["attributes"].get("device_class") == "power"))
    show("Buttons (could mark alerts done)", of("event"))
    print("\nTo-do list todo.alerts:", "ready" if "todo.alerts" in st else "MISSING, add Local To-do named Alerts")


def ids(node, key=""):
    """Entity ids in an automation, minus action names."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k not in ("action", "service", "id", "alias"):
                yield from ids(v, k)
    elif isinstance(node, list):
        for v in node:
            yield from ids(v, key)
    elif isinstance(node, str) and key in ("entity_id", "at") and EID.match(node):
        yield node


def made_here(node):
    """Scenes an automation creates for itself (scene.create): they exist only while it runs."""
    if isinstance(node, dict):
        if node.get("action") == "scene.create":
            yield "scene." + node["data"]["scene_id"]
        for v in node.values():
            yield from made_here(v)
    elif isinstance(node, list):
        for v in node:
            yield from made_here(v)


def check():
    st, sv = states(), services()
    h = macro("haas/house.jinja", "house")
    types = macro("haas/alerts.jinja", "alert_types")
    bad = []
    if "todo.alerts" not in st:
        bad.append("todo.alerts is missing: add the Local To-do integration, list name Alerts")
    for k, allowed in LIMITS.items():
        if h.get(k, "") not in allowed:
            bad.append(f"house.jinja {k}: '{h.get(k)}' should be one of {sorted(allowed)}")
    for k in NEEDS.get(h.get("speak_via"), ()):
        if not h.get(k):
            bad.append(f"house.jinja: speak_via '{h['speak_via']}' needs '{k}'")
    for k in ("lamp", "tts", "speaker", "satellite", "script"):
        if h.get(k) and h[k] not in st:
            bad.append(f"house.jinja {k}: {h[k]} doesn't exist in this house")
    for n in h["notify"] + [n for t in types.values() for n in t.get("notify", [])]:
        if n not in sv:
            bad.append(f"notify service {n} doesn't exist in this house")
    mine = [f for f in sorted((ROOT / "config" / "packages" / "haas").glob("*.yaml"))
            if f.stem not in ("haas_core", "haas_board", "haas_ledger", "haas_schedule")]
    for f in sorted((ROOT / "config" / "automations").glob("*.yaml")) + mine:
        doc = yaml.safe_load(f.read_text(encoding="utf-8"))
        for e in sorted(set(ids(doc)) - set(made_here(doc))):
            if e not in st and not e.startswith("script."):
                bad.append(f"{f.name}: {e} doesn't exist in this house")
    print("\n".join("  ✗ " + b for b in bad) if bad else "Every device HAAS names exists in this house.")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    cmds = {"discover": discover, "check": check}
    if len(sys.argv) != 2 or sys.argv[1] not in cmds:
        sys.exit(__doc__)
    cmds[sys.argv[1]]()
