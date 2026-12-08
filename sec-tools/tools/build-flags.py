#!/usr/bin/env python3
"""Build src/sshledger/assets/flags.json from the flag-icons package.

flag-icons (https://github.com/lipis/flag-icons, MIT) ships one SVG per
country. The web pages embed only the flags they show, once each, as
<symbol id="f-xx"> inside an inline SVG sprite, so here every flag becomes:

  {"xx": {"name": "Country name", "symbol": "<symbol id=\"f-xx\" ...>...</symbol>"}}

with its internal ids prefixed (gradients and clip paths of different flags
must not clash in one page), comments and whitespace removed, and path
coordinates rounded to one decimal (a flag is drawn at ~20 px; the
viewBox is 640x480).

Usage: download the npm tarball and run this on the extracted directory:

  curl -sSLO https://registry.npmjs.org/flag-icons/-/flag-icons-7.6.0.tgz
  mkdir fi && tar -xzf flag-icons-7.6.0.tgz -C fi
  ./build-flags.py fi/package
"""

import json
import re
import shutil
import sys
from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / "src/sshledger/assets"

ROOT_RE = re.compile(r"<svg\b([^>]*)>(.*)</svg>\s*$", re.S)
VIEWBOX_RE = re.compile(r'viewBox="([^"]+)"')
ID_RE = re.compile(r'\sid="([^"]+)"')
COORD_ATTR_RE = re.compile(r'\s(d|points)="([^"]*)"')
DECIMALS_RE = re.compile(r"(\d*\.\d)\d+")


def round_coords(m):
    return f' {m[1]}="{DECIMALS_RE.sub(r"\1", m[2])}"'


def symbol(code, svg):
    svg = re.sub(r"<!--.*?-->", "", svg, flags=re.S)
    svg = re.sub(r"<\?xml[^>]*>", "", svg).strip()
    m = ROOT_RE.search(svg)
    if not m:
        raise ValueError(f"{code}: no <svg> root")
    attrs, inner = m[1], m[2]
    viewbox = VIEWBOX_RE.search(attrs)[1]
    prefix = f"f-{code}-"
    for old in set(ID_RE.findall(inner)):
        new = prefix + old
        inner = inner.replace(f'id="{old}"', f'id="{new}"')
        inner = inner.replace(f"url(#{old})", f"url(#{new})")
        inner = inner.replace(f'href="#{old}"', f'href="#{new}"')
    inner = inner.replace("xlink:href=", "href=")
    inner = re.sub(r'\sxmlns(:\w+)?="[^"]*"', "", inner)
    inner = COORD_ATTR_RE.sub(round_coords, inner)
    inner = re.sub(r">\s+<", "><", inner).strip()
    return f'<symbol id="f-{code}" viewBox="{viewbox}">{inner}</symbol>'


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    pkg = Path(sys.argv[1])
    version = json.loads((pkg / "package.json").read_text())["version"]
    countries = json.loads((pkg / "country.json").read_text())
    flags = {}
    for c in countries:
        code = c["code"]
        flags[code] = {"name": c["name"],
                       "symbol": symbol(code, (pkg / c["flag_4x3"]).read_text())}
    ASSETS.mkdir(parents=True, exist_ok=True)
    out = {"source": f"flag-icons {version} (MIT), https://github.com/lipis/flag-icons",
           "flags": flags}
    (ASSETS / "flags.json").write_text(json.dumps(out, separators=(",", ":"), sort_keys=True) + "\n")
    shutil.copy(pkg / "LICENSE", ASSETS / "LICENSE.flag-icons")
    print(f"{len(flags)} flags from flag-icons {version} -> {ASSETS / 'flags.json'}")


if __name__ == "__main__":
    main()
