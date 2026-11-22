#!/usr/bin/env bash
# Logs the Raspberry Pi temperature and throttling state to the journal (one
# line per run, so after a hang `journalctl -b -1` shows how hot it was) and
# notifies via Telegram when it crosses TEMP_WARN / throttling or
# under-voltage appears, and again when things are back to normal.
set -u
set -o pipefail

TEMP_WARN="${TEMP_WARN:-78}"
TEMP_CLEAR="${TEMP_CLEAR:-72}"
STATE_DIR="${STATE_DIR:-/run/rpi-temp-monitor}"
TELEGRAM_BOT_TOKEN="${TELEGRAM_BOT_TOKEN:-}"
TELEGRAM_CHAT_ID="${TELEGRAM_CHAT_ID:-}"
HOST="$(hostname)"

notify() {
    if [ -z "$TELEGRAM_BOT_TOKEN" ] || [ -z "$TELEGRAM_CHAT_ID" ]; then
        echo "Telegram not configured, not sending: $1"
        return 0
    fi
    # URL (with the token) via stdin config, so it never shows up in `ps`.
    printf 'url = "https://api.telegram.org/bot%s/sendMessage"\n' "$TELEGRAM_BOT_TOKEN" |
        curl -fsS -m 15 --retry 2 -o /dev/null -K - \
            --data-urlencode "chat_id=${TELEGRAM_CHAT_ID}" \
            --data-urlencode "text=$1" ||
        echo "Could not send Telegram notification" >&2
}

# Bits 0-3 of get_throttled: what is happening right now.
describe_throttled() {
    local bits=$1 out=()
    (( bits & 0x1 )) && out+=("bajo voltaje")
    (( bits & 0x2 )) && out+=("frecuencia limitada")
    (( bits & 0x4 )) && out+=("throttling")
    (( bits & 0x8 )) && out+=("límite de temperatura")
    local joined
    joined="$(printf '%s, ' "${out[@]}")"
    echo "${joined%, }"
}

mkdir -p "$STATE_DIR"

milli="$(cat /sys/class/thermal/thermal_zone0/temp)" || { echo "Cannot read temperature" >&2; exit 1; }
temp_int=$(( milli / 1000 ))
temp_txt="${temp_int}.$(( (milli % 1000) / 100 ))"

throttled_raw="$(vcgencmd get_throttled 2>/dev/null | cut -d= -f2)"
throttled_raw="${throttled_raw:-0x0}"
now_bits=$(( throttled_raw & 0xF ))

echo "temp=${temp_txt}C throttled=${throttled_raw}"

temp_flag="$STATE_DIR/temp_alert"
if (( temp_int >= TEMP_WARN )) && [ ! -e "$temp_flag" ]; then
    notify "🌡️ ${HOST}: ${temp_txt} °C (aviso a partir de ${TEMP_WARN} °C)"
    touch "$temp_flag"
elif (( temp_int < TEMP_CLEAR )) && [ -e "$temp_flag" ]; then
    notify "✅ ${HOST}: temperatura de vuelta a ${temp_txt} °C"
    rm -f "$temp_flag"
fi

bits_file="$STATE_DIR/throttled_bits"
prev_bits="$(cat "$bits_file" 2>/dev/null || echo 0)"
if (( now_bits != prev_bits )); then
    if (( now_bits )); then
        notify "⚠️ ${HOST}: $(describe_throttled "$now_bits") (get_throttled=${throttled_raw}, ${temp_txt} °C)"
    else
        notify "✅ ${HOST}: sin throttling ni bajo voltaje (${temp_txt} °C)"
    fi
    echo "$now_bits" > "$bits_file"
fi
