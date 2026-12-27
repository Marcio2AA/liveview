#!/usr/bin/env bash
# Gera LiveView-<versão>-x86_64.AppImage totalmente autocontido:
#   * Python 3.12 portátil (python-build-standalone, glibc 2.17)
#   * PySide6-Essentials + Addons 6.9.3 (manylinux_2_28; do Addons fica só o WebEngine, usado
#     pela interface nova: liveview --nova-interface) + requests/websockets/Pillow/cryptography/yt-dlp
#   * mpv 0.42.0 (build AppImage pkgforge-dev "anylinux", com as libs do próprio mpv)
#   * Deno (runtime JS exigido pelo yt-dlp para desafios do YouTube)
#   * libs auxiliares xcb (libxcb-cursor etc. do Debian buster, glibc <= 2.28)
# As bibliotecas de sistema que devem casar com o hardware ficam de fora: glibc, driver de
# vídeo (GL/EGL/DRM/VA-API/Vulkan), X11/XWayland e servidor de áudio do host.
# O WebEngine também usa do host: NSS/NSPR, ALSA, libgbm, libxkbfile, libxshmfence e afins.
# Uso: packaging/appimage/build.sh
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/liveview/__init__.py")
WORK=${WORK:-$ROOT/build/appimage}
CACHE=${CACHE:-$WORK/cache}
APPDIR=$WORK/AppDir
OUT=${OUT:-$ROOT/dist/LiveView-$VERSION-x86_64.AppImage}
export APPIMAGE_EXTRACT_AND_RUN=1

PBS_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.12.16%2B20261215-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"
DENO_URL="https://github.com/denoland/deno/releases/download/v2.9.9/deno-x86_64-unknown-linux-gnu.zip"
MPV_URL="https://github.com/pkgforge-dev/mpv-AppImage/releases/download/v0.42.0%402026-12-11_1797008334/mpv-v0.42.0-anylinux-x86_64.AppImage"
TOOL_URL="https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage"

mkdir -p "$CACHE" "$ROOT/dist" "$WORK"

fetch() { # url destino
  [ -s "$2" ] || { echo "  baixando $(basename "$2")"; curl -fsSL --retry 3 -o "$2" "$1"; }
}

echo "== ferramentas e fontes"
fetch "$PBS_URL" "$CACHE/python.tar.gz"
fetch "$DENO_URL" "$CACHE/deno.zip"
fetch "$MPV_URL" "$CACHE/mpv.AppImage"
fetch "$TOOL_URL" "$CACHE/appimagetool.AppImage"
chmod +x "$CACHE/appimagetool.AppImage" "$CACHE/mpv.AppImage"

echo "== montando AppDir"
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/lib/liveview" "$APPDIR/usr/share/applications" \
  "$APPDIR/usr/share/icons/hicolor/scalable/apps" "$APPDIR/usr/share/metainfo"

# ---- Python portátil + dependências Python ---------------------------------
tar -xzf "$CACHE/python.tar.gz" -C "$APPDIR/usr/lib/liveview"
PY="$APPDIR/usr/lib/liveview/python/bin/python3.12"
SITE="$APPDIR/usr/lib/liveview/python/lib/python3.12/site-packages"
"$PY" -m pip install --no-cache-dir --no-compile --only-binary=:all: \
  "PySide6-Essentials==6.9.3" "PySide6-Addons==6.9.3" "requests==2.34.2" "websockets==17.4" \
  "Pillow==13.0.0" "cryptography==51.0.1" "yt-dlp==2026.12.12" "yt-dlp-ejs==0.9.0" >/dev/null
# força o wheel manylinux_2_28 da cryptography (pip no Arch pegaria o 2_34)
CRYPT_DIR="$CACHE/cryptography"
mkdir -p "$CRYPT_DIR"
"$PY" -m pip download --no-deps --only-binary=:all: --platform manylinux_2_28_x86_64 \
  --python-version 3.12 --implementation cp --abi cp312 --abi abi3 \
  "cryptography==51.0.1" -d "$CRYPT_DIR" >/dev/null
"$PY" -m pip install --force-reinstall --no-deps --no-compile "$CRYPT_DIR"/*.whl >/dev/null

# limpeza do Python (testes/pip/dev do PySide6)
rm -rf "$APPDIR/usr/lib/liveview/python/lib/python3.12/test" \
       "$APPDIR/usr/lib/liveview/python/lib/python3.12/idlelib" \
       "$APPDIR/usr/lib/liveview/python/lib/python3.12/tkinter" \
       "$APPDIR/usr/lib/liveview/python/lib/python3.12/ensurepip" \
       "$SITE"/pip "$SITE"/pip-*.dist-info "$SITE"/setuptools "$SITE"/setuptools-*.dist-info \
       "$SITE"/pkg_resources "$SITE"/wheel "$SITE"/wheel-*.dist-info \
       "$APPDIR/usr/lib/liveview/python/include" "$APPDIR/usr/lib/liveview/python/share"
PS="$SITE/PySide6"; QT="$PS/Qt"
rm -rf "$PS"/{include,typesystems,scripts,support,doc,glue,examples,__pycache__} "$QT"/{qml,metatypes}
find "$PS" -maxdepth 1 -type f -executable ! -name "*.so" ! -name "libpyside6*.so.*" -delete
find "$PS" -maxdepth 1 -type f -name "*.json" -delete
find "$PS" -name "*.pyi" -delete
find "$PS" -name "__pycache__" -type d -prune -exec rm -rf {} +
# O Addons traz dezenas de módulos: em vez de listar o que sai, listamos o que fica.
# Módulos Python que as duas interfaces importam (WebEngineWidgets puxa Network e PrintSupport):
MODS="Core Gui Widgets Svg SvgWidgets DBus Network PrintSupport WebChannel WebEngineCore WebEngineWidgets"
# Bibliotecas: as dos módulos acima + as que o libQt6WebEngineCore/Widgets carrega (Quick, Qml...):
LIBS="$MODS XcbQpa OpenGL OpenGLWidgets Positioning Qml QmlMeta QmlModels QmlWorkerScript Quick QuickWidgets"
for m in "$PS"/Qt*.abi3.so; do
  n="${m##*/Qt}"; n="${n%%.*}"; [[ " $MODS " == *" $n "* ]] || rm -f "$m"
done
for l in "$QT"/lib/libQt6*.so*; do
  n="${l##*/libQt6}"; n="${n%%.so*}"; [[ " $LIBS " == *" $n "* ]] || rm -f "$l"
done
rm -f "$PS"/libpyside6qml.abi3.so* "$QT"/lib/libav* "$QT"/lib/libsw*   # QML do Python e FFmpeg do QtMultimedia
# WebEngine: processo auxiliar, recursos e só os idiomas pt-BR/en-US (sem as ferramentas de dev)
find "$QT/libexec" -type f ! -name QtWebEngineProcess -delete
find "$QT/translations" -mindepth 1 -maxdepth 1 ! -name qtwebengine_locales -exec rm -rf {} +
find "$QT/translations/qtwebengine_locales" -type f ! -name "pt-BR.pak" ! -name "en-US.pak" -delete
rm -f "$QT"/resources/*devtools* "$QT"/resources/*.debug.*
for d in "$QT"/plugins/*; do
  case "${d##*/}" in
    platforms|platformthemes|platforminputcontexts|xcbglintegrations|imageformats|iconengines) ;;
    *) rm -rf "$d" ;;
  esac
done
find "$QT/plugins/platforms" -type f ! -name libqxcb.so ! -name libqoffscreen.so ! -name libqminimal.so -delete
# plugins cujas bibliotecas (QtPdf, QtVirtualKeyboard) não vão no pacote
rm -f "$QT/plugins/imageformats/libqpdf.so" "$QT/plugins/platforminputcontexts/libqtvirtualkeyboardplugin.so"

# código do LiveView
cp -a "$ROOT/liveview" "$SITE/liveview"
find "$SITE/liveview" -name "__pycache__" -type d -exec rm -rf {} +
find "$SITE/liveview" -name "*.pyc" -delete

# ---- Deno (runtime JS do yt-dlp) --------------------------------------------
mkdir -p "$APPDIR/usr/lib/liveview/deno"
unzip -oq "$CACHE/deno.zip" -d "$APPDIR/usr/lib/liveview/deno"
chmod +x "$APPDIR/usr/lib/liveview/deno/deno"

# ---- mpv autocontido (pkgforge-dev anylinux AppImage) -----------------------
mkdir -p "$WORK/mpv-extract"
( cd "$WORK/mpv-extract" && rm -rf AppDir squashfs-root && "$CACHE/mpv.AppImage" --appimage-extract >/dev/null 2>&1 )
cp -a "$WORK/mpv-extract/AppDir" "$APPDIR/usr/lib/liveview/mpv"
rm -f "$APPDIR/usr/lib/liveview/mpv"/bin/*.hook
rm -f "$APPDIR/usr/lib/liveview/mpv/.DirIcon" "$APPDIR/usr/lib/liveview/mpv/mpv.png" "$APPDIR/usr/lib/liveview/mpv/mpv.desktop"

# ---- libs auxiliares xcb (Debian buster, glibc <= 2.28) ---------------------
mkdir -p "$APPDIR/usr/lib/liveview/xcb-libs"
XCB="$APPDIR/usr/lib/liveview/xcb-libs"
for url in \
  "https://archive.debian.org/debian/pool/main/x/xcb-util-cursor/libxcb-cursor0_0.1.1-4_amd64.deb" \
  "https://archive.debian.org/debian/pool/main/x/xcb-util-wm/libxcb-icccm4_0.4.1-1.1_amd64.deb" \
  "https://archive.debian.org/debian/pool/main/x/xcb-util-image/libxcb-image0_0.4.0-1+b3_amd64.deb" \
  "https://archive.debian.org/debian/pool/main/x/xcb-util-keysyms/libxcb-keysyms1_0.4.0-1+b2_amd64.deb" \
  "https://archive.debian.org/debian/pool/main/x/xcb-util-renderutil/libxcb-render-util0_0.3.9-1+b1_amd64.deb" \
  "https://archive.debian.org/debian/pool/main/x/xcb-util/libxcb-util1_0.4.0-1+b1_amd64.deb"; do
  deb="$CACHE/$(basename "$url")"
  fetch "$url" "$deb"
  tmp=$(mktemp -d)
  ( cd "$tmp" && ar x "$deb" && tar -xf data.tar.* )
  find "$tmp" -name "*.so*" -type f -exec cp -a {} "$XCB/" \;
  rm -rf "$tmp"
done
# o carregador procura pelo SONAME (libxcb-cursor.so.0), não pelo nome completo do arquivo
for lib in "$XCB"/*.so.*.*.*; do
  name="$(basename "$lib")"
  ln -sf "$name" "$XCB/${name%.*.*}"
done

# ---- AppRun, .desktop, ícones, metainfo -------------------------------------
cat > "$APPDIR/AppRun" <<'RUN'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
export PATH="$HERE/usr/lib/liveview/deno:$HERE/usr/lib/liveview/python/bin:$PATH"
export PYTHONNOUSERSITE=1
export PYTHONDONTWRITEBYTECODE=1
export LIVEVIEW_MPV="$HERE/usr/lib/liveview/mpv/AppRun"
export LD_LIBRARY_PATH="$HERE/usr/lib/liveview/xcb-libs${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export QT_QPA_PLATFORM_PLUGIN_PATH="$HERE/usr/lib/liveview/python/lib/python3.12/site-packages/PySide6/Qt/plugins"
export XDG_DATA_DIRS="$HERE/usr/share:${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
exec "$HERE/usr/lib/liveview/python/bin/python3.12" -P -m liveview "$@"
RUN
chmod +x "$APPDIR/AppRun"

cp "$ROOT/packaging/liveview.desktop" "$APPDIR/liveview.desktop"
cp "$ROOT/packaging/icons/liveview-256.png" "$APPDIR/liveview.png"
cp "$ROOT/packaging/icons/liveview-256.png" "$APPDIR/.DirIcon"
cp "$ROOT/packaging/liveview.desktop" "$APPDIR/usr/share/applications/"
cp "$ROOT/packaging/liveview.metainfo.xml" "$APPDIR/usr/share/metainfo/"
cp "$ROOT/packaging/icons/liveview.svg" "$APPDIR/usr/share/icons/hicolor/scalable/apps/"
for size in 128 256 512; do
  mkdir -p "$APPDIR/usr/share/icons/hicolor/${size}x${size}/apps"
  cp "$ROOT/packaging/icons/liveview-$size.png" "$APPDIR/usr/share/icons/hicolor/${size}x${size}/apps/liveview.png"
done
cp "$ROOT/LICENSE" "$APPDIR/usr/share/liveview-LICENSE"

echo "== smoke test do AppDir"
"$APPDIR/AppRun" --version
"$APPDIR/usr/lib/liveview/mpv/AppRun" --version | head -1
"$APPDIR/usr/lib/liveview/deno/deno" --version | head -1
# nenhuma biblioteca do Qt que ficou pode apontar para outra que foi removida
FALTAM=$(find "$PS" -type f \( -name "*.so*" -o -name QtWebEngineProcess \) -exec ldd {} + 2>/dev/null \
  | awk '/not found/ {print $1}' | sort -u || true)
if grep -E '^lib(Qt6|pyside6|shiboken6|icu)' <<<"$FALTAM"; then
  echo "ERRO: bibliotecas do Qt acima são usadas, mas foram removidas do pacote" >&2; exit 1
fi
[ -z "$FALTAM" ] || echo "  aviso: faltam neste sistema (não vão no pacote):" $FALTAM
QT_QPA_PLATFORM=offscreen PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 timeout 90 \
  "$PY" -P "$ROOT/packaging/appimage/testa_webengine.py" "$SITE/liveview/nova/pagina/index.html" || {
  echo "ERRO: o WebEngine do pacote não abriu a página de teste (veja as mensagens acima)" >&2; exit 1; }

echo "== empacotando AppImage"
# o empacotador recusa arquivos que outros usuários não conseguem ler (umask restritivo)
chmod -R a+rX "$APPDIR"
du -sh "$APPDIR"
TMP_OUT="$OUT.tmp.$$"
ARCH=x86_64 "$CACHE/appimagetool.AppImage" --no-appstream "$APPDIR" "$TMP_OUT"
mv -f "$TMP_OUT" "$OUT"
ls -lh "$OUT"
