#!/bin/sh
# /usr/bin/any2s3 — lanceur installé par le RPM (/usr/bin/nfs2s3, l'ancien nom, y mène aussi).
#
# - état, journaux et secrets dans /var/lib/any2s3 (ANY2S3_STATE_DIR pour changer) ;
# - lancé par root, la commande s'exécute sous l'utilisateur any2s3, pour que les
#   fichiers créés (secrets, profils, journaux) restent lisibles par le service.
#   ANY2S3_AS_ROOT=1 force l'exécution en root (source lisible par root seul).
# Les anciennes variables NFS2S3_STATE_DIR et NFS2S3_AS_ROOT restent acceptées.
ANY2S3_STATE_DIR="${ANY2S3_STATE_DIR:-${NFS2S3_STATE_DIR:-/var/lib/any2s3}}"
export ANY2S3_STATE_DIR

if [ "$(id -u)" = "0" ] && [ -z "${ANY2S3_AS_ROOT}${NFS2S3_AS_ROOT}" ]; then
    cd / || exit 1
    exec runuser -u any2s3 -- "$0" "$@"
fi

exec /usr/bin/python3.11 -s /opt/any2s3/any2s3-main.py "$@"
