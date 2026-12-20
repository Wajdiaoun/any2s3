#!/usr/bin/env bash
# Prépare une nouvelle version : numéro mis à jour partout, interface reconstruite,
# commit et tag. Le push du tag déclenche la publication de la release et de son RPM.
#
#   scripts/release.sh 0.2.1        puis   git push origin main && git push origin v0.2.1
#
# Avant de lancer : ajouter une section « ## [0.2.1] - AAAA-MM-JJ » en tête du CHANGELOG.md.
set -euo pipefail

NEW="${1:?usage : scripts/release.sh <version, ex. 0.2.1>}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

[[ "$NEW" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "version invalide : $NEW (format 1.2.3)" >&2; exit 1; }
git diff --quiet && git diff --cached --quiet || { echo "des modifications ne sont pas committées" >&2; exit 1; }
git rev-parse -q --verify "refs/tags/v$NEW" >/dev/null && { echo "le tag v$NEW existe déjà" >&2; exit 1; }
grep -q "^## \[$NEW\]" CHANGELOG.md || { echo "CHANGELOG.md : ajouter d'abord la section « ## [$NEW] - $(date +%F) »" >&2; exit 1; }

sed -i "s/^version = \".*\"/version = \"$NEW\"/" pyproject.toml
sed -i "s/^__version__ = \".*\"/__version__ = \"$NEW\"/" src/nfs2s3/__init__.py
sed -i "0,/\"version\": \".*\"/s//\"version\": \"$NEW\"/" web/package.json

(cd web && npm ci --no-audit --no-fund >/dev/null && npm run build >/dev/null)
python3 -m pytest -q -p no:cacheprovider

git add -A
git commit -m "Version $NEW"
git tag -a "v$NEW" -m "nfs2s3 $NEW"
echo
echo "Version $NEW prête. Publier : git push origin main && git push origin v$NEW"
