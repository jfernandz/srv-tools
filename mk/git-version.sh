#!/bin/sh
# Print the version of the srv-tools tool in directory $1 (default: .),
# derived from git: the last <tool>-v<semver> tag, plus .r<N>.g<hash> when N
# commits since that tag touched the tool or the shared mk/ directory (<hash>
# is the newest of them).
# e.g. 0.4.0 on the tag, 0.4.0.r3.gabc1234 three tool commits later; this
# sorts correctly with vercmp. Used by the Makefiles and the PKGBUILDs.
set -eu

cd "${1:-.}"
name=$(basename "$(pwd -P)")

if tag=$(git describe --tags --abbrev=0 --match "${name}-v[0-9]*" 2>/dev/null); then
  ver=${tag#"${name}-v"}
  n=$(git rev-list --count "$tag..HEAD" -- . ../mk)
else
  ver=0.0.0
  n=$(git rev-list --count HEAD -- . ../mk)
fi
if [ "$n" -gt 0 ]; then
  ver="$ver.r$n.g$(git log -1 --format=%h -- . ../mk)"
fi
printf '%s\n' "$ver"
