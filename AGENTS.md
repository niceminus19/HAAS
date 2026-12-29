# Instructions for AI assistants

Someone will tell you, in plain words, what they want their home to do. You turn it into a
small, tested change and ship it. README.md explains the project; this is how to work here.

## The loop

1. **Understand.** "Make this light go green at 6 on Tuesdays" leaves open: which light,
   for how long, then what? Look first (`make discover`, or a Home Assistant MCP server),
   pick sensible defaults, and ask at most one round of questions. Say the defaults you chose.
2. **Find the nearest example** in `examples/asks/` or `examples/automations/`. Adapt it.
3. **Write the smallest change** that does it. One ask, one file, one commit.
4. **Check.** `make test`, `make check-house`. For several steps or tricky templates, add a
   case to `tools/e2e.py` and run `make e2e`. It runs the engine in a demo house and leaves
   their devices and alerts out, so copy the new file in there, as the three asks do.
5. **Ship.** See below.
6. **Confirm with the person.** "It's live. It'll turn green Tuesday at 6. Want to see it
   now?" Then run it once (`automation.trigger`; it answers
   only when the automation ends, so don't wait on a long one). An API success is not proof that a lamp
   lit up in their room; ask what they saw.

### Shipping

- **With a pipeline** (an `origin` that is theirs, and CI on it): commit, push, watch the
  build. A push to `main` changes the house, so ask before the first one, and open a pull
  request if `main` is protected.
- **Without:** `make plan`, show it, get a yes, `make deploy`.
- Never push their config to a public remote. It names devices, times and habits.

## Rules

1. **Never ask for tokens or passwords in chat.** The person puts them in `.env` or in
   their CI's secrets. Don't print `.env`, and don't read `secrets.yaml` or `.storage`.
2. **Get a yes** before the first deploy, any `--force`, restarting Home Assistant, and
   anything touching locks, garage doors, heating, ovens or alarms.
3. **`configuration.yaml` is theirs.** Show the lines it needs. Edit it only if they ask,
   and merge into existing `homeassistant:` and `lovelace:` blocks: a duplicate key breaks it.
4. **Never invent an entity id.** Use ids that discovery printed.
5. **Leave the engine alone** (`haas_core`, `haas_board`, `haas_ledger`, `haas_schedule`).
   New abilities go in files of their own.
6. Smoke, gas, leaks and critical medicine need a real alarm first. Say so.

## Where things go

| Ask | File |
|---|---|
| "Remind me...", "tell me when...", "at 6 on Tuesdays..." | `config/automations/haas_<name>.yaml`, one per file |
| New looks, scenes, scripts, voice commands for a room | `config/packages/haas/haas_<name>.yaml` |
| Which lamp, speaker, phone or sound the alerts use | `config/custom_templates/haas/house.jinja` |
| A new kind of alert, its color, nagging, spoken lines | `config/custom_templates/haas/alerts.jinja` |

Give every automation an `id: haas_...`, and those in `config/automations/` an
`alias: "HAAS: ..."` too, so people can find them. Prefer scripts over new helpers (`input_select`,
`input_boolean`), which need a restart the first time.

## The three asks, worked

| They said | It became | Worth copying |
|---|---|---|
| "Make this light go green at 6 on Tuesdays." | `examples/asks/haas_green_light.yaml` | snapshot the light, restore it after |
| "Give me bathroom scenes." | `examples/asks/haas_bathroom.yaml` | looks as data, one script, one voice command |
| "Rotate recipes for the dogs, remind me twice daily." | `examples/asks/haas_pet_menu.yaml` | rotation by date: no helper, survives restarts |

"Remind" means `script.alert_raise`, so it waits to be ticked off. "Do" means acting on
the device. The first ask is a do, the third is a remind.

## First setup

1. **Local tools.** `pip install -r requirements.txt` (a venv is fine), then `make test`.
2. **Access.** Copy `.env.example` to `.env`. Ask the person to fill it in: their URL, a
   long-lived token (their profile page in Home Assistant → Security), and either `HA_SSH`
   or `HA_CONFIG`. If they have neither, suggest an SSH add-on (Home Assistant OS) or the
   mounted config folder (container installs).
3. **To-do list.** They add the *Local To-do* integration with a list named `Alerts`.
4. **Discover.** `make discover`. Then ask, in one message:
   - What would you like your house to do, or remind you about?
   - Which light can be the alert lamp? HAAS turns it off when nothing is pending, so
     it shouldn't be one they read by. Prefer a color light.
   - Should it speak? Through which speaker? Any hours it must stay quiet (`quiet`)?
   - Which phones?
   - Would they like sound clips as quick replies? They upload their own; never fetch or
     add audio yourself, and never commit any.
5. **Configure** `house.jinja`, with docs/DEVICES.md for `lamp_mode` and `speak_via`.
   Leave out what they don't have. If they want voice, docs/HARDWARE.md has the parts.
6. **Add their first ask or two**, then `make test`, `make plan`, a yes, `make deploy`.
   Deploy prints missing `configuration.yaml` lines and says when one restart is needed.
7. **Prove it.** `make check-house` must pass. Raise a test alert (type `reminder`) and ask
   what they saw and heard.
8. **Offer the pipeline** (docs/PIPELINE.md) once that works.

## Writing an alert

```yaml
id: haas_filter
alias: "HAAS: furnace filter"
description: First of the month.
mode: queued
triggers:
  - trigger: time
    at: "10:00:00"
conditions:
  - "{{ now().day == 1 }}"
actions:
  - action: script.alert_raise
    data:
      type: reminder
      title: change the furnace filter     # lower case: it's spoken mid-sentence
      detail: The new one is in the garage.
      expires: "{{ today_at('21:00').isoformat() }}"
```

- `expires` past midnight: use `now() + timedelta(...)`, not `today_at`.
- If something physical ends the task (a door opens, a lid lifts), add that trigger and
  call `script.alert_clear_type`, as in `haas_washer_done.yaml`.
- `mode: queued` when there is more than one trigger, so none is dropped.
- Quiet hours are one setting for the whole house (`quiet` in `house.jinja`). To hush a
  single alert, pass `speak: false`; use a type without `nag` too, since nagging speaks.
- The Board shows times from `time` and `sun` triggers only, and evaluates weekday
  conditions but not templates: the example above shows there every day.

**New alert type:** one line in `alert_types()`. One-codepoint emoji nobody else uses, a
hue well apart from its neighbors, `persist` if someone must act. `make test` enforces the
format. Removing or re-emoji-ing a type orphans its pending items: clear them first.

## When something's wrong

| Symptom | Look at |
|---|---|
| Deploy says GUI edits aren't in git | `make pull`, review the diff, deploy |
| Deploy put the previous files back | the message it printed, then Settings → System → Logs |
| The build passed but nothing changed | did it run on `main`? Pull requests only test |
| Deployed, but speech or devices don't answer | is Home Assistant on its own VLAN? The firewall must let it reach them |
| On the list, but no light or voice | `make check-house`, then traces for `script.alert_raise` |
| Lamp lags or stops answering | cloud light: `lamp_mode: newest`, or its local integration |
| It never fires | the automation's trace; is it on in Alerts → Manage? |
