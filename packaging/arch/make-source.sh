#!/usr/bin/env bash
# Gera o tarball de origem usado pelo PKGBUILD do Arch Linux.
# Uso: packaging/arch/make-source.sh
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VER="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/liveview/__init__.py")"
OUT="$ROOT/packaging/arch/liveview-$VER.tar.gz"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
mkdir -p "$STAGE/liveview-$VER"
cp -a "$ROOT/liveview" "$STAGE/liveview-$VER/"
find "$STAGE/liveview-$VER" -name "__pycache__" -type d -exec rm -rf {} +
find "$STAGE/liveview-$VER" -name "*.pyc" -delete
cp "$ROOT/pyproject.toml" "$ROOT/README.md" "$ROOT/LICENSE" "$ROOT/requirements.txt" "$STAGE/liveview-$VER/"
mkdir -p "$STAGE/liveview-$VER/packaging/icons"
cp "$ROOT/packaging/liveview.desktop" "$ROOT/packaging/liveview.metainfo.xml" "$STAGE/liveview-$VER/packaging/"
cp "$ROOT/packaging/icons/"* "$STAGE/liveview-$VER/packaging/icons/"
tar -C "$STAGE" --sort=name --mtime='UTC 2026-01-01' --owner=0 --group=0 --numeric-owner -czf "$OUT" "liveview-$VER"
echo "$OUT"
sha256sum "$OUT"
