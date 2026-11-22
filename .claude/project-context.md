# srv-tools project context

## What this project is

A collection of systemd-based service tools for a Raspberry Pi home server. Packages live under their own subdirectory and are installable via Makefile. Current tools: `p2p-tools`, `backup-tools`, `mc-srv-tools`, `sec-tools`, `health-tools` (Pi temperature/throttling monitor with Telegram alerts).

## p2p-tools — current state

### Purpose
`proton-p2p-port-sync.sh` is a daemon that:
1. Runs a loop every 45 seconds
2. Requests two NAT-PMP port mappings from ProtonVPN's gateway (`10.2.0.1`) via `natpmpc`
3. Syncs each port into the respective app's config and restarts the app if the port changed or the app is down

### Key facts
- ProtonVPN supports **up to 5 forwarded ports per VPN session**. Different external ports are obtained by using different internal port indices in `natpmpc -a <internal_port> 0 <proto> <lifetime> -g <gateway>`.
- aMule uses internal port index `1`; Transmission uses index `2`. These are configurable via `AMULE_INTERNAL_PORT` / `TRANSMISSION_INTERNAL_PORT` env vars.
- The `amule-daemon.service` is a **SysV init script** wrapped by systemd (`Type=forking`, `GuessMainPID=no`, `RemainAfterExit=yes`). It does NOT report startup failure if `amuled` crashes after the init script exits, so the sync script verifies the process is alive via `pgrep` after `systemctl start`.
- `amuleweb` is a child process that outlives `amuled` after stop — the script explicitly kills it and waits.
- Stale `amuled.pid` / `amuled.lock` files in `~/.aMule/` are removed after stop (left behind by SIGKILL).

### Files
- `p2p-tools/src/proton-p2p-port-sync.sh` — main daemon script
- `p2p-tools/src/proton-p2p-port-sync.service` — systemd unit
- `p2p-tools/src/proton-p2p-port-sync.env.example` — env var reference
- `p2p-tools/pkg/Makefile` — install target

### Env vars (all optional, defaults shown)
| Var | Default |
|-----|---------|
| `GATEWAY` | `10.2.0.1` |
| `LIFETIME` | `60` |
| `SLEEP_SECS` | `45` |
| `AMULE_USER` | `pi` |
| `AMULE_CONF` | `/home/pi/.aMule/amule.conf` |
| `AMULE_SERVICE` | `amule-daemon.service` |
| `AMULE_INTERNAL_PORT` | `1` |
| `TRANSMISSION_USER` | `pi` |
| `TRANSMISSION_CONF` | `/etc/transmission-daemon/settings.json` |
| `TRANSMISSION_SERVICE` | `transmission-daemon.service` |
| `TRANSMISSION_INTERNAL_PORT` | `2` |
| `VPN_IFACE` | *(empty — no interface check)* |
| `STATE_DIR` | `/run/proton-p2p-port-sync` |

### Runtime state files
- `/run/proton-p2p-port-sync/amule_port` — last known aMule port
- `/run/proton-p2p-port-sync/transmission_port` — last known Transmission port

## What's next / open questions
- Transmission support is implemented but **not yet tested** — `transmission-daemon` may not be installed yet. Verify `jq` is installed (`apt install jq`) and that `/etc/transmission-daemon/settings.json` exists before enabling.
- The `p2p-tools` package may be renamed `p2p-tools` to reflect dual-service scope — not done yet, pending decision.
- The `Makefile` under `p2p-tools/pkg/` and the `README.adoc` have not been updated to reflect the Transmission additions — needs updating before packaging.
- No AUR package exists for `p2p-tools` yet (unlike `backup-tools` which has one at `backup-tools/aur/`).

## Conventions
- Commit message format: `<tool-name>: <short description>` (e.g. `p2p-tools: fix amuled not restarting`)
- Service hardening via systemd security directives (`ProtectSystem=strict`, `ReadWritePaths=`, etc.)
- Scripts use `set -u` + `set -o pipefail`; temp files always cleaned up on failure paths
