"""The queries behind the web pages. All read-only.

Times in the database are microseconds (events, logins, reports' attacks)
or seconds (sent_at, fetched, observed); `since` and `until` here are
always microseconds: the window [since, until). Days and hours are local time
(SQLite's 'localtime' modifier, i.e. the host's time zone).
"""

import datetime as dt
import json

from .db import has_table
from .textreport import blocked_now

DAY_SQL = "date(ts / 1000000, 'unixepoch', 'localtime')"
HOUR_SQL = "strftime('%Y-%m-%dT%H:00', ts / 1000000, 'unixepoch', 'localtime')"


def ip_filter_sql(alias="ip"):
    return f"{alias} IN (SELECT ip FROM abuse_checks WHERE whitelisted = 1)"


def overview(conn, since, until):
    q = lambda sql, *a: conn.execute(sql, a).fetchone()[0]  # noqa: E731
    w = (since, until)
    k = {}
    k["attacks"] = q("SELECT count(*) FROM events WHERE kind = 'attack' AND ts >= ? AND ts < ?", *w)
    k["ips"] = q("SELECT count(DISTINCT ip) FROM events WHERE kind = 'attack' "
                 "AND ts >= ? AND ts < ?", *w)
    k["new_ips"] = q("SELECT count(*) FROM (SELECT min(ts) AS first FROM events "
                     "WHERE kind = 'attack' GROUP BY ip) WHERE first >= ? AND first < ?", *w)
    k["countries"] = q("SELECT count(DISTINCT i.country) FROM events e JOIN ips i USING (ip) "
                       "WHERE e.kind = 'attack' AND e.ts >= ? AND e.ts < ?", *w)
    k["scanners"] = q("SELECT count(DISTINCT ip) FROM events WHERE kind = 'attack' "
                      f"AND ts >= ? AND ts < ? AND {ip_filter_sql()}", *w)
    k["logins"] = q("SELECT count(*) FROM logins WHERE ts >= ? AND ts < ?", *w)
    k["reported"] = q("SELECT count(*) FROM reports WHERE status = 200 "
                      "AND sent_at >= ? AND sent_at < ?", since // 1000000, until // 1000000)
    k["blocked_now"] = len(blocked_now(conn))
    return k


def first_day(conn):
    """Local date of the first attack, or None."""
    ts = conn.execute("SELECT min(ts) FROM events WHERE kind = 'attack'").fetchone()[0]
    return dt.datetime.fromtimestamp(ts / 1e6).date() if ts else None


def first_attack(conn):
    return conn.execute("SELECT min(ts) FROM events WHERE kind = 'attack'").fetchone()[0]


def attacks_per_day(conn, since, until, ip=None, hourly=False):
    """{date: (from non-scanners, from research scanners)}; with hourly,
    {datetime of the hour: ...}."""
    where, args = "kind = 'attack' AND ts >= ? AND ts < ?", [since, until]
    if ip:
        where += " AND ip = ?"
        args.append(ip)
    key = HOUR_SQL if hourly else DAY_SQL
    rows = conn.execute(
        f"SELECT {key} AS d, sum(NOT ({ip_filter_sql()})), sum({ip_filter_sql()}) "
        f"FROM events WHERE {where} GROUP BY d", args)
    parse = dt.datetime.fromisoformat if hourly else dt.date.fromisoformat
    return {parse(d): (a, s) for d, a, s in rows}


def attacks_by_hour(conn, since, until, by_date=False):
    """{(weekday 0=Monday, hour): attacks}; by_date: {(date, hour): attacks}."""
    row = DAY_SQL if by_date else "strftime('%w', ts / 1000000, 'unixepoch', 'localtime')"
    rows = conn.execute(
        f"SELECT {row}, strftime('%H', ts / 1000000, 'unixepoch', 'localtime'), count(*) "
        "FROM events WHERE kind = 'attack' AND ts >= ? AND ts < ? GROUP BY 1, 2", (since, until))
    if by_date:
        return {(dt.date.fromisoformat(d), int(h)): n for d, h, n in rows}
    return {((int(w) + 6) % 7, int(h)): n for w, h, n in rows}


def top_countries(conn, since, until, limit=None):
    sql = ("SELECT i.country, count(DISTINCT e.ip) AS ips, count(*) AS attacks "
           "FROM events e LEFT JOIN ips i USING (ip) "
           "WHERE e.kind = 'attack' AND e.ts >= ? AND e.ts < ? "
           "GROUP BY i.country ORDER BY attacks DESC, ips DESC")
    if limit:
        sql += f" LIMIT {int(limit)}"
    return conn.execute(sql, (since, until)).fetchall()


def places(conn, since, until):
    """Where the attackers were located: one row per coordinate."""
    return conn.execute(
        "SELECT i.lat, i.lon, max(i.city) AS city, max(i.country) AS country, "
        "count(*) AS attacks, count(DISTINCT e.ip) AS ips "
        "FROM events e JOIN ips i USING (ip) "
        "WHERE e.kind = 'attack' AND e.ts >= ? AND e.ts < ? AND i.lat IS NOT NULL "
        "GROUP BY i.lat, i.lon", (since, until)).fetchall()


def top_asns(conn, since, until, limit=15):
    return conn.execute(
        "SELECT i.asn, max(i.as_org) AS org, max(i.country) AS country, "
        "count(DISTINCT e.ip) AS ips, count(*) AS attacks, "
        f"count(DISTINCT CASE WHEN {ip_filter_sql('e.ip')} THEN e.ip END) AS scanners "
        "FROM events e LEFT JOIN ips i USING (ip) WHERE e.kind = 'attack' AND e.ts >= ? AND e.ts < ? "
        "GROUP BY i.asn ORDER BY attacks DESC LIMIT ?", (since, until, limit)).fetchall()


def like(text):
    """A LIKE pattern matching text anywhere, with its wildcards escaped (ESCAPE '\\')."""
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def own_sql(conn):
    """Attempts from this host itself or from an address that also logged
    in (so likely one's own mistakes, e.g. a key tried before the right
    one): 1 or 0 per row."""
    local = "ip IN ('127.0.0.1', '::1')"
    return f"({local} OR ip IN (SELECT ip FROM accepted))" if has_table(conn, "accepted") else f"({local})"


def login_users(conn):
    """{user: accepted logins ever}."""
    if not has_table(conn, "accepted"):
        return {}
    return dict(conn.execute("SELECT user, sum(n) FROM accepted GROUP BY user").fetchall())


def users(conn, since, until, q=None, valid=None, limit=100, offset=0):
    """User names tried in the window: (rows, total count). q: part of the
    name; valid: only accounts that exist here."""
    where, args = ["ts >= ?", "ts < ?"], [since, until]
    if q:
        where.append("user LIKE ? ESCAPE '\\'")
        args.append(like(q))
    cond = " AND ".join(where)
    having = " HAVING max(valid) = 1" if valid else ""
    total = conn.execute(f"SELECT count(*) FROM (SELECT user FROM logins WHERE {cond} GROUP BY user{having})",
                         args).fetchone()[0]
    rows = conn.execute(
        f"SELECT user, max(valid) AS valid, count(*) AS n, count(DISTINCT ip) AS ips, sum({own_sql(conn)}) AS own, "
        f"min(ts) AS first, max(ts) AS last FROM logins WHERE {cond} GROUP BY user{having} "
        "ORDER BY n DESC, user LIMIT ? OFFSET ?", [*args, limit, offset]).fetchall()
    return rows, total


def top_users(conn, since, until, limit=15):
    return conn.execute(
        f"SELECT user, max(valid) AS valid, count(*) AS n, count(DISTINCT ip) AS ips, sum({own_sql(conn)}) AS own "
        "FROM logins WHERE ts >= ? AND ts < ? GROUP BY user ORDER BY n DESC, user LIMIT ?",
        (since, until, limit)).fetchall()


def scanners(conn, since, until):
    return conn.execute(
        "SELECT coalesce(a.domain, a.isp, 'unknown') AS name, count(DISTINCT e.ip) AS ips, "
        "count(*) AS attacks FROM events e JOIN abuse_checks a USING (ip) "
        "WHERE e.kind = 'attack' AND e.ts >= ? AND e.ts < ? AND a.whitelisted = 1 "
        "GROUP BY name ORDER BY ips DESC, attacks DESC", (since, until)).fetchall()


IP_SORTS = {
    "last": "a.last DESC",
    "first": "a.first DESC",
    "attacks": "a.n DESC, a.last DESC",
    "score": "coalesce(c.score, -1) DESC, a.n DESC",
    "logins": "coalesce(l.n, 0) DESC, a.n DESC",
    "blocks": "coalesce(b.forever, 0) DESC, coalesce(b.n, 0) DESC, a.n DESC",
}


SCORE_BANDS = {
    "high": "c.score >= 75",
    "medium": "c.score BETWEEN 25 AND 74",
    "low": "c.score BETWEEN 1 AND 24",
    "zero": "c.score = 0",
    "unchecked": "c.ip IS NULL",
}
BLOCK_FILTERS = {
    "ever": "b.n IS NOT NULL",
    "forever": "b.forever = 1",
    "never": "b.n IS NULL",
}


def attackers(conn, since, until, country=None, asn=None, prefix=None,
              sort="last", limit=100, offset=0, blocked=None,
              blocks=None, score=None, scanner=None, user=None):
    """Attacking IPs with their figures; (rows, total count). blocks: now
    (blocked now: the set `blocked`), ever, forever, never; score: a key of
    SCORE_BANDS; scanner: only, no, or a scanner's name."""
    where, args = [], [since, until, since, until]
    if country:
        where.append("coalesce(i.country, '') = ?")
        args.append("" if country == "XX" else country)
    if asn is not None:
        where.append("coalesce(i.asn, 0) = ?")
        args.append(asn)
    if prefix:
        where.append("a.ip LIKE ? ESCAPE '\\'")
        args.append(prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    if score:
        where.append(SCORE_BANDS[score])
    if user is not None:
        where.append("a.ip IN (SELECT ip FROM logins WHERE user = ? AND ts >= ? AND ts < ?)")
        args.extend([user, since, until])
    if scanner == "only":
        where.append("c.whitelisted = 1")
    elif scanner == "no":
        where.append("coalesce(c.whitelisted, 0) = 0")
    elif scanner:
        where.append("c.whitelisted = 1 AND coalesce(c.domain, c.isp, 'unknown') = ?")
        args.append(scanner)
    if blocks == "now":
        ips = sorted(blocked or ())
        where.append(f"a.ip IN ({','.join('?' * len(ips)) or 'NULL'})")
        args.extend(ips)
    elif blocks:
        where.append(BLOCK_FILTERS[blocks])
    cond = ("WHERE " + " AND ".join(where)) if where else ""
    base = (
        "FROM (SELECT ip, count(*) AS n, min(ts) AS first, max(ts) AS last FROM events "
        "WHERE kind = 'attack' AND ts >= ? AND ts < ? GROUP BY ip) a "
        "LEFT JOIN ips i USING (ip) LEFT JOIN abuse_checks c USING (ip) "
        "LEFT JOIN (SELECT ip, count(*) AS n FROM logins WHERE ts >= ? AND ts < ? GROUP BY ip) l "
        "USING (ip) "
        # blocks of the whole history: was it ever blocked, and forever?
        "LEFT JOIN (SELECT ip, count(*) AS n, max(block_secs IS NULL) AS forever FROM events "
        "WHERE kind = 'block' GROUP BY ip) b USING (ip) "
        f"{cond}")
    total = conn.execute(f"SELECT count(*) {base}", args).fetchone()[0]
    rows = conn.execute(
        f"SELECT a.ip, a.n, a.first, a.last, i.country, i.city, i.region, i.asn, i.as_org, "
        f"c.score, c.whitelisted, c.domain, c.isp, c.total_reports, c.distinct_users, c.last_reported, "
        f"coalesce(l.n, 0) AS logins, "
        f"coalesce(b.n, 0) AS blocks, coalesce(b.forever, 0) AS blacklisted {base} "
        f"ORDER BY {IP_SORTS.get(sort, IP_SORTS['last'])} LIMIT ? OFFSET ?",
        [*args, limit, offset]).fetchall()
    return rows, total


def ip_detail(conn, ip):
    """Everything about one address, or None if it was never seen."""
    geo = conn.execute("SELECT * FROM ips WHERE ip = ?", (ip,)).fetchone()
    if geo is None:
        return None
    check = conn.execute("SELECT * FROM abuse_checks WHERE ip = ?", (ip,)).fetchone()
    return {
        "geo": geo,
        "check": check,
        "check_data": json.loads(check["data"]) if check else {},
        "events": conn.execute("SELECT ts, kind, service, danger, block_secs FROM events "
                               "WHERE ip = ? ORDER BY ts DESC", (ip,)).fetchall(),
        "users": conn.execute("SELECT user, max(valid) AS valid, count(*) AS n, min(ts) AS first, "
                              "max(ts) AS last FROM logins WHERE ip = ? GROUP BY user "
                              "ORDER BY n DESC, user", (ip,)).fetchall(),
        "reports": conn.execute("SELECT * FROM reports WHERE ip = ? ORDER BY "
                                "coalesce(sent_at, 0) DESC, last_attack DESC", (ip,)).fetchall(),
        "accepted": conn.execute(
            "SELECT user, method, max(key_type) AS key_type, fingerprint, sum(n) AS n, "
            "min(first) AS first, max(last) AS last FROM accepted WHERE ip = ? "
            "GROUP BY 1, 2, 4 ORDER BY last DESC",
            (ip,)).fetchall() if has_table(conn, "accepted") else [],
    }


def reports_per_day(conn, since, until, hourly=False):
    """{date: (reported, rejected)} by the day (or hour) they were sent."""
    key = ("strftime('%Y-%m-%dT%H:00', sent_at, 'unixepoch', 'localtime')" if hourly
           else "date(sent_at, 'unixepoch', 'localtime')")
    rows = conn.execute(
        f"SELECT {key} AS d, sum(status = 200), sum(status = 422) "
        "FROM reports WHERE sent_at >= ? AND sent_at < ? GROUP BY d",
        (since // 1000000, until // 1000000))
    parse = dt.datetime.fromisoformat if hourly else dt.date.fromisoformat
    return {parse(d): (a, b) for d, a, b in rows}


def reports(conn, since, until, limit=100, offset=0):
    args = (since // 1000000, until // 1000000)
    total = conn.execute("SELECT count(*) FROM reports WHERE sent_at >= ? AND sent_at < ?",
                         args).fetchone()[0]
    rows = conn.execute(
        "SELECT r.*, i.country, i.asn, i.as_org FROM reports r LEFT JOIN ips i USING (ip) "
        "WHERE r.sent_at >= ? AND r.sent_at < ? ORDER BY r.sent_at DESC, r.id DESC LIMIT ? OFFSET ?",
        (*args, limit, offset)).fetchall()
    return rows, total


def report_totals(conn, since, until):
    return conn.execute(
        "SELECT sum(status = 200) AS reported, sum(status = 422) AS rejected, "
        "count(DISTINCT ip) AS ips FROM reports WHERE sent_at >= ? AND sent_at < ?",
        (since // 1000000, until // 1000000)).fetchone()


def quota(conn):
    return {r["endpoint"]: r for r in conn.execute("SELECT * FROM quota")}


def last_import(conn):
    row = conn.execute("SELECT value FROM meta WHERE key = 'last_import'").fetchone()
    return int(row[0]) if row else None


# --- accepted logins -----------------------------------------------------
# Rows are hours (one per hour, address, user and key: n logins, first and
# last); a window [since, until) takes the hours that start in it. Each group
# carries its first login ever (not only in the window), so the page can tell
# a key or an origin seen for the first time in the window.

ATTACKER_SQL = "EXISTS (SELECT 1 FROM events e WHERE e.ip = a.ip AND e.kind = 'attack')"
IN_WINDOW = "hour >= ? AND hour < ?"


def accepted_totals(conn, since, until):
    q = lambda sql: conn.execute(sql, (since, until)).fetchone()  # noqa: E731
    k = dict(zip(("logins", "keys", "ips", "users"), q(
        "SELECT coalesce(sum(n), 0), count(DISTINCT user || ' ' || method || ' ' || fingerprint), "
        f"count(DISTINCT ip), count(DISTINCT user) FROM accepted WHERE {IN_WINDOW}")))
    k["new_keys"] = q("SELECT count(*) FROM (SELECT min(first) AS f FROM accepted "
                      "GROUP BY user, method, fingerprint) WHERE f >= ? AND f < ?")[0]
    k["new_ips"] = q("SELECT count(*) FROM (SELECT min(first) AS f FROM accepted GROUP BY ip) "
                     "WHERE f >= ? AND f < ?")[0]
    return k


def accepted_per_day(conn, since, until, hourly=False):
    key = (HOUR_SQL if hourly else DAY_SQL).replace("ts /", "hour /")
    rows = conn.execute(f"SELECT {key} AS d, sum(n) FROM accepted "
                        f"WHERE {IN_WINDOW} GROUP BY d", (since, until))
    parse = dt.datetime.fromisoformat if hourly else dt.date.fromisoformat
    return {parse(d): (n,) for d, n in rows}


def accepted_keys(conn, since, until):
    """Per user and key (or method, without a key): logins in the window,
    origins, first login ever, last login."""
    return conn.execute(
        "SELECT a.user, a.method, max(a.key_type) AS key_type, a.fingerprint, sum(a.n) AS n, "
        "count(DISTINCT a.ip) AS ips, max(a.last) AS last, f.first "
        "FROM accepted a JOIN (SELECT user, method, fingerprint, min(first) AS first "
        "FROM accepted GROUP BY 1, 2, 3) f USING (user, method, fingerprint) "
        f"WHERE a.{IN_WINDOW} GROUP BY 1, 2, 4 ORDER BY last DESC",
        (since, until)).fetchall()


def accepted_origins(conn, since, until):
    """Per address: where it is, logins in the window, users and keys,
    first login ever, last login, whether it ever attacked."""
    return conn.execute(
        "SELECT a.ip, i.country, i.city, i.asn, i.as_org, sum(a.n) AS n, "
        "group_concat(DISTINCT a.user) AS users, "
        "count(DISTINCT a.user || ' ' || a.method || ' ' || a.fingerprint) AS keys, "
        f"max(a.last) AS last, f.first, {ATTACKER_SQL} AS attacker "
        "FROM accepted a LEFT JOIN ips i USING (ip) "
        "JOIN (SELECT ip, min(first) AS first FROM accepted GROUP BY ip) f USING (ip) "
        f"WHERE a.{IN_WINDOW} GROUP BY a.ip ORDER BY last DESC",
        (since, until)).fetchall()


def accepted_recent(conn, since, until, limit=50):
    """The latest hours with logins, per address, user and key."""
    return conn.execute(
        "SELECT a.hour, a.ip, a.user, a.method, a.key_type, a.fingerprint, a.n, a.first, a.last, "
        f"i.country, i.city FROM accepted a LEFT JOIN ips i USING (ip) WHERE a.{IN_WINDOW} "
        "ORDER BY a.last DESC LIMIT ?", (since, until, limit)).fetchall()
