# srv-tools project context

## What this project is

A collection of systemd-based service tools for a Raspberry Pi home server. Packages live under their own subdirectory and are installable via Makefile (any systemd distro) or a personal Arch PKGBUILD that calls the same Makefile. Current tools: `p2p-tools`, `backup-tools`, `mc-srv-tools`, `sec-tools`, `health-tools` (Pi temperature/throttling monitor with Telegram alerts).

## p2p-tools — current state

### Purpose
`proton-p2p-port-sync.sh` is a daemon that:
1. Runs a loop every 45 seconds
2. Requests the NAT-PMP port mapping (UDP + TCP) from ProtonVPN's gateway (`10.2.0.1`) via `natpmpc`
3. Syncs the port into both apps' configs when it changed. A running app is stopped, updated and started again; a stopped app only gets its config updated (systemd manages the app's lifecycle, the script is not a watchdog)

### Key facts
- ProtonVPN gives **one forwarded port per VPN session**: requests with different public port numbers (`natpmpc -a 1 0 ...`, `-a 2 0 ...`) all get the same port back (seen on the Pi, 2026-12: 53051 for 30 days). Both clients get that port, so the user runs only one of them at a time, starting and stopping them by hand. Earlier versions assumed up to 5 distinct ports and had `AMULE_INTERNAL_PORT` / `TRANSMISSION_INTERNAL_PORT`; removed in v0.3.0.
- Proton's gateway refuses a request now and then (`Connection refused`, several times a day). With a 60 s lease and 45 s refresh, waiting another 45 s let the lease lapse, so failures are retried after `RETRY_SECS` (5 s), `RETRY_COUNT` (5) times.
- The `amule-daemon.service` is a **SysV init script** wrapped by systemd (`Type=forking`, `GuessMainPID=no`, `RemainAfterExit=yes`). It does NOT report startup failure if `amuled` crashes after the init script exits, so the sync script verifies the process is alive via `pgrep` after `systemctl start`.
- `amuleweb` is a child process that outlives `amuled` after stop — the script explicitly kills it and waits.
- Stale `amuled.pid` / `amuled.lock` files in `~/.aMule/` are removed after stop (left behind by SIGKILL).

### Files
- `p2p-tools/src/proton-p2p-port-sync.sh` — main daemon script
- `p2p-tools/src/proton-p2p-port-sync.service` — systemd unit
- `p2p-tools/src/proton-p2p-port-sync.env.example` — env var reference
- `p2p-tools/pkg/Makefile` — install (files only) and setup (env file, drop-ins) targets
- `p2p-tools/aur/PKGBUILD` — Arch package (runs `make install`; `make setup` by hand afterwards)

### Env vars (all optional, defaults shown)
| Var | Default |
|-----|---------|
| `GATEWAY` | `10.2.0.1` |
| `LIFETIME` | `60` |
| `SLEEP_SECS` | `45` |
| `RETRY_SECS` | `5` |
| `RETRY_COUNT` | `5` |
| `AMULE_USER` | *(required)* |
| `AMULE_CONF` | `<home of AMULE_USER>/.aMule/amule.conf` |
| `AMULE_SERVICE` | `amule-daemon.service` |
| `TRANSMISSION_USER` | *(required)* |
| `TRANSMISSION_CONF` | `<home of TRANSMISSION_USER>/.config/transmission-daemon/settings.json` |
| `TRANSMISSION_SERVICE` | `transmission-daemon.service` |
| `VPN_IFACE` | *(empty — no interface check)* |
| `STATE_DIR` | `/run/proton-p2p-port-sync` |

### Runtime state files
- `/run/proton-p2p-port-sync/port` — last forwarded port

### Installation
`make setup` (in `p2p-tools/pkg/Makefile`) installs `jq`/`natpmpc` with apt-get if missing and creates `/etc/default/proton-p2p-port-sync.env` from the example only if it does not exist (never overwritten). It reads `AMULE_USER`/`TRANSMISSION_USER` (required, no defaults) from that env file, refuses to write anything else if they are unset or unknown, and writes systemd drop-ins: `proton-p2p-port-sync.service.d/paths.conf` (`ReadWritePaths=` for both clients' config dirs), `transmission-daemon.service.d/override.conf` (`User=`/`Group=` from `TRANSMISSION_USER`, ordered after the sync service) and `amule-daemon.service.d/override.conf` (ordering only). `uninstall-legacy` removes the old `amule-tools` install.

Redeploying on the Pi after this change: the existing env file (copied from the old example) has `AMULE_USER=pi` but no `TRANSMISSION_USER`, so `sudo make install setup` stops at setup and asks for it; add `TRANSMISSION_USER=pi` and run `sudo make setup` again.


## sec-tools — current state

### Purpose
`sec-tools/src/locate-attackers.py` reads the `sshguard.service` journal (`journalctl -o json`, parsed once) and prints, per attacking IP: country, city, region, ASN, attack timestamps, blocks/unblocks and whether it is blocked now, then a "Top countries" summary. `--since` is passed through to `journalctl`. `--check` adds AbuseIPDB data; `--report` reports to AbuseIPDB instead of printing (see below). Packaged since v0.2.0 (`pkg/Makefile`, `aur/PKGBUILD`, `abuseipdb-report.service` + `.timer`).

Reports are saved by hand in `sec-tools/` as `attachs_<date>_<time>.txt` (`*.txt` is git-ignored).

### Geolocation
- Offline, against the DB-IP Lite city + ASN databases (CC BY 4.0, monthly), via the `maxminddb` Python module (Arch `python-maxminddb`, Debian `python3-maxminddb`). The Arch `libmaxminddb` package has no `mmdblookup` binary, hence Python. Imported lazily: `--report` does not need it.
- Databases live in `${GEOIP_DB_DIR:-${XDG_DATA_HOME:-~/.local/share}/dbip}` (~130 MB), re-downloaded when older than 30 days; if the download fails an existing copy is kept.
- db-ip.com answers 403 to the default `Python-urllib` User-Agent, so the script sends its own.
- Web APIs (ipinfo.io) were dropped: ~1,500 unique IPs exceed the free rate limits.

### AbuseIPDB
- Quotas, measured 2026-12-08 from the `X-RateLimit-*` headers: `/check` 1,000/day and `/report` 1,000/day are **separate** counters (the pricing page lumps them together; the API does not); `/clear-address` 5/day. All reset at 00:00 UTC. The script records `X-RateLimit-Remaining` per endpoint and prints it.
- **AbuseIPDB accepts reports for private IPs** (a test report of 10.0.0.1 got HTTP 200; it was deleted with `/clear-address`). The script filters non-global addresses itself (`ipaddress.is_global`). Never probe the API with a "bad" report expecting a rejection.
- `--check`: an `Abuse score:` line per IP (confidence score, reports, distinct users, and for whitelisted IPs `whitelisted research scanner: <domain>`), an AbuseIPDB summary and a "Research scanners" list by domain. Cached in `${CACHE_DIRECTORY:-${XDG_CACHE_HOME:-~/.cache}/srv-tools}/abuseipdb-check.json`: 7 days, 30 for whitelisted IPs. Uncached IPs are queried most recent first; on HTTP 429 querying stops and the rest stay unchecked.
- About a third of our attackers (371 of 999 checked, 2026-12) are research scanners that AbuseIPDB whitelists (Palo Alto 173, Infrawatch 156, Onyphe 28, Censys, ...): they always score 0 and are not reported.
- The API has no batch check: `/check` is one IP per call. `/check-block` (one /24, 100/day) and `/blacklist` (5/day, free tier only score 100) don't fit scattered IPs. ~16 new attackers a day is well within the quota.
- `--report` (v0.2.0): attacks of the last `--days` (default 7, `ABUSEIPDB_REPORT_DAYS`) newer than the last reported one per IP, minus non-global IPs, whitelisted scanners and IPs not checked yet. Categories 18 (Brute-Force) + 22 (SSH), `timestamp` = last attack, comment `sshguard: N SSH attacks between <UTC> and <UTC>` (no hostnames or log lines: reports are public). Dry run unless `--send` / `ABUSEIPDB_SEND=yes`. State `{ip: last reported attack epoch}` in `${STATE_DIRECTORY:-${XDG_STATE_HOME:-~/.local/state}/srv-tools}/abuseipdb-reported.json`, pruned to the window. HTTP 422 (rejected, e.g. same IP within 15 min) counts as handled; 429 stops the run (exit 0); network/5xx errors are retried next run (exit 1). First dry run on the VPS: 112 IPs with new attacks in 7 days, 83 to report, 29 whitelisted.
- `abuseipdb-report.service`: `DynamicUser=yes`, `SupplementaryGroups=systemd-journal`, `StateDirectory=`/`CacheDirectory=sec-tools`, key and settings from `/etc/default/abuseipdb-report.env` (0600). Timer daily at 02:00 + up to 1 h (after the UTC reset). Not enabled by `make setup`.
- The API key is read from `ABUSEIPDB_API_KEY` or `~/.config/srv-tools/abuseipdb.key` (mode 600). Never put it in the repo or in the chat.
