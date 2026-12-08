"""The queries behind the web pages. All read-only.

Times in the database are microseconds (events, logins, reports' attacks)
or seconds (sent_at, fetched, observed); `since` here is always
microseconds, or 0 for the whole history. Days and hours are local time
(SQLite's 'localtime' modifier, i.e. the host's time zone).
"""

import datetime as dt
import json

from .textreport import blocked_now

DAY_SQL = "date(ts / 1000000, 'unixepoch', 'localtime')"


def ip_filter_sql(alias="ip"):
    return f"{alias} IN (SELECT ip FROM abuse_checks WHERE whitelisted = 1)"


def overview(conn, since):
    q = lambda sql, *a: conn.execute(sql, a).fetchone()[0]  # noqa: E731
    k = {}
    k["attacks"] = q("SELECT count(*) FROM events WHERE kind = 'attack' AND ts >= ?", since)
    k["ips"] = q("SELECT count(DISTINCT ip) FROM events WHERE kind = 'attack' AND ts >= ?", since)
    k["new_ips"] = q("SELECT count(*) FROM (SELECT min(ts) AS first FROM events "
                     "WHERE kind = 'attack' GROUP BY ip) WHERE first >= ?", since)
    k["countries"] = q("SELECT count(DISTINCT i.country) FROM events e JOIN ips i USING (ip) "
                       "WHERE e.kind = 'attack' AND e.ts >= ?", since)
    k["scanners"] = q("SELECT count(DISTINCT ip) FROM events WHERE kind = 'attack' AND ts >= ? "
                      f"AND {ip_filter_sql()}", since)
    k["logins"] = q("SELECT count(*) FROM logins WHERE ts >= ?", since)
    k["reported"] = q("SELECT count(*) FROM reports WHERE status = 200 AND sent_at >= ?",
                      since // 1000000)
    k["blocked_now"] = len(blocked_now(conn))
    return k


def first_attack(conn):
    return conn.execute("SELECT min(ts) FROM events WHERE kind = 'attack'").fetchone()[0]


def attacks_per_day(conn, since, ip=None):
    """{date: (from non-scanners, from research scanners)}."""
    where, args = "kind = 'attack' AND ts >= ?", [since]
    if ip:
        where += " AND ip = ?"
        args.append(ip)
    rows = conn.execute(
        f"SELECT {DAY_SQL} AS d, sum(NOT ({ip_filter_sql()})), sum({ip_filter_sql()}) "
        f"FROM events WHERE {where} GROUP BY d", args)
    return {dt.date.fromisoformat(d): (a, s) for d, a, s in rows}


def attacks_by_hour(conn, since):
    """{(weekday 0=Monday, hour): attacks}."""
    rows = conn.execute(
        "SELECT strftime('%w', ts / 1000000, 'unixepoch', 'localtime'), "
        "strftime('%H', ts / 1000000, 'unixepoch', 'localtime'), count(*) "
        "FROM events WHERE kind = 'attack' AND ts >= ? GROUP BY 1, 2", (since,))
    return {((int(w) + 6) % 7, int(h)): n for w, h, n in rows}


def top_countries(conn, since, limit=None):
    sql = ("SELECT i.country, count(DISTINCT e.ip) AS ips, count(*) AS attacks "
           "FROM events e LEFT JOIN ips i USING (ip) WHERE e.kind = 'attack' AND e.ts >= ? "
           "GROUP BY i.country ORDER BY attacks DESC, ips DESC")
    if limit:
        sql += f" LIMIT {int(limit)}"
    return conn.execute(sql, (since,)).fetchall()


def top_asns(conn, since, limit=15):
    return conn.execute(
        "SELECT i.asn, max(i.as_org) AS org, max(i.country) AS country, "
        "count(DISTINCT e.ip) AS ips, count(*) AS attacks, "
        f"count(DISTINCT CASE WHEN {ip_filter_sql('e.ip')} THEN e.ip END) AS scanners "
        "FROM events e LEFT JOIN ips i USING (ip) WHERE e.kind = 'attack' AND e.ts >= ? "
        "GROUP BY i.asn ORDER BY attacks DESC LIMIT ?", (since, limit)).fetchall()


def top_users(conn, since, limit=15):
    return conn.execute(
        "SELECT user, max(valid) AS valid, count(*) AS n, count(DISTINCT ip) AS ips "
        "FROM logins WHERE ts >= ? GROUP BY user ORDER BY n DESC, user LIMIT ?",
        (since, limit)).fetchall()


def scanners(conn, since):
    return conn.execute(
        "SELECT coalesce(a.domain, a.isp, 'unknown') AS name, count(DISTINCT e.ip) AS ips, "
        "count(*) AS attacks FROM events e JOIN abuse_checks a USING (ip) "
        "WHERE e.kind = 'attack' AND e.ts >= ? AND a.whitelisted = 1 "
        "GROUP BY name ORDER BY ips DESC, attacks DESC", (since,)).fetchall()


IP_SORTS = {
    "last": "a.last DESC",
    "first": "a.first DESC",
    "attacks": "a.n DESC, a.last DESC",
    "score": "coalesce(c.score, -1) DESC, a.n DESC",
    "logins": "coalesce(l.n, 0) DESC, a.n DESC",
}


def attackers(conn, since, country=None, asn=None, kind=None, prefix=None,
              sort="last", limit=100, offset=0, blocked=None):
    """Attacking IPs with their figures; (rows, total count)."""
    where, args = [], [since, since]
    if country:
        where.append("coalesce(i.country, '') = ?")
        args.append("" if country == "XX" else country)
    if asn is not None:
        where.append("coalesce(i.asn, 0) = ?")
        args.append(asn)
    if prefix:
        where.append("a.ip LIKE ? ESCAPE '\\'")
        args.append(prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    if kind == "scanner":
        where.append("c.whitelisted = 1")
    elif kind == "attacker":
        where.append("coalesce(c.whitelisted, 0) = 0")
    elif kind == "unchecked":
        where.append("c.ip IS NULL")
    if kind == "blocked":
        ips = sorted(blocked or ())
        where.append(f"a.ip IN ({','.join('?' * len(ips)) or 'NULL'})")
        args.extend(ips)
    cond = ("WHERE " + " AND ".join(where)) if where else ""
    base = (
        "FROM (SELECT ip, count(*) AS n, min(ts) AS first, max(ts) AS last FROM events "
        "WHERE kind = 'attack' AND ts >= ? GROUP BY ip) a "
        "LEFT JOIN ips i USING (ip) LEFT JOIN abuse_checks c USING (ip) "
        "LEFT JOIN (SELECT ip, count(*) AS n FROM logins WHERE ts >= ? GROUP BY ip) l USING (ip) "
        f"{cond}")
    total = conn.execute(f"SELECT count(*) {base}", args).fetchone()[0]
    rows = conn.execute(
        f"SELECT a.ip, a.n, a.first, a.last, i.country, i.city, i.region, i.asn, i.as_org, "
        f"c.score, c.whitelisted, c.domain, c.isp, coalesce(l.n, 0) AS logins {base} "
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
    }


def reports_per_day(conn, since):
    """{date: (reported, rejected)} by the day they were sent."""
    rows = conn.execute(
        "SELECT date(sent_at, 'unixepoch', 'localtime') AS d, sum(status = 200), sum(status = 422) "
        "FROM reports WHERE sent_at >= ? GROUP BY d", (since // 1000000,))
    return {dt.date.fromisoformat(d): (a, b) for d, a, b in rows}


def reports(conn, since, limit=100, offset=0):
    args = (since // 1000000,)
    total = conn.execute("SELECT count(*) FROM reports WHERE sent_at >= ?", args).fetchone()[0]
    rows = conn.execute(
        "SELECT r.*, i.country, i.asn, i.as_org FROM reports r LEFT JOIN ips i USING (ip) "
        "WHERE r.sent_at >= ? ORDER BY r.sent_at DESC, r.id DESC LIMIT ? OFFSET ?",
        (*args, limit, offset)).fetchall()
    return rows, total


def report_totals(conn, since):
    return conn.execute(
        "SELECT sum(status = 200) AS reported, sum(status = 422) AS rejected, "
        "count(DISTINCT ip) AS ips FROM reports WHERE sent_at >= ?",
        (since // 1000000,)).fetchone()


def quota(conn):
    return {r["endpoint"]: r for r in conn.execute("SELECT * FROM quota")}


def last_import(conn):
    row = conn.execute("SELECT value FROM meta WHERE key = 'last_import'").fetchone()
    return int(row[0]) if row else None
