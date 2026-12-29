"""ha — how the tools reach your Home Assistant: its files and its API.

Settings come from .env in the repo root (see .env.example) or the environment:
  HA_URL, HA_TOKEN             the API
  HA_CONFIG                    the config folder, if it's mounted on this machine, or
  HA_SSH, HA_SSH_PORT, HA_DIR  ssh target, port (22) and config folder (/config)
"""
import json
import os
import shlex
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def settings():
    env = {}
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip("'\"")
    env.update({k: v for k, v in os.environ.items() if k.startswith("HA_") and v})
    return env


ENV = settings()


def need(key):
    if not ENV.get(key):
        sys.exit(f"{key} is not set. Copy .env.example to .env and fill it in.")
    return ENV[key]


# ---- the API -------------------------------------------------------------------
def api(method, path, body=None, timeout=60):
    url = need("HA_URL").rstrip("/") + path
    req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + need("HA_TOKEN"),
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode()
    except urllib.error.HTTPError as e:
        hint = " (is the token right?)" if e.code == 401 else ""
        sys.exit(f"Home Assistant answered {e.code} to {method} {path}{hint}")
    except (urllib.error.URLError, OSError) as e:
        sys.exit(f"Can't reach Home Assistant at {ENV['HA_URL']}: {e}")
    return json.loads(raw) if raw else None


def states():
    return {s["entity_id"]: s for s in api("GET", "/api/states")}


def services():
    return {f"{d['domain']}.{s}" for d in api("GET", "/api/services") for s in d["services"]}


# ---- the config folder ----------------------------------------------------------
class Box:
    """Runs small sh scripts inside the config folder, here or over ssh."""

    def __init__(self):
        if ENV.get("HA_CONFIG"):
            self.where = Path(ENV["HA_CONFIG"]).expanduser()
            if not (self.where / "configuration.yaml").exists():
                sys.exit(f"HA_CONFIG={self.where} has no configuration.yaml in it.")
            self.cmd = None
        elif ENV.get("HA_SSH"):
            self.where = ENV["HA_SSH"]
            self.dir = ENV.get("HA_DIR", "/config")
            self.cmd = ["ssh", "-p", ENV.get("HA_SSH_PORT", "22"), "-o", "BatchMode=yes", ENV["HA_SSH"]]
        else:
            sys.exit("Set HA_CONFIG (a mounted folder) or HA_SSH in .env.")

    def run(self, script, stdin=b"", ok=(0,)):
        if self.cmd is None:
            r = subprocess.run(["sh", "-c", script], cwd=self.where, input=stdin, capture_output=True)
        else:
            inner = f"cd {shlex.quote(self.dir)} && {{ {script}\n}}"
            r = subprocess.run(self.cmd + ["sh -c " + shlex.quote(inner)], input=stdin, capture_output=True)
        if r.returncode not in ok:
            sys.exit(f"failed on {self.where}: {r.stderr.decode(errors='replace').strip() or r.returncode}")
        return r

    def read(self, path):
        """File text, or None if it isn't there. An unreachable box stops the run:
        it must never look like an empty file."""
        q = shlex.quote(path)
        r = self.run(f"if [ -f {q} ]; then cat {q}; else exit 44; fi", ok=(0, 44))
        return None if r.returncode == 44 else r.stdout.decode("utf-8")


# ---- the Jinja data files ----------------------------------------------------------
def macro(file, name):
    """Render a data macro (house, alert_types, personas) the way Home Assistant would."""
    try:
        import jinja2
    except ImportError:
        sys.exit("Needs jinja2: pip install -r requirements.txt")
    e = jinja2.Environment(loader=jinja2.FileSystemLoader(str(ROOT / "config" / "custom_templates")))
    e.filters["to_json"] = lambda v: json.dumps(v, ensure_ascii=False)
    e.filters["from_json"] = json.loads
    text = e.from_string("{% from '" + file + "' import " + name + " %}{{ " + name + "() }}").render()
    return json.loads(text)
