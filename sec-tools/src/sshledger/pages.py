"""The web pages: overview (/), attackers (/ips), one IP (/ip/<addr>),
user names tried (/users), accepted logins (/logins) and AbuseIPDB reports
(/reports). Each is one self-contained HTML document."""

import datetime as dt
import ipaddress
import re
import socket
import time
from functools import lru_cache

import sshledger

from . import keys, queries
from .db import has_table
from .geomap import world_map
from .html import (ASSETS, Flags, pill, score_band, ago, bar_chart, bucket_days, bucket_hours, country_name, esc,
                   fmt_int, heatmap, ip_url, local, score_badge, share_bar, status_badges,
                   time_cell, url)
from .textreport import blocked_now

RANGES = {"24h": None, "7d": 7, "30d": 30, "90d": 90, "1y": 365, "all": None}
DEFAULT_RANGE = "30d"
PAGE_SIZE = 100
FOREVER = 2 ** 62
HOURLY_MAX_DAYS = 3
BY_DATE_MAX_DAYS = 14  # the heatmap's rows are the days up to this, else weekdays
DATE_RE = r"\d{4}-\d{2}-\d{2}(T\d{2})?"

ATTACK_SERIES = [("Other attackers", "s1"), ("Research scanners", "s2")]


class NotFound(Exception):
    pass


class BadRequest(Exception):
    pass


@lru_cache(maxsize=4)
def asset(name):
    return (ASSETS / name).read_text()


class Window:
    """The time window of a page: a preset range (whole days up to today,
    or the last 24 hours) or the from/to of a zoom. since/until are the
    microseconds [since, until); qs the URL parameters that keep it."""

    def __init__(self, conn, preset=DEFAULT_RANGE, start=None, end=None):
        now = dt.datetime.now()
        today = now.date()
        self.preset = preset
        if preset == "24h":
            last = now.replace(minute=0, second=0, microsecond=0)
            self.first_dt, self.end_dt = last - dt.timedelta(hours=23), last + dt.timedelta(hours=1)
        elif preset == "all":
            first = queries.first_day(conn) or today
            self.first_dt = dt.datetime.combine(first, dt.time())
            self.end_dt = dt.datetime.combine(today + dt.timedelta(days=1), dt.time())
        elif preset:
            first = today - dt.timedelta(days=RANGES[preset] - 1)
            self.first_dt = dt.datetime.combine(first, dt.time())
            self.end_dt = dt.datetime.combine(today + dt.timedelta(days=1), dt.time())
        else:
            self.first_dt, self.end_dt = start, end
        self.hourly = self.end_dt - self.first_dt <= dt.timedelta(days=HOURLY_MAX_DAYS)
        self.since = int(self.first_dt.timestamp() * 1e6) if preset != "all" else 0
        self.until = int(self.end_dt.timestamp() * 1e6) if not preset else FOREVER
        self.first = self.first_dt.date()
        self.last = (self.end_dt - dt.timedelta(microseconds=1)).date()
        if preset:
            self.qs = {"range": preset} if preset != DEFAULT_RANGE else {}
        else:
            self.qs = {"from": self.param(self.first_dt), "to": self.param(self.end_dt, end=True)}

    @staticmethod
    def param(t, end=False):
        """from/to parameter of a start, or of an (exclusive) end."""
        if t.hour == 0:
            return (t.date() - dt.timedelta(days=1 if end else 0)).isoformat()
        return (t - dt.timedelta(hours=1 if end else 0)).strftime("%Y-%m-%dT%H")

    @property
    def label(self):
        if self.preset:
            return {"24h": "last 24 hours", "7d": "last 7 days", "30d": "last 30 days",
                    "90d": "last 90 days", "1y": "last year", "all": "all time"}[self.preset]
        whole_days = self.first_dt.hour == 0 and self.end_dt.hour == 0
        fmt = "%a %b %-d, %Y" if whole_days else "%a %b %-d, %Y %H:00"
        a = self.first_dt.strftime(fmt)
        if whole_days:
            b = self.last.strftime(fmt)
            return a if a == b else f"{a} – {b}"
        return f"{a} – {self.end_dt.strftime(fmt)}"


def parse_point(v, end=False):
    """A from/to parameter: a date (its whole day) or a date and hour."""
    try:
        if "T" in v:
            t = dt.datetime.strptime(v, "%Y-%m-%dT%H")
            return t + dt.timedelta(hours=1) if end else t
        t = dt.datetime.combine(dt.date.fromisoformat(v), dt.time())
        return t + dt.timedelta(days=1) if end else t
    except ValueError:
        raise BadRequest("bad date") from None


class Params:
    """Validated query parameters: anything else is a 400, never reaches SQL."""

    def __init__(self, query):
        self.q = query

    def get(self, name, pattern, default=None):
        values = self.q.get(name)
        if not values or values[-1] == "":
            return default
        v = values[-1]
        if not re.fullmatch(pattern, v):
            raise BadRequest(f"bad value for {name}")
        return v

    def window(self, conn):
        f, t = self.get("from", DATE_RE), self.get("to", DATE_RE)
        if f or t:
            start, end = parse_point(f or t), parse_point(t or f, end=True)
            if end <= start:
                start, end = parse_point(t, False), parse_point(f, end=True)
            return Window(conn, None, start, end)
        return Window(conn, self.get("range", "|".join(RANGES), DEFAULT_RANGE))

    def page(self):
        return int(self.get("page", r"[1-9]\d{0,4}", "1"))


def layout(title, active, w, body, flags, path, params=None, conn=None, nonce="", static=False):
    """The page around body. w: its Window (None: no time range); params:
    the page's other URL parameters, kept when the range changes. static:
    a snapshot saved as a file (the digest): no range controls."""
    params = {k: v for k, v in (params or {}).items() if v not in (None, "")}
    keep = w.qs if w else {}
    nav = "".join(
        f'<a href="{esc(url(href, **keep))}"'
        f'{" aria-current=page" if key == active else ""}>{name}</a>'
        for key, name, href in (("overview", "Overview", "/"), ("ips", "Attackers", "/ips"),
                                ("users", "Users", "/users"), ("logins", "Logins", "/logins"),
                                ("reports", "Reports", "/reports")))
    toolbar = ""
    if w:
        presets = '<nav class="ranges" aria-label="Time range">' + "".join(
            f'<a href="{esc(url(path, **params, range=r if r != DEFAULT_RANGE else None))}"'
            f'{" aria-current=true" if r == w.preset else ""}>{r}</a>' for r in RANGES) + "</nav>"
        hidden = "".join(f'<input type="hidden" name="{esc(k)}" value="{esc(v)}">' for k, v in params.items())
        dates = (f'<form class="dates" method="get" action="{esc(path)}">{hidden}'
                 f'<input type="date" name="from" value="{w.first.isoformat()}" aria-label="From" required>'
                 f'<span>–</span>'
                 f'<input type="date" name="to" value="{w.last.isoformat()}" aria-label="To" required>'
                 f'<button>Show</button></form>')
        zoomed = ""
        if not w.preset:
            zoomed = (f'<span class="zoomed">{esc(w.label)} '
                      f'<a href="{esc(url(path, **params))}">reset</a></span>')
        toolbar = f'<div class="toolbar">{zoomed}{presets}{dates}</div>'
        if static:
            toolbar = f'<div class="toolbar"><span class="zoomed">{esc(w.label)}</span></div>'
    updated = ""
    if conn is not None:
        last = queries.last_import(conn)
        updated = (f'<span class="updated" title="{esc(local(last, seconds=True))}">'
                   f'updated {esc(ago(last, seconds=True))}</span>') if last else ""
    if static:
        updated = f'<span class="updated">snapshot of {esc(local(time.time(), seconds=True))}</span>'
    host = esc(socket.gethostname())
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="referrer" content="no-referrer">
<title>{esc(title)} · sshledger · {host}</title>
<link rel="icon" href="data:,">
<style>{asset("styles.css")}</style>
</head>
<body>
<header class="top">
  <div class="brand"><strong>sshledger</strong> <span>{host}</span></div>
  <nav class="main">{nav}</nav>
  {updated}
</header>
<main>
{toolbar}
{body}
</main>
<footer>
  sshledger {esc(sshledger.VERSION)} ·
  IP geolocation by <a href="https://db-ip.com">DB-IP</a> (CC BY 4.0) ·
  flags from <a href="https://github.com/lipis/flag-icons">flag-icons</a> (MIT) ·
  map from <a href="https://www.naturalearthdata.com">Natural Earth</a> ·
  abuse data from <a href="https://www.abuseipdb.com">AbuseIPDB</a> ·
  times in {esc(time.strftime("%Z"))}
</footer>
<div id="tip" role="tooltip" hidden></div>
{flags.sprite()}
<script nonce="{nonce}">{asset("script.js")}</script>
</body>
</html>
"""


def card(title, body, extra="", wide=False, sub="", half=False):
    """wide: the whole row; half: two columns of the grid (the whole row
    when it has two or fewer)."""
    sub = f'<p class="sub">{sub}</p>' if sub else ""
    cls = " wide" if wide else " half" if half else ""
    return (f'<section class="card{cls}"><header><h2>{esc(title)}</h2>{extra}</header>'
            f"{sub}{body}</section>")


def stat(label, value, note=""):
    note = f'<span class="note">{note}</span>' if note else ""
    return f'<div class="stat"><span class="label">{esc(label)}</span><span class="value">{value}</span>{note}</div>'


def attacks_chart(conn, w, ip=None, zoom=None):
    """Attacks per hour, day or week of the window; or, for one ip, of its
    whole history. zoom: see bar_chart."""
    now = dt.datetime.now()
    if ip:
        per_day = queries.attacks_per_day(conn, 0, FOREVER, ip)
        if not per_day:
            return '<p class="empty">No attacks.</p>'
        buckets, per = bucket_days(per_day, min(per_day), now.date())
        buckets = [(*b[:2], (sum(b[2]),), *b[3:]) for b in buckets]
        return bar_chart(buckets, [("Attacks", "s1")], "attack", f"Attacks per {per}")
    if w.hourly:
        per_hour = queries.attacks_per_day(conn, w.since, w.until, hourly=True)
        end = min(w.end_dt, now.replace(minute=0, second=0, microsecond=0) + dt.timedelta(hours=1))
        buckets, per = bucket_hours(per_hour, w.first_dt, end)
        empty = not per_hour
    else:
        per_day = queries.attacks_per_day(conn, w.since, w.until)
        buckets, per = bucket_days(per_day, w.first, min(w.last, now.date()))
        empty = not per_day
    if empty or not buckets:
        return '<p class="empty">No attacks in this period.</p>'
    return bar_chart(buckets, ATTACK_SERIES, "attack", f"Attacks per {per}, {w.label}", zoom)


def map_card(conn, w, countries):
    body = world_map(countries, queries.places(conn, w.since, w.until),
                     lambda code: url("/ips", country=code, **w.qs))
    return card("Where from", body, wide=True,
                sub=f"Attacks by country and by the place each IP was located at, {esc(w.label)}. "
                    "Click a country for its attackers.")


def quota_block(conn):
    q = queries.quota(conn)
    today_utc = dt.datetime.now(dt.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    reset = today_utc + dt.timedelta(days=1)
    rows = []
    for ep, label in (("check", "Checks"), ("report", "Reports")):
        r = q.get(ep)
        if r is None:
            rows.append(stat(f"{label} left today", "—", "not used yet"))
            continue
        fresh = r["observed"] >= today_utc.timestamp()
        lim = r["lim"] or 1000
        if fresh:
            rows.append(stat(f"{label} left today", f'{fmt_int(r["remaining"])}<small> / {fmt_int(lim)}</small>',
                             f'as of {esc(ago(r["observed"], seconds=True))}'))
        else:
            rows.append(stat(f"{label} left today", f"{fmt_int(lim)}<small> / {fmt_int(lim)}</small>",
                             "none used since the reset"))
    resets = reset.astimezone().strftime("%H:%M")
    return (f'<div class="stats">{"".join(rows)}</div>'
            f'<p class="sub">Both quotas reset at 00:00 UTC ({esc(resets)} here).</p>')


# --- / -------------------------------------------------------------------

def when_card(conn, w):
    """Attacks per hour of each weekday; for a short window, of each of its
    days instead (a weekday grid of 24 hours would show two half rows)."""
    if w.last - w.first < dt.timedelta(days=BY_DATE_MAX_DAYS):
        # the hours still to come today are out of range too, not zeros
        next_hour = dt.datetime.now().replace(minute=0, second=0, microsecond=0) + dt.timedelta(hours=1)
        days = [w.first + dt.timedelta(days=i) for i in range((w.last - w.first).days + 1)]
        grid = heatmap(queries.attacks_by_hour(conn, w.since, w.until, by_date=True),
                       days=days, start=w.first_dt, end=min(w.end_dt, next_hour))
        sub = "Attacks by day and hour (local time)"
    else:
        grid = heatmap(queries.attacks_by_hour(conn, w.since, w.until))
        sub = "Attacks by weekday and hour (local time)"
    return card("When", grid, wide=True, sub=sub)


def overview(conn, params, nonce, static=False):
    w = params.window(conn)
    flags = Flags()
    k = queries.overview(conn, w.since, w.until)
    rq = (lambda **kw: url("/ips", **w.qs, **kw))

    stats = "".join([
        stat("Attacks", fmt_int(k["attacks"])),
        stat("Attacking IPs", fmt_int(k["ips"]), f'{fmt_int(k["new_ips"])} new'),
        stat("Countries", fmt_int(k["countries"])),
        stat("Research scanners", f'<a href="{esc(rq(scanner="only"))}">{fmt_int(k["scanners"])}</a>',
             "whitelisted by AbuseIPDB"),
        stat("Login attempts", fmt_int(k["logins"]), "invalid users and failed logins"),
        stat("Blocked now", f'<a href="{esc(url("/ips", blocks="now", range="all"))}">'
                            f'{fmt_int(k["blocked_now"])}</a>'),
        stat("Reported", f'<a href="{esc(url("/reports", **w.qs))}">'
                         f'{fmt_int(k["reported"])}</a>', "to AbuseIPDB"),
    ])
    parts = [f'<div class="stats hero">{stats}</div>']
    all_countries = queries.top_countries(conn, w.since, w.until)
    parts.append(map_card(conn, w, all_countries))

    parts.append(card("Attacks", attacks_chart(conn, w, zoom=None if static else "/"), wide=True,
                      sub=f"sshguard attacks, {esc(w.label)}"))
    parts.append(when_card(conn, w))

    total = k["attacks"]
    rows = []
    for r in all_countries[:15]:
        rows.append(f'<tr><td>{flags.country(r["country"], rq(country=r["country"] or "XX"))}</td>'
                    f'<td class="n">{fmt_int(r["ips"])}</td><td class="n">{fmt_int(r["attacks"])}</td>'
                    f'<td class="bar">{share_bar(r["attacks"], total)}</td></tr>')
    parts.append(card("Top countries", table(["Country", "IPs", "Attacks", ""], rows),
                      f'<a class="more" href="{esc(url("/countries", **w.qs))}">all</a>'))

    rows = []
    for r in queries.top_asns(conn, w.since, w.until, 15):
        name = f'AS{r["asn"]} {r["org"] or ""}'.strip() if r["asn"] else "Unknown"
        rows.append(f'<tr><td><span class="country">{flags(r["country"])}'
                    f'<a href="{esc(rq(asn=r["asn"] or 0))}">{esc(name)}</a></span></td>'
                    f'<td class="n">{fmt_int(r["ips"])}</td><td class="n">{fmt_int(r["attacks"])}</td>'
                    f'<td class="n opt">{fmt_int(r["scanners"]) if r["scanners"] else ""}</td></tr>')
    parts.append(card("Top networks (ASN)", table(["Network", "IPs", "Attacks", "Scanners"], rows,
                                                  opt={3})))

    rows = []
    logins = queries.login_users(conn)
    for r in queries.top_users(conn, w.since, w.until, 15):
        rows.append(f'<tr><td>{user_cell(r["user"], r["valid"], w.qs, logins)}</td><td class="n">{attempts_cell(r)}</td>'
                    f'<td class="n">{fmt_int(r["ips"])}</td></tr>')
    parts.append(card("User names tried", table(["User", "Attempts", "IPs"], rows),
                      f'<a class="more" href="{esc(url("/users", **w.qs))}">all</a>',
                      sub="From the sshd log: invalid users and failed logins of existing accounts"))

    rows = []
    for r in queries.scanners(conn, w.since, w.until):
        rows.append(f'<tr><td><a href="{esc(rq(scanner=r["name"]))}">{esc(r["name"])}</a></td>'
                    f'<td class="n">{fmt_int(r["ips"])}</td><td class="n">{fmt_int(r["attacks"])}</td></tr>')
    parts.append(card("Research scanners", table(["Scanner", "IPs", "Attacks"], rows),
                      f'<a class="more" href="{esc(rq(scanner="only"))}">IPs</a>',
                      sub="Whitelisted by AbuseIPDB: never reported"))

    blocked = blocked_now(conn)
    recent, _ = queries.attackers(conn, w.since, w.until, limit=15)
    parts.append(card("AbuseIPDB quota", quota_block(conn), half=True))
    parts.append(card("Latest attackers", attackers_table(recent, flags, blocked, rq), wide=True,
                      extra=f'<a class="more" href="{esc(rq())}">all</a>'))

    body = f'<div class="grid">{"".join(parts)}</div>'
    return layout("Overview", "overview", w, body, flags, "/", conn=conn, nonce=nonce, static=static)


def table(headers, rows, opt=(), cls="", titles=None):
    if not rows:
        return '<p class="empty">Nothing in this period.</p>'
    titles = titles or {}
    head = "".join(f'<th{" class=opt" if i in opt else ""}'
                   f'{f" title={chr(34)}{esc(titles[i])}{chr(34)}" if i in titles else ""}>{esc(h)}</th>'
                   for i, h in enumerate(headers))
    return (f'<div class="scroll"><table class="{cls}"><thead><tr>{head}</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>')


def attackers_table(rows, flags, blocked, link):
    """link(**filter) -> the /ips URL with that filter added: the pills link there."""
    out = []
    for r in rows:
        org = f'AS{r["asn"]} {r["as_org"] or ""}'.strip() if r["asn"] else ""
        scanner = (r["domain"] or r["isp"] or "unknown") if r["whitelisted"] else None
        place = ", ".join(x for x in (r["city"], country_name(r["country"])) if x)
        out.append(
            f'<tr><td><a class="ip" href="{esc(ip_url(r["ip"]))}">{esc(r["ip"])}</a></td>'
            f'<td><span class="country" title="{esc(place)}">{flags(r["country"])}'
            f'<span class="opt">{esc(r["city"] or "")}</span></span></td>'
            f'<td class="opt org">{esc(org)}</td>'
            f'<td class="n">{fmt_int(r["n"])}</td>'
            f'<td class="n opt">{fmt_int(r["logins"]) if r["logins"] else ""}</td>'
            f'<td class="n">{blocks_cell(r["blocks"], r["blacklisted"], link)}</td>'
            f'<td class="t">{time_cell(r["last"])}</td>'
            f'<td class="badges">{score_badge(*abuse_args(r), href=link(score=score_band(r["score"])))} '
            f'{status_badges(r["ip"] in blocked, scanner, link)}</td></tr>')
    return table(["IP", "Where", "Network", "Attacks", "Login tries", "Blocked", "Last attack", "Status"],
                 out, opt={2, 4}, titles={
                     4: "Failed logins and invalid users sshd logged: attempts, none got in",
                     5: "How many times sshguard blocked it (whole history); forever: blacklisted",
                     7: "AbuseIPDB score, blocked right now, research scanner"})


def abuse_args(c):
    return c["score"], c["total_reports"], c["distinct_users"], c["last_reported"], c["whitelisted"]


def user_cell(user, valid, keep, logins=None):
    """A user name tried, linking to the attackers that tried it. logins:
    {user: accepted logins ever}: an account in use gets a "logs in" pill
    (to the Logins page) instead of "exists"."""
    n = (logins or {}).get(user)
    if n:
        mark = " " + pill('<i class="dot"></i>logs in', url("/logins", **keep),
                          f'class="badge ok" title="an account in use: {n:,} accepted logins"')
    elif valid:
        mark = ' <span class="badge warn" title="an account that exists here"><i class="dot"></i>exists</span>'
    else:
        mark = ""
    if not user:
        return f'<code class="muted">(empty)</code>{mark}'
    return (f'<a href="{esc(url("/ips", user=user, **keep))}" title="the attackers that tried it">'
            f'<code>{esc(user)}</code></a>{mark}')


def attempts_cell(r):
    """Attempts, with those from addresses that also logged in apart."""
    own = r["own"] or 0
    if not own:
        return fmt_int(r["n"])
    return (f'{fmt_int(r["n"])} <span class="muted" title="from this host or from addresses that also logged in: '
            f'likely your own mistakes, e.g. a key tried before the right one">({fmt_int(own)} own)</span>')


def blocks_cell(n, forever, link=None):
    def a(text, key, title, cls=""):
        cls = f' class="{cls}"' if cls else ""
        if link:
            return f'<a{cls} href="{esc(link(blocks=key))}" title="{title}">{text}</a>'
        return f'<span{cls} title="{title}">{text}</span>'
    if forever:
        return a("forever", "forever", "blacklisted by sshguard: blocked for good")
    if not n:
        return a("never", "never", "never blocked by sshguard", "muted")
    return a(f"{fmt_int(n)}×", "ever", f"blocked {n} times by sshguard")



# --- /countries ----------------------------------------------------------

def countries(conn, params, nonce):
    w = params.window(conn)
    flags = Flags()
    rows_ = queries.top_countries(conn, w.since, w.until)
    total = sum(r["attacks"] for r in rows_)
    rows = [f'<tr><td>{flags.country(r["country"], url("/ips", country=r["country"] or "XX", **w.qs))}</td>'
            f'<td class="n">{fmt_int(r["ips"])}</td><td class="n">{fmt_int(r["attacks"])}</td>'
            f'<td class="bar">{share_bar(r["attacks"], total)}</td></tr>' for r in rows_]
    body = (f'<div class="grid">{map_card(conn, w, rows_)}</div>'
            + card(f"Countries ({len(rows_)})", table(["Country", "IPs", "Attacks", ""], rows), wide=True,
                   sub=esc(w.label)))
    return layout("Countries", "overview", w, body, flags, "/countries", conn=conn, nonce=nonce)


# --- /ips ----------------------------------------------------------------

BLOCKS = {"": "Any", "now": "Blocked now", "ever": "Ever blocked", "forever": "Blacklisted (forever)",
          "never": "Never blocked"}
SCORES = {"": "Any", "high": "High (75–100)", "medium": "Medium (25–74)", "low": "Low (1–24)",
          "zero": "0", "unchecked": "Not checked"}
SCANNERS = {"": "Include", "no": "Exclude", "only": "Only"}
SORTS = {"last": "Last attack", "first": "First attack", "attacks": "Attacks",
         "score": "Score", "logins": "Login tries", "blocks": "Blocks"}
# the single "kind" filter of the first 0.4 builds
OLD_KINDS = {"scanner": ("scanner", "only"), "attacker": ("scanner", "no"), "blocked": ("blocks", "now"),
             "neverblocked": ("blocks", "never"), "unchecked": ("score", "unchecked")}
SCANNER_RE = r"[\w .,&()'/+-]{1,120}"
USER_RE = r"[^\x00-\x1f\x7f]{1,100}"


def ips(conn, params, nonce):
    w = params.window(conn)
    country = params.get("country", r"[A-Z]{2}")
    asn_s = params.get("asn", r"\d{1,10}")
    asn = int(asn_s) if asn_s is not None else None
    f = {"blocks": params.get("blocks", "|".join(k for k in BLOCKS if k)),
         "score": params.get("score", "|".join(k for k in SCORES if k)),
         "scanner": params.get("scanner", SCANNER_RE)}
    f["user"] = params.get("user", USER_RE)
    old = params.get("kind", "|".join(OLD_KINDS))
    if old:
        f[OLD_KINDS[old][0]] = OLD_KINDS[old][1]
    prefix = params.get("q", r"[0-9A-Fa-f:.]{1,45}")
    sort = params.get("sort", "|".join(SORTS), "last")
    page = params.page()
    flags = Flags()
    blocked = blocked_now(conn)
    rows, total = queries.attackers(conn, w.since, w.until, country, asn, prefix, sort,
                                    PAGE_SIZE, (page - 1) * PAGE_SIZE, blocked, **f)
    keep = {"country": country, "asn": asn_s, **f, "q": prefix,
            "sort": sort if sort != "last" else None, **w.qs}

    def link(**kw):
        return url("/ips", **{**keep, **kw})

    def opts(choices, current):
        return "".join(f'<option value="{esc(v)}"{" selected" if v == (current or "") else ""}>{esc(t)}</option>'
                       for v, t in choices.items())
    scanners = dict(SCANNERS)
    if f["scanner"] and f["scanner"] not in scanners:
        scanners[f["scanner"]] = f"Only {f['scanner']}"
    hidden = "".join(f'<input type="hidden" name="{n}" value="{esc(v)}">'
                     for n, v in (*w.qs.items(), ("country", country), ("asn", asn_s)) if v)
    filters = (f'<form class="filters" method="get" action="/ips">{hidden}'
               f'<label>Blocked <select name="blocks">{opts(BLOCKS, f["blocks"])}</select></label>'
               f'<label>Score <select name="score">{opts(SCORES, f["score"])}</select></label>'
               f'<label>Research scanners <select name="scanner">{opts(scanners, f["scanner"])}</select></label>'
               f'<label>User tried <input name="user" value="{esc(f["user"] or "")}" size="12" '
               f'autocomplete="off" autocapitalize="off" spellcheck="false" maxlength="100" '
               f'title="the exact user name"></label>'
               f'<label>IP starts with <input name="q" value="{esc(prefix or "")}" size="14" '
               f'inputmode="text" autocomplete="off" pattern="[0-9A-Fa-f:.]{{1,45}}"></label>'
               f'<label>Sort by <select name="sort">{opts(SORTS, sort)}</select></label>'
               f'<button>Apply</button></form>')
    chips = []
    if country:
        chips.append((flags.country(country), "country"))
    if asn is not None:
        org = conn.execute("SELECT max(as_org) FROM ips WHERE coalesce(asn, 0) = ?", (asn,)).fetchone()[0]
        chips.append((esc(f"AS{asn} {org or ''}".strip() if asn else "Unknown network"), "asn"))
    if f["blocks"]:
        chips.append((esc(BLOCKS[f["blocks"]]), "blocks"))
    if f["score"]:
        chips.append((esc(f"Score: {SCORES[f['score']]}"), "score"))
    if f["scanner"]:
        chips.append((esc(f"Scanners: {scanners[f['scanner']]}"), "scanner"))
    if f["user"]:
        chips.append((f'tried user <code>{esc(f["user"])}</code>', "user"))
    if prefix:
        chips.append((f"IP {esc(prefix)}…", "q"))
    chips_html = "".join(f'<span class="chip">{text} <a href="{esc(link(**{key: None}))}" '
                         f'aria-label="remove this filter">×</a></span>' for text, key in chips)
    if len(chips) > 1:
        chips_html += (f'<a class="clearall" href="{esc(url("/ips", **w.qs, sort=keep["sort"]))}">'
                       f'clear all</a>')

    pages = (total + PAGE_SIZE - 1) // PAGE_SIZE
    pager = ""
    if pages > 1:
        prev = f'<a href="{esc(url("/ips", **keep, page=page - 1))}">← previous</a>' if page > 1 else ""
        nxt = f'<a href="{esc(url("/ips", **keep, page=page + 1))}">next →</a>' if page < pages else ""
        pager = f'<nav class="pager">{prev}<span>page {page} of {pages}</span>{nxt}</nav>'
    body = card(f"Attackers ({fmt_int(total)})",
                f'{filters}<div class="chips">{chips_html}</div>'
                f"{attackers_table(rows, flags, blocked, link)}{pager}", wide=True,
                sub=f"IPs that attacked in the {esc(w.label)}")
    return layout("Attackers", "ips", w, body, flags, "/ips",
                  {k: v for k, v in keep.items() if k not in ("range", "from", "to")}, conn=conn, nonce=nonce)


# --- /ip/<addr> ----------------------------------------------------------

def ip_page(conn, raw, nonce):
    try:
        ip = str(ipaddress.ip_address(raw))
    except ValueError:
        raise NotFound() from None
    d = queries.ip_detail(conn, ip)
    if d is None:
        raise NotFound()
    flags = Flags()
    g, c, cd = d["geo"], d["check"], d["check_data"]
    attacks = [e for e in d["events"] if e["kind"] == "attack"]
    blocks = [e for e in d["events"] if e["kind"] == "block"]
    is_blocked = ip in blocked_now(conn)
    scanner = (c["domain"] or c["isp"] or "unknown") if c and c["whitelisted"] else None

    place = ", ".join(x for x in (g["city"], g["region"]) if x)
    org = f'AS{g["asn"]} {g["as_org"] or ""}'.strip() if g["asn"] else "Unknown network"
    head = (f'<div class="iphead">{flags(g["country"], big=True)}<div><h1>{esc(ip)}</h1>'
            f'<p>{esc(country_name(g["country"]))}{" · " + esc(place) if place else ""} · '
            f'<a href="{esc(url("/ips", asn=g["asn"] or 0, range="all"))}">{esc(org)}</a></p>'
            f'<p>{score_badge(*(abuse_args(c) if c else (None,)))} {status_badges(is_blocked, scanner)}</p></div></div>')

    summary = '<div class="stats">' + "".join([
        stat("Attacks", fmt_int(len(attacks))),
        stat("First attack", time_cell(attacks[-1]["ts"]) if attacks else "—"),
        stat("Last attack", time_cell(attacks[0]["ts"]) if attacks else "—"),
        stat("Blocks", fmt_int(len(blocks)),
             "blacklisted" if any(b["block_secs"] is None for b in blocks) else ""),
        stat("Login attempts", fmt_int(sum(u["n"] for u in d["users"]))),
    ]) + "</div>"

    parts = []
    if d["accepted"]:
        rows = [f'<tr><td><code>{esc(a["user"])}</code></td><td>{key_cell(a)}</td>'
                f'<td class="n">{fmt_int(a["n"])}</td><td class="t opt">{time_cell(a["first"])}</td>'
                f'<td class="t">{time_cell(a["last"])}</td></tr>' for a in d["accepted"]]
        warning = (" It also attacked: check that these logins were yours."
                   if attacks else "")
        parts.append(card("Logged in", table(["User", "Key", "Logins", "First", "Last"], rows, opt={3}),
                          wide=True, sub="Logins sshd accepted from this address." + warning))
    parts.append(card("sshguard", summary, wide=True))
    if attacks:
        parts.append(card("Attacks", attacks_chart(conn, None, ip=ip), wide=True))

    if c:
        fields = [
            ("Confidence score", score_badge(*abuse_args(c))),
            ("Reports", f'{fmt_int(c["total_reports"])} from {fmt_int(c["distinct_users"])} users'),
            ("Last reported", esc((c["last_reported"] or "never")[:19].replace("T", " "))),
            ("Whitelisted", f"yes, research scanner: {esc(scanner)}" if scanner else "no"),
            ("ISP", esc(cd.get("isp") or "—")),
            ("Usage type", esc(cd.get("usageType") or "—")),
            ("Domain", esc(cd.get("domain") or "—")),
            ("Tor exit node", "yes" if cd.get("isTor") else "no"),
            ("Checked", time_cell(c["fetched"], seconds=True)),
        ]
        dl = "".join(f"<dt>{esc(k)}</dt><dd>{v}</dd>" for k, v in fields)
        abuse = f'<dl class="facts">{dl}</dl>'
    else:
        abuse = '<p class="empty">Not checked yet.</p>'
    parts.append(card("AbuseIPDB", abuse,
                      f'<a class="more" href="https://www.abuseipdb.com/check/{esc(ip)}">abuseipdb.com</a>'))

    rows = []
    for r in d["reports"]:
        status = ("reported" if r["status"] == 200 else f'rejected: {esc(r["detail"] or "")}')
        when = time_cell(r["sent_at"], seconds=True) if r["sent_at"] else '<span class="muted">before 0.3</span>'
        rows.append(f'<tr><td class="t">{when}</td><td class="n">{fmt_int(r["attacks"]) if r["attacks"] else "—"}</td>'
                    f'<td class="t">{time_cell(r["last_attack"])}</td><td>{status}</td></tr>')
    parts.append(card("Reported to AbuseIPDB", table(["Sent", "Attacks", "Up to", "Result"], rows)))

    rows = []
    logins = queries.login_users(conn)
    for u in d["users"]:
        rows.append(f'<tr><td>{user_cell(u["user"], u["valid"], {"range": "all"}, logins)}</td>'
                    f'<td class="n">{fmt_int(u["n"])}</td><td class="t">{time_cell(u["last"])}</td></tr>')
    parts.append(card("User names tried", table(["User", "Attempts", "Last"], rows)))

    rows = []
    shown = d["events"][:300]
    for e in shown:
        if e["kind"] == "attack":
            what = f'attack on {esc(e["service"] or "?")}, danger {esc(e["danger"])}'
        elif e["kind"] == "block":
            what = ("<strong>blocked forever</strong> (blacklist)" if e["block_secs"] is None
                    else f'<strong>blocked</strong> for {fmt_int(e["block_secs"])} s')
        else:
            what = "unblocked"
        rows.append(f'<tr><td class="t">{esc(local(e["ts"], with_seconds=True))}</td><td>{what}</td></tr>')
    more = (f'<p class="sub">The latest {len(shown)} of {fmt_int(len(d["events"]))} events.</p>'
            if len(d["events"]) > len(shown) else "")
    parts.append(card("sshguard log", table(["Time", "Event"], rows) + more, wide=True))

    body = head + f'<div class="grid">{"".join(parts)}</div>'
    return layout(ip, "ips", None, body, flags, "/ip", conn=conn, nonce=nonce)


# --- /users ------------------------------------------------------------

def users(conn, params, nonce):
    w = params.window(conn)
    q = params.get("q", r"[^\x00-\x1f\x7f]{1,64}")
    valid = params.get("valid", "1")
    page = params.page()
    rows_, total = queries.users(conn, w.since, w.until, q, valid, PAGE_SIZE, (page - 1) * PAGE_SIZE)
    keep = {"q": q, "valid": valid, **w.qs}
    logins = queries.login_users(conn)
    rows = [f'<tr><td>{user_cell(r["user"], r["valid"], w.qs, logins)}</td><td class="n">{attempts_cell(r)}</td>'
            f'<td class="n">{fmt_int(r["ips"])}</td><td class="t opt">{time_cell(r["first"])}</td>'
            f'<td class="t">{time_cell(r["last"])}</td></tr>' for r in rows_]
    hidden = "".join(f'<input type="hidden" name="{k}" value="{esc(v)}">' for k, v in w.qs.items())
    form = (f'<form class="filters" method="get" action="/users">{hidden}'
            f'<label>Name contains <input name="q" value="{esc(q or "")}" size="16" autocomplete="off" '
            f'autocapitalize="off" spellcheck="false" maxlength="64"></label>'
            f'<label><input type="checkbox" name="valid" value="1"{" checked" if valid else ""}> '
            f'only accounts that exist here</label><button>Apply</button></form>')
    pages = (total + PAGE_SIZE - 1) // PAGE_SIZE
    pager = ""
    if pages > 1:
        prev = f'<a href="{esc(url("/users", **keep, page=page - 1))}">← previous</a>' if page > 1 else ""
        nxt = f'<a href="{esc(url("/users", **keep, page=page + 1))}">next →</a>' if page < pages else ""
        pager = f'<nav class="pager">{prev}<span>page {page} of {pages}</span>{nxt}</nav>'
    body = card(f"User names tried ({fmt_int(total)})",
                form + table(["User", "Attempts", "IPs", "First", "Last"], rows, opt={3}) + pager, wide=True,
                sub=f"Failed logins and invalid users in the sshd log, {esc(w.label)}; none got in. "
                    "Click a name for the attackers that tried it.")
    return layout("Users", "users", w, body, Flags(), "/users",
                  {"q": q, "valid": valid}, conn=conn, nonce=nonce)


# --- /logins ------------------------------------------------------------

def key_cell(r):
    """The key a login used: its name (from the keys file) and its type and
    fingerprint, shortened; without a key, the method."""
    if not r["fingerprint"]:
        return f'<span class="muted">{esc(r["method"])}</span>'
    fp = r["fingerprint"]
    short = fp[:15] + "…" if len(fp) > 16 else fp
    names = keys.names()
    code = (f'<code class="fp" title="{esc(r["method"])} {esc(r["key_type"] or "")} {esc(fp)}">'
            f'{esc(r["key_type"] or "")} {esc(short)}</code>')
    if name := names.get(fp):
        return f'<span class="keyname">{esc(name)}</span> {code}'
    if names:
        return (f'{code} <span class="badge warn" title="not in {esc(keys.path())}">'
                f'<i class="dot"></i>unnamed</span>')
    return code


def new_badge(first, w, what):
    if w.preset == "all" or first is None or first < w.since:
        return ""
    return (f' <span class="badge warn" title="first login with this {what} ever: '
            f'{esc(local(first))}"><i class="dot"></i>new</span>')


def logins(conn, params, nonce):
    w = params.window(conn)
    flags = Flags()
    if not has_table(conn, "accepted"):
        body = card("Logins", '<p class="empty">No logins imported yet: the importer adds them '
                              "on its next run.</p>", wide=True)
        return layout("Logins", "logins", w, body, flags, "/logins", conn=conn, nonce=nonce)
    k = queries.accepted_totals(conn, w.since, w.until)
    stats = "".join([
        stat("Logins", fmt_int(k["logins"]), "accepted by sshd"),
        stat("Keys", fmt_int(k["keys"]), f'{fmt_int(k["new_keys"])} new' if w.preset != "all" else ""),
        stat("Origins", fmt_int(k["ips"]), f'{fmt_int(k["new_ips"])} new' if w.preset != "all" else ""),
        stat("Users", fmt_int(k["users"])),
    ])
    parts = [f'<div class="stats hero">{stats}</div>']

    now = dt.datetime.now()
    if w.hourly:
        per = queries.accepted_per_day(conn, w.since, w.until, hourly=True)
        end = min(w.end_dt, now.replace(minute=0, second=0, microsecond=0) + dt.timedelta(hours=1))
        buckets, unit = bucket_hours(per, w.first_dt, end)
    else:
        per = queries.accepted_per_day(conn, w.since, w.until)
        buckets, unit = bucket_days(per, w.first, min(w.last, now.date()))
    chart = (bar_chart(buckets, [("Logins", "s1")], "login", f"Logins per {unit}, {w.label}", "/logins")
             if per and buckets else '<p class="empty">No logins in this period.</p>')
    parts.append(card("Logins", chart, wide=True, sub=f"Logins sshd accepted, {esc(w.label)}"))

    rows = [f'<tr><td><code>{esc(r["user"])}</code></td><td>{key_cell(r)}{new_badge(r["first"], w, "key")}</td>'
            f'<td class="n">{fmt_int(r["n"])}</td><td class="n">{fmt_int(r["ips"])}</td>'
            f'<td class="t opt">{time_cell(r["first"])}</td><td class="t">{time_cell(r["last"])}</td></tr>'
            for r in queries.accepted_keys(conn, w.since, w.until)]
    parts.append(card("Keys", table(["User", "Key", "Logins", "Origins", "First ever", "Last"], rows, opt={4}),
                      wide=True, sub=f"Per user and key; new: its first login ever is in this period. "
                          f"Names come from {esc(keys.path())}."))

    rows = []
    for r in queries.accepted_origins(conn, w.since, w.until):
        org = f'AS{r["asn"]} {r["as_org"] or ""}'.strip() if r["asn"] else ""
        place = ", ".join(x for x in (r["city"], country_name(r["country"])) if x)
        warn = (' <span class="badge crit" title="this address also attacked: sshguard logged '
                'attacks from it"><i class="dot"></i>also attacked</span>' if r["attacker"] else "")
        rows.append(
            f'<tr><td><a class="ip" href="{esc(ip_url(r["ip"]))}">{esc(r["ip"])}</a>'
            f'{new_badge(r["first"], w, "address")}{warn}</td>'
            f'<td><span class="country" title="{esc(place)}">{flags(r["country"])}'
            f'<span class="opt">{esc(r["city"] or "")}</span></span></td>'
            f'<td class="opt org">{esc(org)}</td><td class="n">{fmt_int(r["n"])}</td>'
            f'<td><code>{esc((r["users"] or "").replace(",", ", "))}</code></td>'
            f'<td class="n opt">{fmt_int(r["keys"])}</td>'
            f'<td class="t opt">{time_cell(r["first"])}</td><td class="t">{time_cell(r["last"])}</td></tr>')
    parts.append(card("Origins", table(["IP", "Where", "Network", "Logins", "Users", "Keys", "First ever", "Last"],
                                       rows, opt={2, 5, 6}),
                      wide=True, sub="Per address; new: its first login ever is in this period."))

    rows = []
    for r in queries.accepted_recent(conn, w.since, w.until):
        when = esc(local(r["last"], with_seconds=True))
        if r["n"] > 1:  # same hour: the second time without its date
            when = (f'{esc(local(r["first"], with_seconds=True))} – '
                    f'{esc(local(r["last"], with_seconds=True)[-8:])}')
        rows.append(
            f'<tr><td class="t">{when}</td><td class="n">{fmt_int(r["n"])}</td><td><code>{esc(r["user"])}</code></td>'
            f'<td>{key_cell(r)}</td><td><a class="ip" href="{esc(ip_url(r["ip"]))}">{esc(r["ip"])}</a></td>'
            f'<td><span class="country">{flags(r["country"])}<span class="opt">{esc(r["city"] or "")}</span></span></td></tr>')
    parts.append(card("Latest logins", table(["Time", "Logins", "User", "Key", "IP", "Where"], rows), wide=True,
                      sub="Counted per hour, address and key: first and last login of each hour."))

    body = f'<div class="grid">{"".join(parts)}</div>'
    return layout("Logins", "logins", w, body, flags, "/logins", conn=conn, nonce=nonce)


# --- /reports ------------------------------------------------------------

def reports(conn, params, nonce):
    w = params.window(conn)
    page = params.page()
    flags = Flags()
    tot = queries.report_totals(conn, w.since, w.until)
    stats = '<div class="stats">' + "".join([
        stat("Reported", fmt_int(tot["reported"])),
        stat("Rejected", fmt_int(tot["rejected"]), "by AbuseIPDB, e.g. within 15 min"),
        stat("IPs", fmt_int(tot["ips"])),
    ]) + "</div>"
    parts = [card("Reports", stats, wide=True, sub=f"Sent to AbuseIPDB, {esc(w.label)}")]

    per = queries.reports_per_day(conn, w.since, w.until, hourly=w.hourly)
    if per:
        now = dt.datetime.now()
        if w.hourly:
            end = min(w.end_dt, now.replace(minute=0, second=0, microsecond=0) + dt.timedelta(hours=1))
            buckets, unit = bucket_hours(per, w.first_dt, end)
        else:
            buckets, unit = bucket_days(per, w.first, min(w.last, now.date()))
        parts.append(card("Reports sent", bar_chart(buckets, [("Reported", "s1"), ("Rejected", "s2")],
                                                    "report", f"Reports per {unit}", zoom="/reports"),
                          wide=True))

    rows_, total = queries.reports(conn, w.since, w.until, PAGE_SIZE, (page - 1) * PAGE_SIZE)
    rows = []
    for r in rows_:
        result = ("reported" if r["status"] == 200 else f'rejected: {esc(r["detail"] or "")}')
        score = f' {score_badge(r["score"])}' if r["score"] is not None else ""
        rows.append(f'<tr><td class="t">{time_cell(r["sent_at"], seconds=True)}</td>'
                    f'<td><span class="country">{flags(r["country"])}'
                    f'<a class="ip" href="{esc(ip_url(r["ip"]))}">{esc(r["ip"])}</a></span></td>'
                    f'<td class="n">{fmt_int(r["attacks"])}</td>'
                    f'<td class="t opt">{time_cell(r["first_attack"])} – {time_cell(r["last_attack"])}</td>'
                    f'<td>{result}{score}</td></tr>')
    pages = (total + PAGE_SIZE - 1) // PAGE_SIZE
    pager = ""
    keep = dict(w.qs)
    if pages > 1:
        prev = f'<a href="{esc(url("/reports", **keep, page=page - 1))}">← newer</a>' if page > 1 else ""
        nxt = f'<a href="{esc(url("/reports", **keep, page=page + 1))}">older →</a>' if page < pages else ""
        pager = f'<nav class="pager">{prev}<span>page {page} of {pages}</span>{nxt}</nav>'
    parts.append(card(f"History ({fmt_int(total)})",
                      table(["Sent", "IP", "Attacks", "Attacks between", "Result"], rows, opt={3}) + pager,
                      wide=True, sub="Score: what AbuseIPDB answered right after the report"))
    parts.append(card("AbuseIPDB quota", quota_block(conn), wide=True))
    body = f'<div class="grid">{"".join(parts)}</div>'
    return layout("Reports", "reports", w, body, flags, "/reports", conn=conn, nonce=nonce)


def not_found(nonce, what="Not found"):
    body = card(what, '<p>Nothing here. <a href="/">Back to the overview</a>.</p>', wide=True)
    return layout(what, None, None, body, Flags(), "/", nonce=nonce)


def error_page(nonce, what):
    body = card("Error", f"<p>{esc(what)}</p>", wide=True)
    return layout("Error", None, None, body, Flags(), "/", nonce=nonce)

