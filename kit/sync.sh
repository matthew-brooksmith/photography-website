#!/usr/bin/env bash
# Bring this site's shared files up to the latest site-kit.
#
#     bash kit/sync.sh                  # from GitHub (site-kit under the
#                                       # same owner as this site's origin)
#     bash kit/sync.sh ../site-kit      # from a local site-kit checkout
#
# Only the files site-kit owns are replaced (listed in SHARED below). Your
# content, site.conf, index.html, style.css and anything else of the site's
# own is never touched. Review with `git diff` before committing.
set -euo pipefail

SHARED=(
  kit/build.py
  kit/fetch-fonts.py
  kit/sync.sh
  kit/VERSION
  .github/workflows/deploy.yml
  .github/dependabot.yml
  .gitignore
)

SITE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="${1:-}"
TMP=""
if [ -z "$SRC" ]; then
  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT
  ORIGIN="$(git -C "$SITE" config --get remote.origin.url)"
  KIT_URL="${ORIGIN%/*}/site-kit"
  git clone -q --depth 1 "$KIT_URL" "$TMP"
  SRC="$TMP"
fi
SRC="$(cd "$SRC" && pwd)"
[ -f "$SRC/kit/VERSION" ] || { echo "$SRC doesn't look like site-kit." >&2; exit 1; }
[ "$SRC" != "$SITE" ] || { echo "Run this from a site, not from site-kit itself." >&2; exit 1; }

OLD="$(cat "$SITE/kit/VERSION" 2>/dev/null || echo none)"
for f in "${SHARED[@]}"; do
  mkdir -p "$SITE/$(dirname "$f")"
  cp "$SRC/$f" "$SITE/$f"
done
echo "site-kit $OLD → $(cat "$SITE/kit/VERSION"). Check 'git diff', preview with 'python3 kit/build.py --serve', then commit."
