#!/usr/bin/env bash
# Gera o pacote Arch Linux a partir do código atual (tarball + PKGBUILD + .SRCINFO).
# Uso (como usuário comum, dentro do Arch Linux): packaging/arch/build-package.sh
set -euo pipefail
cd "$(dirname "$0")"
VER=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' ../../liveview/__init__.py)
rm -f liveview-*.tar.gz liveview-*-any.pkg.tar.zst
./make-source.sh >/dev/null
HASH=$(sha256sum "liveview-$VER.tar.gz" | awk '{print $1}')
# Mantém o PKGBUILD sempre na versão do código (evita quebrar o build ao esquecer o bump).
sed -i "s|^pkgver=.*|pkgver=$VER|" PKGBUILD
sed -i "s|^sha256sums=.*|sha256sums=('$HASH')|" PKGBUILD
makepkg --printsrcinfo > .SRCINFO
makepkg -f --nodeps
ls -lh "liveview-$VER-1-any.pkg.tar.zst"
