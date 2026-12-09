# srv-tools

Collection of small systemd-based tools for a home server (a Raspberry Pi 4 running Raspberry Pi OS / Debian 13, plus Arch Linux machines). Each tool lives in its own top-level directory and is packaged and versioned independently.

Per-tool background and open questions (p2p-tools, sec-tools, reverse tunnel): @.claude/project-context.md

Private, machine-specific details (IPs, host names, keys; git-ignored, may be missing): @.claude/project-context.local.md

## Layout

Every tool follows the same shape:

```
<tool>/
  README.adoc        # user docs (AsciiDoc)
  src/               # scripts, systemd units, *.env.example, optional <tool>.7.adoc man page
  pkg/Makefile       # what gets installed where; includes ../../mk/common.mk
  aur/PKGBUILD       # personal Arch package: calls pkg/Makefile with PREFIX=/usr
```

`mk/common.mk` holds the shared rules (install/uninstall/build of man pages and units, systemctl targets) and `mk/git-version.sh` the version derived from git.

| Tool | What it does | Packaging |
|------|--------------|-----------|
| `backup-tools` | Config-driven backup units (`backup@.service`) + remote fetcher | Makefile + PKGBUILD |
| `mc-srv-tools` | Minecraft server instances under systemd + tmux (`mc@.service`), managed with `mcctl` | Makefile + PKGBUILD |
| `p2p-tools` | Syncs ProtonVPN NAT-PMP forwarded ports into aMule / Transmission | Makefile + PKGBUILD |
| `health-tools` | Pi temperature / throttling log + Telegram alerts (timer, every 5 min) | Makefile + PKGBUILD |
| `sec-tools` | `sshledger`: SQLite history of sshguard attacks, sshd user names tried and accepted logins (importer timer), per-IP report (offline geolocation, AbuseIPDB check); daily timer reports to AbuseIPDB; read-only web pages on a socket-activated Unix socket (SSH LocalForward) | Makefile + PKGBUILD |

## Conventions

- **Commits**: `<tool>: <short description>` (e.g. `health-tools: add ...`). One tool per commit where possible.
- **Tags**: every release of a tool gets a lightweight tag `<tool>-v<semver>` on the release commit (e.g. `backup-tools-v0.4.0`). A new tool starts at `v0.1.0`. The Arch packages under `aur/` are personal and not published to the AUR: their `package()` copies files straight from the checkout (`cd "$startdir/.."`, no `source=()`, nothing downloaded), so what gets installed is exactly the reviewed working tree. `pkgver` is never edited by hand: it is computed from git as the last `<tool>-v<semver>` tag plus `.r<N>.g<hash>` when N commits since then touched the tool (Arch VCS convention, sorts correctly with `vercmp`), and `prepare()` refuses to build with uncommitted changes in the tool. A release is just: commit, tag `<tool>-v<semver>`, push. `pkgrel` stays 1 unless only the PKGBUILD changes for an already-tagged version. If a tool is ever published to the AUR, its AUR PKGBUILD must download the tag tarball with a pinned `sha256sums` (never `'SKIP'`), computed after the tag is pushed. The old repo-wide tags `v0.1.0` / `v0.1.1` predate this scheme; don't add new ones like them.
- **Makefiles**: a tool's `pkg/Makefile` lists its files (`SCRIPTS`, `UNITS`, `EXAMPLES`, `MANPAGES`, ...) and includes `mk/common.mk`. `make install` only copies files and honours `DESTDIR`/`PREFIX` (default `/usr/local`: scripts in `/usr/local/bin`, units in `/etc/systemd/system`; the PKGBUILD uses `PREFIX=/usr`). Units say `@BINDIR@` where the script path goes; `make` fills it in. Everything local to the machine goes in `setup`, never in `install`. Settings files (env files in `/etc/default/<name>.env`, configs) are listed in `CONFIGS` (`<example>:<path>:<mode>`, secrets `0600`): `setup` creates the missing ones and never overwrites one, and the PKGBUILD ships them (`make install-configs`) and takes its `backup=()` from `make print-backup`, so on Arch pacman keeps edited ones. The tool's own `setup` recipe holds the rest: drop-ins under `/etc/systemd/system` (generated from local settings, so never packaged), dependency checks, sysusers/tmpfiles (pacman's hooks do these on Arch), `daemon-reload`. On Arch the package alone must be enough unless the tool needs generated drop-ins (p2p-tools). `PKGDATA` files (code and assets the scripts load) go to `$(DATADIR)/<tool>`; scripts can say `@PKGDATADIR@`, and a script in a subdirectory of `src/` (`bin/foo`) installs as `foo`. Other targets: `uninstall` (keeps local settings), `reload`, and `enable`/`disable`/`start`/`stop`/`restart` when `MAIN_UNIT` is set. Run from `<tool>/pkg` with `sudo make ...`; test with `make DESTDIR=<tmp> install setup`.
- **Env files with secrets** (e.g. Telegram tokens): `0600` in `CONFIGS`; never overwritten on reinstall (`setup` skips existing files, pacman keeps edited `backup=()` files). Never commit real values; only `*.env.example`. Tools run by hand as a user read their keys from an env var or a `0600` file under `~/.config/srv-tools/` (e.g. `abuseipdb.key`). The repo is public on GitHub.
- **Scripts**: bash with `set -u` and `set -o pipefail` (or `set -euo pipefail`); clean up temp files on failure paths. Keep tokens out of command lines (e.g. pass curl the URL via `-K -` on stdin) so they don't show in `ps`. Python is fine when bash gets awkward (parsing, HTTP/JSON APIs): standard library plus distro-packaged modules only (`python-*` on Arch, `python3-*` on Debian), no pip.
- **systemd units**: harden with `NoNewPrivileges`, `ProtectSystem=strict` + explicit `ReadWritePaths=`, `ProtectKernel*`, `RestrictSUIDSGID`, etc. Only relax what the tool needs and say why in a comment (e.g. no `PrivateDevices` when `vcgencmd` needs `/dev/vcio`). Oneshot units that keep state between runs use `RuntimeDirectory=` + `RuntimeDirectoryPreserve=yes`.
- **Docs**: README and man pages in AsciiDoc; code, comments and docs in English.
- **License**: GPL-3.0-or-later for the whole repo (`LICENSE` at the root); PKGBUILDs use the SPDX id `GPL-3.0-or-later`.

## Environment notes

- There are working copies on the Pi (`~pi/Projects/srv-tools`, host `rpi-home`) and on the user's Arch machines (`~/Projects/srv-tools`), and they drift: fetch first (on the Arch machine the remote is called `github`, not `origin`) and rebase before starting work. The Pi has **no GitHub credentials**: commit and tag there, then push from another machine (or ask the user to push).
- The Pi's default route goes through a ProtonVPN WireGuard tunnel (NetworkManager); some outbound traffic is deliberately routed around it with fwmark rules (see other projects such as pc-picker). Keep this in mind for anything that talks to external services.
- Telegram notifications reuse the user's existing bot (same token/chat as pc-picker, `/opt/pc-picker/.env`).
- The system journal is persistent (`/etc/systemd/journald.conf.d/`), so `journalctl -b -1` covers the previous boot; Raspberry Pi OS defaults to volatile.

## Testing

There is no test suite. Before installing, run scripts by hand with overridden env vars / a temporary `STATE_DIR` (and stubbed commands where needed) to exercise each branch, then install and trigger the real unit once (`systemctl start <unit>`; `journalctl -u <unit>`).
