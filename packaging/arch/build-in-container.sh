#!/usr/bin/env bash
# Constrói o pacote Arch Linux dentro do contêiner archlinux:latest (usado no CI).
# O repositório é montado em /src; o pacote final é copiado para /src/dist/.
set -euo pipefail
pacman -Sy --noconfirm --needed base-devel python python-build python-installer python-wheel python-setuptools
if ! id builder >/dev/null 2>&1; then
  useradd -m builder
  echo 'builder ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/builder
fi
chown -R builder:builder /src
su builder -c 'bash /src/packaging/arch/build-package.sh'
mkdir -p /src/dist
cp -f /src/packaging/arch/liveview-*-any.pkg.tar.zst /src/dist/
chown -R builder:builder /src/dist
ls -lh /src/dist/liveview-*-any.pkg.tar.zst
