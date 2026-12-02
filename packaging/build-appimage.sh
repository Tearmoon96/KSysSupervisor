#!/bin/sh
# Build a self-contained KSysSupervisor AppImage.
#
# The bundle carries its own CPython, PyQt6 and psutil, so it runs on a machine
# that has neither installed. It deliberately does NOT carry libGL, libX11 or
# the graphics drivers: those have to be the host's, or the GPU stress test
# would run on a software rasteriser and the monitor would read the wrong card.
#
# Base interpreter: python-appimage's manylinux build. The wheels installed on
# top come from this machine's pip, so the result needs whatever glibc those
# wheels were built for - currently 2.28, i.e. anything from 2018 onwards.
#
#   ./packaging/build-appimage.sh            build, pruning unused Qt modules
#   ./packaging/build-appimage.sh --full     keep every Qt module (much larger)
#   ./packaging/build-appimage.sh --clean    discard the build tree first
#   ./packaging/build-appimage.sh --edition E --from DIR
#                                            build edition E (standard,
#                                            markdown, markdown-engine) from
#                                            the copy make-release.sh
#                                            assembled for it in DIR
#
# Without --from the application is copied from this checkout as it is. The
# markdown-engine edition also bundles Qt WebEngine (see
# packaging/requirements-engine.txt), which every edition's Qt is pinned to,
# so the three AppImages run the same Qt.
#
# Downloads are cached in build/appimage/cache and reused; each edition has
# its own AppDir, because pruning removes libraries another edition needs.

set -eu

PY_SERIES=3.13
PY_FULL=3.13.15
PY_TAG=cp313
ARCH=x86_64

# What the two downloads below must be. Both come from release tags whose
# files are replaced in place ("continuous", "python3.13"), and both end up
# inside every AppImage - one as its interpreter, the other writes its
# start-up code - so neither is used unless it is the file that was looked
# at. When a download no longer matches, upstream published a new build:
# check it, then put its checksum here.
BASE_SHA256=30b4b8181d70bf80d8b5b8c1724045feffec49adf28e4662496704d1cf696e26
TOOL_SHA256=a6d71e2b6cd66f8e8d16c37ad164658985e0cf5fcaa950c90a482890cb9d13e0

BASE_URL="https://github.com/niess/python-appimage/releases/download/python${PY_SERIES}/python${PY_FULL}-${PY_TAG}-${PY_TAG}-manylinux2014_${ARCH}.AppImage"
TOOL_URL="https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-${ARCH}.AppImage"

ROOT=$(cd "$(dirname "$0")/.." && pwd)
BUILD="$ROOT/build/appimage"
CACHE="$BUILD/cache"
OUTDIR="$ROOT/dist"
PINS="$ROOT/packaging/requirements-appimage.txt"
ENGINE_PINS="$ROOT/packaging/requirements-appimage-engine.txt"

PRUNE=1
CLEAN=0
EDITION=standard
SRC="$ROOT"
while [ $# -gt 0 ]; do
    case "$1" in
        --full)    PRUNE=0 ;;
        --clean)   CLEAN=1 ;;
        --edition) shift; EDITION="$1" ;;
        --from)    shift; SRC=$(cd "$1" && pwd) ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done
case "$EDITION" in
    standard)        SUFFIX="" ;;
    markdown)        SUFFIX="-markdown" ;;
    markdown-engine) SUFFIX="-markdown-engine" ;;
    *) echo "Unknown edition: $EDITION" >&2; exit 2 ;;
esac
APPDIR="$BUILD/AppDir-$EDITION"
[ "$CLEAN" = 1 ] && rm -rf "${APPDIR:?}"

info() { printf '\033[1;34m::\033[0m %s\n' "$1"; }
die()  { printf '\033[1;31m!!\033[0m %s\n' "$1" >&2; exit 1; }

VERSION=$(sed -n 's/^APP_VERSION = "\(.*\)"/\1/p' "$ROOT/ksyssupervisor/__init__.py")
[ -n "$VERSION" ] || die "Could not read APP_VERSION."
info "KSysSupervisor $VERSION, $EDITION edition"

mkdir -p "$CACHE" "$OUTDIR"

fetch() {  # url destination sha256
    if [ ! -s "$2" ]; then
        info "Downloading $(basename "$2")..."
        curl -fL --proto '=https' --tlsv1.2 --retry 3 -o "$2.part" "$1" \
            || die "Download failed: $1"
        mv "$2.part" "$2"
    fi
    # Checked every time, the cached copy included: the cache is a file in
    # the working tree like any other.
    echo "$3  $2" | sha256sum -c --status - \
        || die "$(basename "$2") is not the expected file (sha256 $(sha256sum "$2" | cut -d' ' -f1)). Delete it to download again; if it still differs, see the note on the checksums at the top of this script."
}

BASE="$CACHE/python-base.AppImage"
TOOL="$CACHE/appimagetool.AppImage"
fetch "$BASE_URL" "$BASE" "$BASE_SHA256"
fetch "$TOOL_URL" "$TOOL" "$TOOL_SHA256"
chmod +x "$BASE" "$TOOL"

# ---- the interpreter --------------------------------------------------------

if [ ! -d "$APPDIR" ]; then
    info "Unpacking the base interpreter..."
    rm -rf "$BUILD/squashfs-root"
    (cd "$BUILD" && "$BASE" --appimage-extract >/dev/null) \
        || die "Could not unpack the base AppImage."
    mv "$BUILD/squashfs-root" "$APPDIR"
    # Its own launcher and metadata describe a bare Python, not this app.
    rm -f "$APPDIR"/AppRun "$APPDIR"/*.desktop "$APPDIR"/*.png "$APPDIR"/.DirIcon
    rm -rf "$APPDIR/usr/share/applications" "$APPDIR/usr/share/metainfo"
fi

# The real interpreter, not usr/bin/python3.13 - that is a bash wrapper which
# needs APPDIR already exported and only forwards to this one anyway.
PYHOME="$APPDIR/opt/python$PY_SERIES"
PYBIN="$PYHOME/bin/python$PY_SERIES"
[ -x "$PYBIN" ] || die "No interpreter at $PYBIN."

# ---- the dependencies -------------------------------------------------------

info "Installing PyQt6 and psutil into the bundle..."
# Ready-made packages only, each checked against the checksum recorded for
# it: nothing is built from source here, and nothing is taken on a version
# number's word. Only the engine edition installs the engine; all three get
# the same Qt.
set -- -r "$PINS"
if [ "$EDITION" = markdown-engine ]; then
    info "...and Qt WebEngine"
    set -- "$@" -r "$ENGINE_PINS"
fi
# --no-user, and an empty PYTHONPATH: the host's own site-packages must not
# leak in, or the bundle silently depends on a machine it will not run on.
env -u PYTHONPATH -u PYTHONHOME PYTHONNOUSERSITE=1 \
    "$PYBIN" -m pip install --no-cache-dir --no-warn-script-location \
    --isolated --require-hashes --only-binary :all: --no-deps "$@" >/dev/null \
    || die "pip install failed."

SITE=$("$PYBIN" -c 'import site; print(site.getsitepackages()[0])')

# ---- the application --------------------------------------------------------

info "Copying the application..."
SHARE="$APPDIR/usr/share/ksyssupervisor"
rm -rf "$SHARE"
mkdir -p "$SHARE"
cp -r "$SRC/ksyssupervisor" "$SHARE/"
cp "$SRC/KSysSupervisor.py" "$SHARE/"
cp "$SRC/README.md" "$SRC/LICENSE" "$SRC/CHANGELOG.md" "$SHARE/"
# Shipped so that --install-fan-helper has something to install: an AppImage
# user has no checkout to take them from. Named one by one: the rest of
# packaging/ is build tooling.
mkdir -p "$SHARE/helpers" "$SHARE/packaging"
cp "$ROOT/helpers/ksyssupervisor-fanhelper" "$SHARE/helpers/"
cp "$ROOT/helpers/ksyssupervisor-diskhelper" "$SHARE/helpers/"
cp "$ROOT/packaging/org.ksyssupervisor.fancontrol.policy" "$SHARE/packaging/"
cp "$ROOT/packaging/org.ksyssupervisor.diskmanager.policy" "$SHARE/packaging/"
# The template of the disk utility's right-click entry: an AppImage has no
# installer to place it, so the application writes it from this on request.
cp "$ROOT/packaging/ksyssupervisor_diskutility.desktop" "$SHARE/packaging/"
# The Markdown viewer's "Open With" entry, for the same reason - in the
# editions that have the viewer.
if [ -f "$SRC/packaging/ksyssupervisor-markdown.desktop" ]; then
    cp "$SRC/packaging/ksyssupervisor-markdown.desktop" "$SHARE/packaging/"
fi
chmod 755 "$SHARE/helpers/ksyssupervisor-fanhelper" \
          "$SHARE/helpers/ksyssupervisor-diskhelper"
mkdir -p "$SHARE/Icons"
cp "$ROOT/Icons/iconblue.svg" "$SHARE/Icons/"
find "$SHARE" -name __pycache__ -type d -prune -exec rm -rf {} +

# ---- trimming ---------------------------------------------------------------

if [ "$PRUNE" = 1 ]; then
    info "Removing Qt modules the application does not use..."
    QT="$SITE/PyQt6/Qt6"
    # Qt WebEngine links a good part of what follows (Qml, Quick, WebChannel,
    # Positioning...): in its edition, what it needs is kept, found the way
    # the loader would find it - each library's NEEDED entries, followed.
    KEEP=""
    if [ "$EDITION" = markdown-engine ]; then
        command -v readelf >/dev/null || die "readelf (binutils) is needed."
        KEEP=$("$PYBIN" - "$QT/lib" <<'PYEOF'
import os, re, subprocess, sys
lib = sys.argv[1]
todo = ["libQt6WebEngineWidgets.so.6", "libQt6WebEngineCore.so.6"]
seen = set()
while todo:
    name = todo.pop()
    if name in seen or not os.path.exists(os.path.join(lib, name)):
        continue
    seen.add(name)
    out = subprocess.run(["readelf", "-d", os.path.join(lib, name)],
                         capture_output=True, text=True).stdout
    todo += re.findall(r"\[(libQt6\w+\.so\.6)\]", out)
print(" ".join(sorted(re.sub(r"^libQt6|\.so\.6$", "", n) for n in seen)))
PYEOF
) || die "Could not work out what Qt WebEngine needs."
        info "Kept for Qt WebEngine: $KEEP"
        # The QML side of the engine is for Qt Quick applications.
        rm -f "$QT/lib/libQt6WebEngineQuick"* "$SITE/PyQt6/QtWebEngineQuick"*
    fi
    # The app uses QtCore, QtGui, QtWidgets, QtOpenGL, QtOpenGLWidgets, QtSvg
    # (the icon) and QtDBus (portals, indirectly). Everything below is reachable
    # from none of them; the smoke test at the end is what proves it.
    for mod in Qml Quick Quick3D QuickWidgets QuickTest QuickControls2 \
               QuickParticles QuickShapes QuickTemplates2 QuickLayouts \
               QuickDialogs2 QuickDialogs2QuickImpl QuickDialogs2Utils \
               QuickEffects QuickVectorImage QuickVectorImageGenerator \
               Multimedia MultimediaWidgets MultimediaQuick SpatialAudio \
               Pdf PdfQuick PdfWidgets Bluetooth Nfc Positioning \
               PositioningQuick Sensors SensorsQuick SerialPort SerialBus \
               WebChannel WebChannelQuick WebSockets WebView Sql Test \
               Designer DesignerComponents Help Charts ChartsQml \
               DataVisualization DataVisualizationQml \
               3DCore 3DRender 3DInput 3DLogic 3DAnimation 3DExtras \
               3DQuick 3DQuickScene2D 3DQuickExtras 3DQuickRender \
               3DQuickInput 3DQuickAnimation Scxml StateMachine \
               RemoteObjects TextToSpeech ShaderTools LabsAnimation \
               LabsFolderListModel LabsQmlModels LabsSettings \
               LabsSharedImage LabsWavefrontMesh LabsPlatform \
               ; do
        case " $KEEP " in *" $mod "*) continue ;; esac
        rm -f "$QT/lib/libQt6${mod}.so"* 2>/dev/null || true
        rm -f "$SITE/PyQt6/Qt${mod}."*.so "$SITE/PyQt6/Qt${mod}.pyi" 2>/dev/null || true
    done
    rm -rf "$QT/qml" "$QT/plugins/multimedia" "$QT/plugins/sqldrivers" \
           "$QT/plugins/designer" "$QT/plugins/qmltooling" \
           "$QT/plugins/position" "$QT/plugins/sensors" \
           "$QT/plugins/webview" "$QT/plugins/texttospeech" \
           "$QT/plugins/renderers" "$QT/plugins/geometryloaders" \
           "$QT/plugins/sceneparsers" 2>/dev/null || true
    if [ "$EDITION" = markdown-engine ]; then
        # The engine's own process, and the only translations it needs:
        # Chromium's, without which it does not start.
        find "$QT/translations" -mindepth 1 -maxdepth 1 \
             ! -name qtwebengine_locales -exec rm -rf {} + 2>/dev/null || true
    else
        rm -rf "${QT:?}/libexec"
        # Translations for a UI that has none of its own.
        rm -rf "${QT:?}/translations"
    fi
    # Development leftovers of no use at runtime.
    find "$SITE/PyQt6" -name '*.pyi' -delete 2>/dev/null || true
    rm -rf "$SITE/PyQt6/bindings" "$SITE/PyQt6/Qt6/include" 2>/dev/null || true
    find "$APPDIR" -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
    find "$PYHOME/lib/python$PY_SERIES" -maxdepth 2 -type d \
         \( -name test -o -name tests -o -name idlelib -o -name turtledemo \
            -o -name tkinter \) -prune -exec rm -rf {} + 2>/dev/null || true
    # Tk: the application has no use for it and it is not small. pip is left
    # alone on purpose - removing it makes the AppDir unusable for the next
    # incremental build, which is a worse trade than the space it saves.
    rm -rf "$APPDIR/usr/share/tcltk" 2>/dev/null || true
fi

# ---- launcher and metadata --------------------------------------------------

info "Writing the launcher..."
cat > "$APPDIR/AppRun" <<EOF
#!/bin/sh
HERE=\$(dirname "\$(readlink -f "\$0")")
export APPDIR="\$HERE"

# The interpreter works out its own prefix from its path, so PYTHONHOME is not
# set - it is cleared, along with PYTHONPATH and the user site directory,
# because a bundle that picks up the host's packages is not a bundle.
unset PYTHONHOME PYTHONPATH
export PYTHONNOUSERSITE=1
export PYTHONDONTWRITEBYTECODE=1
export SSL_CERT_FILE="\$HERE/opt/_internal/certs.pem"

# System OpenGL and graphics drivers stay the host's: bundling them would put
# the GPU stress test on a software rasteriser.
exec "\$HERE/opt/python$PY_SERIES/bin/python$PY_SERIES" \\
     "\$HERE/usr/share/ksyssupervisor/KSysSupervisor.py" "\$@"
EOF
chmod 755 "$APPDIR/AppRun"

cat > "$APPDIR/ksyssupervisor.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=KSysSupervisor
GenericName=Hardware Monitor
Comment=Temperatures, fans, clocks and power, with fan control and stress tests
Exec=AppRun %U
Icon=ksyssupervisor
Terminal=false
Categories=System;Monitor;
Keywords=hardware;sensors;temperature;fan;cpu;gpu;stress;
StartupWMClass=KSysSupervisor
EOF

mkdir -p "$APPDIR/usr/share/applications" \
         "$APPDIR/usr/share/icons/hicolor/scalable/apps"
cp "$APPDIR/ksyssupervisor.desktop" "$APPDIR/usr/share/applications/"
cp "$ROOT/Icons/iconblue.svg" \
   "$APPDIR/usr/share/icons/hicolor/scalable/apps/ksyssupervisor.svg"
cp "$ROOT/Icons/iconblue.svg" "$APPDIR/ksyssupervisor.svg"
ln -sf ksyssupervisor.svg "$APPDIR/.DirIcon"

# ---- smoke test -------------------------------------------------------------

info "Checking the bundle can build its windows..."
SMOKE_EDITION=$EDITION
[ "$SRC" = "$ROOT" ] && SMOKE_EDITION=source
env -u PYTHONPATH -u PYTHONHOME PYTHONNOUSERSITE=1 \
    QT_QPA_PLATFORM=offscreen QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu" \
    "$PYBIN" - "$SHARE" "$SMOKE_EDITION" <<'EOF' || die "The bundle failed its smoke test."
import sys
sys.path.insert(0, sys.argv[1])
import psutil                                       # noqa: F401
from PyQt6.QtCore import QCoreApplication, Qt
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QIcon
from PyQt6.QtOpenGLWidgets import QOpenGLWidget     # noqa: F401
from ksyssupervisor.window import KSysSupervisor
from ksyssupervisor.stresswindow import StressWindow
from ksyssupervisor.fanwindow import FanControlWindow  # noqa: F401
from ksyssupervisor.diskwindow import DiskUtilityWindow  # noqa: F401
from ksyssupervisor import (diskctl, diskentry, fanctl,  # noqa: F401
                            installation, updater)

app = QApplication(sys.argv[:1])
icon = QIcon(sys.argv[1] + "/Icons/iconblue.svg")
assert not icon.isNull(), "the SVG icon plugin was pruned away"
window = KSysSupervisor(dep_report=([], []))
window.close()
stress = StressWindow()
stress._closed = True
stress.close()
assert fanctl.bundled_helper()[0] is not None, "the fan helper was not bundled"
assert diskctl.bundled_helper()[0] is not None, "the disk helper was not bundled"
assert diskentry.render(["x"]), "the right-click entry template was not bundled"

from ksyssupervisor import edition
wanted = sys.argv[2]
if wanted != "source":
    assert edition.current() == wanted, "edition.py says " + edition.current()
if wanted == "standard":
    assert not edition.has_markdown(), "the standard edition has the viewer"
elif edition.has_markdown():
    from ksyssupervisor import mdentry, mdwindow
    assert mdentry.render(["x"]), "the Open With entry template was not bundled"
    import os, tempfile
    from PyQt6.QtCore import QSettings
    scratch = QSettings(os.path.join(tempfile.mkdtemp(), "s.ini"),
                        QSettings.Format.IniFormat)
    viewer = mdwindow.MarkdownWindow(settings=scratch)
    assert viewer.preview.uses_engine == (wanted == "markdown-engine"), \
        "the preview is %s" % mdwindow.engine_status()
    if viewer.preview.uses_engine:
        # The engine has to start its own process and draw math with the
        # bundled KaTeX: a page that renders proves the resources, the
        # locales and the helper process all made it in.
        from PyQt6.QtCore import QTimer
        done = []
        viewer.preview.rendered.connect(lambda n: (done.append(n), app.quit()))
        viewer.editor.setPlainText("Math $x^2$")
        viewer.render()
        QTimer.singleShot(60000, app.quit)
        app.exec()
        assert done, "the web engine did not render a page"
    viewer.editor.document().setModified(False)
    viewer.close()
print("smoke test ok (%s)" % mdwindow.engine_status()
      if edition.has_markdown() else "smoke test ok")
# The sensor worker's threads are still running; this is a check, not a session.
import os
sys.stdout.flush()
os._exit(0)
EOF

# ---- pack -------------------------------------------------------------------

OUT="$OUTDIR/KSysSupervisor-$VERSION$SUFFIX-$ARCH.AppImage"
info "Packing $(basename "$OUT")..."
rm -f "$OUT"
# appimagetool is itself an AppImage; where FUSE is unavailable (a container,
# a flatpak sandbox) it can still run by extracting itself first.
ARCH=$ARCH "$TOOL" --no-appstream "$APPDIR" "$OUT" >/dev/null 2>&1 \
    || ARCH=$ARCH "$TOOL" --appimage-extract-and-run --no-appstream "$APPDIR" "$OUT" \
    || die "appimagetool failed."
chmod 755 "$OUT"

info "Done: $OUT ($(du -h "$OUT" | cut -f1))"
