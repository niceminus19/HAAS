# Devices

HAAS uses Home Assistant entities, so the only question is what an entity can do.
Get the device working in Home Assistant first; `make discover` then sorts what you
have by ability. For the boxes behind it all, and how voice works, see
[HARDWARE.md](HARDWARE.md).

## The lamp

| Your light | What you get |
|---|---|
| Color | each alert in its own color |
| White or dimmable | on when something is pending; brightness from the type |
| On/off only | on when something is pending |
| Several lights | make a *Light group* helper and use that one entity |

Home Assistant drops what a light can't do, so nothing else changes.

**Local or cloud?** Look at the integration's page: "Local" answers fast and works
offline. For anything marked "Cloud", keep `lamp_mode: newest`, which sends one command
per change. `cycle` sends one every few seconds, which is only fair on a local light.

## The voice

| You have | `speak_via` | Also set |
|---|---|---|
| A speaker and a text-to-speech engine | `tts` | `tts`, `speaker` |
| Music that should pause and resume | `announce` | `tts`, `speaker` |
| A Home Assistant voice satellite | `satellite` | `satellite` |
| Anything else | `script` | `script`: yours, given `message` and `voice` |

Try `announce` first if the speaker also plays music; whether it resumes afterwards is up
to that speaker's integration. For `script`, write a script that makes your device talk:

```yaml
script:
  my_speaker_says:
    fields: {message: {description: text}}
    sequence:
      - action: notify.my_speaker        # whatever your device's integration offers
        data: {message: "{{ message }}"}
```

## What raises an alert

Anything Home Assistant can trigger on.

| You have | Start from |
|---|---|
| A clock | `haas_trash`, `haas_medicine`, `haas_pet_meals`, `haas_lawn` |
| An appliance that reports "finished" | `haas_washer_done` |
| Any appliance, on a plug that measures power | `haas_dryer_done` |
| A door or window sensor | `haas_door_left_open` |
| A button, remote or tag | `haas_button_done` (marks alerts done) |

## Worked examples: Govee and GE

The author runs these, so they are the ones written down. Integrations change; check the
linked page.

**Govee lights.** [Govee lights local](https://www.home-assistant.io/integrations/govee_light_local/)
is built into Home Assistant and stays on your network. The light must be a supported
model with local control turned on. It appears as a `light.` entity: put it in `lamp`.
Models it doesn't list may only switch on and off. For a light that only works through
Govee's cloud, use a community integration and keep `lamp_mode: newest`.

**GE lighting (Cync, formerly C by GE).** The
[Cync](https://www.home-assistant.io/integrations/cync/) integration is built in and goes
through the cloud, so keep `lamp_mode: newest`. Set the lights up in the Cync app first,
with at least one Wi-Fi device on the account.

**GE appliances (SmartHQ).** The community
[GE Home](https://github.com/simbaja/ha_gehome) integration, installed through HACS, covers
Wi-Fi washers and dryers. Look for entities ending in `_laundry_end_of_cycle` and
`_laundry_door`, and use them in `haas_washer_done.yaml`. The names start with your
appliance's serial number, so leave them out of anything you publish.

**Another brand?** Same three questions: does Home Assistant have an integration, is it
local, and which entity changes when the thing you care about happens? A pull request
adding yours here is welcome.
