"""Names for SSH keys, from /etc/sshledger/keys (or $SSHLEDGER_KEYS).

Each line holds a fingerprint (SHA256:... or MD5:...) and a name after it;
`ssh-keygen -l` output works as it is ("256 SHA256:... comment (ED25519)").
Lines starting with # are comments. Read again whenever the file changes.
"""

import os
import re
from pathlib import Path

KEYS_FILE = Path("/etc/sshledger/keys")
FP_RE = re.compile(r"(?:^|\s)((?:SHA256|MD5):\S+)\s*(.*)$")
TYPE_RE = re.compile(r"\s*\([\w-]+\)$")    # ssh-keygen's " (ED25519)"
MAX_NAME = 60

_cache = {}


def path():
    return Path(os.environ.get("SSHLEDGER_KEYS") or KEYS_FILE)


def parse(text):
    names = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or not (m := FP_RE.search(line)):
            continue
        name = TYPE_RE.sub("", m[2]).strip()[:MAX_NAME]
        if name and name != "no comment":
            names[m[1]] = name
    return names


def names():
    """{fingerprint: name}; empty without the file."""
    p = path()
    try:
        st = p.stat()
    except OSError:
        return {}
    key = (str(p), st.st_mtime_ns, st.st_size)
    if key not in _cache:
        try:
            _cache.clear()
            _cache[key] = parse(p.read_text(errors="replace"))
        except OSError:
            return {}
    return _cache[key]
