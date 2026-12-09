"""Incremental import of the sshguard and sshd journal into the database.

Sources: sshguard (attacks, blocks), sshd (user names tried) and sshd's
accepted logins. Each source keeps the journal cursor where the last import stopped (in the
meta table, committed together with the rows), so a run only reads what is
new, and the history outlives the journal's rotation. The unique indexes make
reading an entry twice harmless (e.g. when the cursor no longer exists and
the whole journal is read again).
"""

import ipaddress
import json
import re
import subprocess
import time
from dataclasses import dataclass

from .db import get_meta, set_meta
from .util import die, warn

# sshguard's own messages (not those systemd logs about the unit)
ATTACK_RE = re.compile(r'^Attack from "([^"]+)" on service (\S+) with danger (\d+)')
BLOCK_RE = re.compile(r'^Blocking "([^"/]+)/\d+" (?:for (\d+) secs|forever)')
UNBLOCK_RE = re.compile(r"^(\S+): unblocking after ")
START_MSG = "Now monitoring attacks."
STOP_PREFIX = "Exiting on "

# sshd: one line per attempt. An invalid user logs "Invalid user" and later
# "Connection closed by invalid user": only the first is counted. An existing
# account (root...) only shows when the connection ends before logging in.
INVALID_RE = re.compile(r"^Invalid user (.*) from (\S+) port \d+$")
AUTH_RE = re.compile(r"^(?:Connection closed by|Disconnected from) authenticating user "
                     r"(\S*) (\S+) port \d+")
# filtered by journalctl, so the accepted logins are left to their own source
SSHD_GREP = ("^(Invalid user |Connection closed by authenticating user "
             "|Disconnected from authenticating user )")
MAX_USER_LEN = 64
# "Accepted publickey for wyre from 1.2.3.4 port 5 ssh2: ED25519 SHA256:..."
# (a certificate adds " ID ... serial ... CA ..." after the fingerprint)
ACCEPTED_RE = re.compile(r"^Accepted (\S+) for (.+) from (\S+) port \d+ \w+"
                         r"(?:: (\S+) (\S+))?")
ACCEPTED_GREP = "^Accepted "


@dataclass
class Source:
    name: str
    args: list            # journalctl match arguments
    grep: str | None = None


SOURCES = [
    Source("sshguard", ["-t", "sshguard"]),
    # sshd-session: the per-connection process of OpenSSH >= 9.8
    Source("sshd", ["-t", "sshd", "-t", "sshd-session"], SSHD_GREP),
    Source("accepted", ["-t", "sshd", "-t", "sshd-session"], ACCEPTED_GREP),
]


def valid_ip(s):
    try:
        ipaddress.ip_address(s)
        return True
    except ValueError:
        return False


def journalctl(args, check_rc=True):
    """Yield the JSON entries journalctl prints, streaming."""
    cmd = ["journalctl", "--no-pager", "-o", "json",
           "--output-fields=MESSAGE,_SOURCE_REALTIME_TIMESTAMP", *args]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True)
    except FileNotFoundError:
        die("journalctl not found")
    for line in proc.stdout:
        yield json.loads(line)
    err = proc.stderr.read().strip()
    rc = proc.wait()
    # with --grep, no match at all exits 1 without a message
    if rc and (err or check_rc):
        raise JournalError(err or f"journalctl exited with {rc}")


class JournalError(Exception):
    pass


def tail_cursor(src):
    """Cursor of the newest entry of the source, or None."""
    last = list(journalctl([*src.args, "-n", "1"]))
    return last[-1].get("__CURSOR") if last else None


def entries(src, cursor):
    """The source's entries after cursor; all of them if the cursor is unusable."""
    args = list(src.args)
    if src.grep:
        args += ["--grep", src.grep]
    try:
        yield from journalctl(args + (["--after-cursor", cursor] if cursor else []),
                              check_rc=not src.grep)
    except JournalError as e:
        if not cursor or "cursor" not in str(e).lower():
            die(f"journalctl failed: {e}")
        warn(f"{src.name}: {e}; reading the whole journal again")
        yield from journalctl(args, check_rc=not src.grep)


def timestamp(entry):
    return int(entry.get("_SOURCE_REALTIME_TIMESTAMP") or entry["__REALTIME_TIMESTAMP"])


def parse_sshguard(msg, ts):
    """Return an events row (ts, kind, ip, service, danger, block_secs) or None."""
    if m := ATTACK_RE.match(msg):
        return (ts, "attack", m[1], m[2], int(m[3]), None)
    if m := BLOCK_RE.match(msg):
        return (ts, "block", m[1], None, None, int(m[2]) if m[2] else None)
    if m := UNBLOCK_RE.match(msg):
        return (ts, "unblock", m[1], None, None, None)
    if msg == START_MSG:
        return (ts, "start", None, None, None, None)
    if msg.startswith(STOP_PREFIX):
        return (ts, "stop", None, None, None, None)
    return None


def parse_sshd(msg, ts):
    """Return a logins row (ts, ip, user, valid) or None."""
    if m := INVALID_RE.match(msg):
        user, ip, ok = m[1], m[2], 0
    elif m := AUTH_RE.match(msg):
        user, ip, ok = m[1], m[2], 1
    else:
        return None
    if not valid_ip(ip):
        return None
    return (ts, ip, user[:MAX_USER_LEN], ok)


def parse_accepted(msg, ts):
    """Return an accepted row (ts, ip, user, method, key_type, fingerprint) or None."""
    if not (m := ACCEPTED_RE.match(msg)) or not valid_ip(m[3]):
        return None
    return (ts, m[3], m[2][:MAX_USER_LEN], m[1], m[4], m[5])


INSERTS = {
    "sshguard": "INSERT OR IGNORE INTO events (ts, kind, ip, service, danger, block_secs) "
                "VALUES (?, ?, ?, ?, ?, ?)",
    "sshd": "INSERT OR IGNORE INTO logins (ts, ip, user, valid) VALUES (?, ?, ?, ?)",
    "accepted": "INSERT OR IGNORE INTO accepted "
                "(ts, ip, user, method, key_type, fingerprint) VALUES (?, ?, ?, ?, ?, ?)",
}


def import_source(conn, src):
    """Import one source; return (entries read, rows added)."""
    key = f"journal_cursor_{src.name}"
    cursor = get_meta(conn, key)
    # with --grep the last entry printed may be far behind the end of the
    # journal: remember the end instead (read before, so nothing is skipped)
    tail = tail_cursor(src) if src.grep else None

    rows, ips, last, n = [], set(), None, 0
    for e in entries(src, cursor):
        n += 1
        last = e.get("__CURSOR") or last
        msg = e.get("MESSAGE")
        if not isinstance(msg, str):  # binary messages come as byte arrays
            continue
        ts = timestamp(e)
        if src.name == "sshguard":
            row = parse_sshguard(msg, ts)
            if row and row[2] and not valid_ip(row[2]):
                row = None
            ip = row[2] if row else None
        else:
            row = (parse_sshd if src.name == "sshd" else parse_accepted)(msg, ts)
            ip = row[1] if row else None
        if row:
            rows.append(row)
            if ip:
                ips.add(ip)

    with conn:
        before = conn.total_changes
        conn.executemany(INSERTS[src.name], rows)
        added = conn.total_changes - before
        conn.executemany("INSERT OR IGNORE INTO ips (ip) VALUES (?)",
                         ((ip,) for ip in ips))
        if new := (tail or last):
            set_meta(conn, key, new)
    return n, added


def import_journal(conn):
    """Import every source; return {source: (entries read, rows added)}."""
    stats = {src.name: import_source(conn, src) for src in SOURCES}
    with conn:
        set_meta(conn, "last_import", int(time.time()))
    return stats
