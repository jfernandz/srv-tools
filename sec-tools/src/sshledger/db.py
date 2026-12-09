"""The SQLite database that keeps the attack history.

Written only by the sshledger units (user sshledger): the importer, the
AbuseIPDB checks and reports. Members of the sshledger group can read it
(sshledger show, the web page), so it uses the default rollback journal
rather than WAL: a reader without write access to the directory cannot open
a WAL database.

Times: events.ts, logins.ts and reports.first_attack/last_attack are
microseconds since the epoch, as the journal gives them; the times we stamp
ourselves (fetched, sent_at, observed) are seconds since the epoch.
"""

import os
import sqlite3
import urllib.parse
from pathlib import Path

from .util import die

SYSTEM_DB = Path("/var/lib/sshledger/attacks.db")
SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- One row per address seen, with its location at import time.
CREATE TABLE ips (
    ip        TEXT PRIMARY KEY,
    country   TEXT,     -- ISO 3166-1 alpha-2
    region    TEXT,
    city      TEXT,
    lat       REAL,
    lon       REAL,
    asn       INTEGER,
    as_org    TEXT,
    geo_build INTEGER   -- build time (epoch) of the DB-IP database; NULL: not located yet
);

-- What sshguard logs: attacks, blocks, unblocks, and its own starts and
-- stops (a stop flushes the temporary blocks; the blacklist stays).
CREATE TABLE events (
    id         INTEGER PRIMARY KEY,
    ts         INTEGER NOT NULL,    -- microseconds since the epoch
    kind       TEXT NOT NULL CHECK (kind IN ('attack', 'block', 'unblock', 'start', 'stop')),
    ip         TEXT,                -- NULL for start and stop
    service    TEXT,                -- attack: the service attacked (SSH)
    danger     INTEGER,             -- attack: sshguard's danger score
    block_secs INTEGER              -- block: its length; NULL: forever (blacklisted)
);
CREATE UNIQUE INDEX events_unique ON events (ts, kind, coalesce(ip, ''));
CREATE INDEX events_ip ON events (ip, ts);
CREATE INDEX events_kind_ts ON events (kind, ts);

-- The user names tried, from the sshd journal.
CREATE TABLE logins (
    id    INTEGER PRIMARY KEY,
    ts    INTEGER NOT NULL,         -- microseconds since the epoch
    ip    TEXT NOT NULL,
    user  TEXT NOT NULL,
    valid INTEGER NOT NULL,         -- 1: the account exists (root...), 0: invalid user
    UNIQUE (ts, ip, user)
);
CREATE INDEX logins_ip ON logins (ip, ts);
CREATE INDEX logins_ts ON logins (ts);

-- The last AbuseIPDB /check answer per address.
CREATE TABLE abuse_checks (
    ip             TEXT PRIMARY KEY,
    fetched        INTEGER NOT NULL,   -- seconds since the epoch
    score          INTEGER,
    total_reports  INTEGER,
    distinct_users INTEGER,
    last_reported  TEXT,               -- ISO 8601, as AbuseIPDB gives it
    whitelisted    INTEGER,
    domain         TEXT,
    isp            TEXT,
    usage_type     TEXT,
    data           TEXT NOT NULL       -- the whole answer, JSON
);

-- What was reported to AbuseIPDB. Attacks of an address up to its highest
-- last_attack are handled and never reported again.
CREATE TABLE reports (
    id           INTEGER PRIMARY KEY,
    ip           TEXT NOT NULL,
    sent_at      INTEGER,              -- seconds; NULL if imported from the old JSON state
    first_attack INTEGER,              -- microseconds
    last_attack  INTEGER NOT NULL,     -- microseconds
    attacks      INTEGER,
    status       INTEGER NOT NULL,     -- HTTP status: 200 reported, 422 rejected
    detail       TEXT,                 -- AbuseIPDB's reason for a 422
    score        INTEGER               -- confidence score AbuseIPDB answered
);
CREATE INDEX reports_ip ON reports (ip, last_attack);
CREATE INDEX reports_sent ON reports (sent_at);

-- X-RateLimit-* of the last answer of each endpoint. The quotas reset at
-- 00:00 UTC, so a value observed before that is stale.
CREATE TABLE quota (
    endpoint  TEXT PRIMARY KEY,        -- check, report
    lim       INTEGER,
    remaining INTEGER NOT NULL,
    observed  INTEGER NOT NULL         -- seconds since the epoch
);
"""


def default_path():
    """$SSHLEDGER_DB, else the unit's StateDirectory, else the system one."""
    if p := os.environ.get("SSHLEDGER_DB"):
        return Path(p)
    if d := os.environ.get("STATE_DIRECTORY"):
        return Path(d.split(":")[0]) / "attacks.db"
    return SYSTEM_DB


def writable(path):
    """Whether this process could write path (SQLite also needs its directory)."""
    parent = path.parent
    if path.exists():
        return os.access(path, os.W_OK) and os.access(parent, os.W_OK)
    return parent.is_dir() and os.access(parent, os.W_OK)


def connect(path, write=False):
    """Open the database; read-only unless write. Dies with a hint on failure."""
    path = Path(path)
    if write:
        if not writable(path):
            die(f"cannot write the database {path} (it is written by the sshledger "
                "units; run them with systemctl, or use --db with a file of your own)")
        conn = sqlite3.connect(path, timeout=60)
    else:
        if not path.exists():
            die(f"no database at {path} (install the sshledger units and let the "
                "importer run, or use --db)")
        uri = f"file:{urllib.parse.quote(str(path.resolve()))}?mode=ro"
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=60)
            conn.execute("SELECT 1 FROM sqlite_master LIMIT 1")
        except sqlite3.OperationalError as e:
            die(f"cannot read the database {path}: {e} "
                "(reading it needs the sshledger group)")
    conn.row_factory = sqlite3.Row
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version != SCHEMA_VERSION:
        # read-only, an older database (the importer has not run since the
        # upgrade) is fine: what it lacks shows as missing (has_table)
        if not write and not 1 <= version < SCHEMA_VERSION:
            die(f"{path} has schema version {version}, this version of sshledger "
                f"reads {SCHEMA_VERSION}; let the importer run first")
        if write:
            migrate(conn, version)
    return conn


# Version 2: the logins sshd accepted, counted per hour, address, user and
# key (automated logins can be thousands a day; one row each took 25 times
# the space of everything else).
SCHEMA_V2 = """
CREATE TABLE accepted (
    hour        INTEGER NOT NULL,   -- start of the hour, microseconds since the epoch
    ip          TEXT NOT NULL,
    user        TEXT NOT NULL,
    method      TEXT NOT NULL,      -- publickey, password, keyboard-interactive/pam...
    fingerprint TEXT NOT NULL,      -- publickey: SHA256:...; "" without a key
    key_type    TEXT,               -- publickey: ED25519, RSA, ED25519-CERT...
    n           INTEGER NOT NULL,   -- logins in that hour
    first       INTEGER NOT NULL,   -- first and last of them, microseconds
    last        INTEGER NOT NULL,
    PRIMARY KEY (hour, ip, user, method, fingerprint)
);
CREATE INDEX accepted_ip ON accepted (ip);
"""


def migrate(conn, version):
    if version > SCHEMA_VERSION:
        die(f"the database has schema version {version}, newer than this "
            f"sshledger ({SCHEMA_VERSION})")
    with conn:
        # one script per migration: executescript() commits before it runs
        if version == 0:
            conn.executescript("BEGIN;" + SCHEMA + SCHEMA_V2)
        elif version < 2:
            conn.executescript("BEGIN;" + SCHEMA_V2)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def has_table(conn, name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                        (name,)).fetchone() is not None


def get_meta(conn, key, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_meta(conn, key, value):
    conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) "
                 "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                 (key, str(value)))
