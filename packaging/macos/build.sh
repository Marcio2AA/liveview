#!/usr/bin/env bash
# Gera o pacote do LiveView para macOS ARM64 (Apple Silicon):
#   dist/LiveView-<versão>-macos-arm64.dmg  (app ad-hoc assinado, sem notarização)
#
# Requer: macOS arm64, Python 3.12, Homebrew (para mpv/dylibbundler), acesso à internet.
# Uso: packaging/macos/build.sh
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/liveview/__init__.py")
WORK=${WORK:-$ROOT/build/macos}
CACHE=$WORK/cache
DIST=$ROOT/dist
mkdir -p "$WORK" "$CACHE" "$DIST"

ARCH=$(uname -m)
if [ "$ARCH" != "arm64" ]; then
  echo "ERRO: este build deve rodar em macOS ARM64 (uname -m = $ARCH)." >&2
  exit 1
fi

DENO_URL=${LIVEVIEW_DENO_URL:-https://github.com/denoland/deno/releases/download/v2.9.9/deno-aarch64-apple-darwin.zip}

fetch() { # url destino
  [ -s "$2" ] || { echo "  baixando $(basename "$2")"; curl -fsSL --retry 3 -o "$2" "$1"; }
}

echo "== dependências Python"
export PIP_DISABLE_PIP_VERSION_CHECK=1
python3 -m pip install --upgrade --no-cache-dir \
  "PySide6-Essentials==6.9.3" "PySide6-Addons==6.9.3" "requests==2.34.2" "websockets==17.4" \
  "Pillow==13.0.0" "cryptography==51.0.1" "yt-dlp==2026.12.12" "yt-dlp-ejs==0.9.0" \
  "pyinstaller==6.22.3"

echo "== mpv (libmpv) e dylibbundler via Homebrew"
if ! command -v brew >/dev/null 2>&1; then
  echo "ERRO: Homebrew não encontrado." >&2
  exit 1
fi
if ! brew list --versions mpv >/dev/null 2>&1; then
  brew install mpv
fi
if ! command -v dylibbundler >/dev/null 2>&1; then
  brew install dylibbundler
fi
MPV_PREFIX=$(brew --prefix mpv)
LIBMPV=$(find "$MPV_PREFIX/lib" -maxdepth 1 -name 'libmpv*.dylib' | head -1 || true)
if [ -z "$LIBMPV" ] || [ ! -f "$LIBMPV" ]; then
  echo "ERRO: libmpv não encontrada em $MPV_PREFIX/lib" >&2
  ls -la "$MPV_PREFIX/lib" >&2 || true
  exit 1
fi
echo "  libmpv: $LIBMPV"

echo "== Deno (runtime JS do yt-dlp)"
DENO_ZIP="$CACHE/deno.zip"
fetch "$DENO_URL" "$DENO_ZIP"
DENO_DIR="$WORK/deno"
if [ ! -x "$DENO_DIR/deno" ]; then
  rm -rf "$DENO_DIR"
  mkdir -p "$DENO_DIR"
  unzip -oq "$DENO_ZIP" -d "$DENO_DIR"
  chmod +x "$DENO_DIR/deno"
fi
"$DENO_DIR/deno" --version | head -1

echo "== PyInstaller"
rm -rf "$WORK/dist" "$WORK/work"
export LIVEVIEW_BUNDLE_LIBMPV=""
export LIVEVIEW_BUNDLE_DENO="$DENO_DIR/deno"
export LIVEVIEW_ICON="$ROOT/packaging/icons/liveview.icns"
python3 -m PyInstaller --noconfirm --clean \
  --distpath "$WORK/dist" --workpath "$WORK/work" \
  "$ROOT/packaging/pyinstaller/liveview.spec"

APP="$WORK/dist/LiveView.app"
if [ ! -d "$APP" ]; then
  echo "ERRO: LiveView.app não foi gerado" >&2
  ls -la "$WORK/dist" >&2 || true
  exit 1
fi
BIN="$APP/Contents/MacOS/LiveView"

echo "== arquivos da interface nova (WebEngine + página)"
for nome in QtWebEngineProcess QtWebEngineCore qtwebengine_resources.pak icudtl.dat pt-BR.pak en-US.pak; do
  if [ -z "$(find "$APP" -type f -name "$nome" -print -quit)" ]; then
    echo "ERRO: $nome não está no app" >&2
    exit 1
  fi
done
if [ -z "$(find "$APP" -type f -path '*/liveview/nova/pagina/index.html' -print -quit)" ]; then
  echo "ERRO: a página da interface nova não está no app" >&2
  exit 1
fi

echo "== empacotando libmpv e dependências no .app"
FRAMEWORKS="$APP/Contents/Frameworks"
mkdir -p "$FRAMEWORKS"
# O dylibbundler recebe uma cópia FORA do app (se o arquivo de entrada estiver no
# mesmo diretório de destino, ele pode apagar a si mesmo ao copiar dependências).
LIBMPV_FIXED="$WORK/libmpv-input.dylib"
cp -L "$LIBMPV" "$LIBMPV_FIXED"
chmod u+w "$LIBMPV_FIXED"
# dylibbundler copia as dependências do Homebrew para uma pasta à parte e reescreve
# os caminhos; só depois copiamos para Frameworks (sem apagar o Python.framework do
# PyInstaller — por isso NÃO usar -od apontando para Contents/Frameworks).
MPV_LIBS="$WORK/mpv-libs"
rm -rf "$MPV_LIBS"
mkdir -p "$MPV_LIBS"
dylibbundler -cd -b -x "$LIBMPV_FIXED" -d "$MPV_LIBS" \
  -p "@executable_path/../Frameworks/" >/dev/null
cp -af "$MPV_LIBS"/. "$FRAMEWORKS"/
cp -f "$LIBMPV_FIXED" "$FRAMEWORKS/libmpv.2.dylib"
chmod u+w "$FRAMEWORKS/libmpv.2.dylib"
# garante o Deno executável onde o app procura (Frameworks ou MacOS)
DENO_FOUND=$(find "$APP" -type f -name deno | head -1 || true)
if [ -z "$DENO_FOUND" ]; then
  cp "$DENO_DIR/deno" "$APP/Contents/MacOS/deno"
  DENO_FOUND="$APP/Contents/MacOS/deno"
fi
chmod +x "$DENO_FOUND"
echo "  deno no app: $DENO_FOUND"
echo "  libs: $(find "$FRAMEWORKS" -maxdepth 1 -name '*.dylib' | wc -l | tr -d ' ') dylibs"

echo "== normalizando LC_RPATH duplicados (dyld recusa rpaths repetidos)"
python3 - "$FRAMEWORKS" "$MPV_LIBS" <<'PY'
import collections
import re
import subprocess
import sys
from pathlib import Path

frameworks = Path(sys.argv[1])
mpv_libs = Path(sys.argv[2])
files = [frameworks / "libmpv.2.dylib"]
if mpv_libs.is_dir():
    files += list(mpv_libs.glob("*.dylib"))
for f in files:
    if not f.is_file():
        continue
    out = subprocess.run(["otool", "-l", str(f)], capture_output=True, text=True).stdout
    rpaths = re.findall(r"cmd LC_RPATH.*?path (.*?) \(offset", out, re.S)
    counts = collections.Counter(rpaths)
    for path, count in counts.items():
        if count > 1:
            # remove todas as ocorrências e adiciona uma só
            for _ in range(count):
                subprocess.run(["install_name_tool", "-delete_rpath", path, str(f)],
                               capture_output=True)
            subprocess.run(["install_name_tool", "-add_rpath", path, str(f)],
                           capture_output=True)
            print(f"  {f.name}: LC_RPATH duplicado removido ({count}x {path})")
subprocess.run(["install_name_tool", "-id", "@executable_path/../Frameworks/libmpv.2.dylib",
                str(frameworks / "libmpv.2.dylib")], capture_output=True)
PY

echo "== diagnóstico das dependências do libmpv"
otool -L "$FRAMEWORKS/libmpv.2.dylib" | head -40 || true
MISSING=0
for f in "$FRAMEWORKS/libmpv.2.dylib" "$MPV_LIBS"/*.dylib; do
  [ -f "$f" ] || continue
  otool -L "$f" | tail -n +2 | awk '{print $1}' | while read -r dep; do
    case "$dep" in
      @executable_path/../Frameworks/*)
        base="${dep##*/}"
        if [ ! -f "$FRAMEWORKS/$base" ]; then echo "  FALTA: $base (requerido por $(basename "$f"))"; fi
        ;;
      /System/*|/usr/lib/*|@rpath/*|@loader_path/*) ;;
      *) echo "  dep externa: $dep (em $(basename "$f"))" ;;
    esac
  done
done

echo "== assinatura ad-hoc"
# re-assina dylibs/executáveis modificados (Apple Silicon exige assinatura válida)
find "$APP/Contents/Frameworks" -type f -name "*.dylib" -print0 2>/dev/null \
  | xargs -0 -I{} codesign --force --sign - {} >/dev/null 2>&1 || true
codesign --force --sign - "$DENO_FOUND" >/dev/null 2>&1 || true
codesign --force --deep --sign - "$APP"
codesign --verify --deep --strict --verbose=2 "$APP" 2>&1 | tail -8 || true

echo "== autoteste do pacote (libmpv + render + vídeo local)"
SELF_OUT="$WORK/selftest.json"
rm -f "$SELF_OUT"
set +e
LIVEVIEW_SELFTEST_OUT="$SELF_OUT" "$BIN" --self-test "$ROOT/tests/assets/sample.mp4" --self-test-out "$SELF_OUT"
RC=$?
set -e
if [ -f "$SELF_OUT" ]; then cat "$SELF_OUT"; echo; fi
if [ "$RC" -ne 0 ]; then
  echo "ERRO: autoteste falhou (código $RC)" >&2
  exit "$RC"
fi

echo "== autoteste da interface nova (página + vídeo local)"
if ! "$BIN" --nova-interface --self-test "$ROOT/tests/assets/sample.mp4"; then
  echo "ERRO: autoteste da interface nova falhou" >&2
  exit 1
fi

echo "== criando o DMG"
STAGE="$WORK/dmg"
rm -rf "$STAGE"
mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/LiveView.app"
ln -s /Applications "$STAGE/Applications"
DMG="$DIST/LiveView-$VERSION-macos-arm64.dmg"
rm -f "$DMG"
hdiutil create -volname "LiveView $VERSION" -srcfolder "$STAGE" -ov -format UDZO "$DMG" >/dev/null
ls -lh "$DMG"
echo "== pronto"
