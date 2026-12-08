"""Offline geolocation against the DB-IP Lite databases.

https://db-ip.com/db/lite.php, CC BY 4.0, published monthly: city (with
latitude and longitude) and ASN. Read with the `maxminddb` module (Arch:
python-maxminddb, Debian: python3-maxminddb), imported only when needed.

Each address is located once and stored in the ips table; when a newer
database is downloaded, every address is located again.
"""

import datetime as dt
import gzip
import os
import shutil
import time
import urllib.request
from pathlib import Path

from .util import USER_AGENT, die, info, warn

DB_KINDS = ("city", "asn")
DB_MAX_AGE_DAYS = 30
DB_URL = "https://download.db-ip.com/free/dbip-{kind}-lite-{month}.mmdb.gz"


def default_dir():
    """$GEOIP_DB_DIR, else the unit's CacheDirectory, else ~/.local/share/dbip."""
    if d := os.environ.get("GEOIP_DB_DIR"):
        return Path(d)
    if d := os.environ.get("CACHE_DIRECTORY"):
        return Path(d.split(":")[0]) / "dbip"
    xdg = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"
    return Path(xdg) / "dbip"


def db_paths(db_dir):
    return {kind: db_dir / f"dbip-{kind}-lite.mmdb" for kind in DB_KINDS}


def update_databases(db_dir):
    """Download each database if missing or older than 30 days.

    A failed download keeps the copy there is (this month's file may not be
    published yet); with no copy at all it is an error.
    """
    db_dir.mkdir(parents=True, exist_ok=True)
    for kind, db in db_paths(db_dir).items():
        fresh = db.is_file() and db.stat().st_size > 0 and \
            time.time() - db.stat().st_mtime < DB_MAX_AGE_DAYS * 86400
        if fresh:
            continue
        url = DB_URL.format(kind=kind, month=dt.date.today().strftime("%Y-%m"))
        tmp = db.with_suffix(".mmdb.tmp")
        info(f"Downloading dbip-{kind}-lite database...")
        try:
            # db-ip.com answers 403 to the default "Python-urllib" User-Agent
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=60) as resp, \
                    gzip.GzipFile(fileobj=resp) as gz, open(tmp, "wb") as out:
                shutil.copyfileobj(gz, out)
            tmp.replace(db)
        except (OSError, EOFError) as e:
            tmp.unlink(missing_ok=True)
            if not db.is_file():
                die(f"could not download dbip-{kind}-lite: {e}")
            warn(f"download failed ({e}), using existing {db}")


def open_databases(db_dir):
    """Return (city reader, asn reader, build) or None when unavailable."""
    paths = db_paths(db_dir)
    if not all(p.is_file() for p in paths.values()):
        return None
    try:
        import maxminddb
    except ImportError:
        warn("python module 'maxminddb' not found, addresses not located "
             "(Arch: pacman -S python-maxminddb, Debian: apt install python3-maxminddb)")
        return None
    city = maxminddb.open_database(paths["city"])
    asn = maxminddb.open_database(paths["asn"])
    build = max(city.metadata().build_epoch, asn.metadata().build_epoch)
    return city, asn, build


def lookup(city_db, asn_db, ip):
    try:
        c = city_db.get(ip) or {}
        a = asn_db.get(ip) or {}
    except ValueError:  # not a valid IP address
        c, a = {}, {}
    sub = (c.get("subdivisions") or [{}])[0]
    loc = c.get("location") or {}
    return {
        "country": c.get("country", {}).get("iso_code"),
        "region": sub.get("names", {}).get("en"),
        "city": c.get("city", {}).get("names", {}).get("en"),
        "lat": loc.get("latitude"),
        "lon": loc.get("longitude"),
        "asn": a.get("autonomous_system_number"),
        "as_org": a.get("autonomous_system_organization"),
    }


def locate_pending(conn, db_dir):
    """Locate the addresses not located yet, or located with an older database.

    Returns how many were located, or None when no database is available.
    """
    opened = open_databases(db_dir)
    if opened is None:
        return None
    city_db, asn_db, build = opened
    try:
        ips = [r[0] for r in conn.execute(
            "SELECT ip FROM ips WHERE geo_build IS NULL OR geo_build < ?", (build,))]
        rows = [{**lookup(city_db, asn_db, ip), "ip": ip, "build": build} for ip in ips]
    finally:
        city_db.close()
        asn_db.close()
    with conn:
        conn.executemany(
            "UPDATE ips SET country = :country, region = :region, city = :city, "
            "lat = :lat, lon = :lon, asn = :asn, as_org = :as_org, geo_build = :build "
            "WHERE ip = :ip", rows)
    return len(rows)
