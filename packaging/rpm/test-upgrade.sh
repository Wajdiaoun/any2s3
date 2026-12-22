#!/bin/bash
# Test réel du passage nfs2s3 (0.6) → any2s3, dans un Rocky Linux 9 démarré avec systemd.
#
#   packaging/rpm/test-upgrade.sh <nfs2s3-0.6.x.rpm> <any2s3-x.y.z.rpm>
#
# Scénario : nfs2s3 installé et utilisé comme en production (service activé, administrateur,
# secret chiffré, réglages modifiés, fichier env, source lisible par un groupe), une copie
# bridée en cours ; installation du RPM any2s3 par-dessus, puis vérification que tout est
# repris : utilisateur (même UID, mêmes groupes), réglages, compte, secret, service, copie
# qui reprend là où elle en était et se termine avec des objets identiques à la source.
set -euo pipefail

OLD_RPM="$1"
NEW_RPM="$2"
API=http://127.0.0.1:8080
PASS=motdepasse-solide-0123
NAME=reprise
NFILES=30

step() { printf '\n==> %s\n' "$*"; }
fail() { echo "ÉCHEC : $*" >&2; exit 1; }
json() { python3.11 -c "import json,sys; d=json.load(sys.stdin); print($1)"; }

login() {   # $1 : valeur de l'en-tête X-Requested-With
    rm -f /tmp/cj
    curl -sf -c /tmp/cj -H "X-Requested-With: $1" -H 'Content-Type: application/json' \
         -d "{\"username\":\"admin\",\"password\":\"$PASS\"}" $API/api/auth/login >/dev/null
}
api() {     # api <méthode> <chemin> [corps JSON] [en-tête]
    curl -sf -b /tmp/cj -X "$1" -H "X-Requested-With: ${4:-any2s3}" -H 'Content-Type: application/json' \
         ${3:+-d "$3"} "$API$2"
}
wait_api() {
    for _ in $(seq 1 60); do curl -sf $API/api/health >/dev/null 2>&1 && return 0; sleep 1; done
    journalctl -u any2s3 -u nfs2s3 --no-pager | tail -40
    fail "l'interface ne répond pas"
}
done_count() { api GET /api/jobs/$NAME "" "$1" | json 'd["counts"].get("done",{}).get("files",0)'; }

step "S3 de test (serveur sur disque, sans dépendance)"
mkdir -p /srv/s3
cat > /tmp/s3.py <<'PY'
import sys, time
sys.path.insert(0, "/w/tests")
from s3disk import S3DiskServer
S3DiskServer("/srv/s3", port=9000).start()
while True:
    time.sleep(3600)
PY
nohup python3.11 /tmp/s3.py >/tmp/s3.log 2>&1 &
for _ in $(seq 1 20); do curl -s -o /dev/null http://127.0.0.1:9000/ && break; sleep 0.5; done
curl -sf -X PUT http://127.0.0.1:9000/migration >/dev/null

step "source lisible seulement par un groupe (comme un partage NFS de production)"
groupadd -r donnees
mkdir -p /srv/projets/sous-dossier
for i in $(seq -w 1 $NFILES); do
    head -c $((2 * 1024 * 1024 + 10#$i)) /dev/urandom > /srv/projets/sous-dossier/fichier-$i.bin
done
echo "petit" > "/srv/projets/accentué é.txt"
chown -R root:donnees /srv/projets
chmod -R u=rwX,g=rX,o= /srv/projets
NFILES=$((NFILES + 1))

step "installation de nfs2s3 0.6 : $(basename "$OLD_RPM")"
dnf install -y -q "$OLD_RPM"
usermod -aG donnees nfs2s3
OLD_UID=$(id -u nfs2s3); OLD_GID=$(id -g nfs2s3)
NFS2S3_PASSWORD=$PASS nfs2s3 user add admin --role admin
sed -i 's/^session_hours: .*/session_hours: 13   # réglage modifié par l administrateur/' /etc/nfs2s3/server.yaml
echo "AWS_REGION=us-east-1   # fichier env de l'administrateur" > /etc/nfs2s3/env
chmod 640 /etc/nfs2s3/env
systemctl enable --now nfs2s3
wait_api

login nfs2s3
api PUT /api/secrets/s3-test '{"kind":"s3","access_key":"AKTEST","secret_key":"secret-test-123"}' nfs2s3 >/dev/null
PROFILE=$(cat <<EOF
version: 1
name: $NAME
source:
  path: /srv/projets
  min_age: 0s
destination:
  endpoint: http://127.0.0.1:9000
  bucket: migration
  prefix: projets/
  credentials: ref:s3-test
copy:
  workers: 2
  part_size: 5MiB
  verify: sha256
  rate: 2MB/s
EOF
)
api POST /api/profiles/import "$(python3.11 -c 'import json,sys; print(json.dumps({"yaml": sys.argv[1]}))' "$PROFILE")" nfs2s3 >/dev/null
api POST /api/jobs/$NAME/start '{}' nfs2s3 >/dev/null

step "copie bridée à 2 Mo/s en cours : attente de quelques fichiers copiés"
for _ in $(seq 1 90); do
    D=$(done_count nfs2s3); [ "$D" -ge 5 ] && break; sleep 1
done
BEFORE=$(done_count nfs2s3)
echo "fichiers copiés avant la mise à jour : $BEFORE / $NFILES"
[ "$BEFORE" -ge 1 ] && [ "$BEFORE" -lt "$NFILES" ] || fail "la copie devait être en cours ($BEFORE / $NFILES)"

step "mise à jour vers any2s3 : $(basename "$NEW_RPM")"
dnf install -y "$NEW_RPM" 2>&1 | tee /tmp/dnf.log
grep -q "Obsoleting\|Remplacement\|Removing\|Suppression" /tmp/dnf.log || echo "(dnf n'affiche pas le remplacement)"

step "paquets"
rpm -q any2s3
rpm -q nfs2s3 >/dev/null 2>&1 && fail "le paquet nfs2s3 est encore installé"
rpm -q --whatprovides nfs2s3 | grep '^any2s3-' >/dev/null || fail "any2s3 ne fournit pas nfs2s3"
[ ! -e /opt/nfs2s3 ] || fail "/opt/nfs2s3 aurait dû partir avec l'ancien paquet"

step "commandes : any2s3 et l'ancien nom nfs2s3"
any2s3 --version
nfs2s3 --version | grep '^any2s3 ' >/dev/null || fail "la commande nfs2s3 ne mène pas à any2s3"
nfs2s3 user list | grep '^admin' >/dev/null || fail "nfs2s3 user list"

step "utilisateur renommé, même UID/GID, groupes gardés"
id any2s3
getent passwd nfs2s3 >/dev/null && fail "l'utilisateur nfs2s3 existe encore"
[ "$(id -u any2s3)" = "$OLD_UID" ] && [ "$(id -g any2s3)" = "$OLD_GID" ] || fail "UID/GID changés"
id -nG any2s3 | grep -w donnees >/dev/null || fail "groupe supplémentaire perdu"
[ "$(getent passwd any2s3 | cut -d: -f6)" = /var/lib/any2s3 ] || fail "répertoire personnel"

step "données et réglages repris"
[ -L /var/lib/nfs2s3 ] && [ "$(readlink /var/lib/nfs2s3)" = any2s3 ] || fail "/var/lib/nfs2s3 n'est pas un lien vers any2s3"
[ -L /etc/nfs2s3 ] || fail "/etc/nfs2s3 n'est pas un lien vers any2s3"
test -f /var/lib/any2s3/server.db
[ "$(stat -c %U:%G /var/lib/any2s3)" = any2s3:any2s3 ] || fail "propriétaire de /var/lib/any2s3"
[ -z "$(find /var/lib/any2s3 ! -user any2s3 -print -quit)" ] || fail "fichiers d'état n'appartenant pas à any2s3"
grep -q "session_hours: 13" /etc/any2s3/server.yaml || fail "server.yaml modifié non repris"
grep -q "fichier env de l'administrateur" /etc/any2s3/env || fail "fichier env non repris"
ls -la /etc/any2s3 /var/lib/any2s3

step "service : any2s3 activé et démarré, l'ancien nom fonctionne"
systemctl is-enabled any2s3
systemctl is-active any2s3 || { journalctl -u any2s3 --no-pager | tail -40; fail "any2s3 n'est pas démarré"; }
systemctl status nfs2s3 --no-pager | head -3
systemctl is-active nfs2s3 >/dev/null || fail "l'alias nfs2s3.service ne répond pas"
wait_api

step "connexion avec le compte existant (en-tête any2s3, puis ancien en-tête nfs2s3)"
login nfs2s3
api GET /api/auth/me "" nfs2s3 | grep admin >/dev/null
login any2s3
api GET /api/secrets | grep s3-test >/dev/null || fail "secret perdu"
api GET /api/profiles | grep "$NAME" >/dev/null || fail "profil perdu"

step "la copie reprend seule et se termine"
for _ in $(seq 1 180); do
    ST=$(api GET /api/jobs/$NAME)
    # copiés + déjà identiques sur S3 (un fichier fini pendant l'arrêt n'est pas renvoyé)
    RUN=$(echo "$ST" | json 'd["running"]')
    D=$(echo "$ST" | json 'sum(d["counts"].get(k,{}).get("files",0) for k in ("done","skipped"))')
    [ "$RUN" = False ] && [ "$D" -ge "$NFILES" ] && break
    sleep 2
done
echo "$ST" | json 'd["counts"]'
[ "$D" = "$NFILES" ] || fail "copie non terminée ($D / $NFILES)"
echo "$ST" | json 'd["counts"]' | grep failed >/dev/null && fail "fichiers en échec"
RUNS=$(api GET /api/jobs/$NAME/runs | json 'len(d)')
echo "lancements : $RUNS"
[ "$RUNS" -ge 2 ] || fail "la reprise après mise à jour n'apparaît pas dans l'historique"

step "objets S3 identiques à la source"
python3.11 - <<'PY'
import hashlib, os, sys
sys.path.insert(0, "/w/tests")
from s3disk import S3DiskServer
st = S3DiskServer.__new__(S3DiskServer)
from pathlib import Path
st.root = Path("/srv/s3")
n = 0
for dirpath, _, files in os.walk("/srv/projets"):
    for f in files:
        p = os.path.join(dirpath, f)
        key = "projets/" + os.path.relpath(p, "/srv/projets")
        o = st.obj("migration", key).with_suffix(".data")
        assert o.exists(), f"objet absent : {key}"
        a = open(p, "rb").read()
        b = open(o, "rb").read()
        assert hashlib.sha256(a).digest() == hashlib.sha256(b).digest(), f"contenu différent : {key}"
        n += 1
print(f"{n} objets vérifiés octet par octet")
PY

step "journal d'activité lisible (ancien lancement inclus)"
for RID in $(api GET /api/jobs/$NAME/runs | json '" ".join(r["run_id"] for r in d)'); do
    N=$(api GET "/api/jobs/$NAME/log?run=$RID" | json 'len(d.get("lines", []))')
    echo "lancement $RID : $N lignes de journal"
done

step "source S3 : copie du bucket « migration » vers le bucket « copie » (paquet installé)"
curl -sf -X PUT http://127.0.0.1:9000/copie >/dev/null
PROFILE_S3=$(cat <<EOF
version: 1
name: s3-vers-s3
source:
  type: s3
  s3:
    endpoint: http://127.0.0.1:9000
    bucket: migration
    prefix: projets/
    credentials: ref:s3-test
destination:
  endpoint: http://127.0.0.1:9000
  bucket: copie
  prefix: double/
  credentials: ref:s3-test
copy:
  workers: 4
  part_size: 5MiB
  verify: sha256
EOF
)
api POST /api/profiles/import "$(python3.11 -c 'import json,sys; print(json.dumps({"yaml": sys.argv[1]}))' "$PROFILE_S3")" >/dev/null
api POST /api/jobs/s3-vers-s3/start '{}' >/dev/null
for _ in $(seq 1 120); do
    ST=$(api GET /api/jobs/s3-vers-s3)
    [ "$(echo "$ST" | json 'd["running"]')" = False ] && [ -n "$(echo "$ST" | json 'd.get("run_id") or ""')" ] && break
    sleep 1
done
echo "$ST" | json 'd["counts"]'
D=$(echo "$ST" | json 'd["counts"].get("done",{}).get("files",0)')
[ "$D" = "$NFILES" ] || fail "copie S3 → S3 incomplète ($D / $NFILES)"
python3.11 - <<'PY'
import os, sys
from pathlib import Path
sys.path.insert(0, "/w/tests")
from s3disk import S3DiskServer
st = S3DiskServer.__new__(S3DiskServer)
st.root = Path("/srv/s3")
n = 0
for dirpath, _, files in os.walk("/srv/projets"):
    for f in files:
        rel = os.path.relpath(os.path.join(dirpath, f), "/srv/projets")
        a = st.obj("migration", "projets/" + rel).with_suffix(".data").read_bytes()
        b = st.obj("copie", "double/" + rel).with_suffix(".data").read_bytes()
        assert a == b == open(os.path.join(dirpath, f), "rb").read(), rel
        n += 1
print(f"{n} objets copiés de bucket à bucket, identiques à la source")
PY

step "fichiers illisibles pour le compte any2s3 (vrais droits) : fiche, explication, test de lecture"
mkdir -p /srv/droits/ferme
echo "lisible" > /srv/droits/ok.txt
echo "confidentiel" > /srv/droits/secret.bin
echo "dans un répertoire fermé" > /srv/droits/ferme/dedans.txt
chmod 755 /srv/droits; chmod 644 /srv/droits/ok.txt; chmod 600 /srv/droits/secret.bin
chmod 755 /srv/droits/ferme; chmod 644 /srv/droits/ferme/dedans.txt
PROFILE_DROITS=$(cat <<EOF
version: 1
name: droits
source:
  path: /srv/droits
  min_age: 0s
destination:
  endpoint: http://127.0.0.1:9000
  bucket: copie
  prefix: droits/
  credentials: ref:s3-test
logs:
  level: files
  max_size: 64KiB
EOF
)
api POST /api/profiles/import "$(python3.11 -c 'import json,sys; print(json.dumps({"yaml": sys.argv[1]}))' "$PROFILE_DROITS")" >/dev/null
run_job() {
    api POST "/api/jobs/$1/start" '{}' >/dev/null
    for _ in $(seq 1 120); do
        ST=$(api GET "/api/jobs/$1")
        [ "$(echo "$ST" | json 'd["running"]')" = False ] && [ -n "$(echo "$ST" | json 'd.get("run_id") or ""')" ] && break
        sleep 1
    done
    echo "$ST" | json 'd["counts"]'
}
run_job droits
FAILED=$(api GET "/api/jobs/droits/files?status=failed" | json '" ".join(str(r["id"]) for r in d)')
[ -n "$FAILED" ] || fail "secret.bin aurait dû être refusé au compte any2s3"
FID=$(api GET "/api/jobs/droits/files?status=failed&q=secret" | json 'd[0]["id"]')
DETAIL=$(api GET "/api/jobs/droits/files/$FID")
echo "$DETAIL" | json '[(e["kind"], e["code"], e["step"]) for e in d["events"]]'
echo "$DETAIL" | json 'd["events"][-1]["code"]' | grep -x EACCES >/dev/null || fail "code EACCES attendu"
echo "$DETAIL" | json 'd["diagnosis"]["title"]' | grep "Lecture refusée" >/dev/null || fail "explication attendue"
echo "$DETAIL" | json 'd["diagnosis"]["advice"]' | grep "setfacl -m u:any2s3:r /srv/droits/secret.bin" >/dev/null \
    || fail "le conseil doit nommer le compte any2s3 et le fichier"
# 0.10 : la même fiche en anglais pour un navigateur anglais ; codes identiques
DETAIL_EN=$(curl -sf -b /tmp/cj -H 'Accept-Language: en-US,en;q=0.9' "$API/api/jobs/droits/files/$FID")
echo "$DETAIL_EN" | json 'd["diagnosis"]["title"]' | grep -x "Read denied to the service account" >/dev/null \
    || fail "explication en anglais attendue"
echo "$DETAIL_EN" | json 'd["events"][-1]["code"]' | grep -x EACCES >/dev/null || fail "code EACCES (anglais)"
ANY2S3_LANG=en any2s3 --help | grep "Robust migration of files to S3" >/dev/null || fail "commande en anglais"
ANY2S3_LANG=fr any2s3 --help | grep "Migration robuste de fichiers vers S3" >/dev/null || fail "commande en français"
CHECK=$(api POST "/api/jobs/droits/files/$FID/check" '{}')
echo "$CHECK" | json '[(s["label"], s["ok"], s["code"]) for s in d["steps"]]'
[ "$(echo "$CHECK" | json 'd["code"]')" = EACCES ] || fail "test de lecture : EACCES attendu"

# répertoire non traversable : le test de lecture nomme le répertoire qui bloque
chmod 700 /srv/droits/ferme
CHECK2=$(api POST "/api/jobs/droits/files/$(api GET "/api/jobs/droits/files?status=all&q=dedans" | json 'd[0]["id"]')/check" '{}')
echo "$CHECK2" | json 'd["steps"][0]["detail"]'
echo "$CHECK2" | json 'd["steps"][0]["detail"]' | grep "^/srv/droits/ferme n'est pas traversable" >/dev/null \
    || fail "le répertoire fermé doit être nommé"
chmod 755 /srv/droits/ferme

# l'administrateur corrige les droits : le test passe, le fichier se copie
chmod 644 /srv/droits/secret.bin
api POST "/api/jobs/droits/files/$FID/check" '{}' | json 'd["ok"]' | grep -x True >/dev/null || fail "test après correction"
api POST "/api/jobs/droits/files/$FID/retry" '{}' >/dev/null
run_job droits
[ -z "$(api GET "/api/jobs/droits/files?status=failed" | json '" ".join(str(r["id"]) for r in d)')" ] || fail "échecs restants"
api GET "/api/jobs/droits/files/$FID" | json '[e["kind"] for e in d["events"]]'
api GET "/api/jobs/droits/log/search?q=secret.bin" | json 'len(d["lines"])'
[ "$(api GET "/api/jobs/droits/log/search?q=secret.bin" | json 'len({l["run"] for l in d["lines"]})')" = 2 ] \
    || fail "la recherche dans tous les lancements doit trouver les deux lancements"

step "tableaux de bord : historique repris, analyse, ressources"
# 0.11 : tableaux de bord. Les lancements faits par nfs2s3 0.6.0 sont repris dans l'historique d'activité,
# l'analyse désigne la cause des échecs, et les ressources du serveur se lisent avec le service durci
OV=$(curl -sf -b /tmp/cj "$API/api/overview?period=24h")
echo "$OV" | json '(d["totals"]["files"], d["totals"]["bytes"], d["runs"], sorted({r["job"] for r in d["recent"]}))'
REPORTS=$(ls /var/lib/any2s3/jobs/*/reports/*-summary.json | wc -l)
test "$(echo "$OV" | json 'd["runs"]["count"]')" = "$REPORTS" || fail "historique d'activité : $REPORTS lancements attendus"
echo "$OV" | json 'd["totals"]["bytes"] > 0' | grep -x True >/dev/null || fail "historique d'activité vide"
curl -sf -b /tmp/cj "$API/api/jobs/droits/insights" | json 'd["data"]["total"]["files"] > 0' | grep -x True >/dev/null || fail "analyse"
sleep 3
curl -sf -b /tmp/cj "$API/api/system" | json 'len(d["points"]) > 0 and d["mem_total"] > 0 and d["disk"]["free"] > 0' | grep -x True >/dev/null \
    || fail "ressources du serveur"

step "recherche de fichiers : suivi de la 0.6 converti, index utilisable avec le SQLite de RHEL 9"
curl -sf -b /tmp/cj "$API/api/jobs/droits/files/search?q=t" | json 'd["partial"], d["index"]["state"], len(d["rows"]) > 0' | tee /dev/stderr \
    | grep -F "(False, 'small', True)" >/dev/null || fail "recherche de fichiers"
cat > /tmp/index.py <<'PY'
import sys
sys.path.insert(0, "/opt/any2s3/lib")
from pathlib import Path
from any2s3.core import filesearch as fs, journal as J, searchindex as si
assert si.supported(), "SQLite sans FTS5 trigram"
old = [str(p) for p in Path("/var/lib/any2s3/jobs").glob("*/journal.db") if J.Journal(p, readonly=True).needs_upgrade]
assert not old, f"suivis non convertis : {old}"
Path("/tmp/idx").mkdir()
j = J.Journal(Path("/tmp/idx/journal.db"))
for a in range(0, 120000, 1000):
    j.upsert_scanned(1, [(f"d{i % 90}/Fiche-{i:06d}.pdf".encode(), i, 1, 0o644, 0, 0, "k", "pending", None) for i in range(a, a + 1000)])
fs.QUICK = fs.SECOND = None
assert si.build(j.path) == "ready"
r = fs.search(j, fs.Query(text="fiche-04567"))
assert r.found == 10 and not r.partial, r
print("index de recherche : ok, SQLite", J.sqlite3.sqlite_version)
PY
runuser -u any2s3 -- python3.11 -s /tmp/index.py || fail "index de recherche"

step "mise à jour any2s3 → any2s3 (réinstallation du même paquet) : rien ne bouge"
dnf reinstall -y -q "$NEW_RPM"
systemctl is-active any2s3
[ "$(id -u any2s3)" = "$OLD_UID" ]
grep -q "session_hours: 13" /etc/any2s3/server.yaml

step "désinstallation : les données restent"
dnf remove -y -q any2s3
test -f /var/lib/any2s3/server.db
! systemctl is-active any2s3 >/dev/null 2>&1

echo
echo "OK : passage nfs2s3 → any2s3 vérifié"
