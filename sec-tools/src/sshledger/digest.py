"""The daily digest: the web overview of one day as an HTML file, sent to
Telegram as a document (as pc-picker sends its report), with a short
caption: the day's figures and, only when there are any, the alerts about
accepted logins: a key or an origin seen for the first time ever, a login
without a key (a password), an origin that also attacked that day.
"""

import datetime as dt
import html
import json
import os
import re
import secrets
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import keys, pages, queries
from .db import has_table
from .html import country_name
from .util import USER_AGENT, die, warn

TELEGRAM_URL = "https://api.telegram.org/bot{token}/{method}"
MAX_CAPTION = 1024      # Telegram's limit for a document's caption
MAX_ALERTS = 5          # alerts listed in the caption before "and N more"
AVERAGE_DAYS = 7        # the day is compared with the daily average of the days before
TRIES = 3


def esc(value):
    return html.escape(str(value), quote=False)


def count(value, word):
    return f"{value:,} {word}{'' if value == 1 else 's'}"


def flag(cc):
    """The flag emoji of a country code ('' without one)."""
    if not cc or len(cc) != 2 or not cc.isalpha():
        return ""
    return "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in cc.upper()) + " "


def micro(t):
    return int(t.timestamp() * 1e6)


def day_bounds(day):
    start = dt.datetime.combine(day, dt.time())
    return micro(start), micro(start + dt.timedelta(days=1))


def trend(conn, day, attacks, since):
    """' · +27% on the 7-day average', or '' without days before."""
    first = queries.first_day(conn)
    before = max(day - dt.timedelta(days=AVERAGE_DAYS), first or day)
    days = (day - before).days
    if days <= 0:
        return ""
    prev = conn.execute("SELECT count(*) FROM events WHERE kind = 'attack' AND ts >= ? AND ts < ?",
                        (day_bounds(before)[0], since)).fetchone()[0]
    average = prev / days
    if not average:
        return ""
    pct = (attacks - average) / average * 100
    if abs(pct) < 10:
        return f" · as usual ({days}-day average {average:,.0f})"
    return f" · {'+' if pct > 0 else '−'}{abs(pct):.0f}% on the {days}-day average"


def key_name(row, names):
    if not row["fingerprint"]:
        return row["method"]
    return names.get(row["fingerprint"]) or f"{row['key_type'] or 'key'} {row['fingerprint'][7:15]}…"


def login_alerts(conn, since, until):
    """(summary line, [alert lines]) of the accepted logins."""
    if not has_table(conn, "accepted"):
        return None, []
    t = queries.accepted_totals(conn, since, until)
    if not t["logins"]:
        return "🔑 No accepted logins", []
    names = keys.names()
    alerts = []
    for r in queries.accepted_keys(conn, since, until):
        new, by_key = r["first"] >= since, r["method"] == "publickey"
        if new or not by_key:
            what = (f"new key {esc(key_name(r, names))}" if by_key else f"{esc(r['method'])} login")
            alerts.append(f"{'🆕' if new else '⚠️'} {what} for {esc(r['user'])}")
    for r in queries.accepted_origins(conn, since, until):
        # an address that attacked some other day (a mistyped login is
        # enough) would be flagged every day: only attacks of this day count
        attacked = r["attacker"] and conn.execute(
            "SELECT count(*) FROM events WHERE kind = 'attack' AND ip = ? AND ts >= ? AND ts < ?",
            (r["ip"], since, until)).fetchone()[0]
        if r["first"] >= since or attacked:
            where = r["city"] or (country_name(r["country"]) if r["country"] else "")
            alerts.append(f"{'🆕 new origin' if r['first'] >= since else '⚠️ origin'} "
                          f"{flag(r['country'])}{esc(r['ip'])}" + (f" ({esc(where)})" if where else "")
                          + (f", {count(attacked, 'attack')} too" if attacked else ""))
    line = (f"🔑 {count(t['logins'], 'accepted login')} · {count(t['keys'], 'key')} · "
            f"{count(t['ips'], 'origin')}")
    return line, alerts


def caption(conn, day):
    since, until = day_bounds(day)
    k = queries.overview(conn, since, until)
    lines = [f"🛡 <b>sshledger</b> · {esc(socket.gethostname())} · {esc(day.strftime('%a %b %-d'))}",
             f"⚔️ {count(k['attacks'], 'attack')} · {count(k['ips'], 'IP')} ({k['new_ips']:,} new)"
             + trend(conn, day, k["attacks"], since)]
    if k["logins"]:
        lines.append(f"🚫 {count(k['logins'], 'failed login attempt')}")
    top = queries.top_countries(conn, since, until, 3)
    if top:
        lines.append("🌍 " + " · ".join(f"{flag(r['country'])}{r['attacks']:,}" for r in top))
    summary, alerts = login_alerts(conn, since, until)
    if summary:
        lines.append(summary + (f" · <b>{count(len(alerts), 'alert')}</b>" if alerts else ""))
    shown = alerts[:MAX_ALERTS]
    if len(alerts) > MAX_ALERTS:
        shown.append(f"… and {len(alerts) - MAX_ALERTS} more, see the file")
    lines += [f"  {a}" for a in shown]
    text = "\n".join(lines)
    return text if len(text) <= MAX_CAPTION else text[:MAX_CAPTION - 1] + "…"


def page(conn, day, web_url=None):
    """The overview of the day as a snapshot: no range controls. Its links
    lead to web_url (the pages through the SSH forward) when given; without
    it they would lead nowhere, so they become plain text and the menu and
    the "all" links go."""
    d = day.isoformat()
    doc = pages.overview(conn, pages.Params({"from": [d], "to": [d]}), secrets.token_urlsafe(16),
                         static=True)
    if web_url:
        return doc.replace("<head>\n", f'<head>\n<base href="{html.escape(web_url.rstrip("/") + "/")}">\n', 1)
    doc = re.sub(r'<nav class="main">.*?</nav>', "", doc, count=1, flags=re.S)
    doc = re.sub(r'<a class="more" href="/[^"]*">[^<]*</a>', "", doc)
    return re.sub(r'<a\b([^>]*?)\s+href="/[^"]*"([^>]*)>(.*?)</a>', unlink, doc, flags=re.S)


def unlink(m):
    """A link without its href: a <g> inside the map's SVG (a <span> there
    would make the browser close the SVG and break the rest of the page),
    a <span> elsewhere."""
    tag = "g" if m[3].lstrip().startswith(("<path", "<circle")) else "span"
    return f"<{tag}{m[1]}{m[2]}>{m[3]}</{tag}>"


def plain(text):
    """The caption without its HTML: for the terminal, and the fallback
    when Telegram refuses the markup."""
    return html.unescape(re.sub(r"<[^>]+>", "", text))


def multipart(fields, name, filename, content):
    boundary = "sshledger" + secrets.token_hex(12)
    out = []
    for k, v in fields.items():
        out.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    out.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
               f"Content-Type: text/html; charset=utf-8\r\n\r\n".encode() + content + b"\r\n")
    out.append(f"--{boundary}--\r\n".encode())
    return b"".join(out), f"multipart/form-data; boundary={boundary}"


def post(token, fields, filename, content):
    body, ctype = multipart(fields, "document", filename, content)
    req = urllib.request.Request(TELEGRAM_URL.format(token=token, method="sendDocument"), data=body,
                                 method="POST", headers={"Content-Type": ctype, "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def send(text, filename, content):
    """Send the file with its caption to $TELEGRAM_CHAT_ID; 1 when it could not."""
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        die("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are needed to send the digest")
    fields = {"chat_id": chat, "caption": text, "parse_mode": "HTML"}
    for attempt in range(1, TRIES + 1):
        try:
            post(token, fields, filename, content)
            print(f"Digest sent ({len(content) // 1024} KB)")
            return 0
        except urllib.error.HTTPError as e:
            # never print e.url: it holds the token
            detail = e.read().decode(errors="replace")[:300]
            if e.code == 400 and "parse_mode" in fields:
                warn(f"Telegram refused the caption ({detail}); sending it as plain text")
                fields = {"chat_id": chat, "caption": plain(text)}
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


def run(conn, day, do_send, output=None):
    text = caption(conn, day)
    content = page(conn, day, os.environ.get("SSHLEDGER_WEB_URL")).encode()
    filename = f"sshledger-{socket.gethostname()}-{day.isoformat()}.html"
    if output:
        Path(output).write_bytes(content)
    if not do_send:
        print(plain(text))
        if output:
            print(f"\nPage written to {output}")
        return 0
    return send(text, filename, content)
