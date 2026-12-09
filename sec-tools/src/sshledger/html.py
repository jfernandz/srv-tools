"""HTML building blocks of the web pages: escaping, formats, flags, charts.

Everything that comes from the database is attacker-controlled at some
point (user names tried, AS names, scanner domains...), so every value
goes through esc() and the browser script only ever uses textContent.

The charts are plain HTML and CSS (no SVG text), so their labels keep their
size on a phone; the page's script only adds the tooltips. Every chart has
a table view.
"""

import datetime as dt
import html
import json
import math
import time
import urllib.parse
from functools import lru_cache
from pathlib import Path

ASSETS = Path(__file__).resolve().parent / "assets"


def esc(value):
    return html.escape("" if value is None else str(value), quote=True)


def fmt_int(n):
    return f"{n or 0:,}"


def compact(n):
    if n >= 10000:
        return f"{n / 1000:.0f}K"
    return f"{n:,}"


def local(us_or_s, seconds=False, with_seconds=False):
    if us_or_s is None:
        return "—"
    t = us_or_s if seconds else us_or_s / 1e6
    return dt.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M" + (":%S" if with_seconds else ""))


def ago(us_or_s, seconds=False, now=None):
    if us_or_s is None:
        return "never"
    t = us_or_s if seconds else us_or_s / 1e6
    d = (now or time.time()) - t
    if d < 90:
        return "just now"
    for unit, secs in (("day", 86400), ("hour", 3600), ("min", 60)):
        if d >= secs * (1.5 if unit != "min" else 1):
            n = round(d / secs)
            return f"{n} {unit}{'s' if n != 1 and unit != 'min' else ''} ago"
    return "just now"


def time_cell(us_or_s, seconds=False):
    """A time with the relative one as its tooltip."""
    if us_or_s is None:
        return "—"
    return f'<time title="{esc(ago(us_or_s, seconds))}">{esc(local(us_or_s, seconds))}</time>'


def url(path, **params):
    q = urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
    return f"{path}?{q}" if q else path


def ip_url(ip, **params):
    return url("/ip/" + urllib.parse.quote(ip, safe=""), **params)


def json_script(data, element_id):
    text = json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")
    return f'<script type="application/json" id="{esc(element_id)}">{text}</script>'


# --- flags ---------------------------------------------------------------

@lru_cache(maxsize=1)
def flag_data():
    try:
        return json.loads((ASSETS / "flags.json").read_text())["flags"]
    except (OSError, ValueError, KeyError):
        return {}


def country_name(code):
    if not code:
        return "Unknown"
    f = flag_data().get(code.lower())
    return f["name"] if f else code


class Flags:
    """Collects the flags a page uses; sprite() emits each one once."""

    def __init__(self):
        self.used = set()

    def __call__(self, code, big=False):
        key = (code or "xx").lower()
        if key not in flag_data():
            key = "xx"
        self.used.add(key)
        name = esc(country_name(code))
        return (f'<svg class="flag{" big" if big else ""}" viewBox="0 0 640 480" role="img" '
                f'aria-label="{name}"><title>{name}</title><use href="#f-{key}"/></svg>')

    def country(self, code, link=None):
        label = esc(country_name(code))
        text = f'<a href="{esc(link)}">{label}</a>' if link else label
        return f'<span class="country">{self(code)}{text}</span>'

    def sprite(self):
        data = flag_data()
        symbols = "".join(data[c]["symbol"] for c in sorted(self.used) if c in data)
        # not display:none: some browsers then drop the gradients inside
        return f'<svg class="sprite" aria-hidden="true">{symbols}</svg>' if symbols else ""


# --- badges --------------------------------------------------------------

SCORE_LEVELS = ((75, "crit", "high"), (25, "serious", "medium"), (1, "warn", "low"), (0, "ok", "zero"))


def score_band(score):
    """The score filter of /ips a score falls in."""
    if score is None:
        return "unchecked"
    return next(b for lim, _, b in SCORE_LEVELS if score >= lim)


def pill(tag_html, href, attrs):
    """A badge; a link to a filter when href is given."""
    if href:
        return f'<a href="{esc(href)}" {attrs}>{tag_html}</a>'
    return f'<span {attrs}>{tag_html}</span>'


def score_badge(score, reports=None, users=None, last=None, whitelisted=False, href=None):
    """AbuseIPDB confidence score: a status dot plus the number, never color
    alone; its tooltip says what the number means."""
    if score is None:
        return pill("not checked", href,
                    'class="badge muted" data-tip="Not checked in AbuseIPDB yet\n'
                    'The daily run checks new attackers; when the quota runs out, the rest wait '
                    'for the next day."')
    cls, band = next((c, b) for lim, c, b in SCORE_LEVELS if score >= lim)
    lines = [f"AbuseIPDB abuse confidence: {score}%",
             "How sure AbuseIPDB is that this IP is abusive, from the reports of its users: "
             "how many, how recent and how trusted the reporters are. 0%: no recent reports "
             "(or a whitelisted scanner); 100%: reported a lot, lately."]
    if reports is not None:
        when = f", last on {last[:10]}" if last else ""
        lines.append(f"Reported {reports:,} times by {users or 0:,} users{when}.")
    if whitelisted:
        lines.append("Whitelisted by AbuseIPDB: its score stays at 0.")
    lines.append(f"Level here: {band}. sshledger's bands: 75–100 high, 25–74 medium, 1–24 low "
                 "(AbuseIPDB has no official bands; its blacklist takes 25 to 100, 100 by default).")
    if href:
        lines.append(f"Click: the attackers with a {band} score.")
    return pill(f'<i class="dot"></i>{score}%', href,
                f'class="score {cls}" data-tip="{esc(chr(10).join(lines))}"'
                + ("" if href else ' tabindex="0"'))


def status_badges(blocked=False, scanner=None, link=None):
    """link(**filter) -> URL of /ips with that filter; None: plain badges."""
    out = []
    if blocked:
        out.append(pill('<i class="dot"></i>blocked', link and link(blocks="now"),
                        'class="badge crit" title="blocked by sshguard right now"'))
    if scanner:
        out.append(pill(f'<i class="dot"></i>scanner: {esc(scanner)}', link and link(scanner=scanner),
                        'class="badge info" title="research scanner whitelisted by AbuseIPDB"'))
    return " ".join(out)


# --- charts --------------------------------------------------------------

def nice_ticks(vmax, count=4):
    """(top, step) with round numbers, top >= vmax."""
    if vmax <= 0:
        return 1, 1
    raw = vmax / count
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    step = max(1, int(step)) if step >= 1 else step
    top = math.ceil(vmax / step) * step
    return top, step


def bucket_days(per_day, start, end, max_bars=92):
    """[(axis label, tip label, (values...), zoom from, zoom to)] per day, or
    per week (from Monday) when the span has more than max_bars days. The
    zoom bounds are the from/to URL parameters of the bar's days."""
    days = (end - start).days + 1
    width = len(next(iter(per_day.values()), (0, 0)))
    if days <= max_bars:
        out = []
        for i in range(days):
            d = start + dt.timedelta(days=i)
            out.append((d.strftime("%b %-d"), d.strftime("%a %Y-%m-%d"),
                        per_day.get(d, (0,) * width), d.isoformat(), d.isoformat()))
        return out, "day"
    week = start - dt.timedelta(days=start.weekday())
    out = []
    while week <= end:
        vals = [0] * width
        for i in range(7):
            v = per_day.get(week + dt.timedelta(days=i))
            if v:
                vals = [a + (b or 0) for a, b in zip(vals, v)]
        out.append((week.strftime("%b %-d"), f"week of {week.strftime('%Y-%m-%d')}", tuple(vals),
                    max(week, start).isoformat(), min(week + dt.timedelta(days=6), end).isoformat()))
        week += dt.timedelta(days=7)
    return out, "week"


def bucket_hours(per_hour, start, end):
    """Like bucket_days, per hour from the datetime start (an o'clock) to end."""
    width = len(next(iter(per_hour.values()), (0, 0)))
    out = []
    h = start
    while h < end:
        axis = h.strftime("%b %-d") if h.hour == 0 or h == start else h.strftime("%H:00")
        key = h.strftime("%Y-%m-%dT%H")
        out.append((axis, h.strftime("%a %Y-%m-%d %H:00–%H:59"),
                    per_hour.get(h, (0,) * width), key, key))
        h += dt.timedelta(hours=1)
    return out, "hour"


def bar_chart(buckets, series, unit, label, zoom=None):
    """Stacked columns. buckets: see bucket_days; series: [(name, css class)]
    bottom-up. zoom: the URL (with its query) that dragging over the bars or
    clicking one opens with from/to added; None: no zoom.
    Returns the chart HTML with legend and table."""
    totals = [sum(v or 0 for v in b[2]) for b in buckets]
    top, step = nice_ticks(max(totals, default=0))
    n = len(buckets)
    grid = []
    v = 0
    while v <= top + 1e-9:
        pct = v / top * 100
        grid.append(f'<span class="gl" style="bottom:{pct:.2f}%"><b>{esc(compact(int(v)))}</b></span>')
        v += step
    cols = []
    for (axis, tip, values, zfrom, zto), total in zip(buckets, totals):
        segs = "".join(
            f'<i class="seg {cls}" style="height:{(val or 0) / top * 100:.2f}%"></i>'
            for (name, cls), val in zip(series, values) if val)
        lines = [f"{total:,} {unit}{'' if total == 1 else 's'}", tip]
        if len(series) > 1:
            lines += [f"{name}: {(val or 0):,}" for (name, _), val in zip(series, values)]
        z = f' data-from="{esc(zfrom)}" data-to="{esc(zto)}"' if zoom else ""
        cols.append(f'<div class="col" tabindex="0"{z} data-tip="{esc(chr(10).join(lines))}">{segs}</div>')
    m = min(n, 7)
    idx = sorted({round(k * (n - 1) / (m - 1)) for k in range(m)}) if m > 1 else [0]
    xl = []
    for i in idx:
        cls = "first" if i == 0 and n > 1 else "last" if i == n - 1 and n > 1 else ""
        xl.append(f'<span class="{cls}" style="left:{(i + 0.5) / n * 100:.2f}%">{esc(buckets[i][0])}</span>')
    legend = ""
    if len(series) > 1:
        legend = '<ul class="legend">' + "".join(
            f'<li><i class="key {cls}"></i>{esc(name)}</li>' for name, cls in series) + "</ul>"
    if zoom:
        legend = (legend or '<ul class="legend"></ul>').replace(
            "</ul>", '<li class="hint">drag over the bars'
            + ("" if "T" in buckets[0][3] else " or click one") + ' to zoom in</li></ul>')
    head = "".join(f"<th>{esc(name)}</th>" for name, _ in series) if len(series) > 1 else ""
    rows = "".join(
        f"<tr><td>{esc(b[1])}</td>"
        + ("".join(f"<td>{fmt_int(v)}</td>" for v in b[2]) if len(series) > 1 else "")
        + f"<td>{fmt_int(total)}</td></tr>"
        for b, total in zip(buckets, totals))
    table = (f'<details class="tableview"><summary>Table</summary><div class="scroll">'
             f'<table class="num"><thead><tr><th></th>{head}<th>Total</th></tr></thead>'
             f'<tbody>{rows}</tbody></table></div></details>')
    zattr = f' data-zoom="{esc(zoom)}"' if zoom else ""
    return (f'<div class="barchart"{zattr} role="img" aria-label="{esc(label)}">'
            f'<div class="plot">{"".join(grid)}<div class="cols" style="--n:{n}">{"".join(cols)}</div>'
            f'<div class="brush" hidden></div></div>'
            f'<div class="xlabels">{"".join(xl)}</div></div>{legend}{table}')


WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
HEAT_LEVELS = 6


def heatmap(counts, unit="attack", days=None, start=None, end=None):
    """Grid of counts per row and hour, sequential ramp, with the totals of
    each hour (bars on top) and each row (bars on the right). Rows are the
    weekdays, counts {(weekday, hour): n}; or, with days (a list of dates),
    those days, counts {(date, hour): n}, and the hours outside the window
    [start, end) (datetimes) drawn as out of range."""
    if days is None:
        rows = [(w, name, f"{WEEKDAY_NAMES[w]}s") for w, name in enumerate(WEEKDAYS)]
        every, row_word = "every day", "weekday"
    else:
        rows = [(d, d.strftime("%a %-d"), d.strftime("%a %b %-d")) for d in days]
        every, row_word = "all days shown", "day"

    def out(key, h):
        if days is None:
            return False
        t = dt.datetime.combine(key, dt.time(h))
        return t < start or t >= end

    vmax = max(counts.values(), default=0)
    by_hour = [sum(counts.get((k, h), 0) for k, _, _ in rows) for h in range(24)]
    by_row = [sum(counts.get((k, h), 0) for h in range(24)) for k, _, _ in rows]
    total = sum(by_row)
    hmax, rmax = max(by_hour) or 1, max(by_row) or 1

    def level(n):
        if not n:
            return 0
        return max(1, math.ceil(n / vmax * HEAT_LEVELS))

    def share(n):
        return f" ({n / total * 100:.1f}%)" if total else ""

    def plural(n):
        return f"{n:,} {unit}{'' if n == 1 else 's'}"

    cells = ['<span class="hcorner"></span>']
    for h, n in enumerate(by_hour):
        tip = f"{plural(n)}{share(n)}\n{h:02d}:00–{h:02d}:59, {every}"
        cells.append(f'<span class="hbar" tabindex="0" data-tip="{esc(tip)}">'
                     f'<i style="height:{n / hmax * 100:.1f}%"></i></span>')
    cells.append('<span class="hcorner"></span>')
    cells += ['<span class="hh"></span>'] + [
        f'<span class="hh">{h:02d}</span>' if h % 3 == 0 else '<span class="hh"></span>'
        for h in range(24)] + [f'<span class="hh dtitle">per {row_word}</span>']
    for (key, name, long_name), n_row in zip(rows, by_row):
        cells.append(f'<span class="wd">{esc(name)}</span>')
        for h in range(24):
            if out(key, h):
                cells.append('<i class="cell out"></i>')
                continue
            n = counts.get((key, h), 0)
            tip = f"{plural(n)}\n{long_name if days else name} {h:02d}:00–{h:02d}:59"
            cells.append(f'<i class="cell q{level(n)}" tabindex="0" data-tip="{esc(tip)}"></i>')
        tip = f"{plural(n_row)}{share(n_row)}\n{long_name}, all hours"
        cells.append(f'<span class="dbar" tabindex="0" data-tip="{esc(tip)}">'
                     f'<i style="width:{n_row / rmax * 100:.1f}%"></i><b>{compact(n_row)}</b></span>')
    ramp = "".join(f'<i class="cell q{i}"></i>' for i in range(HEAT_LEVELS + 1))
    trows = "".join(
        f"<tr><th>{esc(long_name if days else name)}</th>"
        + "".join(f"<td>{'' if out(key, h) else counts.get((key, h), 0) or ''}</td>" for h in range(24))
        + f"<td><b>{fmt_int(n_row)}</b></td></tr>"
        for (key, name, long_name), n_row in zip(rows, by_row))
    trows += ("<tr><th>Total</th>" + "".join(f"<td><b>{fmt_int(n)}</b></td>" for n in by_hour)
              + f"<td><b>{fmt_int(total)}</b></td></tr>")
    table = ('<details class="tableview"><summary>Table</summary><div class="scroll"><table class="num heat">'
             "<thead><tr><th></th>" + "".join(f"<th>{h:02d}</th>" for h in range(24)) +
             f"<th>Total</th></tr></thead><tbody>{trows}</tbody></table></div></details>")
    cls = "heatmap" if days is None else "heatmap bydate"
    return (f'<div class="{cls}" role="img" aria-label="{unit}s by {row_word} and hour, local time, '
            f'with the totals per hour and per {row_word}">'
            f'{"".join(cells)}</div><div class="ramp"><span>0</span>{ramp}<span>{fmt_int(vmax)}</span>'
            f'<span class="muted">per hour of a {row_word}; bars: totals per hour and per {row_word}</span></div>'
            f"{table}")


def share_bar(value, total):
    pct = value / total * 100 if total else 0
    return f'<span class="share" title="{pct:.1f}%"><i style="width:{pct:.2f}%"></i></span>'
