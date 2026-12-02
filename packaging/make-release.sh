#!/bin/sh
# Build everything a KSysSupervisor release publishes, into release/.
#
# Three editions (see ksyssupervisor/edition.py), each as the Python version
# and as an AppImage; <e> is "" for the standard one, "-markdown" or
# "-markdown-engine" for the others:
#
#   release/KSysSupervisor-<version><e>/                 the Python version, unpacked
#   release/KSysSupervisor-<version><e>.tar.gz           ...and packed, with install.sh
#   release/KSysSupervisor-<version><e>-x86_64.AppImage  the AppImage
#   release/SHA256SUMS                                   checksums of all six
#
# The files at the top level are the release's assets, and the in-app updater
# looks for them by exactly these names - renaming one breaks updates. The
# standard edition's names are the ones every release had before editions:
# copies already installed look for those.
#
# Only runtime files go in: the list below is an allowlist, so a new
# development file stays out unless it is added here on purpose.
#
#   ./packaging/make-release.sh               tests, then build
#   ./packaging/make-release.sh --skip-tests  build only
#   ./packaging/make-release.sh --no-appimage Python versions only
#   ./packaging/make-release.sh --out DIR     build into DIR, not release/
#                                             (a trial build that leaves the
#                                             published files alone)
#   ./packaging/make-release.sh --edition E   only that edition (a trial)

set -eu

ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT="$ROOT/release"

RUN_TESTS=1
APPIMAGE=1
EDITIONS="standard markdown markdown-engine"
ONLY=""
while [ $# -gt 0 ]; do
    case "$1" in
        --skip-tests)  RUN_TESTS=0 ;;
        --no-appimage) APPIMAGE=0 ;;
        --out)         shift; OUT=$(mkdir -p "$1" && cd "$1" && pwd) ;;
        --edition)     shift; ONLY="$1" ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done
if [ -n "$ONLY" ]; then
    case " $EDITIONS " in
        *" $ONLY "*) EDITIONS="$ONLY" ;;
        *) echo "Unknown edition: $ONLY (one of: $EDITIONS)" >&2; exit 2 ;;
    esac
fi
# release/ is what gets uploaded, and SHA256SUMS lists what this run built:
# a partial run there would leave files beside it that the list does not
# name - files the updater then refuses. A trial goes somewhere else.
if [ "$OUT" = "$ROOT/release" ] && { [ -n "$ONLY" ] || [ "$APPIMAGE" = 0 ]; }; then
    echo "A partial build (--edition, --no-appimage) needs --out DIR: release/" >&2
    echo "holds only complete releases." >&2
    exit 2
fi

info() { printf '\033[1;34m::\033[0m %s\n' "$1"; }
die()  { printf '\033[1;31m!!\033[0m %s\n' "$1" >&2; exit 1; }

# ---- version ----------------------------------------------------------------

VERSION=$(sed -n 's/^APP_VERSION = "\(.*\)"/\1/p' "$ROOT/ksyssupervisor/__init__.py")
[ -n "$VERSION" ] || die "Could not read APP_VERSION."
echo "$VERSION" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$' \
    || die "APP_VERSION '$VERSION' is not MAJOR.MINOR.PATCH."
grep -q "^## $VERSION\$" "$ROOT/CHANGELOG.md" \
    || die "CHANGELOG.md has no '## $VERSION' section."
info "KSysSupervisor $VERSION"

# ---- tests ------------------------------------------------------------------

if [ "$RUN_TESTS" = 1 ]; then
    info "Running the test suite..."
    (cd "$ROOT" && python3 -m unittest discover -s tests >/dev/null 2>&1) \
        || die "Tests failed. Run 'python3 -m unittest discover -s tests' to see why."
fi

# Words that must not appear in anything published, one extended regex per
# line, kept in an optional local file that is itself never published. Checked
# over each edition and over every file git would publish.
FORBIDDEN="$ROOT/.release-forbidden"
check_forbidden() {  # directory
    [ -f "$FORBIDDEN" ] || return 0
    FOUND=$( { grep -rilE -f "$FORBIDDEN" "$1";
               cd "$ROOT" && git ls-files -co --exclude-standard -z 2>/dev/null \
                   | xargs -0 -r grep -ilE -f "$FORBIDDEN" --; } 2>/dev/null || true)
    if [ -n "$FOUND" ]; then
        echo "$FOUND" >&2
        die "The files above contain words listed in .release-forbidden."
    fi
}

# The time everything in the archives carries: the last commit's.
STAMP=$(git -C "$ROOT" log -1 --format=%ct 2>/dev/null || true)
[ -n "$STAMP" ] || STAMP=$(date +%s)

suffix() {  # edition -> what it adds to the names
    case "$1" in standard) echo "" ;; *) echo "-$1" ;; esac
}

# ---- one edition ------------------------------------------------------------

build_edition() {  # edition
    EDITION=$1
    NAME="KSysSupervisor-$VERSION$(suffix "$EDITION")"
    DIR="${OUT:?}/${NAME:?}"

    info "Assembling $NAME/ ($EDITION edition)..."
    rm -rf "${DIR:?}" "${OUT:?}/${NAME:?}.tar.gz" "${OUT:?}/${NAME:?}-x86_64.AppImage"
    mkdir -p "$DIR/helpers" "$DIR/packaging" "$DIR/Icons"

    for file in KSysSupervisor.py requirements.txt install.sh uninstall.sh \
                README.md LICENSE CHANGELOG.md; do
        cp "$ROOT/$file" "$DIR/" || die "Missing $file."
    done
    # The package as git knows it - tracked files and new ones not ignored -
    # rather than the folder as it happens to be: an editor's backup or a
    # scratch file left in there would otherwise be published.
    if git -C "$ROOT" rev-parse --git-dir >/dev/null 2>&1; then
        (cd "$ROOT" && git ls-files -co --exclude-standard -z -- ksyssupervisor \
            | xargs -0 -r cp --parents -t "$DIR" --) \
            || die "Could not copy the package."
    else
        cp -r "$ROOT/ksyssupervisor" "$DIR/"
    fi
    cp "$ROOT/helpers/ksyssupervisor-fanhelper" "$DIR/helpers/"
    cp "$ROOT/helpers/ksyssupervisor-diskhelper" "$DIR/helpers/"
    cp "$ROOT/packaging/org.ksyssupervisor.fancontrol.policy" "$DIR/packaging/"
    cp "$ROOT/packaging/org.ksyssupervisor.diskmanager.policy" "$DIR/packaging/"
    cp "$ROOT/packaging/ksyssupervisor_diskutility.desktop" "$DIR/packaging/"
    cp "$ROOT/packaging/ksyssupervisor-markdown.desktop" "$DIR/packaging/"
    cp "$ROOT/Icons/iconblue.svg" "$DIR/Icons/"

    # What makes it this edition. The viewer is every module named md* plus
    # its assets and its "Open With" entry; the standard edition has none of
    # them, so nothing of it can be switched on by accident.
    sed -i "s/^EDITION = \".*\"\$/EDITION = \"$EDITION\"/" \
        "$DIR/ksyssupervisor/edition.py"
    grep -q "^EDITION = \"$EDITION\"\$" "$DIR/ksyssupervisor/edition.py" \
        || die "Could not set the edition in edition.py."
    case "$EDITION" in
        standard)
            rm -rf "${DIR:?}"/ksyssupervisor/md*.py "${DIR:?}/ksyssupervisor/mdassets" \
                   "${DIR:?}/packaging/ksyssupervisor-markdown.desktop" ;;
        markdown-engine)
            { echo; cat "$ROOT/packaging/requirements-engine.txt"; } \
                >> "$DIR/requirements.txt" ;;
    esac

    find "$DIR" -name __pycache__ -type d -prune -exec rm -rf {} +
    find "$DIR" -name '*.py[co]' -type f -delete
    chmod 755 "$DIR/KSysSupervisor.py" "$DIR/install.sh" "$DIR/uninstall.sh" \
              "$DIR/helpers/ksyssupervisor-fanhelper" \
              "$DIR/helpers/ksyssupervisor-diskhelper"

    check_forbidden "$DIR"

    # The unpacked copy has to run: importing the package from it proves every
    # module it needs made it through the allowlist.
    # PYTHONDONTWRITEBYTECODE: the check must not leave __pycache__ behind in
    # the folder that is packed next.
    (cd "$DIR" && PYTHONDONTWRITEBYTECODE=1 QT_QPA_PLATFORM=offscreen python3 -c "
import os, sys; sys.path.insert(0, '.')
import ksyssupervisor.window, ksyssupervisor.fanwindow, ksyssupervisor.stresswindow
import ksyssupervisor.diskwindow
import ksyssupervisor.updater
from ksyssupervisor import diskctl, diskentry, edition, fanctl
assert fanctl.bundled_helper()[0], 'the fan helper is missing'
assert diskctl.bundled_helper()[0], 'the disk helper is missing'
assert diskentry.render(['x']), 'the right-click entry template is missing'
assert edition.current() == '$EDITION', 'edition.py says ' + edition.current()
if '$EDITION' == 'standard':
    assert not edition.has_markdown(), 'the standard edition has the viewer'
else:
    import ksyssupervisor.mdwindow
    from ksyssupervisor import mdentry, mdpage
    assert edition.has_markdown(), 'the viewer is missing'
    assert mdentry.render(['x']), 'the Open With entry template is missing'
    for name in ('kss.js', 'katex/katex.min.js', 'mermaid/mermaid.min.js'):
        assert os.path.isfile(os.path.join(mdpage.ASSETS_DIR, name)), name
") || die "The assembled $EDITION edition does not import."

    info "Packing $NAME.tar.gz..."
    # Nothing of this machine or this moment in the archive - owner, time,
    # permissions as the working tree has them - so the same source packs to
    # the same bytes and a download can be compared with a rebuild.
    tar -C "$OUT" --owner=0 --group=0 --numeric-owner --sort=name \
        --mtime="@$STAMP" --mode='go-w,a+rX,u+w' \
        -c "$NAME" | gzip -n > "$OUT/$NAME.tar.gz"
    ASSETS="$ASSETS $NAME.tar.gz"

    if [ "$APPIMAGE" = 1 ]; then
        info "Building the $EDITION AppImage..."
        "$ROOT/packaging/build-appimage.sh" --edition "$EDITION" --from "$DIR" \
            || die "The $EDITION AppImage build failed."
        cp "$ROOT/dist/$NAME-x86_64.AppImage" "$OUT/" \
            || die "build-appimage.sh did not produce $NAME-x86_64.AppImage."
        ASSETS="$ASSETS $NAME-x86_64.AppImage"
    fi
}

# ---- every edition ----------------------------------------------------------

mkdir -p "$OUT"
rm -f "${OUT:?}/SHA256SUMS"
ASSETS=""
for EDITION in $EDITIONS; do
    build_edition "$EDITION"
done

# ---- checksums --------------------------------------------------------------

info "Writing SHA256SUMS..."
# shellcheck disable=SC2086 # ASSETS is a list of plain file names
(cd "$OUT" && sha256sum $ASSETS > SHA256SUMS)

echo
info "Release $VERSION is in $OUT:"
# shellcheck disable=SC2086
(cd "$OUT" && ls -lh $ASSETS SHA256SUMS | awk '{print "   ", $5, $NF}')
echo "    (and each .tar.gz unpacked beside it)"
echo
echo "Publish: tag v$VERSION, then create a GitHub release with the files above."
