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

: "${MC_SERVER_DIR:?MC_SERVER_DIR is required}"
: "${MC_JAR_NAME:?MC_JAR_NAME is required}"

MC_JAVA_BIN="${MC_JAVA_BIN:-/usr/bin/java}"
MC_XMX="${MC_XMX:-4G}"
MC_XMS="${MC_XMS:-4G}"
MC_TMUX_SESSION="${MC_TMUX_SESSION:-mc-${INSTANCE}}"
MC_STARTUP_GRACE="${MC_STARTUP_GRACE:-3}"

if [[ ! -d "$MC_SERVER_DIR" ]]; then
  echo "MC_SERVER_DIR does not exist: $MC_SERVER_DIR" >&2
  exit 1
fi

if [[ ! -f "$MC_SERVER_DIR/$MC_JAR_NAME" ]]; then
  echo "MC_JAR_NAME not found: $MC_SERVER_DIR/$MC_JAR_NAME" >&2
  exit 1
fi

if tmux has-session -t "$MC_TMUX_SESSION" 2>/dev/null; then
  exit 0
fi

# The server command is given to tmux as separate arguments, so tmux runs it
# directly instead of through the user's login shell: the mc system user's
# shell is nologin. -c sets the working directory.
LAUNCH_CMD=("$MC_JAVA_BIN" "-Xmx$MC_XMX" "-Xms$MC_XMS" -jar "$MC_JAR_NAME" nogui)

# remain-on-exit keeps the pane around if the server dies during startup, so
# its last output can be copied to the journal. It is set in the same tmux
# invocation as new-session, before the server can possibly exit.
tmux new-session -d -s "$MC_TMUX_SESSION" -c "$MC_SERVER_DIR" -- "${LAUNCH_CMD[@]}" \; \
  set-option -w -t "$MC_TMUX_SESSION" remain-on-exit on

# If the process exits immediately (bad path, bad jar, EULA, Java version,
# permissions...), fail loudly and show why.
sleep "$MC_STARTUP_GRACE"
if [[ "$(tmux display-message -p -t "$MC_TMUX_SESSION" '#{pane_dead}' 2>/dev/null || echo 1)" == 1 ]]; then
  echo "server in tmux session '$MC_TMUX_SESSION' exited during startup; last output:" >&2
  tmux capture-pane -p -J -t "$MC_TMUX_SESSION" -S -40 2>/dev/null | sed '/^$/d' >&2 || true
  tmux kill-session -t "$MC_TMUX_SESSION" 2>/dev/null || true
  exit 1
fi
# from now on a stopped server ends its session, as mc-tmux-stop.sh expects
tmux set-option -w -t "$MC_TMUX_SESSION" remain-on-exit off
