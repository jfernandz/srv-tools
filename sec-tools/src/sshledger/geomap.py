"""The world map: countries colored by attacks (log scale), and a dot per
place the attackers were located at, sized by its attacks.

assets/world.json comes from tools/build-map.py (Natural Earth, Equal
Earth projection); the dots are projected here with the same formula.
"""

import json
import math
from functools import lru_cache

from .html import ASSETS, country_name, esc, fmt_int

A1, A2, A3, A4 = 1.340264, -0.081106, 0.000893, 0.003796
M = math.sqrt(3) / 2
LEVELS = 6
DOT_MIN, DOT_MAX = 1.6, 9.0    # on a map 1000 units wide


@lru_cache(maxsize=1)
def world():
    try:
        return json.loads((ASSETS / "world.json").read_text())
    except (OSError, ValueError):
        return None


def project(w, lat, lon):
    lam, phi = math.radians(lon), math.radians(lat)
    theta = math.asin(M * math.sin(phi))
    t2 = theta * theta
    t6 = t2 * t2 * t2
    x = lam * math.cos(theta) / (M * (A1 + 3 * A2 * t2 + t6 * (7 * A3 + 9 * A4 * t2)))
    y = -theta * (A1 + A2 * t2 + t6 * (A3 + A4 * t2))
    x0, y0 = w["offset"]
    return (x - x0) * w["scale"], (y - y0) * w["scale"]


@lru_cache(maxsize=1)
def _sea(width, height, scale):
    w = world()
    edge = [project(w, lat, -180) for lat in range(90, -91, -2)]
    edge += [project(w, lat, 180) for lat in range(-90, 91, 2)]
    return "M" + "L".join(f"{x:.0f} {y:.0f}" for x, y in edge) + "Z"


def sea(w):
    """The outline of the globe (the meridians of ±180° in Equal Earth),
    filled as the sea behind the land."""
    return _sea(w["width"], w["height"], w["scale"])


def level(n, vmax):
    """1..LEVELS on a log scale: a few countries have most of the attacks."""
    if not n:
        return 0
    if vmax <= 1:
        return LEVELS
    return max(1, math.ceil(math.log(n) / math.log(vmax) * LEVELS - 1e-9))


def plural(n, unit):
    return f"{n:,} {unit}{'' if n == 1 else 's'}"


def world_map(countries, places, country_url):
    """countries: rows with country, attacks, ips; places: rows with lat,
    lon, city, country, attacks, ips; country_url(code) -> link."""
    w = world()
    if w is None:
        return '<p class="empty">No map: assets/world.json is missing.</p>'
    by_code = {r["country"]: r for r in countries if r["country"]}
    vmax = max((r["attacks"] for r in by_code.values()), default=0)

    quiet = [d for c, d in w["countries"].items() if c not in by_code] + w["other"]
    parts = [f'<path class="sea" d="{sea(w)}"/>', f'<path class="land q0" d="{"".join(quiet)}"/>']
    for code, r in sorted(by_code.items(), key=lambda kv: kv[1]["attacks"]):
        d = w["countries"].get(code)
        if not d:
            continue   # too small for the map at 1:50m: only its dot shows
        tip = (f"{country_name(code)}\n{plural(r['attacks'], 'attack')} from "
               f"{plural(r['ips'], 'IP')}")
        parts.append(f'<a href="{esc(country_url(code))}" data-tip="{esc(tip)}" '
                     f'aria-label="{esc(country_name(code))}">'
                     f'<path class="land q{level(r["attacks"], vmax)}" d="{d}"/></a>')

    pmax = max((p["attacks"] for p in places), default=0)
    unit = w["width"] / 1000
    dots, labels = [], []
    for p in sorted(places, key=lambda p: -p["attacks"]):
        x, y = project(w, p["lat"], p["lon"])
        r = (DOT_MIN + (DOT_MAX - DOT_MIN) * math.sqrt(p["attacks"] / pmax) if pmax else DOT_MIN) * unit
        where = ", ".join(x for x in (p["city"], country_name(p["country"])) if x)
        tip = f"{where}\n{plural(p['attacks'], 'attack')} from {plural(p['ips'], 'IP')}"
        dots.append(f'<circle class="place" cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}" data-r="{r:.1f}" '
                    f'data-tip="{esc(tip)}"/>')
        if p["city"]:
            # shown by the page's script once zoomed in, biggest places first,
            # skipping those that would overlap one already shown
            labels.append(f'<text class="plabel" x="{x:.1f}" y="{y:.1f}" data-r="{r:.1f}" '
                          f'display="none">{esc(p["city"])}</text>')

    ramp = '<i class="cell land0"></i>' + "".join(f'<i class="cell q{i}"></i>' for i in range(1, LEVELS + 1))
    legend = (f'<div class="maplegend"><div class="ramp"><span>0</span>{ramp}'
              f'<span>{fmt_int(vmax)} attacks</span><span class="muted">(log scale)</span></div>'
              f'<span class="dotkey"><svg viewBox="0 0 20 20" aria-hidden="true">'
              f'<circle class="place" cx="10" cy="10" r="5"/></svg>'
              f'a place attackers were located at, sized by its attacks</span></div>')

    rows = "".join(
        f'<tr><td>{esc(", ".join(x for x in (p["city"], country_name(p["country"])) if x))}</td>'
        f'<td>{fmt_int(p["attacks"])}</td><td>{fmt_int(p["ips"])}</td></tr>'
        for p in sorted(places, key=lambda p: -p["attacks"])[:100])
    table = ('<details class="tableview"><summary>Table: top places</summary><div class="scroll">'
             '<table class="num"><thead><tr><th>Place</th><th>Attacks</th><th>IPs</th></tr></thead>'
             f'<tbody>{rows}</tbody></table></div></details>') if places else ""

    controls = ('<div class="mapctl" hidden>'
                '<button type="button" data-zoom="in" aria-label="Zoom in" title="Zoom in">+</button>'
                '<button type="button" data-zoom="out" aria-label="Zoom out" title="Zoom out">−</button>'
                '<button type="button" data-zoom="reset" aria-label="Whole world" title="Whole world">⟲</button>'
                '<button type="button" data-zoom="full" aria-label="Full screen" title="Full screen" '
                'aria-pressed="false"><svg viewBox="0 0 16 16" aria-hidden="true">'
                '<path class="enter" d="M2 6V2h4M10 2h4v4M14 10v4h-4M6 14H2v-4"/>'
                '<path class="exit" d="M6 2v4H2M10 2v4h4M14 10h-4v4M2 10h4v4"/></svg></button>'
                '</div><p class="maphint" hidden>Drag a box, Ctrl + wheel or double-click to zoom; '
                'middle button or Shift + drag to move</p>')
    return (f'<figure class="map"><svg viewBox="0 0 {w["width"]} {w["height"]}" '
            f'style="--ar:{w["width"] / w["height"]:.4f}" role="img" '
            f'aria-label="World map of the attacks by country and place">'
            f'{"".join(parts)}<g class="places">{"".join(dots)}</g>'
            f'<g class="labels" aria-hidden="true">{"".join(labels)}</g></svg>{controls}</figure>'
            f'{legend}{table}')
