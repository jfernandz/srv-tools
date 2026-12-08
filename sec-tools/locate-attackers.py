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
"""

import argparse
import datetime as dt
import gzip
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
ABUSE_MAX_AGE_DAYS = 90     # report window AbuseIPDB looks at
ABUSE_CACHE_TTL_DAYS = 7
# whitelisted research scanners stay whitelisted: recheck them less often
ABUSE_CACHE_TTL_WHITELISTED_DAYS = 30
ABUSE_HIGH_SCORE = 75
ABUSE_WORKERS = 4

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
    attacks: list = field(default_factory=list)  # timestamps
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
        ts = dt.datetime.fromtimestamp(int(usec) / 1e6).strftime("%Y-%m-%d %H:%M:%S")

        if m := ATTACK_RE.match(msg):
            ip = m[1]
            attackers.setdefault(ip, Attacker(ip)).attacks.append(ts)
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
    xdg = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(xdg) / "srv-tools/abuseipdb-check.json"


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
                    return ip, json.load(resp)["data"]
            except urllib.error.HTTPError as e:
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

        cache_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(fresh))
        tmp.replace(cache_file)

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


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--since", help="only journal entries since this time "
                        "(any value journalctl --since accepts)")
    parser.add_argument("--check", action="store_true",
                        help="also look up each IP in AbuseIPDB (needs an API key)")
    args = parser.parse_args()

    attackers = read_journal(args.since)
    geo = geolocate(attackers, ensure_databases(default_db_dir())) if attackers else {}
    abuse = abuse_check(attackers) if args.check and attackers else None
    print_report(attackers, geo, abuse)


if __name__ == "__main__":
    main()
