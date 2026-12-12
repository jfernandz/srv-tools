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
- `p2p-tools/aur/PKGBUILD` — Arch package (`make install` + the env file; `make setup` by hand afterwards for the drop-ins)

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
History of the SSH attacks sshguard blocks on the VPS (Arch), in SQLite, so it outlives journal rotation (the journal only goes back to 2026-07-01; an older text report covers 2026-02-13..03-06, the gap is lost and the user chose not to backfill). The component is called **sshledger**, chosen by the user because nobody else uses it (2026-12-08: no GitHub repo, AUR or PyPI package of that name; `sectools` looked repetitive in `sec-tools/src/`, and `sshwatch`, `attackmap`, `mapattack` are taken on GitHub): command `sshledger` with subcommands `show`, `import`, `update-geoip`, `import-json`, `report` (AbuseIPDB). `src/bin/sshledger` is a launcher (finds the `sshledger` package in `@PKGDATADIR@` = `/usr/share/sec-tools`, or `src/` in the checkout); `src/sshledger/` has `db` (schema), `journal` (import), `geo`, `abuseipdb`, `textreport`, `cli`. `locate-attackers.py` is gone (the user used it by hand only and prefers the web).

- v0.3.0: database `/var/lib/sshledger/attacks.db` (0640, group `sshledger`; rollback journal, not WAL, so read-only group members can open it). Tables `events` (attack/block/unblock/start/stop, ts in µs), `logins` (user names tried, from sshd), `ips` (geo incl. lat/lon, ASN), `abuse_checks`, `reports`, `quota`, `meta` (journal cursors). Static user `sshledger` (sysusers) instead of DynamicUser: several units share the DB and the user is added to the group to read it.
- Units: `sshledger-import` (every 10 min, journal group, `PrivateNetwork=yes`), `sshledger-geoip` (daily look, monthly download), `sshledger-abuseipdb` (daily, `import` then `report`, key in `/etc/default/sshledger-abuseipdb.env`), `sshledger-digest` (daily Telegram digest, v0.7.0). `make enable` = import + geoip timers; the report and digest timers are enabled by hand.
- Import: `journalctl -t sshguard` and `-t sshd -t sshd-session --grep ...` (the accepted logins, ~190k since July, are filtered out by journalctl). With `--grep` the cursor stored is the journal tail read before the scan. Unique indexes make re-reading harmless. First import ~19 s (sshd scan), then <0.5 s.
- `sshledger show` reads the DB (output identical to 0.2's locate-attackers.py plus "Users tried" and "Top users tried"); `--since` is parsed by the script (dates, today, yesterday, -7d...). A database of one's own: `--db FILE` / `$SSHLEDGER_DB`. `import-json` imports the 0.2 JSON files (the VPS has ~/.cache/srv-tools/abuseipdb-check.json, 999 checks).
- sshguard here: blacklist at 120 (`Blocking ... forever`, reloaded at start), restarts flush temporary blocks; `blocked_now` accounts for that.

### Plan (agreed 2026-12-08)
- v0.4.0 web (done, 2026-12-09): HTML/CSS charts instead of SVG (labels keep their size on phones), tooltips from `data-tip` via textContent, every chart with a `<details>` table; modules `queries.py`, `html.py`, `pages.py`, `web.py`, assets `styles.css`/`script.js`/`flags.json` (built by `tools/build-flags.py`, 1-decimal truncation: integer rounding breaks compact path syntax). Extra page `/countries`. CSP: script nonce, `style-src 'unsafe-inline'` (style attributes). Pages ~70 KB raw / 13 KB gz. Original plan: `sshledger-web.socket` (`/run/sshledger/web.sock`, 0660 group `sshledger`) + socket-activated service as `sshledger`, `PrivateNetwork=yes`, DB read-only, exits when idle; reached with `LocalForward 127.0.0.1:8022 /run/sshledger/web.sock` in the user's ssh config. Host header check (DNS rebinding), GET only, gzip. Pages `/`, `/ips`, `/ip/<addr>`, `/reports`; UI in English. Ideas from pc-picker (Pi, `price_watcher/serve.py`, `report_html.py`): HTML built per request, server-side SVG + embedded JSON for JS tooltips, CSS/JS in real files inlined. Flags: flag-icons 4x3 (MIT), only the page's flags as `<symbol>`s (43 countries ≈ 182 KB raw / 51 KB gz; ES/HR/AD are most of it).
- v0.5.0 (released 2026-12-09, tag on 6da8ce6): everything after the 0.4.0 tag. Selectable range and drag-to-zoom on the charts, blocks column, pill filters, Users page and user filter (`/ips?user=`), and the map: `geomap.py` + `assets/world.json` (8000 units wide, tolerance 1.5: 104 KB / 42 KB gz so zooming up to 32x stays sharp; 1:50m has no more detail than that, 236 countries; zoom/pan/pinch in script.js by viewBox, non-scaling strokes; Somaliland→SO, Northern Cyprus→CY, areas without a code drawn plain), on `/` and `/countries`; dots in ink color. Colors (2026-12-09, user's choice): heatmap and map use a warm "heat" ramp (light: pale peach to deep red; dark: dim ember to glowing orange) because a blue ramp read backwards in dark mode (palest = most); research scanners are magenta (#ee7fac / #e24d8b; violet failed the CVD check against the blue series), also the "scanner" pill. Also in 0.4: selectable range (`from`/`to`, drag to zoom, presets are whole days), blocks column, score tooltips (our bands, AbuseIPDB has none). sshguard here blacklists at accumulated danger 120 (`BLACKLIST_FILE=120:/var/db/sshguard/blacklist.db`), hence `forever`; only 220 of 1474 attackers were ever blocked (low-and-slow, e.g. 16 IPs of 102.220.160.0/22 on 2026-11-08/09, 1,423 attacks, 0 blocks).
- Original map plan: Natural Earth 1:50m (public domain), Equal Earth, Douglas-Peucker 0.5 px on 1000 px, relative integer paths: 43 KB raw / 13 KB gz with all 242 countries (110m lacks SG, AD, HK). Choropleth (log scale) + city dots (DB-IP has lat/lon; ~230 distinct points). Build script in the repo, generated JSON committed. Attribution "IP geolocation by DB-IP" on every page.
- v0.6.0 (released 2026-12-09, tag on 49056ca): no text selection when dragging, full-width heatmap with totals per hour and weekday (tiles sized with container units: aspect-ratio + max-height capped their width), and accepted logins: schema v2 adds `accepted`, one row per hour, ip, user, method and fingerprint ("" without a key) with n, first, last: one row per login took 57 MB (indexes repeating the fingerprint), per hour 1,265 rows, +0.2 MB, pages 10–50 ms. Summing means re-reading must not count twice: grep sources skip entries newer than the tail read before the scan (__REALTIME_TIMESTAMP), and after a full reread (no or bad cursor) logins up to max(last) are skipped; own journal source `accepted` (`--grep '^Accepted '`, cursor `journal_cursor_accepted`); the read-only web tolerates a v1 DB (`has_table`). Page `/logins` (stats, per day, keys and origins with `new` = first login ever in the range, `also attacked` when the IP is in events, latest 50) and a "Logged in" card on `/ip/<addr>`. The VPS had 191,772 accepted logins since July, 99% from two automated keys at <proton-exit-ip>; first import ~26 s. The user's home IP shows `also attacked`. Key names (2026-12-09): `/etc/sshledger/keys` (CONFIGS, 0644, `$SSHLEDGER_KEYS`), `SHA256:... name` or `ssh-keygen -l` output as is; `keys.py` rereads it on mtime change; keys not named show `unnamed` once the file names any. The VPS's keys: the user's laptop, Termius, pi@rpi-home-tunnel (reverse tunnel; 31k logins, bursts of reconnects), pi@rpi-home-backups (rrsync); the Pi's old key (160k logins Jul 1–Oct 12, no longer in authorized_keys). The automated logins come from the Pi's ProtonVPN exit.
- v0.7.0 (released 2026-12-09, tag on f86a43c): `sshledger digest` (default yesterday, `--day`, `--send`, `--output`). The user wanted it like pc-picker, not a long text message: it sends the day's overview page as an HTML document (`sendDocument`, multipart by hand, ~185 KB) with a short caption (attacks vs the 7-day average, top 3 countries, accepted logins, and alerts only when there are any: new key or origin ever, login without a key, origin that also attacked that day; a home IP that attacked once must not alert every day). The page is a snapshot (`static=True`: no range controls or drag-zoom); without `SSHLEDGER_WEB_URL` its links are unlinked (`<g>` inside the map SVG: a `<span>` there closes the SVG), with it a `<base>` points them at the web through the tunnel. Unit `sshledger-digest.service` (import, then digest --send) + timer 08:00, env `/etc/default/sshledger-digest.env` (0600, `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID`, the same bot as pc-picker), not enabled by `make enable`; the package's install script prints the steps and restarts a running `sshledger-web.service` on upgrade (it kept serving old code). Also in 0.7.0: heatmap by date and hour for ranges up to 14 days (weekdays made no sense for 24h), main menu fits phones, full-screen map button (browser fullscreen + landscape lock; the browser's exit notice can't be removed, the user chose to keep real fullscreen), tooltips on tap (a map country takes two taps), Users: `logs in` pill for accounts with accepted logins and `(N own)` attempts from 127.0.0.1 or addresses that also logged in (the user's `wyre` attempts were their own). Map CSS must say `.map > svg`: the buttons' icons are svgs too.
- v0.7.1 (2026-12-09): the digest caption says `accepted logins` and failed attempts apart ("54 logins" read as attempts). v0.7.2 (released 2026-12-12): the map has a sea (globe outline), visible borders and its own color for land without attacks (it was indistinguishable from the background). Dark mode keeps a dark map but with its own ramp, bright yellow (few) to dark maroon (many), so more is darker in both modes (the user rejected the old ember-to-orange ramp, which read backwards, and a dimmed light "paper" map in dark mode); zero is neutral gray, and the dark heatmap uses the same ramp.
- Next ideas: group attackers by network (/24 or ASN) to spot low-and-slow campaigns; sshguard tuning (`DETECTION_TIME`, `IPV4_SUBNET=24`) is sshguard config, not sshledger, and needs the user's OK.

Reports are saved by hand in `sec-tools/` as `attachs_<date>_<time>.txt` (`*.txt` is git-ignored).

### Geolocation
- Offline, against the DB-IP Lite city + ASN databases (CC BY 4.0, monthly), via the `maxminddb` Python module (Arch `python-maxminddb`, Debian `python3-maxminddb`). The Arch `libmaxminddb` package has no `mmdblookup` binary, hence Python.
- Databases live in `$GEOIP_DB_DIR`, else `$CACHE_DIRECTORY/dbip` (units: `/var/cache/sshledger/dbip`), else `~/.local/share/dbip` (~130 MB), re-downloaded when older than 30 days; if the download fails an existing copy is kept. Each IP is located once and stored; a newer DB build relocates all.
- db-ip.com answers 403 to the default `Python-urllib` User-Agent, so the script sends its own.
- Web APIs (ipinfo.io) were dropped: ~1,500 unique IPs exceed the free rate limits.

### AbuseIPDB
- Quotas, measured 2026-12-08 from the `X-RateLimit-*` headers: `/check` 1,000/day and `/report` 1,000/day are **separate** counters (the pricing page lumps them together; the API does not); `/clear-address` 5/day. All reset at 00:00 UTC. The script records `X-RateLimit-Remaining` per endpoint and prints it.
- **AbuseIPDB accepts reports for private IPs** (a test report of 10.0.0.1 got HTTP 200; it was deleted with `/clear-address`). The script filters non-global addresses itself (`ipaddress.is_global`). Never probe the API with a "bad" report expecting a rejection.
- `--check`: an `Abuse score:` line per IP (confidence score, reports, distinct users, and for whitelisted IPs `whitelisted research scanner: <domain>`), an AbuseIPDB summary and a "Research scanners" list by domain. Cached in the `abuse_checks` table (0.2: a JSON file): 7 days, 30 for whitelisted IPs. Uncached IPs are queried most recent first; on HTTP 429 querying stops and the rest stay unchecked.
- About a third of our attackers (371 of 999 checked, 2026-12) are research scanners that AbuseIPDB whitelists (Palo Alto 173, Infrawatch 156, Onyphe 28, Censys, ...): they always score 0 and are not reported.
- The API has no batch check: `/check` is one IP per call. `/check-block` (one /24, 100/day) and `/blacklist` (5/day, free tier only score 100) don't fit scattered IPs. ~16 new attackers a day is well within the quota.
- `--report` (v0.2.0): attacks of the last `--days` (default 7, `ABUSEIPDB_REPORT_DAYS`) newer than the last reported one per IP, minus non-global IPs, whitelisted scanners and IPs not checked yet. Categories 18 (Brute-Force) + 22 (SSH), `timestamp` = last attack, comment `sshguard: N SSH attacks between <UTC> and <UTC>` (no hostnames or log lines: reports are public). Dry run unless `--send` / `ABUSEIPDB_SEND=yes`. Every report is a row of `reports` (0.2: a JSON state file); the last handled attack per IP is `max(last_attack)`. HTTP 422 (rejected, e.g. same IP within 15 min) counts as handled; 429 stops the run (exit 0); network/5xx errors are retried next run (exit 1). First dry run on the VPS: 112 IPs with new attacks in 7 days, 83 to report, 29 whitelisted.
- `sshledger-abuseipdb.service` (0.2: `abuseipdb-report.service` with `DynamicUser=yes`): user `sshledger`, `SupplementaryGroups=systemd-journal`, `StateDirectory=`/`CacheDirectory=sshledger`, key and settings from `/etc/default/sshledger-abuseipdb.env` (0600). Timer daily at 02:00 + up to 1 h (after the UTC reset). Not enabled by `make setup`.
- The API key is read from `ABUSEIPDB_API_KEY` or `~/.config/srv-tools/abuseipdb.key` (mode 600). Never put it in the repo or in the chat.

## Reverse SSH tunnel Pi → VPS (planned tool, not in the repo yet)

Host names, addresses, key names and the deployed config: `.claude/project-context.local.md` (private, git-ignored).

### What it is
The user's way into the Pi from outside: ProtonVPN (their plan) allows no inbound access, the VPS has a fixed IP and DNS. Only SSH is needed (user's choice, 2026-12-09; WireGuard Pi↔VPS was discussed and set aside). Today it is a hand-made systemd unit on the Pi running `ssh -N <host alias>` as `pi`, `Restart=always`, `RestartSec=10`, with `ServerAliveInterval 30`, `ServerAliveCountMax 3`, `ExitOnForwardFailure yes` and a `RemoteForward` of a localhost-only port on the VPS to the Pi's sshd; the key is restricted on the VPS (`restrict,port-forwarding,permitlisten=...,command="/usr/bin/false"`). The user logs in with `ssh -J <vps>` to that port.

### Why it reconnected in bursts (diagnosed 2026-12-09)
Not repeated drops: one network outage on the Pi (twice in November, both ~04:57, cause unknown: NetworkManager logs nothing, same Proton exit IP before and after), then the VPS's sshd kept the dead session and the forwarded port for hours (`ClientAliveInterval` was 0; TCP keepalive did not close it, probably because of Proton's NAT). Every retry got `cannot listen to port`, `ExitOnForwardFailure` exited, systemd retried 10 s later: ~850 and ~4,400 logins a day in sshledger, and no access to the Pi meanwhile. Same after a Pi reboot.

### Done
- 2026-12-09: VPS sshd drop-in with `ClientAliveInterval 60` + `ClientAliveCountMax 3` (user's choice over 30×3: idle sessions survive, only clients that stop answering for 3 min are dropped, e.g. a suspended laptop or Termius frozen in the background). Undo: delete it and reload sshd. Fallback if Termius sessions suffer: a second sshd port for the tunnel only, with `Match LocalPort`.

### Planned (not started, wait for the user)
- New tool (name proposed: `tunnel-tools`, command `revtunnel`, v0.1.0): env file `/etc/default/revtunnel.env` (REMOTE_HOST/PORT/USER, REMOTE_FORWARD, IDENTITY_FILE); the script fixes `-N`, `ExitOnForwardFailure=yes`, `ServerAliveInterval=30`, `ServerAliveCountMax=3`, `ConnectTimeout=15`, `BatchMode=yes`, `StrictHostKeyChecking=yes` with its own known_hosts; unit with backoff (`RestartSec=10`, `RestartSteps=`, `RestartMaxDelaySec=5min`, `StartLimitIntervalSec=0`) and hardening. Proposed a static system user `revtunnel` with key in `/etc/revtunnel/` (0600) so the unit can use `ProtectHome=yes`; logging into the Pi as `pi` is unaffected (the tunnel just forwards to the Pi's sshd). Server side only as docs + example drop-in, never installed by `make`.
- Route Pi→VPS traffic around ProtonVPN with fwmark rules (as pc-picker does) so Proton outages don't cut access; check pc-picker's rules and any kill switch on the Pi first.

## Private details
Never put IPs, host names, key names or fingerprints, domains or ports of the user's machines in this file (the repo is public): they go in `.claude/project-context.local.md`.
