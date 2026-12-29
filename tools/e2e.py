#!/usr/bin/env python3
"""e2e — boots a throwaway Home Assistant in docker, deploys HAAS into it with the
real deploy tool, and raises, clears and expires real alerts. Touches no real house.

    python3 tools/e2e.py          (needs docker; a few minutes on the first run)
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from ha import ROOT, macro

IMAGE = os.environ.get("HA_IMAGE", "ghcr.io/home-assistant/home-assistant:stable")
NAME, PORT = f"haas-e2e-{os.getpid()}", int(os.environ.get("E2E_PORT", "18123"))
URL = f"http://127.0.0.1:{PORT}"
CONFIG = """homeassistant:
  time_zone: Etc/GMT+8
  packages: !include_dir_named packages
automation: !include automations.yaml
frontend:
api:
config:
conversation:
demo:
lovelace:
  dashboards:
    haas-alerts:
      mode: yaml
      title: Alerts
      filename: dashboards/haas/alerts.yaml
input_text:
  said: {max: 255}
input_boolean:
  relay:
template:
  - light:
      - name: Plain
        state: "{{ is_state('input_boolean.relay', 'on') }}"
        turn_on: {action: input_boolean.turn_on, target: {entity_id: input_boolean.relay}}
        turn_off: {action: input_boolean.turn_off, target: {entity_id: input_boolean.relay}}
script:
  say_it:
    fields: {message: {description: text}}
    sequence:
      - action: input_text.set_value
        target: {entity_id: input_text.said}
        data: {value: "{{ message }}"}
"""
ENGINE = {"haas_core", "haas_board", "haas_ledger", "haas_schedule", "haas_voice_clear", "haas_voice_status"}
STARTER = {"washer", "trash_out", "medicine", "pet_food", "reminder"}
MINE = "- id: '1700000000001'\n  alias: my own automation\n  triggers: []\n  actions: []\n"
token = None


def call(method, path, body=None, form=False):
    data = None if body is None else (urllib.parse.urlencode(body) if form else json.dumps(body)).encode()
    head = {"Content-Type": "application/x-www-form-urlencoded" if form else "application/json"}
    if token:
        head["Authorization"] = "Bearer " + token
    with urllib.request.urlopen(urllib.request.Request(URL + path, data, head, method=method), timeout=60) as r:
        raw = r.read().decode()
        return json.loads(raw) if raw else None


def until(what, fn, secs=60):
    end, last = time.time() + secs, None
    while time.time() < end:
        try:
            last = fn()
            if last:
                return last
        except (OSError, KeyError, ValueError) as e:
            last = e
        time.sleep(0.5)
    raise AssertionError(f"timed out waiting for: {what} (last: {last})")


def state(e):
    return call("GET", "/api/states/" + e)


def act(service, **data):
    call("POST", "/api/services/" + service.replace(".", "/"), data)


def ticks(n):
    return lambda: state("sensor.haas_alerts")["state"] == str(n)


def main():
    global token
    gone = STARTER - set(macro("haas/alerts.jinja", "alert_types"))
    if gone:
        sys.exit(f"e2e uses the starter alert types; these are missing from alerts.jinja: {sorted(gone)}")
    t = Path(tempfile.mkdtemp(prefix="haas-e2e-"))
    cfg, repo = t / "config", t / "repo"
    (cfg / "packages").mkdir(parents=True)
    (cfg / "packages" / "mine.yaml").write_text("input_boolean:\n  mine:\n")
    (cfg / "configuration.yaml").write_text(CONFIG)
    (cfg / "automations.yaml").write_text(MINE)
    shutil.copytree(ROOT, repo, ignore=shutil.ignore_patterns(".git", ".env", ".venv", "__pycache__"))
    # Your devices and alerts stay out of it: the engine, in a demo house.
    for f in [*(repo / "config/automations").glob("*.yaml"), *(repo / "config/packages/haas").glob("*.yaml")]:
        if f.stem not in ENGINE:
            f.unlink()
    house = repo / "config/custom_templates/haas/house.jinja"
    blank = house.read_text()

    def furnish(**devices):
        """Fill house() with these devices and nothing else."""
        full = dict({"lamp": "", "lamp_mode": "newest", "speak_via": "", "tts": "", "speaker": "", "satellite": "",
                     "script": "", "notify": [], "speak_delay": 0, "quiet": [], "sounds": {}}, **devices)
        body = "{%- macro house() -%}\n{{ " + repr(full) + " | to_json }}\n{%- endmacro -%}"
        house.write_text(re.sub(r"\{%- macro house\(\) -%\}.*?\{%- endmacro -%\}", lambda m: body, blank, count=1, flags=re.S))

    demo = {"lamp": "light.bed_light", "speak_via": "script", "script": "script.say_it"}
    furnish(**demo)
    for n in ("haas_trash", "haas_medicine", "haas_pet_meals", "haas_lawn", "haas_voice_history"):
        shutil.copy(repo / f"examples/automations/{n}.yaml", repo / "config/automations")

    # The three asks from the README, pointed at the demo house's lights.
    for n, to, was, now in (("haas_green_light", "automations", "light.replace_me_lamp", "light.ceiling_lights"),
                            ("haas_pet_menu", "automations", "", ""),
                            ("haas_bathroom", "packages/haas", "light.replace_me_bathroom", "light.kitchen_lights")):
        text = (repo / f"examples/asks/{n}.yaml").read_text()
        (repo / f"config/{to}/{n}.yaml").write_text((text.replace(was, now) if was else text)
                                                       .replace("minutes: 30", "seconds: 5"))

    def tool(*args, ok=0):
        env = {k: v for k, v in os.environ.items() if not k.startswith("HA_")}
        r = subprocess.run([sys.executable, *args], cwd=repo, capture_output=True, text=True,
                           env=dict(env, HA_URL=URL, HA_TOKEN=token, HA_CONFIG=str(cfg)))
        assert r.returncode == ok, f"{args} exit {r.returncode}\n{r.stdout}{r.stderr}"
        return r.stdout + r.stderr

    subprocess.run(["docker", "run", "-d", "--name", NAME, "-v", f"{cfg}:/config",
                    "-p", f"127.0.0.1:{PORT}:8123", IMAGE], check=True, stdout=subprocess.DEVNULL)
    try:
        until("Home Assistant to start", lambda: call("GET", "/api/onboarding"), 300)
        code = call("POST", "/api/onboarding/users", {"client_id": URL + "/", "name": "e2e", "username": "e2e",
                                                       "password": os.urandom(12).hex(), "language": "en"})["auth_code"]
        token = call("POST", "/auth/token", {"grant_type": "authorization_code", "code": code,
                                             "client_id": URL + "/"}, form=True)["access_token"]
        flow = call("POST", "/api/config/config_entries/flow", {"handler": "local_todo"})["flow_id"]
        call("POST", f"/api/config/config_entries/flow/{flow}", {"todo_list_name": "Alerts"})
        until("todo.alerts", lambda: state("todo.alerts"))

        assert "restart Home Assistant once" in tool("tools/haas_deploy.py")
        act("homeassistant.restart")
        time.sleep(5)
        until("the restart", lambda: state("sensor.haas_ledger")["state"] == "0", 180)
        assert "Deployed and reloaded" in tool("tools/haas_deploy.py")
        assert (cfg / "packages/mine.yaml").exists() and "my own automation" in (cfg / "automations.yaml").read_text()
        assert "exists in this house" in tool("tools/haas_house.py", "check")
        assert "light.bed_light" in tool("tools/haas_house.py", "discover")
        print("ok  deploy: installed, reloaded, and left the owner's files alone")

        act("script.alert_raise", type="washer", title="the washer is done", detail="Move the load.", message="Laundry.")
        until("one alert", ticks(1))
        lamp = until("the lamp", lambda: state("light.bed_light")["state"] == "on" and state("light.bed_light"))
        assert abs(lamp["attributes"]["hs_color"][0] - 195) < 3, lamp["attributes"]
        until("the voice", lambda: state("input_text.said")["state"] == "Laundry.")
        print("ok  raise: on the list, lamp in the washer's color, spoken")

        act("script.alert_raise", type="trash_out", title="take out the trash", detail="Tonight.", speak=False)
        until("two alerts", ticks(2))
        until("the newest color", lambda: abs(state("light.bed_light")["attributes"]["hs_color"][0] - 320) < 3)
        said = call("POST", "/api/conversation/process", {"text": "what's pending", "language": "en"})
        assert "2 things pending" in json.dumps(said), said
        act("script.alert_serve_newest")
        until("back to one", ticks(1))
        until("the washer's color again", lambda: abs(state("light.bed_light")["attributes"]["hs_color"][0] - 195) < 3)
        said = call("POST", "/api/conversation/process", {"text": "clear my alerts", "language": "en"})
        assert "Cleared one alert" in json.dumps(said), said
        until("empty", ticks(0))
        until("lamp off", lambda: state("light.bed_light")["state"] == "off")
        print("ok  clear: newest first, then by voice; lamp follows, then goes off")

        soon = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() + 4))
        act("script.alert_raise", type="medicine", title="medicine", detail="Morning dose.", expires=soon, speak=False)
        until("the medicine alert", ticks(1))
        until("it to expire on time", ticks(0), 30)
        rows = until("six ledger rows", lambda: (lambda r: r if len(r) == 6 else None)(
            [json.loads(x) for x in (cfg / "haas/ledger.jsonl").read_text().splitlines()]))
        assert [r["outcome"] for r in rows if r["kind"] == "cleared"] == ["served", "served", "missed"], rows
        said = call("POST", "/api/conversation/process", {"text": "how many times did we do trash this week", "language": "en"})
        assert "Once in the last seven days" in json.dumps(said), said
        print("ok  expiry and ledger: missed is recorded as missed, and history answers")

        assert len(state("sensor.haas_upcoming")["attributes"]["rows"]) > 20
        for m in ("earlier", "lane_now", "upcoming", "later"):
            html = urllib.request.Request(URL + "/api/template", json.dumps(
                {"template": "{% from 'haas/board.jinja' import " + m + " %}{{ " + m + "() }}"}).encode(),
                {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
            with urllib.request.urlopen(html, timeout=30) as r:
                assert r.read().strip(), m
        print("ok  board: the schedule and all four lanes render")

        # "Make this light go green at 6 on Tuesdays."
        auto = lambda i: next(s["entity_id"] for s in call("GET", "/api/states")
                              if s["entity_id"].startswith("automation.") and s["attributes"].get("id") == i)
        act("light.turn_on", entity_id="light.ceiling_lights", hs_color=[30, 90])
        # Triggering waits for the automation to finish, so watch from the side.
        run = threading.Thread(target=act, args=("automation.trigger",), kwargs={"entity_id": auto("haas_green_light")})
        run.start()
        until("the light to go green", lambda: abs(state("light.ceiling_lights")["attributes"]["hs_color"][0] - 120) < 3)
        run.join()
        until("the light to go back", lambda: abs(state("light.ceiling_lights")["attributes"]["hs_color"][0] - 30) < 3)
        # "Give me bathroom scenes."
        said = call("POST", "/api/conversation/process", {"text": "set the bathroom to ocean", "language": "en"})
        assert "Bathroom is on ocean" in json.dumps(said), said
        until("the ocean look", lambda: abs(state("light.kitchen_lights")["attributes"]["hs_color"][0] - 212) < 4)
        said = call("POST", "/api/conversation/process", {"text": "set the bathroom to disco", "language": "en"})
        assert "I know bright" in json.dumps(said), said
        # "Rotate a few recipes for the dogs' food and remind me twice daily."
        act("automation.trigger", entity_id=auto("haas_pet_menu"))
        until("the dogs' food", ticks(1))
        item = state("sensor.haas_alerts")["attributes"]["items"][0]
        assert item["type"] == "pet_food" and any(w in item["detail"].lower() for w in ("rice", "potato")), item
        plan = [r for r in state("sensor.haas_upcoming")["attributes"]["rows"] if r["id"] == "haas_pet_menu"]
        assert len(plan) >= 14, plan  # twice a day, all week, on the board
        act("script.alert_clear_all")
        until("a clean slate", ticks(0))
        print("ok  asks: the green light, the bathroom scenes and the dogs' menu all do what was said")

        core = repo / "config/packages/haas/haas_core.yaml"
        good = core.read_text()
        core.write_text(good.replace("mode: queued", "mode: nonsense", 1))
        assert "previous files are back" in tool("tools/haas_deploy.py", ok=1)
        assert (cfg / "packages/haas/haas_core.yaml").read_text() == good
        act("script.alert_raise", type="reminder", title="still works", detail="After a rollback.", speak=False)
        until("alerts to work after the rollback", ticks(1))
        print("ok  rollback: a broken script is refused, the old files return, and alerts still work")
        act("script.alert_clear_all")
        until("empty again", ticks(0))

        # A lamp that can only switch on and off, and the two speaker routes.
        core.write_text(good)
        flow = call("POST", "/api/config/config_entries/flow", {"handler": "google_translate"})["flow_id"]
        call("POST", f"/api/config/config_entries/flow/{flow}", {"language": "en", "tld": "com"})
        until("a speech engine", lambda: any(e["entity_id"].startswith("tts.") for e in call("GET", "/api/states")))
        engine = next(e["entity_id"] for e in call("GET", "/api/states") if e["entity_id"].startswith("tts."))
        plain = {"lamp": "light.plain", "tts": engine, "speaker": "media_player.living_room"}
        for via in ("tts", "announce"):
            furnish(speak_via=via, **plain)
            tool("tools/haas_deploy.py")
            tool("tools/haas_house.py", "check")
            t0 = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
            act("script.alert_raise", type="washer", title="the washer is done", detail="x", message=f"Spoken by {via}.")
            until("the plain lamp", lambda: state("light.plain")["state"] == "on")
            until(f"the speaker, via {via}", lambda: "tts" in str(
                state("media_player.living_room")["attributes"].get("media_content_id"))
                and state("media_player.living_room")["last_updated"] >= t0)
            act("script.alert_clear_all")
            until("the plain lamp off", lambda: state("light.plain")["state"] == "off")
        subprocess.run(["docker", "exec", NAME, "sh", "-c", "mkdir -p /media /config/media && "
                        "touch /media/ding.mp3 /config/media/ding.mp3"], check=True)
        furnish(sounds={"cleared": "ding.mp3", "error": ["ding.mp3"]}, **plain)
        tool("tools/haas_deploy.py")
        player = lambda: str(state("media_player.living_room")["attributes"].get("media_content_id"))
        act("script.alert_sound", kind="cleared")
        until("the clip on the speaker", lambda: "ding.mp3" in player())
        act("script.alert_sound", kind="empty")  # none set: silent, no error
        said = call("POST", "/api/conversation/process", {"text": "clear my alerts", "language": "en"})
        assert "Nothing to clear" in json.dumps(said), said  # no satellite: still a sentence
        print("ok  devices: an on/off lamp works, sound clips play, and speech reaches a speaker both ways")

        furnish(quiet=["00:00", "23:59"], **demo)
        tool("tools/haas_deploy.py")
        act("input_text.set_value", entity_id="input_text.said", value="silence")
        act("script.alert_raise", type="washer", title="the washer is done", detail="x", message="Too loud.")
        until("the lamp, which ignores quiet hours", lambda: state("light.bed_light")["state"] == "on")
        time.sleep(1)
        assert state("input_text.said")["state"] == "silence", "spoke during quiet hours"
        act("script.alert_read_aloud")
        until("an answer when asked", lambda: state("input_text.said")["state"].startswith("One thing pending"))
        print("ok  quiet hours: nothing speaks up on its own, and it still answers")

        log = subprocess.run(["docker", "logs", NAME], capture_output=True, text=True)
        noisy = [x for x in (log.stdout + log.stderr).splitlines()
                 if ("ERROR" in x or "WARNING" in x) and ("haas" in x.lower() or "script.alert" in x) and "nonsense" not in x]
        print(f"log: {len(noisy)} warning(s) or error(s) naming HAAS")
        print("\n".join("  " + x[:220] for x in noisy[:12]))
        print("e2e: all scenarios pass")
    except BaseException:
        subprocess.run(f"docker logs --tail 40 {NAME}", shell=True)
        raise
    finally:
        # The container writes as root, so it cleans up its own folder.
        subprocess.run(["docker", "exec", NAME, "sh", "-c", "rm -rf /config/* /config/.[!.]*"], capture_output=True)
        subprocess.run(["docker", "rm", "-f", NAME], capture_output=True)
        shutil.rmtree(t, ignore_errors=True)


if __name__ == "__main__":
    main()
