# HAAS

**Talk to your AI. Your house changes.**

> "Make this light go green at 6 on Tuesdays."

> "Give me bathroom scenes."

> "Rotate a few recipes for the dogs' food and remind me twice daily. Here are the building blocks."

You say it in plain words. Your AI writes the change, it gets tested, and your home does
it. No YAML, no hunting through menus.

All three have working code you can read: [examples/asks/](examples/asks/).

## Why it matters

A smart home does what its apps allow, and past that you become a programmer in your spare
time. An AI can do that part. What was missing is a safe path from *"I'd like..."* to a
running house: one where a mistake is caught before you're standing in the dark.

HAAS is that path.

```
 you      "Give me bathroom scenes."
  │
  ▼
 AI       Claude Desktop + MCP servers: sees your devices, writes the change
  │
  ▼
 git      Forgejo, in your home: every change is saved, readable, reversible
  │
  ▼
 CI       Drone: tests it, then deploys it
  │
  ▼
 house    Home Assistant checks it and reloads. If it's broken, the old version returns.
```

- **You stay in charge.** Every change is a commit you can read, question or undo.
- **It's yours.** Git, CI and Home Assistant all run in your home. The AI is the part you
  choose: this was built with Claude, and [AGENTS.md](AGENTS.md) is plain text any
  assistant can follow.
- **Any brand.** It speaks to Home Assistant, never to a vendor. The author's lights are
  Govee and GE; yours can be anything. See [docs/DEVICES.md](docs/DEVICES.md).

## What's in the box

1. **The pipeline.** Instructions for the AI, tests, a deploy that rolls itself back, and
   a ready [.drone.yml](.drone.yml). Set up in [docs/PIPELINE.md](docs/PIPELINE.md).
2. **An alert system** (the name: Home Assistant Alert System), the first thing built
   this way and the thing most asks end up using. More [below](#the-alert-system).

## Start

You need Home Assistant and an AI that can edit files and run commands: Claude Desktop
with a terminal MCP server, Claude Code, Codex, Cursor. Clone this, point it at the
folder, and say:

> Read AGENTS.md and set this up for my house.

It finds your devices, asks what you want, shows you the plan, and deploys. You do three
things yourself: create an access token, add a to-do list, restart once.

**Start small if you like.** `make deploy` from your own machine does everything except
the push-to-deploy part. Add Forgejo and Drone when you want changes to land on their own.

<details>
<summary><b>Or by hand</b></summary>

Python 3.10+, and a way to Home Assistant's config folder: SSH, or the folder mounted on
your machine. On Windows, use WSL.

1. Settings → Devices & services → Add integration → *Local To-do*, named `Alerts`.
2. `pip install -r requirements.txt`, copy `.env.example` to `.env`, fill it in.
3. `make discover` lists what you have. Put your picks in
   [`house.jinja`](config/custom_templates/haas/house.jinja).
4. Copy what you want from `examples/` and change the times and `replace_me` entities.
5. `make plan` shows what would be installed; `make deploy` installs it.
6. Deploy prints any `configuration.yaml` lines it needs. Add them, restart once.
7. `make check-house`, then in Developer Tools → Actions run `script.alert_raise` with
   type `reminder`, a title and a detail.

</details>

## What keeps it safe

- **It has its own corner.** Deploy replaces three folders of its own (`packages/haas`,
  `custom_templates/haas`, `dashboards/haas`), keeps its tools and ledger in `haas/`, and
  changes only its own entries in `automations.yaml`: ids starting `haas_`, aliases
  starting `HAAS:`. The rest of your config is left alone. (When `automations.yaml` does
  change, it's rewritten as Home Assistant's own editor would, so comments in it are lost.)
- **Three gates.** Tests before anything ships, Home Assistant's own validation before
  anything reloads, and a look afterwards that every script and alert is running. Fail
  either of the last two and the previous version goes back.
- **Your edits win.** Change an alert in Home Assistant's editor and deploy refuses to
  overwrite it. `make pull` brings it into git.
- **Proven somewhere else first.** `make e2e` boots a throwaway Home Assistant in docker
  and runs the lot: deploys, alerts, all three asks, a deliberate breakage. Your house
  isn't touched.

Take a Home Assistant backup before the first deploy anyway.

## The alert system

An alert is a **to-do item that waits for a human**. When it's raised, a lamp turns its
color, a voice says it, your phone gets a "Done" button, and it sits in a list until
someone ticks it off or it expires. Every ending is logged as `served` or `missed`, so
"how many times did we do trash this week?" has an answer.

Each surface is optional. With nothing configured it's a list and a dashboard. Set quiet
hours and nothing speaks up on its own at night.

```
any automation ──▶ script.alert_raise ──▶ todo.alerts (the truth)
                                             │
                    ┌──────────┬─────────────┼──────────────┐
                    ▼          ▼             ▼              ▼
                  lamp       voice     phone + Done    dashboard, Assist
```

- **The list is the truth.** Items read like a person wrote them: `🧺 The washer is
  done`. The emoji is the type. Tick one anywhere and every surface follows.
- **The lamp is a render of the list.** Newest color wins; clear it and the next shows.
- **Expiry is built in.** Past due, a `persist` alert is `missed` and a `flash` one `expired`.
- **The ledger** is one JSON line per raise and clear, in `/config/haas/ledger.jsonl`, kept
  forever. Items ticked in the to-do list itself are sorted into `served` or `missed` by
  the time they were ticked.

| Script | What it does |
|---|---|
| `alert_raise` | add an alert: `type`, `title`, `detail`, optional `expires`, `message`, `speak` |
| `alert_clear_type` | clear a type, e.g. when the washer door opens |
| `alert_clear` | clear one by `uid`, with an `outcome` |
| `alert_clear_all` | clear everything |
| `alert_serve_newest` | mark the newest done; bind it to a button |
| `alert_read_aloud` | say what's pending |

**Everyday control needs no AI.** "What's pending" and "clear my alerts" are plain
sentence matches in Assist. A satellite can answer with a sound clip of yours instead of a
sentence: a chime for done, a grumble for nothing pending. Upload clips in Home
Assistant's Media panel and name them under `sounds` in `house.jinja`. This repo ships
none, so use audio you have the rights to.

To add a surface of your own (a TV, an LED sign), listen for the `alert_raised` and
`alert_cleared` events, or read `sensor.haas_alerts`.

## How the author runs it

- **Claude Desktop** is where the talking happens, with MCP servers for files and shell,
  and for Home Assistant itself. The AI has its own Forgejo account, so its commits carry
  its name.
- **Forgejo and Drone** run at home. A push to `main` tests and deploys.
- **Speech runs on a separate machine.** Whisper (hearing) and Piper (speaking) sit on a
  small server, and the Raspberry Pi running Home Assistant calls them over the network,
  through [Wyoming](https://www.home-assistant.io/integrations/wyoming/). The heavy work
  stays off the Pi. A different Piper voice takes over each day: list yours under
  `personas` in `alerts.jinja`.
- **Home Assistant lives on an IoT VLAN** with the lights and TVs. That network can't open
  connections to the main one, except where a firewall rule allows it, such as Home
  Assistant to the speech server. A compromised gadget has less to reach. If you do this,
  let Drone and your own machine in to Home Assistant.

It works on one box and a flat network too.

## Layout

```
AGENTS.md                                   how the AI works here
examples/asks/                              what people said, and what it became
examples/automations/                       alerts ready to copy
config/custom_templates/haas/house.jinja    YOUR DEVICES   what the alerts use
config/custom_templates/haas/alerts.jinja   ALERT TYPES    colors, emoji, nagging, voices
config/automations/                         YOUR ALERTS    one file each, GUI-editable
config/packages/haas/                       THE ENGINE     plus features your AI adds
.drone.yml  docs/PIPELINE.md                push to deploy
tools/                                      deploy, discover, check, tests
```

## Limits

This is for comfort and chores. It goes quiet when the power, the network or Home
Assistant does, so use a real alarm for smoke, gas and leaks, and keep a second reminder
for medicine that matters. An AI can also misread you: say what you want, then look at
what it did.

## Credit and license

Designed by niceminus19. Code largely written with Claude (Anthropic).
GPL-3.0; see [LICENSE](LICENSE).
