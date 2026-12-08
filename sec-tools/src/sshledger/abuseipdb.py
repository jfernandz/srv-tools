"""AbuseIPDB: check addresses (cached in the database) and report attackers.

Free plan quotas, measured: /check 1,000 a day and /report 1,000 a day,
counted separately, both reset at 00:00 UTC. The X-RateLimit-* headers of
each answer are kept in the quota table.

AbuseIPDB accepts reports for private addresses, so those are filtered here;
research scanners it whitelists (Censys, Palo Alto...) are never reported.
"""

import ipaddress
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .util import USER_AGENT, die, info, utc_iso, warn

CHECK_URL = "https://api.abuseipdb.com/api/v2/check"
REPORT_URL = "https://api.abuseipdb.com/api/v2/report"
CATEGORIES = "18,22"        # Brute-Force, SSH
REPORT_DAYS = 7             # default for --report: attacks of the last N days
MAX_AGE_DAYS = 90           # report window AbuseIPDB looks at in /check
CACHE_TTL_DAYS = 7
# whitelisted research scanners stay whitelisted: recheck them less often
CACHE_TTL_WHITELISTED_DAYS = 30
HIGH_SCORE = 75
WORKERS = 4

# (limit, remaining) from the last answer of each endpoint in this run
QUOTA = {}


def load_api_key():
    key = os.environ.get("ABUSEIPDB_API_KEY")
    if not key:
        xdg = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
        path = Path(xdg) / "srv-tools/abuseipdb.key"
        try:
            key = path.read_text().strip()
        except OSError:
            die(f"no AbuseIPDB API key: set ABUSEIPDB_API_KEY or create {path}")
    return key


def note_quota(endpoint, headers):
    if not headers:
        return
    left, lim = headers.get("X-RateLimit-Remaining"), headers.get("X-RateLimit-Limit")
    if left is not None and left.isdigit():
        QUOTA[endpoint] = (int(lim) if lim and lim.isdigit() else None, int(left))


def save_quota(conn):
    now = int(time.time())
    with conn:
        conn.executemany(
            "INSERT INTO quota (endpoint, lim, remaining, observed) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (endpoint) DO UPDATE SET lim = coalesce(excluded.lim, lim), "
            "remaining = excluded.remaining, observed = excluded.observed",
            [(ep, lim, left, now) for ep, (lim, left) in QUOTA.items()])


def quota_line():
    left = ", ".join(f"{ep}s {left}" for ep, (_, left) in sorted(QUOTA.items()))
    return f"AbuseIPDB quota left today: {left}" if left else None


def is_public(ip):
    try:
        return ipaddress.ip_address(ip).is_global
    except ValueError:
        return False


def scanner_name(data):
    return data.get("domain") or data.get("isp") or "unknown"


def ttl(whitelisted):
    return (CACHE_TTL_WHITELISTED_DAYS if whitelisted else CACHE_TTL_DAYS) * 86400


def cached_checks(conn, fresh_only=True):
    """{ip: check data} from the database; only unexpired ones if fresh_only."""
    now = time.time()
    return {r["ip"]: json.loads(r["data"])
            for r in conn.execute("SELECT ip, fetched, whitelisted, data FROM abuse_checks")
            if not fresh_only or now - r["fetched"] < ttl(r["whitelisted"])}


def store_check(conn, ip, fetched, data):
    conn.execute(
        "INSERT OR REPLACE INTO abuse_checks (ip, fetched, score, total_reports, "
        "distinct_users, last_reported, whitelisted, domain, isp, usage_type, data) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (ip, int(fetched), data.get("abuseConfidenceScore"), data.get("totalReports"),
         data.get("numDistinctUsers"), data.get("lastReportedAt"),
         1 if data.get("isWhitelisted") else 0, data.get("domain"), data.get("isp"),
         data.get("usageType"), json.dumps(data)))


def check(conn, ips, can_write=True):
    """Return {ip: AbuseIPDB check data} for the given addresses.

    ips is in priority order (most recent attacker first). Unexpired answers
    come from the database; the rest are queried while the quota lasts (on
    HTTP 429 querying stops and they stay unchecked) and stored. Without
    write access, only what the database has is returned (expired or not).
    """
    ips = list(ips)
    wanted = set(ips)
    if not can_write:
        return {ip: d for ip, d in cached_checks(conn, fresh_only=False).items() if ip in wanted}

    fresh = cached_checks(conn)
    pending = [ip for ip in ips if ip not in fresh]
    if pending:
        key = load_api_key()
        quota_hit = threading.Event()
        errors = Counter()

        def query(ip):
            if quota_hit.is_set():
                return ip, None
            qs = urllib.parse.urlencode({"ipAddress": ip, "maxAgeInDays": MAX_AGE_DAYS})
            req = urllib.request.Request(f"{CHECK_URL}?{qs}", headers={
                "Key": key, "Accept": "application/json", "User-Agent": USER_AGENT})
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    note_quota("check", resp.headers)
                    return ip, json.load(resp)["data"]
            except urllib.error.HTTPError as e:
                note_quota("check", e.headers)
                if e.code == 429:
                    quota_hit.set()
                else:
                    errors[f"HTTP {e.code}"] += 1
                    if e.code in (401, 403):
                        quota_hit.set()  # bad key: no point going on
            except (OSError, ValueError, KeyError) as e:
                errors[type(e).__name__] += 1
            return ip, None

        info(f"Checking {len(pending)} IPs in AbuseIPDB...")
        now = time.time()
        with ThreadPoolExecutor(WORKERS) as pool, conn:
            for ip, data in pool.map(query, pending):
                if data is not None:
                    fresh[ip] = data
                    store_check(conn, ip, now, data)

        if quota_hit.is_set() and not errors:
            unchecked = sum(ip not in fresh for ip in pending)
            warn(f"AbuseIPDB daily quota used up, {unchecked} IPs left unchecked")
        for err, n in errors.items():
            warn(f"AbuseIPDB check failed for {n} IPs: {err}")
        save_quota(conn)

    return {ip: d for ip, d in fresh.items() if ip in wanted}


def send_report(key, ip, times):
    """POST one report; return (HTTP status, error detail, score)."""
    n = len(times)
    comment = (f"sshguard: {n} SSH attacks between {utc_iso(times[0])} and {utc_iso(times[-1])}"
               if n > 1 else f"sshguard: SSH attack at {utc_iso(times[0])}")
    data = urllib.parse.urlencode({
        "ip": ip, "categories": CATEGORIES, "comment": comment,
        "timestamp": utc_iso(times[-1]),
    }).encode()
    req = urllib.request.Request(REPORT_URL, data=data, headers={
        "Key": key, "Accept": "application/json", "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            note_quota("report", resp.headers)
            try:
                score = json.load(resp)["data"]["abuseConfidenceScore"]
            except (ValueError, KeyError, TypeError):
                score = None
            return resp.status, None, score
    except urllib.error.HTTPError as e:
        note_quota("report", e.headers)
        try:
            detail = json.load(e)["errors"][0]["detail"]
        except (ValueError, KeyError, IndexError, TypeError):
            detail = e.reason
        return e.code, detail, None
    except OSError as e:
        return None, str(e), None


def record_report(conn, ip, times, status, detail, score):
    with conn:
        conn.execute(
            "INSERT INTO reports (ip, sent_at, first_attack, last_attack, attacks, "
            "status, detail, score) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (ip, int(time.time()), times[0], times[-1], len(times), status, detail, score))


def run_report(conn, days, send):
    """Report the attacks not reported yet; return the exit status.

    Looks at the attacks of the last `days` days newer than the last one
    already handled for each address.
    """
    cutoff = int((time.time() - days * 86400) * 1e6)
    handled = dict(conn.execute("SELECT ip, max(last_attack) FROM reports GROUP BY ip"))
    attacks = {}
    for ip, ts in conn.execute("SELECT ip, ts FROM events WHERE kind = 'attack' "
                               "AND ts > ? ORDER BY ts", (cutoff,)):
        attacks.setdefault(ip, []).append(ts)

    private, candidates = 0, {}
    for ip, times in attacks.items():
        if not is_public(ip):
            private += 1  # AbuseIPDB accepts reports for private IPs: never send them
            continue
        newer = [t for t in times if t > handled.get(ip, 0)]
        if newer:
            candidates[ip] = newer

    by_recent = sorted(candidates, key=lambda ip: candidates[ip][-1], reverse=True)
    abuse = check(conn, by_recent) if candidates else {}
    whitelisted = [ip for ip in candidates if abuse.get(ip, {}).get("isWhitelisted")]
    unchecked = [ip for ip in candidates if ip not in abuse]
    todo = [ip for ip in by_recent if ip not in whitelisted and ip not in unchecked]

    mode = "Reporting" if send else "Dry run (set ABUSEIPDB_SEND=yes or use --send to report)"
    print(f"{mode}: attacks of the last {days} days not reported yet")
    key = load_api_key() if send and todo else None
    reported, rejected, failed, quota_hit = 0, 0, Counter(), False
    for ip in todo:
        times = candidates[ip]
        what = f"{ip}: {len(times)} attack(s), last {utc_iso(times[-1])}"
        if not send:
            print(f"  would report {what}")
            continue
        status, err, score = send_report(key, ip, times)
        if status == 200:
            print(f"  reported {what}")
            record_report(conn, ip, times, status, None, score)
            reported += 1
        elif status == 429:
            quota_hit = True
            warn("AbuseIPDB daily report quota used up; the rest goes in the next run")
            break
        elif status == 422:
            # AbuseIPDB refuses this report (e.g. reported in the last 15 min):
            # retrying would not help, so count these attacks as handled
            print(f"  rejected {what}: {err}")
            record_report(conn, ip, times, status, err, None)
            rejected += 1
        else:
            print(f"  failed {what}: {status or ''} {err}".rstrip(), file=sys.stderr)
            failed[f"HTTP {status}" if status else "network"] += 1
            if status in (401, 403):
                break  # bad key: no point going on
        if QUOTA.get("report", (None, None))[1] == 0:
            quota_hit = True
            warn("AbuseIPDB daily report quota used up; the rest goes in the next run")
            break
    if QUOTA:
        save_quota(conn)

    print(f"Summary: {len(candidates)} IPs with new attacks; "
          f"{reported if send else len(todo)} {'reported' if send else 'to report'}, "
          f"{len(whitelisted)} whitelisted scanners skipped, "
          f"{len(unchecked)} not checked yet (next run), "
          f"{private} private IPs ignored"
          + (f", {rejected} rejected" if rejected else "")
          + (f", {sum(failed.values())} failed (next run)" if failed else ""))
    if line := quota_line():
        print(line)
    return 1 if failed and not quota_hit else 0


def import_json(conn, path):
    """Import a JSON file of sec-tools <= 0.2: the check cache
    (abuseipdb-check.json, {ip: {fetched, data}}) or the report state
    (abuseipdb-reported.json, {ip: last reported attack, epoch seconds}).
    "-" reads standard input. Returns a description of what was imported.
    """
    try:
        text = sys.stdin.read() if str(path) == "-" else Path(path).read_text()
        data = json.loads(text)
    except (OSError, ValueError) as e:
        die(f"cannot read {path}: {e}")
    if not isinstance(data, dict):
        die(f"{path}: not a sec-tools JSON file")
    values = list(data.values())
    with conn:
        if all(isinstance(v, dict) and "fetched" in v and "data" in v for v in values):
            n = 0
            for ip, e in data.items():
                row = conn.execute("SELECT fetched FROM abuse_checks WHERE ip = ?", (ip,)).fetchone()
                if row is None or row[0] < e["fetched"]:
                    store_check(conn, ip, e["fetched"], e["data"])
                    n += 1
            return f"{n} AbuseIPDB checks (of {len(data)})"
        if all(isinstance(v, (int, float)) for v in values):
            for ip, t in data.items():
                conn.execute("INSERT INTO reports (ip, last_attack, status, detail) "
                             "VALUES (?, ?, 200, 'imported from abuseipdb-reported.json')",
                             (ip, round(t * 1e6)))
            return f"{len(data)} reported addresses"
    die(f"{path}: neither abuseipdb-check.json nor abuseipdb-reported.json")
