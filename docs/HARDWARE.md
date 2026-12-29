# Hardware

**The minimum:** whatever already runs your Home Assistant, plus one light. Everything
else here is optional, and nothing has to be the same model. Whether a particular light or
speaker fits is a question for [DEVICES.md](DEVICES.md).

## The author's setup

| Box | Its job | Could the Pi do it? |
|---|---|---|
| Raspberry Pi 4, 8 GB | Home Assistant OS: automations, alerts, dashboards | that's the one |
| 4 × Home Assistant Voice Preview Edition | hears the wake word, listens, answers, one per area | no |
| Mini PC (ASUS VivoMini, 16 GB) | speech: Whisper and Piper, on the CPU | yes, more slowly |
| Workstation | Forgejo, Drone, Claude Desktop and its MCP servers | better kept off it |

The rule behind it: **the Pi decides, other boxes do the heavy lifting.** Turning speech
into text is the hardest work in the house, and it comes in bursts. Moved elsewhere, it
can take all the CPU it wants while the lights stay quick.

The intention is, if the mini PC is off, it fails gracefully and continues to work. This
is untested. If the workstation is off, the house runs what it was
last given; only new changes wait.

## Voice assistants

A satellite is a small box with a microphone and a speaker. It does little thinking
itself. When you say "clear my alerts":

```
 satellite    hears its wake word, on the device, then streams what you say
    │
    ▼
 Whisper      turns it into text                              (mini PC)
    │
    ▼
 Assist       matches the sentence, runs the automation       (Pi)
    │
    ▼
 satellite    plays your sound clip, or an answer from Piper  (mini PC)
```

No LLM anywhere in that. The AI writes these commands ahead of time; it isn't in the room
when you use them.

What HAAS does with a satellite:

- **Commands:** "what's pending", "clear my alerts", "set the bathroom to ember", and
  whatever you ask your AI to add. A command works on every satellite.
- **Announcements:** set `speak_via` to `satellite` in `house.jinja`.
- **Quick replies:** your own sound clips, under `sounds`.
- **Buttons:** `examples/automations/haas_button_done.yaml` marks the newest alert done.
- **Light:** if yours shows up in Home Assistant as a light, it can join the alert lamp's group.

No satellite? The Home Assistant phone app takes the same sentences, spoken or typed.

## Running speech on another machine

Anything with docker works. This is the author's file, with a stock voice:

```yaml
services:
  whisper:                       # speech to text
    image: rhasspy/wyoming-whisper:latest
    restart: unless-stopped
    ports: ["10300:10300"]
    volumes: ["./whisper:/data"]
    command: --model small.en --language en --uri tcp://0.0.0.0:10300 --data-dir /data --download-dir /data
    deploy:
      resources:
        limits: {memory: 4G}

  piper:                         # text to speech
    image: rhasspy/wyoming-piper:latest
    restart: unless-stopped
    ports: ["10200:10200"]
    volumes: ["./piper:/data"]
    command: --voice en_US-lessac-medium --data-dir /data --uri tcp://0.0.0.0:10200
```

1. `docker compose up -d`. The first start downloads the models.
2. In Home Assistant, add the
   [Wyoming Protocol](https://www.home-assistant.io/integrations/wyoming/) integration
   twice: that machine's address with port 10300, then with 10200.
3. Settings → Voice assistants: pick them for speech-to-text and text-to-speech.

**Choosing a Whisper model.** `small.en` is English only and is what the author settled
on. Smaller ones (`base.en`, `tiny.en`) answer sooner and mishear more. For other
languages, use a name without `.en` and set `--language`.

**Voices.** Any [Piper voice](https://rhasspy.github.io/piper-samples/) can be named in
`personas` in `alerts.jinja`; list several and they take turns by day.

**Keep those ports at home.** Neither service asks for a password, so anyone who can reach
them can use them. If Home Assistant is on its own VLAN, let only it through to 10200 and
10300. See [the network section](PIPELINE.md#4-the-network).
