#!/usr/bin/env bash
set -euo pipefail

INSTANCE="${1:?usage: mc-tmux-start.sh <instance>}"

if [[ -f /etc/default/mc/common.env ]]; then
  # shellcheck disable=SC1091
  source /etc/default/mc/common.env
fi
if [[ -f "/etc/default/mc/${INSTANCE}.env" ]]; then
  # shellcheck disable=SC1090
  source "/etc/default/mc/${INSTANCE}.env"
fi

if [[ -z "${MC_SERVER_DIR:-}" || -z "${MC_JAR_NAME:-}" ]]; then
  echo "MC_SERVER_DIR and MC_JAR_NAME are required (/etc/default/mc/${INSTANCE}.env)" >&2
  exit 78
fi

MC_JAVA_BIN="${MC_JAVA_BIN:-/usr/bin/java}"
MC_XMX="${MC_XMX:-4G}"
MC_XMS="${MC_XMS:-4G}"
MC_TMUX_SESSION="${MC_TMUX_SESSION:-mc-${INSTANCE}}"
MC_STARTUP_GRACE="${MC_STARTUP_GRACE:-3}"
# One tmux server per instance (socket mc-<instance>): its processes stay in
# this unit's cgroup, so stopping one instance never takes another one down.
TMUX_SOCKET="mc-${INSTANCE}"
# Without a session bus, tmux cannot move the server into its own
# tmux-spawn-*.scope (tmux >= 3.4 does that through the user's systemd), so
# the server stays in this unit's cgroup: stopped, accounted and limited
# with it, whether or not the instance user has a systemd user instance.
tmux() { env -u DBUS_SESSION_BUS_ADDRESS -u XDG_RUNTIME_DIR tmux -L "$TMUX_SOCKET" "$@"; }

# Problems that a restart cannot fix exit with EX_CONFIG (78), which the
# unit lists in RestartPreventExitStatus=.
EX_CONFIG=78

if [[ ! -d "$MC_SERVER_DIR" ]]; then
  echo "MC_SERVER_DIR does not exist: $MC_SERVER_DIR" >&2
  exit "$EX_CONFIG"
fi

if [[ ! -f "$MC_SERVER_DIR/$MC_JAR_NAME" ]]; then
  echo "MC_JAR_NAME not found: $MC_SERVER_DIR/$MC_JAR_NAME" >&2
  exit "$EX_CONFIG"
fi

if tmux has-session -t "$MC_TMUX_SESSION" 2>/dev/null; then
  echo "tmux session '$MC_TMUX_SESSION' already exists on socket $TMUX_SOCKET" >&2
  exit "$EX_CONFIG"
fi

pane() { tmux display-message -p -t "$MC_TMUX_SESSION" "$1" 2>/dev/null; }

# Printed by this (main) process with builtins only: lines written by a
# short-lived child can reach the journal without the unit attached.
last_output() {
  local out line
  out="$(tmux capture-pane -p -J -t "$MC_TMUX_SESSION" -S -40 2>/dev/null)" || true
  while IFS= read -r line; do
    # skip blank lines and tmux's own "Pane is dead (status N, ...)" line
    if [[ -n "$line" && "$line" != "Pane is dead "* ]]; then
      printf '%s\n' "$line" >&2
    fi
  done <<<"$out"
  return 0
}

# The server command is given to tmux as separate arguments, so tmux runs it
# directly instead of through the user's login shell: the mc system user's
# shell is nologin. -c sets the working directory.
LAUNCH_CMD=("$MC_JAVA_BIN" "-Xmx$MC_XMX" "-Xms$MC_XMS" -jar "$MC_JAR_NAME" nogui)

# remain-on-exit keeps the pane after the server exits, so its exit status
# and last output can still be read. It is set in the same tmux invocation
# as new-session, before the server can possibly exit.
tmux new-session -d -s "$MC_TMUX_SESSION" -c "$MC_SERVER_DIR" -- "${LAUNCH_CMD[@]}" \; \
  set-option -w -t "$MC_TMUX_SESSION" remain-on-exit on

# If the process exits immediately (bad path, bad jar, EULA, Java version,
# permissions...), fail the start and show why.
sleep "$MC_STARTUP_GRACE"
if [[ "$(pane '#{pane_dead}' || echo 1)" == 1 ]]; then
  echo "server in tmux session '$MC_TMUX_SESSION' exited during startup; last output:" >&2
  last_output
  tmux kill-server 2>/dev/null || true
  exit "$EX_CONFIG"   # bad jar, EULA, Java version...: retrying will not help
fi

# This script stays as the unit's main process (Type=notify) and exits with
# the server's own exit status, which systemd could not see otherwise: the
# server is a child of tmux, not of systemd. That is what lets
# Restart=on-failure tell a crash from a normal "stop".
systemd-notify --ready --status="running in tmux -L $TMUX_SOCKET, session $MC_TMUX_SESSION"

trap 'exit 143' TERM   # systemd stopping us: mc-tmux-stop.sh handles the server
while [[ "$(pane '#{pane_dead}' || echo 1)" == 0 ]]; do
  sleep 2 & wait $!
done

status="$(pane '#{pane_dead_status}' || true)"
status="${status:-1}"   # pane already gone: unknown, treat as a failure
if [[ "$status" != 0 ]]; then
  echo "server exited with status $status; last output:" >&2
  last_output
fi
tmux kill-server 2>/dev/null || true
exit "$status"
