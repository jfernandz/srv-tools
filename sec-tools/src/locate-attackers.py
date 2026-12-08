#!/usr/bin/env python3
"""Report where the attackers seen by sshguard come from.

Reads the sshguard journal once, groups attacks/blocks/unblocks per IP and
geolocates every IP offline against the DB-IP Lite databases
(https://db-ip.com, CC BY 4.0, published monthly).

Needs the `maxminddb` module (Arch: python-maxminddb, Debian: python3-maxminddb).

With --check, each IP is also looked up in AbuseIPDB (abuse confidence score
and report count). That needs an API key in $ABUSEIPDB_API_KEY or in
~/.config/srv-tools/abuseipdb.key. Results are cached for 7 days, so runs
past the free daily quota (1,000 checks) fill in the rest on later days.

With --report, no report is printed: the attacks of the last days that were
not reported yet are reported to AbuseIPDB instead (categories Brute-Force
and SSH), skipping private addresses and the research scanners AbuseIPDB
whitelists. Without --send (or ABUSEIPDB_SEND=yes) it is a dry run that only
says what it would report. What was reported is remembered, so an attack is
never reported twice. abuseipdb-report.timer runs this once a day.
"""

import argparse
import datetime as dt
import gzip
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

DB_KINDS = ("city", "asn")
DB_MAX_AGE_DAYS = 30
DB_URL = "https://download.db-ip.com/free/dbip-{kind}-lite-{month}.mmdb.gz"

USER_AGENT = "srv-tools"

ABUSE_CHECK_URL = "https://api.abuseipdb.com/api/v2/check"
ABUSE_REPORT_URL = "https://api.abuseipdb.com/api/v2/report"
ABUSE_CATEGORIES = "18,22"  # Brute-Force, SSH
ABUSE_REPORT_DAYS = 7       # default for --report: attacks of the last N days
ABUSE_MAX_AGE_DAYS = 90     # report window AbuseIPDB looks at
ABUSE_CACHE_TTL_DAYS = 7
# whitelisted research scanners stay whitelisted: recheck them less often
ABUSE_CACHE_TTL_WHITELISTED_DAYS = 30
ABUSE_HIGH_SCORE = 75
ABUSE_WORKERS = 4

# X-RateLimit-Remaining from the last answer of each endpoint, when known.
# Checks and reports have separate daily quotas (1,000 each on the free plan).
QUOTA_LEFT = {}

ATTACK_RE = re.compile(r'^Attack from "([^"]+)"')
BLOCK_RE = re.compile(r'^Blocking "([^"/]+)/\d+"')
UNBLOCK_RE = re.compile(r"^(\S+): unblocking after ")


def die(msg):
    print(f"Error: {msg}", file=sys.stderr)
    sys.exit(1)


def warn(msg):
    print(f"Warning: {msg}", file=sys.stderr)


@dataclass
class Attacker:
    ip: str
    attacks: list = field(default_factory=list)  # timestamps, local time
    times: list = field(default_factory=list)    # the same, as epoch seconds
    blocks: int = 0
    unblocks: int = 0
    last_block: str | None = None
    last_unblock: str | None = None
    blocked_now: bool = False


def read_journal(since):
    """Return {ip: Attacker} in first-seen order, parsing the journal once."""
    cmd = ["journalctl", "-u", "sshguard.service", "--no-pager", "-o", "json"]
    if since:
        cmd += ["--since", since]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    except FileNotFoundError:
        die("journalctl not found")
    except subprocess.CalledProcessError as e:
        die(f"journalctl failed: {e.stderr.strip()}")

    attackers = {}
    for line in proc.stdout.splitlines():
        entry = json.loads(line)
        if entry.get("SYSLOG_IDENTIFIER") != "sshguard":
            continue
        msg = entry.get("MESSAGE")
        if not isinstance(msg, str):  # binary messages come as byte arrays
            continue
        usec = entry.get("_SOURCE_REALTIME_TIMESTAMP") or entry["__REALTIME_TIMESTAMP"]
        epoch = int(usec) / 1e6
        ts = dt.datetime.fromtimestamp(epoch).strftime("%Y-%m-%d %H:%M:%S")

        if m := ATTACK_RE.match(msg):
            ip = m[1]
            a = attackers.setdefault(ip, Attacker(ip))
            a.attacks.append(ts)
            a.times.append(epoch)
        elif (m := BLOCK_RE.match(msg)) and m[1] in attackers:
            a = attackers[m[1]]
            a.blocks += 1
            a.last_block = ts
            a.blocked_now = True
        elif (m := UNBLOCK_RE.match(msg)) and m[1] in attackers:
            a = attackers[m[1]]
            a.unblocks += 1
            a.last_unblock = ts
            a.blocked_now = False
    return attackers


def default_db_dir():
    xdg = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"
    return Path(os.environ.get("GEOIP_DB_DIR") or Path(xdg) / "dbip")


def ensure_databases(db_dir):
    """Download each DB-IP Lite database if missing or older than 30 days."""
    db_dir.mkdir(parents=True, exist_ok=True)
    paths = {}
    for kind in DB_KINDS:
        db = db_dir / f"dbip-{kind}-lite.mmdb"
        paths[kind] = db
        fresh = db.is_file() and db.stat().st_size > 0 and \
            time.time() - db.stat().st_mtime < DB_MAX_AGE_DAYS * 86400
        if fresh:
            continue
        url = DB_URL.format(kind=kind, month=dt.date.today().strftime("%Y-%m"))
        tmp = db.with_suffix(".mmdb.tmp")
        print(f"Downloading dbip-{kind}-lite database...", file=sys.stderr)
        try:
            # db-ip.com answers 403 to the default "Python-urllib" User-Agent
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=60) as resp, \
                    gzip.GzipFile(fileobj=resp) as gz, open(tmp, "wb") as out:
                shutil.copyfileobj(gz, out)
            tmp.replace(db)
        except (OSError, EOFError) as e:
            # this month's file may not be published yet: keep using the old one
            tmp.unlink(missing_ok=True)
            if not db.is_file():
                die(f"could not download dbip-{kind}-lite: {e}")
            warn(f"download failed ({e}), using existing {db}")
    return paths


def geolocate(ips, db_paths):
    """Return {ip: dict(country, city, region, company)}."""
    try:
        import maxminddb
    except ImportError:
        die("python module 'maxminddb' not found "
            "(Arch: pacman -S python-maxminddb, Debian: apt install python3-maxminddb)")

    geo = {}
    with maxminddb.open_database(db_paths["city"]) as city_db, \
            maxminddb.open_database(db_paths["asn"]) as asn_db:
        for ip in ips:
            try:
                c = city_db.get(ip) or {}
                a = asn_db.get(ip) or {}
            except ValueError:  # not a valid IP address
                c, a = {}, {}
            sub = (c.get("subdivisions") or [{}])[0]
            num = a.get("autonomous_system_number")
            org = a.get("autonomous_system_organization", "")
            geo[ip] = {
                "country": c.get("country", {}).get("iso_code"),
                "city": c.get("city", {}).get("names", {}).get("en"),
                "region": sub.get("names", {}).get("en"),
                "company": f"AS{num} {org}".strip() if num else None,
            }
    return geo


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


def abuse_cache_path():
    # CACHE_DIRECTORY is set by systemd (CacheDirectory= in the timer's unit)
    if d := os.environ.get("CACHE_DIRECTORY"):
        return Path(d) / "abuseipdb-check.json"
    xdg = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(xdg) / "srv-tools/abuseipdb-check.json"


def report_state_path():
    # STATE_DIRECTORY is set by systemd (StateDirectory= in the timer's unit)
    if d := os.environ.get("STATE_DIRECTORY"):
        return Path(d) / "abuseipdb-reported.json"
    xdg = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state"
    return Path(xdg) / "srv-tools/abuseipdb-reported.json"


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(path)


def note_quota(kind, headers):
    left = headers.get("X-RateLimit-Remaining") if headers else None
    if left is not None and left.isdigit():
        QUOTA_LEFT[kind] = int(left)


def abuse_check(attackers):
    """Return {ip: AbuseIPDB check data} for as many IPs as the quota allows.

    Cached entries younger than ABUSE_CACHE_TTL_DAYS (whitelisted ones:
    ABUSE_CACHE_TTL_WHITELISTED_DAYS) are reused. Uncached IPs
    are queried most recent attacker first; on HTTP 429 (daily quota used up)
    querying stops and the rest are left unchecked.
    """
    cache_file = abuse_cache_path()
    try:
        cache = json.loads(cache_file.read_text())
    except (OSError, ValueError):
        cache = {}
    now = time.time()

    def ttl(e):
        days = (ABUSE_CACHE_TTL_WHITELISTED_DAYS if e["data"].get("isWhitelisted")
                else ABUSE_CACHE_TTL_DAYS)
        return days * 86400

    fresh = {ip: e for ip, e in cache.items() if now - e["fetched"] < ttl(e)}

    pending = sorted((a for a in attackers.values() if a.ip not in fresh),
                     key=lambda a: a.attacks[-1], reverse=True)
    if pending:
        key = load_api_key()
        quota_hit = threading.Event()
        errors = Counter()

        def query(ip):
            if quota_hit.is_set():
                return ip, None
            qs = urllib.parse.urlencode(
                {"ipAddress": ip, "maxAgeInDays": ABUSE_MAX_AGE_DAYS})
            req = urllib.request.Request(f"{ABUSE_CHECK_URL}?{qs}", headers={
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

        print(f"Checking {len(pending)} IPs in AbuseIPDB...", file=sys.stderr)
        with ThreadPoolExecutor(ABUSE_WORKERS) as pool:
            for ip, data in pool.map(query, (a.ip for a in pending)):
                if data is not None:
                    fresh[ip] = {"fetched": now, "data": data}

        if quota_hit.is_set() and not errors:
            unchecked = sum(a.ip not in fresh for a in pending)
            warn(f"AbuseIPDB daily quota used up, {unchecked} IPs left unchecked")
        for err, n in errors.items():
            warn(f"AbuseIPDB check failed for {n} IPs: {err}")

        write_json(cache_file, fresh)

    return {ip: e["data"] for ip, e in fresh.items() if ip in attackers}


def scanner_name(data):
    return data.get("domain") or data.get("isp") or "unknown"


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


def print_report(attackers, geo, abuse=None):
    na = "N/A"
    for a in attackers.values():
        g = geo.get(a.ip, {})
        print(f"==== {a.ip} ==== <--------------------------")
        print(f"Country:     {g.get('country') or na}")
        print(f"City:        {g.get('city') or na}")
        print(f"Region:      {g.get('region') or na}")
        print(f"Company:     {g.get('company') or na}")
        if abuse is not None:
            print(f"Abuse score: {abuse_line(abuse.get(a.ip))}")
        print()
        print(f"Attacks:      {len(a.attacks)}")
        if a.attacks:
            print("Timestamps:")
            print("\n".join(a.attacks))
        print(f"Blocks:       {a.blocks}")
        print(f"Unblocks:     {a.unblocks}")
        print(f"Last blocked: {a.last_block or 'never'}")
        print(f"Last unblock: {a.last_unblock or 'never'}")
        print(f"Blocked now:  {'yes' if a.blocked_now else 'no'}")
        print()

    print("==========================")
    print(f"Total unique attackers: {len(attackers)}")
    print()
    if abuse is not None:
        scores = [d["abuseConfidenceScore"] for d in abuse.values()]
        print("AbuseIPDB:")
        print(f"  checked:            {len(abuse)} of {len(attackers)}")
        print(f"  score >= {ABUSE_HIGH_SCORE}%:       "
              f"{sum(s >= ABUSE_HIGH_SCORE for s in scores)}")
        print(f"  never reported:     "
              f"{sum(not d['totalReports'] for d in abuse.values())}")
        scanners = Counter(scanner_name(d) for d in abuse.values()
                           if d.get("isWhitelisted"))
        print(f"  whitelisted:        {sum(scanners.values())}")
        if "check" in QUOTA_LEFT:
            print(f"  checks left today:  {QUOTA_LEFT['check']}")
        print()
        if scanners:
            print("Research scanners (whitelisted by AbuseIPDB):")
            for name, n in sorted(scanners.items(), key=lambda kv: (-kv[1], kv[0])):
                print(f"{n:7d} {name}")
            print()
    print("Top countries:")
    counts = Counter(geo.get(ip, {}).get("country") or na for ip in attackers)
    for country, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        print(f"{n:7d} {country}")


def utc_iso(epoch):
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_public(ip):
    try:
        return ipaddress.ip_address(ip).is_global
    except ValueError:
        return False


def send_report(key, ip, times):
    """POST one report; return (HTTP status, error message or None)."""
    n = len(times)
    comment = (f"sshguard: {n} SSH attack{'s' if n > 1 else ''} "
               f"between {utc_iso(times[0])} and {utc_iso(times[-1])}"
               if n > 1 else f"sshguard: SSH attack at {utc_iso(times[0])}")
    data = urllib.parse.urlencode({
        "ip": ip, "categories": ABUSE_CATEGORIES, "comment": comment,
        "timestamp": utc_iso(times[-1]),
    }).encode()
    req = urllib.request.Request(ABUSE_REPORT_URL, data=data, headers={
        "Key": key, "Accept": "application/json", "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            note_quota("report", resp.headers)
            return resp.status, None
    except urllib.error.HTTPError as e:
        note_quota("report", e.headers)
        try:
            detail = json.load(e)["errors"][0]["detail"]
        except (ValueError, KeyError, IndexError, TypeError):
            detail = e.reason
        return e.code, detail
    except OSError as e:
        return None, str(e)


def run_report(attackers, days, send):
    """Report the attacks not reported yet; return the exit status."""
    state_file = report_state_path()
    try:
        state = json.loads(state_file.read_text())  # {ip: last reported attack}
    except (OSError, ValueError):
        state = {}
    cutoff = time.time() - days * 86400

    private, candidates = 0, {}
    for a in attackers.values():
        if not is_public(a.ip):
            private += 1  # AbuseIPDB accepts reports for private IPs: never send them
            continue
        newer = [t for t in a.times if t > max(cutoff, state.get(a.ip, 0))]
        if newer:
            candidates[a.ip] = newer

    abuse = abuse_check({ip: attackers[ip] for ip in candidates}) if candidates else {}
    whitelisted = [ip for ip in candidates if abuse.get(ip, {}).get("isWhitelisted")]
    unchecked = [ip for ip in candidates if ip not in abuse]
    todo = sorted((ip for ip in candidates if ip not in whitelisted and ip not in unchecked),
                  key=lambda ip: candidates[ip][-1], reverse=True)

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
        status, err = send_report(key, ip, times)
        if status == 200:
            print(f"  reported {what}")
            state[ip] = times[-1]
            reported += 1
        elif status == 429:
            quota_hit = True
            warn("AbuseIPDB daily report quota used up; the rest goes in the next run")
            break
        elif status == 422:
            # AbuseIPDB refuses this report (e.g. reported in the last 15 min):
            # retrying would not help, so count these attacks as handled
            print(f"  rejected {what}: {err}")
            state[ip] = times[-1]
            rejected += 1
        else:
            print(f"  failed {what}: {status or ''} {err}".rstrip(), file=sys.stderr)
            failed[f"HTTP {status}" if status else "network"] += 1
            if status in (401, 403):
                break  # bad key: no point going on
        if QUOTA_LEFT.get("report") == 0:
            quota_hit = True
            warn("AbuseIPDB daily report quota used up; the rest goes in the next run")
            break

    if send:
        # forget IPs whose last reported attack is out of the window anyway
        write_json(state_file, {ip: t for ip, t in state.items() if t > cutoff})

    print(f"Summary: {len(candidates)} IPs with new attacks; "
          f"{reported if send else len(todo)} {'reported' if send else 'to report'}, "
          f"{len(whitelisted)} whitelisted scanners skipped, "
          f"{len(unchecked)} not checked yet (next run), "
          f"{private} private IPs ignored"
          + (f", {rejected} rejected" if rejected else "")
          + (f", {sum(failed.values())} failed (next run)" if failed else ""))
    left = ", ".join(f"{k}s {v}" for k, v in sorted(QUOTA_LEFT.items()))
    if left:
        print(f"AbuseIPDB quota left today: {left}")
    return 1 if failed and not quota_hit else 0


def env_flag(name):
    return os.environ.get(name, "").strip().lower() in ("1", "yes", "true", "on")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--since", help="only journal entries since this time "
                        "(any value journalctl --since accepts)")
    parser.add_argument("--check", action="store_true",
                        help="also look up each IP in AbuseIPDB (needs an API key)")
    parser.add_argument("--report", action="store_true",
                        help="report new attacks to AbuseIPDB instead of printing "
                        "the report (dry run unless --send)")
    parser.add_argument("--send", action="store_true",
                        help="with --report, really send (also ABUSEIPDB_SEND=yes)")
    parser.add_argument("--days", type=int, metavar="N",
                        default=int(os.environ.get("ABUSEIPDB_REPORT_DAYS") or ABUSE_REPORT_DAYS),
                        help="with --report, attacks of the last N days "
                        f"(default {ABUSE_REPORT_DAYS}, or ABUSEIPDB_REPORT_DAYS)")
    args = parser.parse_args()
    if args.send and not args.report:
        parser.error("--send only makes sense with --report")

    if args.report:
        attackers = read_journal(args.since or f"-{args.days}d")
        sys.exit(run_report(attackers, args.days, args.send or env_flag("ABUSEIPDB_SEND")))

    attackers = read_journal(args.since)
    geo = geolocate(attackers, ensure_databases(default_db_dir())) if attackers else {}
    abuse = abuse_check(attackers) if args.check and attackers else None
    print_report(attackers, geo, abuse)


if __name__ == "__main__":
    main()
