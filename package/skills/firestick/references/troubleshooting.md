# firestick — Troubleshooting

## `kali_unreachable`
The iMac (192.0.2.230) isn't responding on port 7090.

```bash
ping -c 2 192.0.2.230                                    # is the box up?
sshpass -p <SSH_PASSWORD> ssh morgan@192.0.2.230 'systemctl --no-pager status firetv-fleet-api'
sshpass -p <SSH_PASSWORD> ssh morgan@192.0.2.230 'sudo systemctl restart firetv-fleet-api'
curl -s http://192.0.2.230:7090/api/v1/healthz
```

## `device_unreachable`
The stick is asleep or off-network.

1. Try `<room> wake` first — sends `KEYCODE_WAKEUP` after circuit cooldown.
2. If still no response, the stick may have rebooted and dropped `tcpip 5555`. From Kali:
   ```bash
   adb connect <ip>:5555
   ```
   If it returns `cannot connect`, the daemon needs re-arming. With no USB on the stick, the recovery is physical (unplug 10s + plug back).
3. WoL on Fire TV 1st-gen 4K (AFTMM) is unreliable when the WiFi radio is fully powered down — physical power cycle is the canonical fix.

## `parse_failure`
Intent parser didn't find a room or verb. The `hint` field tells you what was missing.

- `ambiguous_room` — no room in the text and no `last_target` in state. Specify a room.
- `unknown_verb` — verb isn't in the alias table. Use `home`, `pause`, `volume up`, etc.
- `missing_value` — `vol` needs an integer; `launch` needs an app.

## `app_not_installed`
The app isn't on that stick. Sideload it (see `~/AI/Scripts/setup_firestick.sh` for the BeeTV+VLC pattern) or pick a different stick.

## PiPup notify fails (`pipup_unreachable`)
First-time setup per stick (one-shot, from Kali):

```bash
adb connect <ip>:5555
adb -s <ip>:5555 install -r /opt/firestick/apk/PiPup.apk
adb -s <ip>:5555 shell appops set nl.rogro82.pipup SYSTEM_ALERT_WINDOW allow
adb -s <ip>:5555 shell dumpsys deviceidle whitelist +nl.rogro82.pipup
adb -s <ip>:5555 shell am start -n nl.rogro82.pipup/.MainActivity
```

Then re-issue the notify. The API caches `pipup_installed=true` after a successful POST.

## ADB key wiped / "unauthorized"
If `state` returns `unauthorized`:

```bash
# Kali side
sshpass -p <SSH_PASSWORD> ssh morgan@192.0.2.230 'adb disconnect <ip>:5555 && adb connect <ip>:5555'
```
Then walk to the TV with the remote, accept "Allow USB debugging?" → check "Always allow".

## Sporadic "Connection reset by peer" on adb-shell

Cause: the `adb` CLI daemon and `firetv-fleet-api` (adb-shell direct TCP) are fighting over port 5555 on the stick.

The systemd unit auto-kills the CLI daemon on every start (`ExecStartPre=-/usr/bin/adb kill-server`). If you need to use `adb` from the Kali shell directly, **stop firetv-fleet-api first**:

```bash
sshpass -p <SSH_PASSWORD> ssh morgan@192.0.2.230 'echo <SSH_PASSWORD> | sudo -S systemctl stop firetv-fleet-api'
# ... do your adb work ...
sshpass -p <SSH_PASSWORD> ssh morgan@192.0.2.230 'echo <SSH_PASSWORD> | sudo -S systemctl start firetv-fleet-api'
```

## Service won't start
```bash
sshpass -p <SSH_PASSWORD> ssh morgan@192.0.2.230 'journalctl -u firetv-fleet-api --no-pager -n 80'
```
Common causes:
- `devices.yaml` validation failure (printed in journal).
- Port 7090 in use (`ss -tlnp | grep 7090`).
- `~/.config/firestick/adbkey` permissions wrong (`chmod 600`).
