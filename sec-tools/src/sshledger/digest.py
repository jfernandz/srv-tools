"""The daily digest: one day of attacks and accepted logins, as a Telegram
message (HTML parse mode) or printed.

What deserves a look comes first in its section and is marked: keys and
origins logging in for the first time ever, logins with a password, and
accepted logins from an address that also attacked.
"""

import datetime as dt
import html
import json
import os
import re
import socket
import time
import urllib.error
import urllib.request

from . import keys, queries
from .db import has_table
from .html import country_name
from .util import USER_AGENT, die, warn

TELEGRAM_URL = "https://api.telegram.org/bot{token}/sendMessage"
MAX_LEN = 4096          # Telegram's limit for one message
TOP = 5                 # entries in the top lists
MAX_NEW = 10            # new keys / origins listed before "and N more"
AVERAGE_DAYS = 7        # the day is compared with the daily average of the days before
TRIES = 3


def esc(value):
    return html.escape(str(value), quote=False)


def n(value):
    return f"{value:,}"


def count(value, word):
    return f"{value:,} {word}{'' if value == 1 else 's'}"


def flag(cc):
    """The flag emoji of a country code ('' without one)."""
    if not cc or len(cc) != 2 or not cc.isalpha():
        return ""
    return "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in cc.upper()) + " "


def place(row):
    city = row["city"] or ""
    country = country_name(row["country"]) if row["country"] else "unknown country"
    return f"{flag(row['country'])}{esc(city + ', ' if city else '')}{esc(country)}"


def micro(t):
    return int(t.timestamp() * 1e6)


def day_window(day):
    start = dt.datetime.combine(day, dt.time())
    return start, start + dt.timedelta(days=1)


def change(value, average):
    if not average:
        return ""
    pct = (value - average) / average * 100
    if abs(pct) < 10:
        return " (about the usual)"
    return f" ({'+' if pct > 0 else '−'}{abs(pct):.0f}% on the average)"


def attacks_section(conn, since, until, day):
    k = queries.overview(conn, since, until)
    first = queries.first_day(conn)
    before = day - dt.timedelta(days=AVERAGE_DAYS)
    if first and first > before:
        before = first
    days = (day - before).days
    average = None
    if days > 0:
        a_since, _ = day_window(before)
        prev = conn.execute("SELECT count(*) FROM events WHERE kind = 'attack' AND ts >= ? AND ts < ?",
                            (micro(a_since), since)).fetchone()[0]
        average = prev / days
    blocks = conn.execute(
        "SELECT count(DISTINCT ip), count(DISTINCT CASE WHEN block_secs IS NULL THEN ip END) "
        "FROM events WHERE kind = 'block' AND ts >= ? AND ts < ?", (since, until)).fetchone()

    lines = [f"<b>{count(k['attacks'], 'attack')}</b> from {count(k['ips'], 'IP')} ({n(k['new_ips'])} new)"
             + change(k["attacks"], average)]
    if average is not None:
        lines.append(f"Daily average of the {days} days before: {n(round(average))}")
    if not k["attacks"]:
        return lines
    blocked = (f"{count(blocks[0], 'IP')}" + (f", {n(blocks[1])} of them forever" if blocks[1] else "")
               if blocks[0] else "none")
    lines.append(f"Blocked: {blocked} · blocked now: {n(k['blocked_now'])}")

    countries = queries.top_countries(conn, since, until, TOP)
    lines.append("Countries: " + " · ".join(
        f"{flag(r['country'])}{esc(r['country'] or '??')} {n(r['attacks'])}" for r in countries))
    nets = []
    for r in queries.top_asns(conn, since, until, TOP):
        name = f"AS{r['asn']} {r['org'] or ''}".strip() if r["asn"] else "unknown network"
        nets.append(f"{flag(r['country'])}{esc(name)}: {n(r['attacks'])} from {count(r['ips'], 'IP')}")
    lines.append("Networks:\n" + "\n".join(f"  {x}" for x in nets))

    users = queries.top_users(conn, since, until, TOP)
    if users:
        lines.append(f"Users tried ({n(k['logins'])} attempts): " + " · ".join(
            f"{esc(r['user']) or '(empty)'}{' (exists)' if r['valid'] else ''} {n(r['n'])}" for r in users))
    scanners = queries.scanners(conn, since, until)
    if scanners:
        lines.append(f"Research scanners: {count(k['scanners'], 'IP')} (" + ", ".join(
            f"{esc(r['name'])} {n(r['ips'])}" for r in scanners[:3])
            + (", ..." if len(scanners) > 3 else "") + ")")

    t = queries.report_totals(conn, since, until)
    if t["reported"] or t["rejected"]:
        q = queries.quota(conn)
        left = ", ".join(f"{ep}s {r['remaining']}" for ep, r in sorted(q.items()))
        lines.append(f"AbuseIPDB: {n(t['reported'] or 0)} reported, {n(t['rejected'] or 0)} rejected"
                     + (f" · quota left: {left}" if left else ""))
    return lines


def key_name(row, names):
    if row["method"] != "publickey" or not row["fingerprint"]:
        return row["method"]
    name = names.get(row["fingerprint"])
    if name:
        return name
    return f"{row['key_type'] or 'key'} {row['fingerprint'][:19]}…" + (" (unnamed)" if names else "")


def logins_section(conn, since, until):
    if not has_table(conn, "accepted"):
        return []
    t = queries.accepted_totals(conn, since, until)
    if not t["logins"]:
        return ["<b>Accepted logins</b>: none"]
    names = keys.names()
    lines = [f"<b>Accepted logins: {n(t['logins'])}</b> from {count(t['ips'], 'IP')}, "
             f"{count(t['keys'], 'key')}, {count(t['users'], 'user')}"]

    rows = queries.accepted_keys(conn, since, until)
    alerts = []
    for r in rows:
        new, by_key = r["first"] >= since, r["method"] == "publickey"
        if not (new or not by_key):
            continue
        mark = ("🆕 " if new else "") + ("" if by_key else "⚠️ ")
        what = ("New key" if by_key else f"Login with {r['method']}")
        alerts.append(f"{mark}{what}: {esc(r['user'])}"
                      + (f" with {esc(key_name(r, names))}" if by_key else "")
                      + f", {count(r['n'], 'login')} from {count(r['ips'], 'IP')}")
    for r in queries.accepted_origins(conn, since, until):
        new = r["first"] >= since
        # an address that attacked some other day (a mistyped login is
        # enough) would be flagged every day: only attacks of this day count
        attacked = r["attacker"] and conn.execute(
            "SELECT count(*) FROM events WHERE kind = 'attack' AND ip = ? AND ts >= ? AND ts < ?",
            (r["ip"], since, until)).fetchone()[0]
        if not (new or attacked):
            continue
        what = "🆕 New origin" if new else "⚠️ Origin"
        net = f", AS{r['asn']} {r['as_org'] or ''}".rstrip() if r["asn"] else ""
        alerts.append(f"{what}: {esc(r['ip'])} {place(r)}{esc(net)} · {esc(r['users'])}, "
                      f"{count(r['n'], 'login')}"
                      + (f" · and {count(attacked, 'attack')} the same day" if attacked else ""))
    if len(alerts) > MAX_NEW:
        alerts = alerts[:MAX_NEW] + [f"... and {len(alerts) - MAX_NEW} more"]
    lines += alerts

    per_key = {}
    for r in rows:
        k = f"{r['user']}: {key_name(r, names)}"
        per_key[k] = per_key.get(k, 0) + r["n"]
    lines.append("Keys: " + " · ".join(f"{esc(k)} {n(v)}" for k, v in
                                        sorted(per_key.items(), key=lambda kv: -kv[1])))
    return lines


def build(conn, day, web_url=None):
    start, end = day_window(day)
    since, until = micro(start), micro(end)
    host = socket.gethostname()
    parts = [f"🛡 <b>sshledger</b> · {esc(host)} · {esc(day.strftime('%a %b %-d, %Y'))}",
             "\n".join(attacks_section(conn, since, until, day)),
             "\n".join(logins_section(conn, since, until))]
    if web_url:
        parts.append(f"{esc(web_url.rstrip('/'))}/?from={day.isoformat()}&amp;to={day.isoformat()}")
    text = "\n\n".join(p for p in parts if p)
    if len(text) > MAX_LEN:
        text = text[:MAX_LEN - 2] + "\n…"
    return text


def plain(text):
    """The message without its HTML: for the terminal, and the fallback
    when Telegram refuses the markup."""
    return html.unescape(re.sub(r"<[^>]+>", "", text))


def post(token, payload):
    req = urllib.request.Request(TELEGRAM_URL.format(token=token), method="POST",
                                 data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def send(text):
    """Send to $TELEGRAM_CHAT_ID; exit status 1 when it could not be sent."""
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        die("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are needed to send the digest")
    payload = {"chat_id": chat, "text": text, "parse_mode": "HTML",
               "link_preview_options": {"is_disabled": True}}
    for attempt in range(1, TRIES + 1):
        try:
            post(token, payload)
            print("Digest sent")
            return 0
        except urllib.error.HTTPError as e:
            # never print e.url: it holds the token
            detail = e.read().decode(errors="replace")[:300]
            if e.code == 400 and "parse_mode" in payload:
                warn(f"Telegram refused the markup ({detail}); sending it as plain text")
                payload = {"chat_id": chat, "text": plain(text),
                           "link_preview_options": {"is_disabled": True}}
                continue
            if e.code < 500 and e.code != 429:
                warn(f"Telegram answered HTTP {e.code}: {detail}")
                return 1
            warn(f"Telegram answered HTTP {e.code} (try {attempt} of {TRIES})")
        except (urllib.error.URLError, OSError) as e:
            warn(f"cannot reach Telegram: {getattr(e, 'reason', e)} (try {attempt} of {TRIES})")
        if attempt < TRIES:
            time.sleep(10 * attempt)
    return 1


def run(conn, day, do_send):
    text = build(conn, day, os.environ.get("SSHLEDGER_WEB_URL"))
    if not do_send:
        print(plain(text))
        return 0
    return send(text)
