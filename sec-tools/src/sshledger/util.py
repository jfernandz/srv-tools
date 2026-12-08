"""Small helpers shared by the sshledger modules."""

import datetime as dt
import os
import sys

USER_AGENT = "srv-tools"


def die(msg):
    print(f"Error: {msg}", file=sys.stderr)
    sys.exit(1)


def warn(msg):
    print(f"Warning: {msg}", file=sys.stderr)


def info(msg):
    print(msg, file=sys.stderr)


def env_flag(name):
    return os.environ.get(name, "").strip().lower() in ("1", "yes", "true", "on")


def utc_iso(usec):
    """UTC timestamp for AbuseIPDB (and anything public)."""
    return dt.datetime.fromtimestamp(usec / 1e6, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_str(usec):
    """Local time, to the second, as the reports always printed it."""
    return dt.datetime.fromtimestamp(usec / 1e6).strftime("%Y-%m-%d %H:%M:%S")
