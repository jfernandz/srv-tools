#!/usr/bin/env python3
"""Report where the attackers seen by sshguard come from.

Reads the sshguard journal once, groups attacks/blocks/unblocks per IP and
geolocates every IP offline against the DB-IP Lite databases
(https://db-ip.com, CC BY 4.0, published monthly).

Needs the `maxminddb` module (Arch: python-maxminddb, Debian: python3-maxminddb).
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
import time
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

DB_KINDS = ("city", "asn")
DB_MAX_AGE_DAYS = 30
DB_URL = "https://download.db-ip.com/free/dbip-{kind}-lite-{month}.mmdb.gz"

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
            req = urllib.request.Request(url, headers={"User-Agent": "srv-tools"})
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


def print_report(attackers, geo):
    na = "N/A"
    for a in attackers.values():
        g = geo.get(a.ip, {})
        print(f"==== {a.ip} ==== <--------------------------")
        print(f"Country:     {g.get('country') or na}")
        print(f"City:        {g.get('city') or na}")
        print(f"Region:      {g.get('region') or na}")
        print(f"Company:     {g.get('company') or na}")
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
    print("Top countries:")
    counts = Counter(geo.get(ip, {}).get("country") or na for ip in attackers)
    for country, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        print(f"{n:7d} {country}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--since", help="only journal entries since this time "
                        "(any value journalctl --since accepts)")
    args = parser.parse_args()

    attackers = read_journal(args.since)
    geo = geolocate(attackers, ensure_databases(default_db_dir())) if attackers else {}
    print_report(attackers, geo)


if __name__ == "__main__":
    main()
