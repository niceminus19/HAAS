# The pipeline: from a sentence to the house

Four pieces. Each works without the ones after it, so add them one at a time.

| Piece | Job | The author uses | Also fits |
|---|---|---|---|
| AI | understands you, writes the change | Claude Desktop | any assistant that edits files and runs commands |
| Git | keeps every change | Forgejo, at home | Gitea, or any private repo |
| CI | tests, then deploys | Drone, at home | anything that runs a shell and can reach Home Assistant |
| House | does it | Home Assistant | |

## 1. The AI

It needs two abilities:

- **Files and a shell** on the machine holding this folder. A coding agent has them. In
  Claude Desktop, add an MCP server that provides them.
- **A view of the house.** `make discover` is enough. Home Assistant's own
  [MCP server](https://www.home-assistant.io/integrations/mcp_server/) adds live state and
  control, so the AI can try a color on the lamp before writing it down. Choose how much
  it may do there: device control only, or read-only, are both options.

  Claude's own connector reaches that server from the cloud, even in Claude Desktop, so
  Home Assistant would have to be reachable from the internet. To keep your home closed,
  run a small local proxy such as [mcp-proxy](https://github.com/sparfenyuk/mcp-proxy) on
  your machine instead. That's what the author does.

A shell is real power. Use a machine and a user you'd trust a new colleague with, and
keep approval prompts on.

Now "make this light go green at 6 on Tuesdays" plus `make deploy` already works.

## 2. Git

Your copy names your devices and your routines, so it belongs somewhere **private**.
Create an empty private repo on your Forgejo, then:

```sh
git remote rename origin upstream
git remote add origin git@forgejo.example.lan:you/HAAS.git
git push -u origin main
```

`git pull upstream main` brings in updates to HAAS later.

Give the AI its own account and SSH key, with write access to this repo alone. Its
commits then carry its name, and you can shut it off without touching yours. To approve
each change yourself, protect `main` and have it open pull requests.

## 3. CI

[.drone.yml](../.drone.yml) is ready to use. A pull request runs the tests. A push to
`main` runs the tests, then `haas_deploy.py`, which rolls back by itself if Home Assistant
objects.

1. Connect Drone to Forgejo (Drone's Gitea provider speaks to it) and activate the repo.
2. Make a key for Drone alone: `ssh-keygen -t ed25519 -f drone_ha -C drone`. Add
   `drone_ha.pub` to your Home Assistant SSH add-on.
3. In Home Assistant, make a user for Drone and create its access token there. It needs
   to be an administrator to check and reload the config. Limit it to local access.
4. Add these secrets to the repo in Drone:

| Secret | Value |
|---|---|
| `ha_url` | `http://homeassistant.local:8123`, as Drone reaches it |
| `ha_token` | the Drone user's token |
| `ha_ssh` | `root@homeassistant.local` |
| `ha_ssh_port` | the add-on's port, often `22` |
| `ha_ssh_key` | the private key on one line: `base64 -w0 drone_ha` |
| `ha_known_hosts` | output of `ssh-keyscan -p PORT HOST`, run from a network you trust |

Leave pull requests without secrets, which is Drone's default: a proposed change
shouldn't be able to read your token.

The first deploy still wants a person: it prints the `configuration.yaml` lines and asks
for one restart. After that, a push is all it takes.

**GitHub instead?** Its hosted runners can't reach a house, and opening one up for them
isn't worth it. Use a self-hosted runner on a private repo, never on a public one, where
strangers' pull requests could run on your machine.

## 4. The network

Everything above can sit on one flat network. If Home Assistant is on its own IoT VLAN:

| From | To | Why |
|---|---|---|
| CI and your machine | Home Assistant: SSH and 8123 | deploy |
| Home Assistant | speech server | Whisper and Piper, if they run elsewhere |

Block other new connections from IoT to the main network.

## When a deploy goes wrong

- **Tests fail:** nothing left the CI. The log names the file.
- **Home Assistant objects:** the previous files are already back. The log says why.
- **It works, but it's not what you meant:** say so, or `git revert` and push. The house
  follows git.
- **CI is down:** `make deploy` from your machine does the same job.

## Secrets that look wrong

- An empty secret usually means its name in Drone doesn't match the table.
- `error in libcrypto` from ssh means a mangled key. Paste it again as the single base64 line.
