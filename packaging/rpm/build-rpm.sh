#!/usr/bin/env bash
# Construit le RPM autonome de any2s3 pour RHEL 9 (x86_64, Python 3.11).
#
# Fonctionne sur n'importe quel Linux avec python3, pip et rpmbuild : les dépendances
# sont téléchargées pour la plateforme cible (cp311, manylinux x86_64), pas pour
# la machine de construction.
#
#   packaging/rpm/build-rpm.sh [release]      → dist/any2s3-<version>-<release>.el9.x86_64.rpm
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
RELEASE="${1:-1}"
VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' "$ROOT/pyproject.toml" | head -1)"
PYVER=3.11
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
STAGE="$WORK/staging"
mkdir -p "$STAGE/lib" "$ROOT/dist"

command -v rpmbuild >/dev/null || { echo "rpmbuild introuvable (dnf install rpm-build / apt install rpm)" >&2; exit 1; }
[ -f "$ROOT/src/any2s3/web/static/index.html" ] || { echo "interface non construite : cd web && npm ci && npm run build" >&2; exit 1; }

echo "==> roue any2s3 $VERSION"
python3 -m pip wheel --no-deps -q -w "$WORK/wheels" "$ROOT"
rm -rf "$ROOT/build"

echo "==> dépendances pour CPython $PYVER manylinux x86_64"
python3 -m pip install -q --no-compile --target "$STAGE/lib" \
    --platform manylinux2014_x86_64 --platform manylinux_2_28_x86_64 --platform manylinux_2_34_x86_64 \
    --implementation cp --python-version "$PYVER" --only-binary=:all: \
    -c "$ROOT/packaging/rpm/constraints.txt" \
    "$(ls "$WORK"/wheels/any2s3-*.whl)[web]"
rm -rf "$STAGE/lib/bin"

# byte-code pré-compilé si un python3.11 est disponible (démarrage plus rapide)
if command -v python3.11 >/dev/null; then
    python3.11 -m compileall -q -j 0 "$STAGE/lib" >/dev/null || true
fi

echo "==> fichiers du paquet"
cp "$ROOT/packaging/rpm/any2s3.sh" "$ROOT/packaging/rpm/any2s3-main.py" "$ROOT/packaging/rpm/any2s3.service" "$STAGE/"
cp "$ROOT/deploy/nginx/any2s3.conf" "$STAGE/nginx-any2s3.conf"
cp "$ROOT/README.fr.md" "$ROOT/README.md" "$ROOT/LICENSE" "$STAGE/"
cat > "$STAGE/server.yaml" <<'EOF'
# Réglages de l'interface web any2s3 (relus au redémarrage : systemctl restart any2s3)
host: 127.0.0.1          # 0.0.0.0 pour écouter sur le réseau (préférer nginx en HTTPS devant)
port: 8080
secure_cookies: false    # true dès que l'accès passe par HTTPS
session_hours: 12
browse_roots:            # répertoires que l'explorateur de l'interface peut parcourir
  - /mnt
resume_on_start: true    # relance les tâches interrompues par un arrêt du service ou un reboot
EOF
# modèle de profil, extrait du code sans l'importer (aucune dépendance requise ici)
python3 - "$ROOT/src/any2s3/cli.py" > "$STAGE/profil-exemple.yaml" <<'PY'
import ast, sys
tree = ast.parse(open(sys.argv[1], encoding="utf-8").read())
val = next(n.value for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "TEMPLATE")
tpl = (val.args[0] if isinstance(val, ast.Call) else val).value   # TEMPLATE = N_("""…""") depuis la 0.10
print(tpl.format(name="exemple"), end="")
PY

tar -C "$WORK" -czf "$WORK/any2s3-$VERSION-staging.tar.gz" staging

echo "==> rpmbuild"
mkdir -p "$WORK/rpmbuild/SOURCES"
cp "$WORK/any2s3-$VERSION-staging.tar.gz" "$WORK/rpmbuild/SOURCES/"
rpmbuild -bb --quiet \
    --define "_topdir $WORK/rpmbuild" \
    --define "_unitdir /usr/lib/systemd/system" \
    --define "_sharedstatedir /var/lib" \
    --define "dist .el9" \
    --define "any2s3_version $VERSION" \
    --define "any2s3_release $RELEASE" \
    --define "any2s3_date $(LC_ALL=C date '+%a %b %d %Y')" \
    "$ROOT/packaging/rpm/any2s3.spec"

RPM="$(find "$WORK/rpmbuild/RPMS" -name '*.rpm' | head -1)"
cp "$RPM" "$ROOT/dist/"
echo "==> $ROOT/dist/$(basename "$RPM") ($(du -h "$RPM" | cut -f1))"
