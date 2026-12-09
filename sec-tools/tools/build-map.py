#!/usr/bin/env python3
"""Build src/sshledger/assets/world.json, the world map of the web pages,
from Natural Earth's 1:50m countries (public domain).

The countries are projected with Equal Earth (equal-area: a country's size
on the map is its real size), scaled to 8000 units wide (the page shows
it ~1000 to 2000 px wide and zooms in up to 32x), simplified with
Douglas-Peucker at 1.5 units and stored as SVG paths of integers,
relative after the first point (~104 KB, 42 KB gzipped). Antarctica is left out. The page projects
the attackers' coordinates with the same formula and the "scale" and
"offset" stored here (sshledger/geomap.py).

  {"source": ..., "width": 8000, "height": h, "scale": s, "offset": [x0, y0],
   "countries": {"ES": "M480 190l2-1...z", ...}, "other": ["M...", ...]}

"other" holds the areas with no ISO code of their own (Siachen Glacier...).
Features that share a code (Australia's territories) are merged.

Usage, on the GeoJSON of natural-earth-vector:

  curl -sSLO https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/ne_50m_admin_0_countries.geojson
  ./build-map.py ne_50m_admin_0_countries.geojson
"""

import json
import math
import sys
from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / "src/sshledger/assets"
WIDTH = 8000
TOLERANCE = 1.5
SKIP = {"AQ"}
# no ISO code of their own in Natural Earth; DB-IP places their IPs here
ALIASES = {"Somaliland": "SO", "Northern Cyprus": "CY"}

A1, A2, A3, A4 = 1.340264, -0.081106, 0.000893, 0.003796
M = math.sqrt(3) / 2


def equal_earth(lon, lat):
    lam, phi = math.radians(lon), math.radians(lat)
    theta = math.asin(M * math.sin(phi))
    t2 = theta * theta
    t6 = t2 * t2 * t2
    x = lam * math.cos(theta) / (M * (A1 + 3 * A2 * t2 + t6 * (7 * A3 + 9 * A4 * t2)))
    y = theta * (A1 + A2 * t2 + t6 * (A3 + A4 * t2))
    return x, -y


def simplify(points, tol):
    """Douglas-Peucker, iterative."""
    if len(points) < 3:
        return points
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        (ax, ay), (bx, by) = points[a], points[b]
        dx, dy = bx - ax, by - ay
        norm = math.hypot(dx, dy)
        best, idx = 0.0, None
        for i in range(a + 1, b):
            px, py = points[i]
            d = (abs(dy * px - dx * py + bx * ay - by * ax) / norm if norm
                 else math.hypot(px - ax, py - ay))
            if d > best:
                best, idx = d, i
        if idx is not None and best > tol:
            keep[idx] = True
            stack += [(a, idx), (idx, b)]
    return [p for p, k in zip(points, keep) if k]


def area(pts):
    return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1]))) / 2


def num(v, first):
    s = str(v)
    return s if first or s.startswith("-") else " " + s


def encode(ring):
    x0, y0 = ring[0]
    out = [f"M{x0}{num(y0, False)}l"]
    px, py = x0, y0
    first = True
    for x, y in ring[1:]:
        out.append(num(x - px, first) + num(y - py, False))
        first = False
        px, py = x, y
    return "".join(out) + "z"


def main(src):
    data = json.loads(Path(src).read_text())
    raw = {}
    for f in data["features"]:
        p = f["properties"]
        code = ALIASES.get(p["ADMIN"]) or next(
            (c for c in (p.get("ISO_A2_EH"), p.get("ISO_A2"), p.get("WB_A2")) if c and c != "-99"), None)
        if code in SKIP:
            continue
        g = f["geometry"]
        polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
        raw.setdefault(code, []).extend(ring for poly in polys for ring in poly)

    proj = {c: [[equal_earth(lon, lat) for lon, lat in ring] for ring in rings] for c, rings in raw.items()}
    xs = [x for rings in proj.values() for r in rings for x, _ in r]
    ys = [y for rings in proj.values() for r in rings for _, y in r]
    x0, y0 = min(xs), min(ys)
    scale = WIDTH / (max(xs) - x0)
    height = math.ceil((max(ys) - y0) * scale)

    countries, other = {}, []
    for code, rings in proj.items():
        done = []
        for ring in rings:
            pts = [((x - x0) * scale, (y - y0) * scale) for x, y in ring]
            pts = simplify(pts, TOLERANCE)
            ints = []
            for x, y in pts:
                q = (round(x), round(y))
                if not ints or ints[-1] != q:
                    ints.append(q)
            if len(ints) > 1 and ints[0] == ints[-1]:
                ints.pop()
            done.append((area(ints) if len(ints) >= 3 else 0, ints))
        done.sort(key=lambda t: -t[0])
        # the biggest ring always stays (Andorra, Singapore...); other specks go
        kept = [r for i, (a, r) in enumerate(done) if (i == 0 and len(r) >= 2) or a >= 1]
        path = "".join(encode(r) for r in kept if len(r) >= 2)
        if code:
            countries[code] = path
        else:
            other.append(path)

    out = {
        "source": "Natural Earth 1:50m admin 0 countries v5.1.2 (public domain), "
                  "Equal Earth projection; built by tools/build-map.py",
        "width": WIDTH, "height": height, "scale": scale, "offset": [x0, y0],
        "countries": dict(sorted(countries.items())), "other": other,
    }
    dest = ASSETS / "world.json"
    dest.write_text(json.dumps(out, separators=(",", ":")) + "\n")
    print(f"{dest}: {len(countries)} countries, {WIDTH}x{height}, {dest.stat().st_size:,} bytes")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
