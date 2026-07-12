---
name: firestick
description: Control Amazon Fire TV / Fire Stick devices on the home network — adjust volume, play/pause/skip media, launch streaming apps (Netflix, Prime, YouTube, Plex, Jellyfin, Disney+, Spotify, Tubi), navigate menus, wake/sleep, capture screenshots, push on-screen notifications. Use this skill WHENEVER the user references a TV by room name (living room, bedroom, garage, all), mentions Fire TV, Fire Stick, Amazon TV, or any playback/volume/app-launch action — even without naming the device explicitly. Examples that should trigger this skill — "pause the bedroom", "turn down the living room", "launch netflix in the garage", "show 'CSI armed' on every TV", "what's playing in the living room", "mute everything", "wake the bedroom tv". Talks to the firetv-fleet HTTP API on Kali (192.0.2.230:7090).
argument-hint: <room or "all"> <action> [value]   |   <free text>
allowed-tools: Bash(curl *), Bash(python3 *)
disable-model-invocation: false
user-invocable: true
---

# Fire TV Fleet Control

Parse the user's request and dispatch via the Kali HTTP API.

## Execute

```!
bash ${CLAUDE_SKILL_DIR}/scripts/firestick.sh "$ARGUMENTS"
```

## Behavior

The script wraps the user's text in `{"text": "..."}` and POSTs it to `/api/v1/intent`. The Kali side parses the intent (room aliases, verbs, values), dispatches the action to one or all Fire TVs, and returns a JSON response with per-device results.

Three accepted input forms — all flow through `/api/v1/intent`:

| Form | Example | Notes |
|---|---|---|
| Structured | `living_room pause` | room id + canonical verb |
| Free text | `turn down the living room` | parser finds room + verb |
| Multi-target | `all home` | targets every device |

The script falls back to a `device_unreachable` error if Kali is offline. In that case, the iMac (192.0.2.230) needs to be checked.

## Available verbs

- **Navigation:** home, back, up, down, left, right, ok, menu
- **Power:** wake, sleep, restart
- **Media:** play, pause, ff (fast-forward), rewind, next, prev
- **Volume:** volume up, volume down, mute, vol N (0-15 absolute)
- **App:** launch netflix | prime | youtube | plex | jellyfin | tubi | disney | spotify
- **State:** status, screenshot, current
- **Overlay:** notify "TITLE" "MESSAGE" [SECONDS]

## Room aliases (current fleet)

| Canonical | Aliases |
|---|---|
| living_room | lr, couch, big_tv, tv, livingrm, living |
| bedroom     | bed, br, master, mbr |
| garage      | shop, gar, workshop |
| all         | (multi-target) |

## When something goes wrong

- `parse_failure` — the intent parser couldn't find a room or verb. Suggestion is in `hint`.
- `device_unreachable` — stick is asleep or off-network. Skill suggests `wake` next.
- `app_not_installed` — `launch <app>` against a stick that doesn't have it. App name returned in `hint`.
- HTTP 5xx from Kali — the systemd unit (`firetv-fleet-api`) likely died; `systemctl status firetv-fleet-api` from Kali to diagnose.

See `references/troubleshooting.md` for the recovery playbook.
