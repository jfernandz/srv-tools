"""The plain-text report of `sshledger show`, read from the database."""

import datetime as dt
import re
from collections import Counter
from dataclasses import dataclass, field

from .abuseipdb import HIGH_SCORE, QUOTA, scanner_name
from .util import local_str

NA = "N/A"
MAX_USERS_PER_IP = 8
TOP_USERS = 20

RELATIVE_RE = re.compile(r"-?(\d+)\s*(s|sec|m|min|h|d|w)")
UNIT_SECS = {"s": 1, "sec": 1, "m": 60, "min": 60, "h": 3600, "d": 86400, "w": 604800}


@dataclass
class Attacker:
    ip: str
    attacks: list = field(default_factory=list)  # microseconds
    blocks: int = 0
    unblocks: int = 0
    last_block: int | None = None
    last_unblock: int | None = None
    blocked_now: bool = False
    users: Counter = field(default_factory=Counter)


def parse_since(value):
    """Microseconds since the epoch for --since: a date or date and time
    (2026-12-01, "2026-12-01 18:00"), today, yesterday, or a relative time
    such as -7d, -12h, -2w, -30min."""
    s = value.strip().lower()
    now = dt.datetime.now()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if s == "today":
        t = midnight
    elif s == "yesterday":
        t = midnight - dt.timedelta(days=1)
    elif m := RELATIVE_RE.fullmatch(s):
        t = now - dt.timedelta(seconds=int(m[1]) * UNIT_SECS[m[2]])
    else:
        try:
            t = dt.datetime.fromisoformat(value.strip())
        except ValueError:
            raise ValueError(f"cannot understand --since {value!r} (use e.g. 2026-12-01, "
                             "'2026-12-01 18:00', today, yesterday, -7d, -12h)") from None
    return int(t.timestamp() * 1e6)


def blocked_now(conn):
    """Addresses sshguard blocks now.

    Blacklisted ones (blocked forever) stay blocked across restarts; a
    temporary block counts if it came after sshguard's last start and was
    not lifted. When sshguard's last message was its exit, nothing is.
    """
    start, stop = conn.execute(
        "SELECT max(CASE WHEN kind = 'start' THEN ts END), "
        "max(CASE WHEN kind = 'stop' THEN ts END) FROM events").fetchone()
    if stop and (not start or stop > start):
        return set()
    blocked = {r[0] for r in conn.execute(
        "SELECT DISTINCT ip FROM events WHERE kind = 'block' AND block_secs IS NULL")}
    state = {}
    for ip, kind in conn.execute(
            "SELECT ip, kind FROM events WHERE kind IN ('block', 'unblock') AND ts > ? "
            "ORDER BY ts", (start or 0,)):
        state[ip] = kind == "block"
    return blocked | {ip for ip, b in state.items() if b}


def load_attackers(conn, since=None):
    """{ip: Attacker} in first-seen order, for the attacks since `since` (µs)."""
    since = since or 0
    attackers = {}
    for ip, ts in conn.execute("SELECT ip, ts FROM events WHERE kind = 'attack' "
                               "AND ts >= ? ORDER BY ts", (since,)):
        attackers.setdefault(ip, Attacker(ip)).attacks.append(ts)
    for ip, kind, ts in conn.execute("SELECT ip, kind, ts FROM events WHERE kind IN "
                                     "('block', 'unblock') AND ts >= ? ORDER BY ts", (since,)):
        if a := attackers.get(ip):
            if kind == "block":
                a.blocks += 1
                a.last_block = ts
            else:
                a.unblocks += 1
                a.last_unblock = ts
    for ip in blocked_now(conn):
        if a := attackers.get(ip):
            a.blocked_now = True
    for ip, user, n in conn.execute("SELECT ip, user, count(*) FROM logins WHERE ts >= ? "
                                    "GROUP BY ip, user", (since,)):
        if a := attackers.get(ip):
            a.users[user] = n
    return attackers


def load_geo(conn):
    return {r["ip"]: r for r in conn.execute("SELECT * FROM ips")}


def top_users(conn, since=None):
    return conn.execute(
        "SELECT user, max(valid) AS valid, count(*) AS n, count(DISTINCT ip) AS ips "
        "FROM logins WHERE ts >= ? GROUP BY user ORDER BY n DESC, user LIMIT ?",
        (since or 0, TOP_USERS)).fetchall()


def show_user(user):
    if not user:
        return "(empty)"
    return "".join(c if c.isprintable() else "?" for c in user)


def company(g):
    if not g or not g["asn"]:
        return None
    return f"AS{g['asn']} {g['as_org'] or ''}".strip()


def abuse_line(data):
    if data is None:
        return "N/A (not checked)"
    score, reports = data["abuseConfidenceScore"], data["totalReports"]
    # whitelisted IPs (research scanners such as Censys or Palo Alto) always
    # score 0 however many reports they get
    wl = ""
    if data.get("isWhitelisted"):
        wl = f", whitelisted research scanner: {scanner_name(data)}"
    if not reports:
        return f"{score}% (no reports{wl})"
    last = (data.get("lastReportedAt") or "")[:10] or "?"
    return (f"{score}% ({reports} reports from {data['numDistinctUsers']} "
            f"users, last {last}{wl})")


def print_report(attackers, geo, users, abuse=None):
    for a in attackers.values():
        g = geo.get(a.ip)
        print(f"==== {a.ip} ==== <--------------------------")
        print(f"Country:     {(g and g['country']) or NA}")
        print(f"City:        {(g and g['city']) or NA}")
        print(f"Region:      {(g and g['region']) or NA}")
        print(f"Company:     {company(g) or NA}")
        if abuse is not None:
            print(f"Abuse score: {abuse_line(abuse.get(a.ip))}")
        print()
        print(f"Attacks:      {len(a.attacks)}")
        if a.attacks:
            print("Timestamps:")
            print("\n".join(local_str(t) for t in a.attacks))
        print(f"Blocks:       {a.blocks}")
        print(f"Unblocks:     {a.unblocks}")
        print(f"Last blocked: {local_str(a.last_block) if a.last_block else 'never'}")
        print(f"Last unblock: {local_str(a.last_unblock) if a.last_unblock else 'never'}")
        print(f"Blocked now:  {'yes' if a.blocked_now else 'no'}")
        if a.users:
            shown = a.users.most_common(MAX_USERS_PER_IP)
            more = len(a.users) - len(shown)
            print("Users tried:  " + ", ".join(f"{show_user(u)} ({n})" for u, n in shown)
                  + (f" (+{more} more)" if more else ""))
        print()

    print("==========================")
    print(f"Total unique attackers: {len(attackers)}")
    print()
    if abuse is not None:
        scores = [d["abuseConfidenceScore"] for d in abuse.values()]
        print("AbuseIPDB:")
        print(f"  checked:            {len(abuse)} of {len(attackers)}")
        print(f"  score >= {HIGH_SCORE}%:       {sum(s >= HIGH_SCORE for s in scores)}")
        print(f"  never reported:     {sum(not d['totalReports'] for d in abuse.values())}")
        scanners = Counter(scanner_name(d) for d in abuse.values() if d.get("isWhitelisted"))
        print(f"  whitelisted:        {sum(scanners.values())}")
        if "check" in QUOTA:
            print(f"  checks left today:  {QUOTA['check'][1]}")
        print()
        if scanners:
            print("Research scanners (whitelisted by AbuseIPDB):")
            for name, n in sorted(scanners.items(), key=lambda kv: (-kv[1], kv[0])):
                print(f"{n:7d} {name}")
            print()
    if users:
        print("Top users tried (attempts, IPs; * = existing account):")
        for r in users:
            print(f"{r['n']:7d} {r['ips']:5d} {show_user(r['user'])}{' *' if r['valid'] else ''}")
        print()
    print("Top countries:")
    counts = Counter((geo.get(ip) and geo[ip]["country"]) or NA for ip in attackers)
    for country, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        print(f"{n:7d} {country}")
