"""The sshledger command line."""

import argparse
import datetime as dt
import os
import sys
from pathlib import Path

import sshledger

from . import abuseipdb, db, digest, geo, journal, textreport
from .util import env_flag, info, warn

DESCRIPTION = """\
The history of the SSH attacks sshguard blocks on this host, in an SQLite
database that outlives the journal's rotation.

The units run import, update-geoip and report as the sshledger user; they
write the database. show and web only read it: members of the sshledger
group can run them.
"""


def parse_args(argv):
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", type=Path, metavar="FILE",
                        help=f"the database (default $SSHLEDGER_DB or {db.SYSTEM_DB})")

    p = argparse.ArgumentParser(prog="sshledger", description=DESCRIPTION,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=f"sshledger {sshledger.VERSION}")
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND")

    s = sub.add_parser("show", parents=[common],
                       help="print the report: per IP, location, attacks, blocks and user "
                       "names tried; then the top users and countries")
    s.add_argument("--since", metavar="TIME",
                   help="only attacks since TIME: 2026-12-01, '2026-12-01 18:00', today, "
                   "yesterday, -7d, -12h...")
    s.add_argument("--check", action="store_true",
                   help="add AbuseIPDB data, checking the IPs not checked in the last 7 days "
                   "(needs the API key and write access to the database; without them, "
                   "what the database has)")

    sub.add_parser("import", parents=[common],
                   help="import the new sshguard and sshd journal entries and locate the new IPs")
    sub.add_parser("update-geoip", parents=[common],
                   help="download the DB-IP databases if older than 30 days and locate every "
                   "IP again with a newer one")

    s = sub.add_parser("import-json", parents=[common],
                       help="import abuseipdb-check.json or abuseipdb-reported.json "
                       "of sec-tools <= 0.2")
    s.add_argument("files", nargs="+", metavar="FILE", help="'-' reads standard input")

    s = sub.add_parser("report", parents=[common],
                       help="report the new attacks to AbuseIPDB (dry run unless --send)")
    s.add_argument("--send", action="store_true",
                   help="really send (also ABUSEIPDB_SEND=yes)")
    s.add_argument("--days", type=int, metavar="N",
                   default=int(os.environ.get("ABUSEIPDB_REPORT_DAYS") or abuseipdb.REPORT_DAYS),
                   help="attacks of the last N days "
                   f"(default {abuseipdb.REPORT_DAYS}, or ABUSEIPDB_REPORT_DAYS)")

    s = sub.add_parser("digest", parents=[common],
                       help="the day's overview page, sent to Telegram with --send with a short "
                       "summary (else the summary is printed)")
    s.add_argument("--day", metavar="DATE", default="yesterday",
                   help="the local day: 2026-12-01, today or yesterday (default)")
    s.add_argument("--send", action="store_true",
                   help="send it with TELEGRAM_BOT_TOKEN to TELEGRAM_CHAT_ID")
    s.add_argument("--output", type=Path, metavar="FILE",
                   help="also write the day's page to FILE")

    s = sub.add_parser("web", parents=[common],
                       help="serve the web pages (read-only); started by sshledger-web.socket")
    s.add_argument("--listen", metavar="ADDR",
                   help="HOST:PORT or a Unix socket PATH, when not started by systemd")
    s.add_argument("--idle-timeout", type=int, metavar="SECS",
                   help="exit after SECS without requests (default 600 under systemd, "
                   "else never)")

    args = p.parse_args(argv)
    if args.command == "digest":
        today = dt.date.today()
        days = {"today": today, "yesterday": today - dt.timedelta(days=1)}
        try:
            args.day = days.get(args.day) or dt.date.fromisoformat(args.day)
        except ValueError:
            p.error(f"bad --day: {args.day}")
    args.since_us = None
    if getattr(args, "since", None):
        try:
            args.since_us = textreport.parse_since(args.since)
        except ValueError as e:
            p.error(str(e))
    return args


def locate(conn):
    geo_dir = geo.default_dir()
    located = geo.locate_pending(conn, geo_dir)
    if located is None:
        warn(f"no DB-IP databases in {geo_dir}: IPs not located yet "
             "(sshledger update-geoip downloads them)")
    elif located:
        print(f"Located {located} IPs")


def show(args, path):
    can_write = args.check and db.writable(path)
    if args.check and not can_write:
        warn(f"cannot write {path}: AbuseIPDB data as the database has it, "
             "nothing is checked now")
    conn = db.connect(path, write=can_write)
    attackers = textreport.load_attackers(conn, args.since_us)
    abuse = None
    if args.check:
        order = sorted(attackers.values(), key=lambda a: a.attacks[-1], reverse=True)
        abuse = abuseipdb.check(conn, (a.ip for a in order), can_write)
    textreport.print_report(attackers, textreport.load_geo(conn),
                            textreport.top_users(conn, args.since_us), abuse)


def main(argv=None):
    args = parse_args(argv)
    path = args.db or db.default_path()

    if args.command == "show":
        show(args, path)
        return
    if args.command == "digest":
        sys.exit(digest.run(db.connect(path), args.day, args.send, args.output))
    if args.command == "web":
        from . import web
        web.serve(path, args.listen, args.idle_timeout)
        return

    conn = db.connect(path, write=True)
    if args.command == "import":
        stats = journal.import_journal(conn)
        print("Imported: " + ", ".join(f"{name} {added} new of {read} entries read"
                                       for name, (read, added) in stats.items()))
        locate(conn)
    elif args.command == "update-geoip":
        geo.update_databases(geo.default_dir())
        locate(conn)
    elif args.command == "import-json":
        for f in args.files:
            info(f"{f}: imported {abuseipdb.import_json(conn, f)}")
    elif args.command == "report":
        sys.exit(abuseipdb.run_report(conn, args.days, args.send or env_flag("ABUSEIPDB_SEND")))
