#!/usr/bin/env bash
# Construit l'ISO d'installation any2s3 (Rocky Linux 9 + any2s3, hors ligne).
# À lancer sur Rocky/Alma/RHEL 9 en root (ou dans un conteneur rockylinux:9 --privileged) :
#
#   iso/build-iso.sh dist/any2s3-0.3.0-1.el9.x86_64.rpm      → dist/any2s3-0.3.0-rocky9-x86_64.iso
#
# Variables : ROOT_PASSWORD (défaut « any2s3 »), BOOT_ISO (ISO de boot Rocky déjà téléchargée).
set -euo pipefail

RPM="$(readlink -f "${1:?usage : iso/build-iso.sh <any2s3.rpm>}")"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="$(rpm -qp --qf '%{VERSION}' "$RPM")"
ROOT_PASSWORD="${ROOT_PASSWORD:-any2s3}"
WORK="$(mktemp -d /var/tmp/any2s3-iso.XXXX)"
trap 'rm -rf "$WORK"' EXIT
OUT="$ROOT/dist/any2s3-$VERSION-rocky9-x86_64.iso"
MIRROR="${MIRROR:-https://download.rockylinux.org/pub/rocky/9}"

dnf install -y -q lorax xorriso createrepo_c dnf-plugins-core openssl >/dev/null

echo "==> ISO de démarrage Rocky 9"
if [ -z "${BOOT_ISO:-}" ]; then
    BOOT_ISO="$WORK/boot.iso"
    curl -fsSL -o "$BOOT_ISO" "$MIRROR/isos/x86_64/Rocky-9-latest-x86_64-boot.iso"
    curl -fsSL -o "$WORK/CHECKSUM" "$MIRROR/isos/x86_64/CHECKSUM"
    REAL="$(grep -o 'Rocky-9\.[0-9]*-x86_64-boot.iso' "$WORK/CHECKSUM" | head -1)"
    EXPECTED="$(grep "($REAL)" "$WORK/CHECKSUM" | awk '{print $NF}')"
    echo "$EXPECTED  $BOOT_ISO" | sha256sum -c -
fi

echo "==> dépôt de paquets embarqué (installation minimale + any2s3)"
REPO="$WORK/any2s3-repo"
mkdir -p "$REPO/Packages" "$WORK/installroot"
PKGS=(@core kernel nginx firewalld chrony openssh-server openssl curl nfs-utils cifs-utils
      policycoreutils-python-utils glibc-langpack-fr glibc-langpack-en langpacks-core-fr
      lvm2 xfsprogs dosfstools grub2-pc grub2-pc-modules grub2-efi-x64 grub2-tools-efi shim-x64 efibootmgr
      python3.11 util-linux shadow-utils systemd open-vm-tools cloud-utils-growpart)
dnf install -y --installroot="$WORK/installroot" --releasever=9 --setopt=reposdir=/etc/yum.repos.d --setopt=varsdir=/etc/dnf/vars \
    --setopt=install_weak_deps=False --setopt=cachedir="$WORK/cache" --downloadonly \
    --exclude='linux-firmware*' --exclude='*-firmware' \
    --downloaddir="$REPO/Packages" "${PKGS[@]}" >/dev/null
cp "$RPM" "$REPO/Packages/"
COMPS="$(find /var/cache/dnf "$WORK/cache" -name '*comps*BaseOS*.xml*' 2>/dev/null | head -1)"
if [ -z "$COMPS" ]; then
    dnf makecache -q --repo baseos >/dev/null
    COMPS="$(find /var/cache/dnf -name '*comps*BaseOS*.xml*' | head -1)"
fi
case "$COMPS" in
    *.xz) xz -dc "$COMPS" > "$WORK/comps.xml" ;;
    *.gz) gzip -dc "$COMPS" > "$WORK/comps.xml" ;;
    *) cp "$COMPS" "$WORK/comps.xml" ;;
esac
echo "    ISO de démarrage : $(du -h "$BOOT_ISO" | cut -f1) ; plus gros paquets :"
{ ls -S -s --block-size=M "$REPO/Packages" | head -12 | sed 's/^/      /'; } || true
createrepo_c -q -g "$WORK/comps.xml" "$REPO"
echo "    $(ls "$REPO/Packages" | wc -l) paquets, $(du -sh "$REPO" | cut -f1)"

echo "==> kickstart"
HASH="$(openssl passwd -6 "$ROOT_PASSWORD")"
sed -e "s|@ROOT_PASSWORD_HASH@|$HASH|" -e "s|@ROOT_PASSWORD_HINT@|$ROOT_PASSWORD|" \
    "$ROOT/iso/ks.cfg" > "$WORK/ks.cfg"
ksvalidator "$WORK/ks.cfg" 2>/dev/null || true

echo "==> ISO finale"
mkdir -p "$ROOT/dist"
MKKS_ARGS=(--ks "$WORK/ks.cfg" --add "$REPO"
           -R "Install Rocky Linux" "Installer any2s3 (EFFACE le premier disque) - Rocky Linux"
           -R "Test this media & install Rocky Linux" "Tester le support puis installer any2s3 - Rocky Linux")
if [[ "$(mkksiso --help 2>&1)" == *--rm-args* ]]; then
    MKKS_ARGS+=(--rm-args "rd.live.check")
fi
rm -f "$OUT"
mkksiso "${MKKS_ARGS[@]}" "$BOOT_ISO" "$OUT"
implantisomd5 "$OUT" >/dev/null 2>&1 || true
echo "==> $OUT ($(du -h "$OUT" | cut -f1))"
