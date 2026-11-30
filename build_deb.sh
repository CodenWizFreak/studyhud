#!/usr/bin/env bash
# Builds and validates studyhud_<version>_all.deb from this source tree.
# usage: ./build_deb.sh            (output: ./studyhud_<version>_all.deb)
set -euo pipefail
cd "$(dirname "$0")"

say()  { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

command -v dpkg-deb >/dev/null || fail "dpkg-deb not found (sudo apt install dpkg-dev)"
command -v python3  >/dev/null || fail "python3 not found"

PKG=$(awk '/^Package:/{print $2}' DEBIAN/control)
VERSION=$(awk '/^Version:/{print $2}' DEBIAN/control)
ARCH=$(awk '/^Architecture:/{print $2}' DEBIAN/control)
OUT="${PKG}_${VERSION}_${ARCH}.deb"
STAGE="$(mktemp -d)/${PKG}"
trap 'rm -rf "$(dirname "$STAGE")"' EXIT

say "Checking Python syntax"
python3 - <<'PY'
import glob, sys
bad = 0
for f in glob.glob("usr/lib/studyhud/*.py") + ["usr/bin/studyhud"]:
    try:
        compile(open(f, encoding="utf-8").read(), f, "exec")
    except SyntaxError as e:
        print("  syntax error:", f, e); bad = 1
sys.exit(bad)
PY

say "Checking required files"
for f in DEBIAN/control usr/bin/studyhud usr/share/applications/studyhud.desktop \
         usr/share/icons/hicolor/scalable/apps/studyhud.svg \
         usr/lib/studyhud/{__init__,main,db,theme_engine,daily_gate,insights_ml,view_hud,view_schedule,view_calendar_todos,view_health,view_appearance,view_subjects,view_stats,common}.py; do
    [ -f "$f" ] || fail "missing $f"
done

say "Staging package tree"
mkdir -p "$STAGE"
cp -a DEBIAN usr "$STAGE"/
find "$STAGE" -name '__pycache__' -prune -exec rm -rf {} +
gzip -9n "$STAGE/usr/share/doc/studyhud/changelog"
gzip -9n "$STAGE/usr/share/man/man1/studyhud.1"
find "$STAGE" -type d -exec chmod 755 {} +
find "$STAGE" -type f -exec chmod 644 {} +
chmod 755 "$STAGE/usr/bin/studyhud"
for s in postinst postrm preinst prerm; do [ -f "$STAGE/DEBIAN/$s" ] && chmod 755 "$STAGE/DEBIAN/$s"; done
SIZE=$(du -sk --exclude=DEBIAN "$STAGE" | cut -f1)
grep -q '^Installed-Size:' "$STAGE/DEBIAN/control" || sed -i "/^Architecture:/a Installed-Size: ${SIZE}" "$STAGE/DEBIAN/control"

say "Building ${OUT}"
rm -f "$OUT"
dpkg-deb --build --root-owner-group -Zxz "$STAGE" "$OUT" >/dev/null

say "Validating"
dpkg-deb --info "$OUT" | sed -n '1,/^ Description/p' | sed 's/^/    /'
CONTENTS=$(dpkg-deb --contents "$OUT")
for p in ./usr/bin/studyhud ./usr/lib/studyhud/main.py ./usr/lib/studyhud/insights_ml.py \
         ./usr/share/applications/studyhud.desktop ./usr/share/icons/hicolor/scalable/apps/studyhud.svg; do
    grep -q " $p\$" <<<"$CONTENTS" || fail "package is missing $p"
done
grep -q 'drwxr-xr-x root/root' <<<"$CONTENTS" || fail "ownership is not root/root"
if command -v desktop-file-validate >/dev/null; then
    desktop-file-validate usr/share/applications/studyhud.desktop && echo "    desktop file: valid"
else echo "    (desktop-file-validate not installed - skipped)"; fi
if command -v lintian >/dev/null; then
    echo "    lintian:"; lintian --tag-display-limit 0 "$OUT" 2>&1 | sed 's/^/      /' || true
else echo "    (lintian not installed - skipped; sudo apt install lintian)"; fi

say "Done: $(pwd)/${OUT}  ($(du -h "$OUT" | cut -f1))"
echo "    Install with:  sudo apt install ./${OUT}"
