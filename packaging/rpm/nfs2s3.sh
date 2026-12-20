#!/bin/sh
# /usr/bin/nfs2s3 — lanceur installé par le RPM.
#
# - état, journaux et secrets dans /var/lib/nfs2s3 (NFS2S3_STATE_DIR pour changer) ;
# - lancé par root, la commande s'exécute sous l'utilisateur nfs2s3, pour que les
#   fichiers créés (secrets, profils, journaux) restent lisibles par le service.
#   NFS2S3_AS_ROOT=1 force l'exécution en root (source lisible par root seul).
NFS2S3_STATE_DIR="${NFS2S3_STATE_DIR:-/var/lib/nfs2s3}"
export NFS2S3_STATE_DIR

if [ "$(id -u)" = "0" ] && [ -z "$NFS2S3_AS_ROOT" ]; then
    cd / || exit 1
    exec runuser -u nfs2s3 -- "$0" "$@"
fi

exec /usr/bin/python3.11 -s /opt/nfs2s3/nfs2s3-main.py "$@"
