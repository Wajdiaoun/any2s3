#!/bin/bash
# Construit l'OVA any2s3 à partir du disque d'une VM installée avec l'ISO
# (installeur démarré avec le paramètre « any2s3.ova », jamais redémarrée ensuite).
#
#   iso/build-ova.sh <disque.qcow2> <version> [dossier de sortie]
#
# Produit <sortie>/any2s3-<version>-x86_64.ova : descripteur OVF, manifeste SHA-256
# et disque VMDK « streamOptimized » (format attendu par vCenter, ESXi et ovftool).
set -euo pipefail

DISK=${1:?disque qcow2 attendu}
VERSION=${2:?version attendue}
OUT=${3:-dist}
HERE=$(cd "$(dirname "$0")" && pwd)
NAME="any2s3-$VERSION-x86_64"
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

command -v qemu-img >/dev/null || { echo "qemu-img est nécessaire" >&2; exit 1; }
mkdir -p "$OUT"

echo "==> disque VMDK streamOptimized"
VMDK="$NAME-disk1.vmdk"
qemu-img convert -p -O vmdk -o subformat=streamOptimized,adapter_type=lsilogic "$DISK" "$WORK/$VMDK"

CAPACITY=$(qemu-img info --output=json "$DISK" | python3 -c 'import json,sys; print(json.load(sys.stdin)["virtual-size"])')
POPULATED=$(qemu-img info --output=json "$DISK" | python3 -c 'import json,sys; print(json.load(sys.stdin)["actual-size"])')
FILE_SIZE=$(stat -c %s "$WORK/$VMDK")

echo "==> descripteur OVF"
sed -e "s/@VERSION@/$VERSION/g" -e "s/@DISK_FILE@/$VMDK/g" -e "s/@DISK_FILE_SIZE@/$FILE_SIZE/g" \
    -e "s/@DISK_CAPACITY@/$CAPACITY/g" -e "s/@DISK_POPULATED@/$POPULATED/g" \
    "$HERE/any2s3.ovf.in" > "$WORK/$NAME.ovf"
if grep -q '@[A-Z_]*@' "$WORK/$NAME.ovf"; then
    echo "variable non remplacée dans l'OVF" >&2; exit 1
fi
python3 -c 'import sys, xml.etree.ElementTree as ET; ET.parse(sys.argv[1])' "$WORK/$NAME.ovf"

echo "==> manifeste"
(cd "$WORK" && for f in "$NAME.ovf" "$VMDK"; do
    echo "SHA256($f)= $(sha256sum "$f" | cut -d' ' -f1)"
done) > "$WORK/$NAME.mf"

echo "==> archive OVA (l'OVF doit être le premier fichier)"
tar -C "$WORK" --format=ustar --owner=0 --group=0 --numeric-owner --mode=0644 \
    -cf "$OUT/$NAME.ova" "$NAME.ovf" "$NAME.mf" "$VMDK"
tar -tvf "$OUT/$NAME.ova"
echo "==> $OUT/$NAME.ova ($(du -h "$OUT/$NAME.ova" | cut -f1))"
