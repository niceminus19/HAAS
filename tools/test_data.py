"""Checks the data people (and their AIs) edit: python3 tools/test_data.py"""
import re

from ha import ROOT, macro
from haas_ledger import alert_types as ledger_types
from haas_sync import load, managed


def raises(node):
    """Every alert type an automation raises or clears by name."""
    if isinstance(node, dict):
        if node.get("action") in ("script.alert_raise", "script.alert_clear_type"):
            yield node["data"]["type"]
        for v in node.values():
            yield from raises(v)
    elif isinstance(node, list):
        for v in node:
            yield from raises(v)


def main():
    types = macro("haas/alerts.jinja", "alert_types")
    emojis = [t["emoji"] for t in types.values()]
    for k, t in types.items():
        assert re.fullmatch(r"[a-z0-9_]+", k), f"{k}: use a-z, 0-9 and _"
        assert len(t["emoji"]) == 1, f"{k}: emoji must be one codepoint, this is {len(t['emoji'])}; pick another"
        assert t["mode"] in ("persist", "flash"), f"{k}: mode is persist or flash"
        assert 0 <= t["hs"][0] <= 360 and 0 <= t["hs"][1] <= 100, f"{k}: hs out of range"
        assert 1 <= t.get("bri", 100) <= 100, f"{k}: bri is 1-100"
        assert "nag" not in t or {"every", "times"} <= set(t["nag"]), f"{k}: nag needs every and times"
    assert len(set(emojis)) == len(emojis), "two alert types share an emoji"
    seen = ledger_types(ROOT / "config" / "custom_templates" / "haas" / "alerts.jinja")
    assert {v[0]: v[1] for v in seen.values()} == {k: t["mode"] for k, t in types.items()}, \
        "the ledger can't read every type: keep 'emoji' first and 'mode' on the same line"
    assert all(p["lines"] for p in macro("haas/alerts.jinja", "personas")), "a persona has no lines"
    assert isinstance(macro("haas/house.jinja", "house")["notify"], list), "house.jinja notify must be a list"

    sounds = macro("haas/house.jinja", "house").get("sounds", {})
    assert set(sounds) <= {"cleared", "empty", "error"}, "house.jinja sounds: cleared, empty, error"
    assert all(isinstance(v, (str, list)) for v in sounds.values()), "house.jinja sounds: a file name or a list"
    audio = [str(f.relative_to(ROOT)) for f in ROOT.rglob("*") if ".git" not in f.parts and ".venv" not in f.parts
             and f.suffix.lower() in (".mp3", ".wav", ".flac", ".ogg", ".m4a", ".opus")]
    assert not audio, f"keep audio out of this repo, upload it in Home Assistant instead: {audio}"

    quiet = macro("haas/house.jinja", "house").get("quiet", [])
    assert quiet == [] or (len(quiet) == 2 and all(re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", q) for q in quiet)), \
        "house.jinja quiet: [] or two 24-hour times, like ['22:00', '07:00']"

    for d in ("config/automations", "config/packages/haas", "examples/automations", "examples/asks"):
        for f in sorted((ROOT / d).glob("*.yaml")):
            doc = load(f)
            if "id" in doc:  # one automation; otherwise a package, which may hold several
                assert managed(doc), f"{f.name}: give it an id starting haas_, or an alias starting HAAS:"
            else:
                for x in doc.get("automation") or []:
                    assert str(x["id"]).startswith("haas_"), f"{f.name}: automation ids start haas_"
            unknown = sorted({k for k in raises(doc) if "{" not in k and k not in types})
            if d.startswith("examples") and unknown:
                print(f"note: {f.name} uses {unknown}, which you removed; add it back before copying that example")
            else:
                assert not unknown, f"{f.name}: {unknown} isn't in alert_types()"
    print("data: all checks pass")


if __name__ == "__main__":
    main()
