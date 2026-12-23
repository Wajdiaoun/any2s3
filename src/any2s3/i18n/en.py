"""Catalogue anglais : texte français du code (clé) -> traduction anglaise.

Les accolades {nom} et les %s / %d doivent se retrouver à l'identique dans la traduction
(tests/unit/test_i18n.py le vérifie, ainsi que la présence de chaque texte passé à tr()).
"""

EN = {
    # --- cli.py
    'version: 1\nname: {name}\nsource:\n  path: /mnt/nfs/projets    # répertoire de ce serveur : disque, partage NFS ou SMB monté\n  # Source S3 (un bucket vers un autre) : remplacer « path » et « follow_symlinks » par\n  #   type: s3\n  #   s3:\n  #     endpoint: https://ancien-s3.exemple.local\n  #     bucket: ancien-bucket\n  #     prefix: projets/\n  #     credentials: ref:s3-ancien   # lecture seule suffit (s3:ListBucket, s3:GetObject)\n  follow_symlinks: false\n  min_age: 15m              # ignore les fichiers modifiés il y a moins de 15 min\n  exclude: ["*.tmp", ".snapshot"]\ndestination:\n  endpoint: https://s3.exemple.local\n  region: us-east-1\n  bucket: mon-bucket\n  prefix: projets/\n  credentials: ref:s3-prod  # any2s3 secret set s3-prod --s3   (ou « env »)\n  # ca_bundle: /etc/pki/tls/certs/ca-interne.pem\nnetwork:\n  # proxy: http://proxy.exemple.local:8080\n  # proxy_credentials: ref:proxy-corp\n  no_proxy: []\ncopy:\n  workers: 8                # fichiers en parallèle\n  part_concurrency: 4       # parts en parallèle par fichier\n  part_size: 64MiB          # agrandie automatiquement pour les très gros fichiers\n  verify: sha256            # none | size | sha256 | download\n  overwrite: if-different   # never | if-different | always\n  # rate: 100MB/s           # débit hors plages horaires (illimité par défaut)\nschedule:\n  timezone: Europe/Paris\n  windows:\n    - {{ days: [mon-fri], from: "08:00", to: "19:00", rate: 20MB/s }}\n    - {{ days: [sat], from: "10:00", to: "14:00", rate: pause }}\n':
        'version: 1\nname: {name}\nsource:\n  path: /mnt/nfs/projects   # directory on this server: disk, mounted NFS or SMB share\n  # S3 source (one bucket to another): replace "path" and "follow_symlinks" with\n  #   type: s3\n  #   s3:\n  #     endpoint: https://old-s3.example.local\n  #     bucket: old-bucket\n  #     prefix: projects/\n  #     credentials: ref:s3-old   # read-only is enough (s3:ListBucket, s3:GetObject)\n  follow_symlinks: false\n  min_age: 15m              # skips files modified less than 15 min ago\n  exclude: ["*.tmp", ".snapshot"]\ndestination:\n  endpoint: https://s3.example.local\n  region: us-east-1\n  bucket: my-bucket\n  prefix: projects/\n  credentials: ref:s3-prod  # any2s3 secret set s3-prod --s3   (or "env")\n  # ca_bundle: /etc/pki/tls/certs/internal-ca.pem\nnetwork:\n  # proxy: http://proxy.example.local:8080\n  # proxy_credentials: ref:proxy-corp\n  no_proxy: []\ncopy:\n  workers: 8                # files in parallel\n  part_concurrency: 4       # parts in parallel per file\n  part_size: 64MiB          # enlarged automatically for very large files\n  verify: sha256            # none | size | sha256 | download\n  overwrite: if-different   # never | if-different | always\n  # rate: 100MB/s           # rate outside the time windows (unlimited by default)\nschedule:\n  timezone: Europe/Paris\n  windows:\n    - {{ days: [mon-fri], from: "08:00", to: "19:00", rate: 20MB/s }}\n    - {{ days: [sat], from: "10:00", to: "14:00", rate: pause }}\n',
    'profil introuvable : {path}':
        'profile not found: {path}',
    'profil invalide : {path}':
        'invalid profile: {path}',
    'profil invalide : {exc}':
        'invalid profile: {exc}',
    '\narrêt demandé : fin des parts en cours puis sortie (Ctrl-C à nouveau pour forcer)':
        '\nstop requested: finishing the parts in progress, then exiting (Ctrl-C again to force)',
    'erreur fatale':
        'fatal error',
    'ERREUR : {exc}':
        'ERROR: {exc}',
    '{pct:5.1f} %  {human_size} / {human_size2}  fichiers {nfiles}/{job_total_files}  échecs {s_files_failed}  débit {human_speed}  plafond {human_rate}  fin estimée {eta_text}':
        '{pct:5.1f} %  {human_size} / {human_size2}  files {nfiles}/{job_total_files}  failed {s_files_failed}  rate {human_speed}  cap {human_rate}  estimated end {eta_text}',
    'connexion au S3…':
        'connecting to S3…',
    'parcours de la source…':
        'scanning the source…',
    'parcours de la source : {ss_files} fichiers ({human_size}) dans {ss_dirs} répertoires — {v}':
        'scanning the source: {ss_files} files ({human_size}) in {ss_dirs} directories — {v}',
    '{v} ne répond plus depuis {int} s : {v2}\ncopie suspendue, reprise automatique à son retour (Ctrl-C pour arrêter)':
        '{v} has not responded for {int} s: {v2}\ncopy suspended, resumes automatically when it is back (Ctrl-C to stop)',
    'copie':
        'copy',
    '{human_size} / {human_size2}   fichiers {v}/{job_total_files}   identiques {s_files_skipped}   échecs {s_files_failed}':
        '{human_size} / {human_size2}   files {v}/{job_total_files}   identical {s_files_skipped}   failed {s_files_failed}',
    'débit {human_speed}   plafond actuel {human_rate}   fin estimée {eta_text}':
        'rate {human_speed}   current cap {human_rate}   estimated end {eta_text}',
    "simulation : rien n'a été envoyé":
        'dry run: nothing was sent',
    '  à copier  : {cnt}  + en cours {cnt2} + en échec {cnt3}':
        '  to copy  : {cnt}  + in progress {cnt2} + failed {cnt3}',
    '  déjà faits: {cnt}  identiques {cnt2}':
        '  done     : {cnt}  identical {cnt2}',
    '  exclus    : {cnt}  reportés (min_age) {cnt2}':
        '  excluded : {cnt}  deferred (min_age) {cnt2}',
    'terminé':
        'finished',
    'terminé avec des échecs':
        'finished with failures',
    'interrompu (reprenable)':
        'interrupted (resumable)',
    '{status} en {duration}':
        '{status} in {duration}',
    '  ERREUR : {res_error}':
        '  ERROR: {res_error}',
    '  envoyés ce lancement : {res_files_done} fichiers, {human_size}':
        '  sent this run: {res_files_done} files, {human_size}',
    '  déjà identiques sur S3 : {res_files_skipped}':
        '  already identical on S3: {res_files_skipped}',
    '  état global : copiés {cnt}, identiques {cnt2}, en échec {cnt3}, restants {cnt4}, en cours {cnt5}':
        '  overall: copied {cnt}, identical {cnt2}, failed {cnt3}, remaining {cnt4}, in progress {cnt5}',
    '  exclus {cnt}, reportés (min_age) {cnt2}':
        '  excluded {cnt}, deferred (min_age) {cnt2}',
    '  voir les échecs : any2s3 failed {job_profile_name}  (relancer : any2s3 run <profil> --retry-failed)':
        '  see failures: any2s3 failed {job_profile_name}  (retry: any2s3 run <profile> --retry-failed)',
    'aucun lancement pour cette tâche':
        'no run yet for this task',
    'copiés':
        'copied',
    'à copier':
        'to copy',
    'en échec':
        'failed',
    'reportés':
        'deferred',
    '  uploads multipart ouverts (reprenables) : {n}':
        '  open multipart uploads (resumable): {n}',
    'aucun fichier en échec':
        'no failed file',
    'ÉCHEC':
        'FAILED',
    '         conseil : {hint}':
        '         advice: {hint}',
    'Tout est prêt':
        'All set',
    '{n} problème(s) à corriger':
        '{n} problem(s) to fix',
    ' ({n} avertissement(s), {s} s)':
        ' ({n} warning(s), {s} s)',
    '{n} upload(s) multipart annulé(s)':
        '{n} multipart upload(s) aborted',
    '{args_output} existe déjà (--force pour écraser)':
        '{args_output} already exists (--force to overwrite)',
    'profil écrit : {args_output}':
        'profile written: {args_output}',
    'profil valide : {profile_name}':
        'valid profile: {profile_name}',
    'profil exporté : {args_output}':
        'profile exported: {args_output}',
    'secret supprimé : {args_name}':
        'secret deleted: {args_name}',
    'utilisateur proxy : ':
        'proxy user: ',
    'mot de passe proxy : ':
        'proxy password: ',
    'secret enregistré : {args_name} (chiffré dans {store_store_file})':
        'secret saved: {args_name} (encrypted in {store_store_file})',
    "ERREUR : l'interface web demande les dépendances « web » : pip install 'any2s3[web]'":
        'ERROR: the web interface needs the "web" dependencies: pip install \'any2s3[web]\'',
    'aucun utilisateur : créer un administrateur avec « any2s3 user add <nom> --role admin »':
        'no user yet: create an administrator with "any2s3 user add <name> --role admin"',
    'any2s3 {version} : http://{host}:{port}  (état : {args_state_dir})':
        'any2s3 {version}: http://{host}:{port}  (state: {args_state_dir})',
    'utilisateur supprimé : {args_name}':
        'user deleted: {args_name}',
    'mot de passe (10 caractères min.) : ':
        'password (10 characters min.): ',
    'ERREUR : les mots de passe diffèrent':
        'ERROR: the passwords do not match',
    'utilisateur créé : {args_name} ({args_role})':
        'user created: {args_name} ({args_role})',
    'mot de passe changé : {args_name}':
        'password changed: {args_name}',
    'Migration robuste de fichiers vers S3.':
        'Robust migration of files to S3.',
    "répertoire d'état : journaux, rapports, secrets (défaut : %(default)s)":
        'state directory: journals, reports, secrets (default: %(default)s)',
    'journal détaillé':
        'verbose log',
    'lancer ou reprendre une copie':
        'start or resume a copy',
    'scanner seulement, ne rien envoyer':
        'scan only, send nothing',
    'remettre les échecs à zéro avant de lancer':
        'reset failures before starting',
    "oublier l'état de la tâche et repartir de zéro":
        'forget the task state and start from scratch',
    're-parcourir toute la source même pour une reprise (pas de reprise rapide)':
        'scan the whole source again even when resuming (no quick resume)',
    'source/destination modifiée mais même stockage (autre adresse) : garder le suivi':
        'source/destination changed but same storage (other address): keep the tracking',
    'pas de barre de progression (une ligne / 30 s)':
        'no progress bar (one line every 30 s)',
    'état de la tâche':
        'task status',
    'lister les fichiers en échec':
        'list failed files',
    'tester la source, la connexion S3 et le proxy':
        'test the source, the S3 connection and the proxy',
    'annuler les uploads multipart ouverts de la tâche':
        "abort the task's open multipart uploads",
    'créer, valider, exporter un profil':
        'create, validate, export a profile',
    'écrire un profil modèle':
        'write a template profile',
    'réécrire le profil normalisé (sans secret)':
        'rewrite the normalized profile (without secrets)',
    'gérer les secrets chiffrés':
        'manage encrypted secrets',
    'paire de clés S3 (défaut)':
        'S3 key pair (default)',
    'identifiant proxy':
        'proxy credentials',
    "lancer l'interface web":
        'start the web interface',
    "adresse d'écoute (défaut : server.yaml, sinon 127.0.0.1)":
        'listen address (default: server.yaml, otherwise 127.0.0.1)',
    'port (défaut : server.yaml, sinon 8080)':
        'port (default: server.yaml, otherwise 8080)',
    "gérer les comptes de l'interface web":
        'manage web interface accounts',
    # --- core/diagnose.py
    'uid {uid} (inconnu de ce serveur)':
        'uid {uid} (unknown on this server)',
    'gid {gid} (inconnu de ce serveur)':
        'gid {gid} (unknown on this server)',
    'Lecture refusée au compte du service':
        'Read denied to the service account',
    "Le service lit la source sous le compte « {v} » (uid {v2}, groupes : {join}). Le fichier appartient à {user}, groupe {group}, droits {mode_text}. Pour l'autoriser sans changer le propriétaire : setfacl -m u:{v}:r {q} — et le droit de traverser chaque répertoire parent (setfacl -m u:{v}:x <répertoire>), ou ajouter {v} au groupe du fichier si ce groupe a la lecture. Sur un partage NFS, ces droits se règlent sur le serveur (export, root_squash, ACL NFSv4). « Tester la lecture » indique le répertoire qui bloque.":
        'The service reads the source as the account "{v}" (uid {v2}, groups: {join}). The file belongs to {user}, group {group}, permissions {mode_text}. To allow it without changing the owner: setfacl -m u:{v}:r {q} — plus the right to traverse each parent directory (setfacl -m u:{v}:x <directory>), or add {v} to the file\'s group if that group can read it. On an NFS share, these rights are set on the server (export, root_squash, NFSv4 ACL). "Test reading" shows the directory that blocks.',
    "Erreur d'entrée/sortie en lisant le fichier":
        'Input/output error while reading the file',
    "Le système a renvoyé une erreur de lecture : secteur défectueux, fichier abîmé sur le serveur NFS, ou incident réseau ponctuel. Vérifier sur ce serveur : dd if={q} of=/dev/null bs=1M, et « dmesg » ; côté serveur NFS, ses journaux et l'état des disques. Si « Tester la lecture » réussit maintenant, c'était ponctuel : relancer ce fichier.":
        'The system returned a read error: bad sector, damaged file on the NFS server, or a one-off network incident. Check on this server: dd if={q} of=/dev/null bs=1M, and "dmesg"; on the NFS server, its logs and the state of its disks. If "Test reading" succeeds now, it was a one-off: retry this file.',
    'Référence NFS périmée (stale file handle)':
        'Stale NFS file handle',
    "Le fichier a été remplacé ou le partage remonté pendant la copie. Le relancer suffit en général ; si cela se répète, remonter le partage (umount/mount) et vérifier l'export.":
        'The file was replaced or the share remounted during the copy. Retrying it is usually enough; if it happens again, remount the share (umount/mount) and check the export.',
    'Fichier disparu depuis le scan':
        'File gone since the scan',
    'Il a été supprimé, déplacé ou renommé après le parcours de la source. Un lancement avec un scan complet met la liste à jour (bouton « Reprendre avec un scan complet »).':
        'It was deleted, moved or renamed after the source was scanned. A run with a full scan updates the list ("Resume with a full scan" button).',
    'Le serveur de la source ne répondait pas':
        'The source server was not responding',
    'Coupure réseau ou serveur NFS indisponible au moment de la lecture. Si cela touche beaucoup de fichiers, régler « Si la source ne répond plus » sur « Attendre son retour » ; sinon relancer ce fichier.':
        'Network outage or NFS server unavailable at read time. If many files are affected, set "If the source stops responding" to "Wait for it to come back"; otherwise retry this file.',
    'Fichier modifié pendant sa copie':
        'File modified during its copy',
    "Sa taille ou sa date a changé pendant l'envoi : il n'est jamais validé à moitié, il sera recopié au prochain passage. Un fichier modifié en permanence (journal, base de données ouverte) doit être exclu, ou copié à l'arrêt de l'application ; « Ignorer les fichiers modifiés depuis moins de » (min_age) évite les fichiers en cours d'écriture.":
        'Its size or date changed while it was being sent: it is never validated half-way, it will be copied again on the next pass. A file that changes all the time (log, open database) should be excluded, or copied while the application is stopped; "Skip files modified less than" (min_age) avoids files still being written.',
    'Fichier plus gros que ce que le stockage accepte pour un objet':
        'File larger than the storage accepts for one object',
    "Augmenter copy.max_object_size si le stockage S3 l'accepte (5 Tio sur AWS).":
        'Increase copy.max_object_size if the S3 storage accepts it (5 TiB on AWS).',
    'le bucket source':
        'the source bucket',
    'le stockage S3':
        'the S3 storage',
    'Accès refusé par {where}':
        'Access denied by {where}',
    "Les clés sont reconnues mais n'ont pas ce droit (politique du bucket ou du compte). Destination : s3:PutObject, s3:GetObject, multipart ; source S3 : s3:ListBucket et s3:GetObject. Le bouton « Tester » du profil vérifie chaque droit.":
        'The keys are recognized but lack this permission (bucket or account policy). Destination: s3:PutObject, s3:GetObject, multipart; S3 source: s3:ListBucket and s3:GetObject. The profile\'s "Test" button checks each permission.',
    'Objet archivé (GLACIER / DEEP_ARCHIVE)':
        'Archived object (GLACIER / DEEP_ARCHIVE)',
    'Le restaurer sur le stockage source (RestoreObject) avant de le copier.':
        'Restore it on the source storage (RestoreObject) before copying it.',
    "Le stockage S3 a refusé ou n'a pas répondu à temps":
        'The S3 storage refused or did not answer in time',
    'Erreur passagère du service : le fichier est retenté en fin de copie. Si elle se répète, réduire « Fichiers en parallèle » ou fixer une limite de débit.':
        'Transient service error: the file is retried at the end of the copy. If it keeps happening, lower "Files in parallel" or set a rate limit.',
    "Nom de fichier qui n'est pas en UTF-8":
        'File name that is not UTF-8',
    "S3 n'accepte que des noms UTF-8. Renommer le fichier, ou convertir l'arborescence : convmv -f latin1 -t utf8 -r --notest {q}":
        'S3 only accepts UTF-8 names. Rename the file, or convert the tree: convmv -f latin1 -t utf8 -r --notest {q}',
    'Lien symbolique ignoré':
        'Symbolic link skipped',
    'Les liens ne sont pas suivis par défaut ; régler « Liens symboliques » sur « Suivre ».':
        'Links are not followed by default; set "Symbolic links" to "Follow".',
    'Fichier spécial (socket, FIFO, périphérique)':
        'Special file (socket, FIFO, device)',
    "Ces fichiers n'ont pas de contenu à copier : ils sont ignorés et signalés.":
        'These files have no content to copy: they are skipped and reported.',
    'Fichier trop récent':
        'File too recent',
    'Il est copié au prochain lancement, une fois plus ancien que le délai min_age du profil.':
        "It will be copied on the next run, once it is older than the profile's min_age delay.",
    'propriétaire {user}, groupe {group}, droits {mode_text}':
        'owner {user}, group {group}, permissions {mode_text}',
    "{display_path} n'est pas traversable par le service ({who})":
        '{display_path} cannot be traversed by the service ({who})',
    'Répertoires parents':
        'Parent directories',
    '{v} répertoire(s) traversable(s)':
        '{v} directory(ies) traversable',
    '{s_st_size} octets · modifié le {strftime} · propriétaire {user}, groupe {group}, droits {mode_text}':
        '{s_st_size} bytes · modified on {strftime} · owner {user}, group {group}, permissions {mode_text}',
    'Informations du fichier':
        'File information',
    ' · différent du dernier scan':
        ' · different from the last scan',
    'Ouverture en lecture':
        'Opening for reading',
    'Lecture du contenu':
        'Reading the content',
    '{n} octets lus (début et fin) en {v:.0f} ms':
        '{n} bytes read (start and end) in {v:.0f} ms',
    "Informations de l'objet":
        'Object information',
    # --- core/engine.py
    'la source':
        'the source',
    'démarrage':
        'starting',
    'connexion au S3':
        'connecting to S3',
    'scan de la source':
        'scanning the source',
    'préparation (reprise des envois interrompus)':
        'preparing (resuming interrupted uploads)',
    'fin des envois en cours':
        'finishing the uploads in progress',
    'la tâche « {self_profile_name} » tourne déjà (verrou {v})':
        'the task "{self_profile_name}" is already running (lock {v})',
    'source/destination modifiée (%s) : suivi conservé%s':
        'source/destination changed (%s): tracking kept%s',
    ' (aucun fichier encore copié)':
        ' (no file copied yet)',
    "la source ou la destination du profil a changé depuis le dernier lancement, alors que {copied} fichier(s) ont déjà été copiés vers l'ancienne destination : choisir entre repartir de zéro (any2s3 run --reset) et garder le suivi si c'est le même stockage sous une autre adresse (any2s3 run --keep-journal)":
        "the profile's source or destination changed since the last run, while {copied} file(s) were already copied to the former destination: choose between starting from scratch (any2s3 run --reset) and keeping the tracking if it is the same storage under another address (any2s3 run --keep-journal)",
    'étape : %s':
        'stage: %s',
    'pause demandée':
        'pause requested',
    'reprise demandée':
        'resume requested',
    'débit hors plages modifié pendant la copie : %s':
        'off-window rate changed during the copy: %s',
    'planning modifié pendant la copie (%d plage(s))':
        'schedule changed during the copy (%d window(s))',
    "{upper}{v} ne répond plus ({reason}) : tâche arrêtée (réglage « arrêter »), aucun fichier compté en échec ; la relancer à son retour, elle reprendra là où elle s'est arrêtée":
        '{upper}{v} is not responding ({reason}): task stopped ("stop" setting), no file counted as failed; start it again when it is back, it will resume where it stopped',
    ', abandon après {human_duration}':
        ', giving up after {human_duration}',
    '%s ne répond plus : %s — copie suspendue, reprise automatique à son retour (vérification toutes les %s%s)':
        '%s is not responding: %s — copy suspended, resumes automatically when it is back (checked every %s%s)',
    '%s%s est de retour après %s de coupure : reprise de la copie':
        '%s%s is back after a %s outage: resuming the copy',
    "{upper}{v} est toujours indisponible après {human_duration} ({reason}) : tâche arrêtée, aucun fichier compté en échec ; la relancer à son retour, elle reprendra là où elle s'est arrêtée":
        '{upper}{v} is still unavailable after {human_duration} ({reason}): task stopped, no file counted as failed; start it again when it is back, it will resume where it stopped',
    'suivi de la tâche réinitialisé : départ de zéro':
        'task tracking reset: starting from scratch',
    'lancement %s : %s → %s/%s%s':
        'run %s: %s → %s/%s%s',
    '%d fichier(s) en échec remis dans la file':
        '%d failed file(s) put back in the queue',
    'reprise rapide : liste du scan complet du %s, %d fichier(s) restant(s) ; les fichiers apparus depuis seront pris en compte au prochain lancement complet':
        'quick resume: list from the full scan of %s, %d file(s) remaining; files that appeared since will be picked up on the next full run',
    'nouveau scan de la source après son retour':
        'new scan of the source after its return',
    'scan terminé : %d fichiers, %d octets, %d exclus, %d reportés, %d erreurs, %.1fs':
        'scan finished: %d files, %d bytes, %d excluded, %d deferred, %d errors, %.1fs',
    'à copier : %d fichier(s), %d octets%s':
        'to copy: %d file(s), %d bytes%s',
    ' ({already} déjà copiés lors des lancements précédents)':
        ' ({already} already copied in previous runs)',
    'abort obsolète %s : %s':
        'stale abort %s: %s',
    '%d fichier(s) remis en file pendant une coupure : nouvelle passe':
        '%d file(s) put back in the queue during an outage: new pass',
    'nouvelle passe sur %d fichier(s) en échec':
        'new pass over %d failed file(s)',
    'erreur inattendue sur %s':
        'unexpected error on %s',
    'planning : débit %s':
        'schedule: rate %s',
    'S3 injoignable : {self_stats_net_failures_in_a_row} fichiers de suite en échec réseau ; arrêt pour ne pas épuiser les essais (relancer quand le service est rétabli)':
        'S3 unreachable: {self_stats_net_failures_in_a_row} files in a row failed with a network error; stopping so as not to use up the retries (start again once the service is back)',
    'coupures pendant ce lancement : %s':
        'outages during this run: %s',
    'fin : %s en %.1f s · %d copiés, %d identiques, %d en échec · %s envoyés (moyenne %s)':
        'end: %s in %.1f s · %d copied, %d identical, %d failed · %s sent (average %s)',
    # --- core/health.py
    "le partage {v} n'est plus monté ({self_root} est maintenant sur le disque local)":
        'the share {v} is no longer mounted ({self_root} is now on the local disk)',
    '{self_root} ne répond plus depuis {waited} s (montage NFS bloqué ou serveur injoignable : la lecture reprendra seule à son retour)':
        '{self_root} has not responded for {waited} s (NFS mount hung or server unreachable: reading will resume by itself when it is back)',
    '{self_root} ne répond pas en {self_timeout:.0f} s (serveur NFS injoignable ?)':
        '{self_root} does not respond within {self_timeout:.0f} s (NFS server unreachable?)',
    'introuvable (partage démonté, ou répertoire renommé ?)':
        'not found (share unmounted, or directory renamed?)',
    # --- core/keys.py
    'nom de fichier non UTF-8 : {shown}':
        'file name not utf-8: {shown}',
    'nom de fichier contenant des caractères de contrôle':
        'file name containing control characters',
    'clé S3 de plus de {MAX_KEY_BYTES} octets ({len})':
        'S3 key longer than {MAX_KEY_BYTES} bytes ({len})',
    # --- core/probe.py
    'Source : répertoire lisible':
        'Source: readable directory',
    'Adresse du S3':
        'S3 address',
    'Proxy':
        'Proxy',
    'Résolution DNS':
        'DNS resolution',
    'Port TCP joignable':
        'TCP port reachable',
    'Chiffrement TLS et certificat':
        'TLS encryption and certificate',
    'Réponse du service S3':
        'S3 service response',
    'Identifiants S3':
        'S3 credentials',
    'Accès au bucket (lecture)':
        'Bucket access (read)',
    'Écriture, intégrité et métadonnées':
        'Write, integrity and metadata',
    'Envoi en plusieurs parties (gros fichiers)':
        'Multipart upload (large files)',
    "127.0.0.1 et localhost désignent ce serveur any2s3 lui-même, pas votre poste ni le stockage : indiquez l'adresse du S3 telle qu'on la joint depuis ce serveur.":
        '127.0.0.1 and localhost mean this any2s3 server itself, not your computer nor the storage: enter the S3 address as it is reached from this server.',
    "non testé : corriger d'abord l'adresse du S3":
        'not tested: fix the S3 address first',
    'non testé : le réseau ne permet pas encore de joindre le S3':
        'not tested: the network cannot reach the S3 yet',
    "non testé : identifiants à corriger d'abord":
        'not tested: fix the credentials first',
    "non testé : le bucket n'est pas accessible":
        'not tested: the bucket is not accessible',
    "{path} n'existe pas sur ce serveur":
        '{path} does not exist on this server',
    'Vérifier le chemin, et que le partage NFS est bien monté (df -h, mount | grep nfs).':
        'Check the path, and that the NFS share is mounted (df -h, mount | grep nfs).',
    "{path} n'est pas un répertoire":
        '{path} is not a directory',
    "{path} : lecture refusée pour l'utilisateur du service":
        '{path}: read denied to the service user',
    "Le service tourne sous l'utilisateur any2s3 : lui donner le droit de lecture (groupe, ACL, ou export NFS sans root_squash pour ce compte).":
        'The service runs as the any2s3 user: give it read access (group, ACL, or NFS export without root_squash for this account).',
    '{path} ne répond pas en {SOURCE_TIMEOUT:.0f} s':
        '{path} does not respond within {SOURCE_TIMEOUT:.0f} s',
    'Montage NFS bloqué ? Vérifier que le serveur NFS répond (showmount -e, ping) ; un montage « hard » attend indéfiniment le serveur.':
        'NFS mount hung? Check that the NFS server answers (showmount -e, ping); a "hard" mount waits for the server forever.',
    '{fstype} monté depuis {src}':
        '{fstype} mounted from {src}',
    'disque local ({fstype})':
        'local disk ({fstype})',
    'plus de 10 000 éléments':
        'more than 10,000 entries',
    '{n} élément(s)':
        '{n} entry(ies)',
    '{count} au premier niveau':
        '{count} at the top level',
    "Répertoire vide : il n'y a rien à copier (mauvais chemin, ou partage non monté ?).":
        'Empty directory: there is nothing to copy (wrong path, or share not mounted?).',
    'adresse du S3 source invalide : {loc_endpoint}':
        'invalid source S3 address: {loc_endpoint}',
    'Forme attendue : https://s3.exemple.local ou http://10.0.0.5:9000':
        'Expected form: https://s3.example.local or http://10.0.0.5:9000',
    'identifiants de la source : {strip}':
        'source credentials: {strip}',
    'Créer le secret dans Administration › Secrets, ou en choisir un autre dans le champ « Identifiants » de la source.':
        'Create the secret in Administration › Secrets, or choose another one in the source\'s "Credentials" field.',
    'le S3 source ({where}) ne répond pas':
        'the source S3 ({where}) does not respond',
    "Vérifier l'adresse et le port, et depuis ce serveur : curl -v <adresse>. Un proxy est-il nécessaire pour le joindre ?":
        'Check the address and port, and from this server: curl -v <address>. Is a proxy needed to reach it?',
    'S3 source injoignable ({where}) : {err}':
        'source S3 unreachable ({where}): {err}',
    "Vérifier l'adresse, le port et le pare-feu depuis ce serveur (curl -v <adresse>), et le proxy si le S3 source est derrière un proxy.":
        'Check the address, port and firewall from this server (curl -v <address>), and the proxy if the source S3 is behind one.',
    'lire le bucket source':
        'read the source bucket',
    'dans le bucket':
        'in the bucket',
    '« {loc_bucket} » ({where}) accessible, mais aucun objet {what}':
        '"{loc_bucket}" ({where}) accessible, but no object {what}',
    'Rien à copier : vérifier le bucket et le préfixe de la source.':
        'Nothing to copy: check the source bucket and prefix.',
    'plus de 1 000 objets':
        'more than 1,000 objects',
    '« {loc_bucket} » ({where}) · {count} {what} · lecture vérifiée sur « {sample} »':
        '"{loc_bucket}" ({where}) · {count} {what} · read checked on "{sample}"',
    "« {url} » : l'adresse doit commencer par http:// ou https://":
        '"{url}": the address must start with http:// or https://',
    'Exemples : https://s3.mondomaine.fr ou http://10.0.0.5:8000':
        'Examples: https://s3.mydomain.com or http://10.0.0.5:8000',
    '« {url} » : nom de machine absent':
        '"{url}": host name missing',
    '« {url} » : numéro de port invalide':
        '"{url}": invalid port number',
    ' (Amazon S3, région {dest_region})':
        ' (Amazon S3, region {dest_region})',
    ' (ce serveur lui-même)':
        ' (this server itself)',
    "L'endpoint ne doit contenir que l'adresse du service : le bucket se renseigne dans son propre champ.":
        'The endpoint must only contain the service address: the bucket goes in its own field.',
    '{detail} · le chemin « /{path} » contient le nom du bucket':
        '{detail} · the path "/{path}" contains the bucket name',
    "{detail} · chemin « /{path} » ajouté à l'adresse":
        '{detail} · path "/{path}" added to the address',
    'aucun proxy configuré : connexion directe':
        'no proxy configured: direct connection',
    '{self__host} est dans « Sans proxy pour » : connexion directe':
        '{self__host} is in "No proxy for": direct connection',
    'identifiant proxy : {exc}':
        'proxy credentials: {exc}',
    'Vérifier le secret choisi dans « Identifiant proxy ».':
        'Check the secret chosen in "Proxy credentials".',
    'adresse de proxy invalide : {net_proxy}':
        'invalid proxy address: {net_proxy}',
    'le proxy {self__proxy_host}:{self__proxy_port} ne répond pas en {NET_TIMEOUT:.0f} s':
        'the proxy {self__proxy_host}:{self__proxy_port} does not respond within {NET_TIMEOUT:.0f} s',
    'Pare-feu entre ce serveur et le proxy, ou mauvais port.':
        'Firewall between this server and the proxy, or wrong port.',
    'nom du proxy inconnu du DNS : {self__proxy_host}':
        'proxy name unknown to DNS: {self__proxy_host}',
    ' · avec identifiant':
        ' · with credentials',
    'résolution et connexion faites par le proxy':
        'resolution and connection done by the proxy',
    'endpoint en http : connexion non chiffrée (les données circulent en clair)':
        'endpoint over http: unencrypted connection (data travels in clear text)',
    'le proxy demande une authentification (407)':
        'the proxy requires authentication (407)',
    'Créer un secret « Identifiant proxy » et le choisir dans Réseau › Identifiant proxy.':
        'Create a "Proxy credentials" secret and choose it in Network › Proxy credentials.',
    'le proxy refuse cette destination (403)':
        'the proxy refuses this destination (403)',
    "Demander l'ouverture de {self__host}:{self__port} sur le proxy, ou ajouter l'endpoint dans « Sans proxy pour » s'il est interne.":
        'Ask for {self__host}:{self__port} to be opened on the proxy, or add the endpoint to "No proxy for" if it is internal.',
    'tunnel via le proxy impossible : {text}':
        'tunnel through the proxy failed: {text}',
    "Si le S3 est interne, l'ajouter dans « Sans proxy pour » (ex. 10.0.0.0/8, *.mondomaine.fr).":
        'If the S3 is internal, add it to "No proxy for" (e.g. 10.0.0.0/8, *.mydomain.com).',
    'adresse IP : pas de résolution DNS nécessaire':
        'IP address: no DNS resolution needed',
    'le DNS ne répond pas en {NET_TIMEOUT:.0f} s pour {self__host}':
        'DNS does not answer within {NET_TIMEOUT:.0f} s for {self__host}',
    'Vérifier les serveurs DNS de ce serveur (/etc/resolv.conf, nmcli).':
        "Check this server's DNS servers (/etc/resolv.conf, nmcli).",
    '{self__host} : nom inconnu du DNS':
        '{self__host}: name unknown to DNS',
    "Vérifier l'orthographe, le domaine DNS, ou utiliser l'adresse IP du S3.":
        "Check the spelling, the DNS domain, or use the S3's IP address.",
    'port {self__port} ouvert sur {ip}':
        'port {self__port} open on {ip}',
    'port {self__port} fermé sur {ip} : connexion refusée':
        'port {self__port} closed on {ip}: connection refused',
    "La machine répond mais aucun service n'écoute sur le port {self__port}. Vérifier le port de l'endpoint (souvent 443, 80, 8000 ou 9000) et que le service S3 est démarré.":
        "The machine answers but no service listens on port {self__port}. Check the endpoint's port (often 443, 80, 8000 or 9000) and that the S3 service is running.",
    'aucune réponse de {ip}:{self__port} en {NET_TIMEOUT:.0f} s':
        'no answer from {ip}:{self__port} within {NET_TIMEOUT:.0f} s',
    "Un pare-feu filtre probablement ce port (sur ce serveur : firewall-cmd --list-all ; sur le réseau ; ou sur le S3), ou la route est absente. Si l'accès sort par un proxy, le renseigner dans Réseau.":
        'A firewall probably filters this port (on this server: firewall-cmd --list-all; on the network; or on the S3), or the route is missing. If access goes out through a proxy, enter it under Network.',
    "Pas de route vers cette adresse : vérifier la passerelle, le VLAN, ou l'adresse du S3.":
        'No route to this address: check the gateway, the VLAN, or the S3 address.',
    'le certificat ne correspond pas au nom {self__host} ({msg})':
        'the certificate does not match the name {self__host} ({msg})',
    "Utiliser dans l'endpoint le nom présent dans le certificat (pas l'adresse IP), ou faire réémettre le certificat avec ce nom.":
        'Use in the endpoint the name found in the certificate (not the IP address), or have the certificate reissued with this name.',
    'certificat expiré ({msg})':
        'certificate expired ({msg})',
    'Le certificat du S3 doit être renouvelé.':
        "The S3's certificate must be renewed.",
    'certificat non reconnu ({msg})':
        'certificate not trusted ({msg})',
    'Certificat émis par une autorité interne : indiquer son fichier dans « Certificat de CA interne » (ex. /etc/pki/tls/certs/ca-interne.pem). En test seulement : désactiver la vérification TLS (verify_tls: false).':
        'Certificate issued by an internal authority: enter its file in "Internal CA certificate" (e.g. /etc/pki/tls/certs/internal-ca.pem). For tests only: turn off TLS verification (verify_tls: false).',
    'ce port ne parle pas HTTPS':
        'this port does not speak HTTPS',
    'Le service sur le port {self__port} répond en clair : essayer http:// au lieu de https://.':
        'The service on port {self__port} answers in clear text: try http:// instead of https://.',
    'pas de réponse TLS en {NET_TIMEOUT:.0f} s':
        'no TLS answer within {NET_TIMEOUT:.0f} s',
    'Le port est ouvert mais le service ne répond pas : mauvais port, ou service saturé.':
        'The port is open but the service does not answer: wrong port, or service overloaded.',
    'échec TLS : {msg}':
        'TLS failure: {msg}',
    '{version} · certificat non vérifié (vérification TLS désactivée)':
        '{version} · certificate not verified (TLS verification turned off)',
    'Acceptable en test seulement : en production, fournir la CA interne et réactiver la vérification.':
        'Acceptable for tests only: in production, provide the internal CA and turn verification back on.',
    '{version} · certificat valide':
        '{version} · valid certificate',
    ' pour {cn}':
        ' for {cn}',
    ' · expire le {exp:%d/%m/%Y}':
        ' · expires on {exp:%Y-%m-%d}',
    'Faire renouveler le certificat du S3 bientôt.':
        "Have the S3's certificate renewed soon.",
    ' (dans {days} jours)':
        ' (in {days} days)',
    "le service n'a pas répondu en {HTTP_TIMEOUT:.0f} s":
        'the service did not answer within {HTTP_TIMEOUT:.0f} s',
    'Le port est ouvert mais rien ne répond : mauvais port, ou service S3 arrêté/saturé.':
        'The port is open but nothing answers: wrong port, or S3 service stopped/overloaded.',
    'Ce port attend peut-être du HTTPS : essayer https://.':
        'This port may expect HTTPS: try https://.',
    "réponse illisible : ce n'est pas un service HTTP":
        'unreadable answer: this is not an HTTP service',
    'connexion coupée par le service':
        'connection closed by the service',
    'requête HTTP impossible : {exc}':
        'HTTP request failed: {exc}',
    'HTTP {resp_status} ({ctype}) · ne ressemble pas à une API S3':
        'HTTP {resp_status} ({ctype}) · does not look like an S3 API',
    "Le port répond, mais pas comme un service S3 (page web ?). Vérifier le port : l'API S3 et la console d'administration sont souvent sur des ports différents (ex. MinIO : 9000 pour l'API, 9001 pour la console).":
        'The port answers, but not like an S3 service (web page?). Check the port: the S3 API and the admin console are often on different ports (e.g. MinIO: 9000 for the API, 9001 for the console).',
    ' · horloge décalée de {int} min':
        ' · clock off by {int} min',
    "L'horloge de ce serveur et celle du S3 diffèrent de plus de 5 minutes : S3 refusera les requêtes signées (RequestTimeTooSkewed). Vérifier la synchronisation NTP : chronyc tracking.":
        "This server's clock and the S3's differ by more than 5 minutes: S3 will refuse signed requests (RequestTimeTooSkewed). Check NTP synchronization: chronyc tracking.",
    'Créer le secret dans Administration › Secrets, ou en choisir un autre dans le champ « Identifiants » du profil.':
        'Create the secret in Administration › Secrets, or choose another one in the profile\'s "Credentials" field.',
    "variables d'environnement du service":
        "the service's environment variables",
    'coffre chiffré « {v} »':
        'encrypted vault "{v}"',
    '{src} · access key {key}':
        '{src} · access key {key}',
    'chaîne AWS par défaut':
        'default AWS chain',
    'aucun identifiant S3 trouvé (chaîne AWS par défaut vide)':
        'no S3 credentials found (default AWS chain empty)',
    'Enregistrer les clés dans Administration › Secrets (type « Clés S3 »), puis les choisir dans le champ « Identifiants » du profil.':
        'Save the keys in Administration › Secrets (type "S3 keys"), then choose them in the profile\'s "Credentials" field.',
    'chaîne AWS par défaut ({found_method}) · access key {mask}':
        'default AWS chain ({found_method}) · access key {mask}',
    "le bucket « {bucket} » n'existe pas sur ce stockage":
        'the bucket "{bucket}" does not exist on this storage',
    'Créer le bucket, ou corriger son nom (sensible à la casse).':
        'Create the bucket, or fix its name (case-sensitive).',
    'accès refusé ({action})':
        'access denied ({action})',
    "Les clés sont reconnues mais n'ont pas ce droit sur le bucket (politique du bucket ou du compte), ou le bucket appartient à un autre compte.":
        'The keys are recognized but lack this permission on the bucket (bucket or account policy), or the bucket belongs to another account.',
    'access key inconnue du stockage':
        'access key unknown to the storage',
    "Vérifier le secret choisi dans « Identifiants » (Administration › Secrets) : clé d'un autre compte ou d'un autre stockage ?":
        'Check the secret chosen in "Credentials" (Administration › Secrets): a key from another account or another storage?',
    "signature refusée : la secret key ne correspond pas à l'access key":
        'signature refused: the secret key does not match the access key',
    'Ressaisir la secret key du secret (Administration › Secrets).':
        'Enter the secret key of the secret again (Administration › Secrets).',
    'horloge de ce serveur trop décalée par rapport au S3':
        "this server's clock is too far off the S3's",
    'Vérifier la synchronisation NTP : chronyc tracking.':
        'Check NTP synchronization: chronyc tracking.',
    'région refusée par le stockage':
        'region refused by the storage',
    'Renseigner la région du bucket dans le champ Région (ex. eu-west-3).':
        "Enter the bucket's region in the Region field (e.g. eu-west-3).",
    'le bucket est dans une autre région':
        'the bucket is in another region',
    'Renseigner la région du bucket dans le champ Région.':
        "Enter the bucket's region in the Region field.",
    'nom de bucket refusé : {bucket}':
        'bucket name refused: {bucket}',
    'Vérifier le nom du bucket.':
        'Check the bucket name.',
    'Le service ne répond pas comme prévu aux requêtes S3 : voir les étapes réseau ci-dessus.':
        'The service does not answer S3 requests as expected: see the network steps above.',
    'lister le bucket':
        'list the bucket',
    'contient déjà des objets {where}':
        'already contains objects {where}',
    "aucun objet {where} pour l'instant":
        'no object {where} yet',
    'écrire un objet':
        'write an object',
    "Droit d'écriture (s3:PutObject) manquant : la copie échouera sur chaque fichier.":
        'Write permission (s3:PutObject) missing: the copy will fail on every file.',
    'écriture OK':
        'write OK',
    'ETag = MD5 (intégrité contrôlée)':
        'ETag = MD5 (integrity checked)',
    'Le stockage chiffre probablement les objets (SSE) : désactiver le contrôle ETag du profil (copy.check_etag: false). Le SHA-256 reste vérifié.':
        "The storage probably encrypts objects (SSE): turn off the profile's ETag check (copy.check_etag: false). SHA-256 is still verified.",
    'métadonnées conservées':
        'metadata kept',
    'métadonnées x-amz-meta perdues':
        'x-amz-meta metadata lost',
    "Le stockage ne conserve pas les métadonnées : la date d'origine et le SHA-256 ne seront pas stockés avec les objets, et la reprise comparera seulement les tailles.":
        'The storage does not keep metadata: the original date and SHA-256 will not be stored with the objects, and resume will only compare sizes.',
    'relecture impossible ({describe})':
        'read-back failed ({describe})',
    'objet de test supprimé':
        'test object deleted',
    'objet de test non supprimé':
        'test object not deleted',
    'Droit s3:DeleteObject manquant ({describe}) : supprimer « {key} » à la main.':
        'Missing s3:DeleteObject permission ({describe}): delete "{key}" by hand.',
    'envoi multipart':
        'multipart upload',
    'Les fichiers de plus de {self_profile_copy__multipart_threshold} seront refusés.':
        'Files larger than {self_profile_copy__multipart_threshold} will be refused.',
    'autorisé (utilisé pour les fichiers de plus de {seuil})':
        'allowed (used for files larger than {seuil})',
    # --- core/ratelimit.py
    'débit négatif':
        'negative rate',
    "source raccourcie pendant l'envoi":
        'source shortened during upload',
    "fichier source raccourci pendant l'envoi":
        'source file shortened during upload',
    # --- core/s3client.py
    'endpoint %s dans no_proxy : connexion directe':
        'endpoint %s in no_proxy: direct connection',
    # --- core/scanner.py
    'source introuvable ou pas un répertoire : {root}':
        'source not found or not a directory: {root}',
    'modifié récemment (min_age)':
        'modified recently (min_age)',
    'répertoire illisible : {exc_strerror}':
        'unreadable directory: {exc_strerror}',
    'lien symbolique ignoré (follow_symlinks: false)':
        'symbolic link skipped (follow_symlinks: false)',
    'stat impossible : {exc_strerror}':
        'stat failed: {exc_strerror}',
    'boucle de liens symboliques ignorée':
        'symbolic link loop skipped',
    'fichier spécial (socket, FIFO, périphérique)':
        'special file (socket, FIFO, device)',
    'la source ne répond plus':
        'the source stopped responding',
    'scan interrompu':
        'scan interrupted',
    "source vide alors que %d fichier(s) étaient connus : rien n'est marqué comme disparu (partage démonté ?)":
        'source empty while %d file(s) were known: nothing is marked as gone (share unmounted?)',
    # --- core/sources.py
    'fichier modifié depuis le scan : sera recopié au prochain passage':
        'file modified since the scan: will be copied again on the next pass',
    'fichier source raccourci pendant la lecture':
        'source file shortened while being read',
    'fichier modifié pendant la copie : sera recopié au prochain passage':
        'file modified during the copy: will be copied again on the next pass',
    'objet source modifié depuis le scan : sera recopié au prochain passage':
        'source object modified since the scan: will be copied again on the next pass',
    'objet source remplacé pendant la copie : sera recopié au prochain passage':
        'source object replaced during the copy: will be copied again on the next pass',
    'objet source introuvable (supprimé depuis le scan ?) : {self_key}':
        'source object not found (deleted since the scan?): {self_key}',
    'source S3, {what} refusé : {describe}':
        'S3 source, {what} refused: {describe}',
    'objet archivé (GLACIER) : à restaurer avant de pouvoir le copier':
        'archived object (GLACIER): must be restored before it can be copied',
    'lecture des informations':
        'reading the information',
    'lecture incomplète ({len}/{size} octets)':
        'incomplete read ({len}/{size} bytes)',
    'objet source modifié pendant la copie : sera recopié au prochain passage':
        'source object modified during the copy: will be copied again on the next pass',
    'le S3 source ({self_src_where}) ne répond pas : {reason}':
        'the source S3 ({self_src_where}) does not respond: {reason}',
    'bucket source introuvable : {self_bucket} ({self_where})':
        'source bucket not found: {self_bucket} ({self_where})',
    'source S3 : liste du bucket {self_bucket} refusée ({describe}) ; vérifier les identifiants de la source et leurs droits (s3:ListBucket)':
        'S3 source: listing of bucket {self_bucket} refused ({describe}); check the source credentials and their permissions (s3:ListBucket)',
    'le S3 source ({self_where}) ne répond pas : {describe}':
        'the source S3 ({self_where}) does not respond: {describe}',
    'le S3 source ({self_where}) ne répond plus':
        'the source S3 ({self_where}) stopped responding',
    'clé terminée par « / » avec un contenu : copie impossible sous ce nom':
        'key ending with "/" that has content: cannot be copied under this name',
    'objet archivé ({v}) : à restaurer avant de pouvoir le copier':
        'archived object ({v}): must be restored before it can be copied',
    "bucket source vide alors que %d objet(s) étaient connus : rien n'est marqué comme disparu":
        'source bucket empty while %d object(s) were known: nothing is marked as gone',
    # --- core/transfer.py
    'préparation':
        'preparing',
    'en attente (pause, planning ou mémoire)':
        'waiting (pause, schedule or memory)',
    "comparaison avec l'objet S3":
        'comparing with the S3 object',
    "calcul de l'empreinte SHA-256":
        'computing the SHA-256 fingerprint',
    'lecture':
        'reading',
    'envoi':
        'sending',
    'assemblage des parts':
        'assembling the parts',
    'vérification sur S3':
        'verifying on S3',
    "fichier de {size} octets : dépasse la taille maximale d'un objet ({cfg_max_object_size} octets, réglage copy.max_object_size)":
        'file of {size} bytes: exceeds the maximum object size ({cfg_max_object_size} bytes, setting copy.max_object_size)',
    'fichier de {size} octets : il faudrait des parts de {part} octets, au-delà de copy.max_part_size ({cfg_max_part_size})':
        'file of {size} bytes: it would need parts of {part} bytes, beyond copy.max_part_size ({cfg_max_part_size})',
    '%s : %s — nouvel essai %d/%d dans %.0fs':
        '%s: %s — retry %d/%d in %.0fs',
    '{what} : {err} — nouvel essai {attempt}/{retries}':
        '{what}: {err} — retry {attempt}/{retries}',
    'remis en file pendant une coupure':
        'put back in the queue during an outage',
    '%s : remis en file (coupure)':
        '%s: put back in the queue (outage)',
    'copié après {row_attempts} échec(s)':
        'copied after {row_attempts} failure(s)',
    'copié : %s (%s en %.1f s, %s/s)':
        'copied: %s (%s in %.1f s, %s/s)',
    'identique sur S3, non renvoyé : %s (%s)':
        'identical on S3, not sent again: %s (%s)',
    'upload multipart perdu côté S3, à reprendre : {exc}':
        'multipart upload lost on the S3 side, to be restarted: {exc}',
    'réseau : {describe}':
        'network: {describe}',
    'lecture source : {err}':
        'source read: {err}',
    "l'objet existe déjà sur S3 avec un contenu différent (overwrite: never)":
        'the object already exists on S3 with different content (overwrite: never)',
    'ETag renvoyé par S3 ({etag}) différent du MD5 envoyé ({md5})':
        'ETag returned by S3 ({etag}) differs from the MD5 sent ({md5})',
    '%s : upload précédent obsolète, recommencé':
        '%s: previous upload stale, restarted',
    '%s : upload précédent introuvable côté S3, recommencé':
        '%s: previous upload not found on the S3 side, restarted',
    '%s : reprise, %d/%d parts déjà envoyées':
        '%s: resuming, %d/%d parts already sent',
    "part {n} relue différemment pendant l'envoi : fichier modifié":
        'part {n} read differently during upload: file modified',
    'part {n} : ETag renvoyé ({etag}) différent du MD5 envoyé ({md5})':
        'part {n}: returned ETag ({etag}) differs from the MD5 sent ({md5})',
    '%s : part %d/%d confirmée (%s)':
        '%s: part %d/%d confirmed (%s)',
    'parts manquantes avant assemblage : {n}':
        'parts missing before assembly: {n}',
    "ETag final ({etag}) différent de l'ETag attendu ({expected}) : objet incohérent":
        'final ETag ({etag}) differs from the expected ETag ({expected}): inconsistent object',
    "vérification : objet introuvable après l'envoi":
        'verification: object not found after upload',
    'vérification : taille {get} sur S3, {row_size} attendue':
        'verification: size {get} on S3, {row_size} expected',
    'vérification : x-amz-meta-sha256 absent ou différent':
        'verification: x-amz-meta-sha256 missing or different',
    'vérification : le contenu relu sur S3 ne correspond pas au SHA-256 source':
        'verification: the content read back from S3 does not match the source SHA-256',
    # --- profiles/model.py
    'jour inconnu : {token!r} (mon..sun ou lun..dim)':
        'unknown day: {token!r} (mon..sun or lun..dim)',
    'nom de bucket invalide : {v!r}':
        'invalid bucket name: {v!r}',
    "credentials doit valoir 'env', 'ref:<nom>' ou être absent":
        "credentials must be 'env', 'ref:<name>' or absent",
    'source.path : répertoire source obligatoire (source de type « files »)':
        'source.path: source directory required (source of type "files")',
    'source.s3 : bucket source obligatoire (source de type « s3 »)':
        'source.s3: source bucket required (source of type "s3")',
    "proxy_credentials doit valoir 'ref:<nom>'":
        "proxy_credentials must be 'ref:<name>'",
    'part_size doit faire au moins 5MiB (minimum S3)':
        'part_size must be at least 5MiB (S3 minimum)',
    'max_part_size doit être >= part_size':
        'max_part_size must be >= part_size',
    'memory_budget doit être >= part_size':
        'memory_budget must be >= part_size',
    'multipart_threshold doit être <= memory_budget':
        'multipart_threshold must be <= memory_budget',
    'multipart_threshold doit être > 0':
        'multipart_threshold must be > 0',
    'au moins un jour est requis':
        'at least one day is required',
    'heure invalide : {v!r} (format HH:MM)':
        'invalid time: {v!r} (format HH:MM)',
    'fuseau horaire inconnu : {v!r}':
        'unknown time zone: {v!r}',
    'max_size : au moins 64KiB':
        'max_size: at least 64KiB',
    'profil en version {v}, cet outil ne connaît que la version {PROFILE_VERSION}':
        'profile version {v}, this tool only knows version {PROFILE_VERSION}',
    'name : lettres, chiffres, . _ - (64 caractères max)':
        'name: letters, digits, . _ - (64 characters max)',
    '{path} : le profil doit être un objet YAML':
        '{path}: the profile must be a YAML object',
    # --- secrets.py
    "{self_key_file} est lisible par d'autres utilisateurs (mode {oct}) ; corriger avec : chmod 600 {self_key_file}":
        '{self_key_file} is readable by other users (mode {oct}); fix with: chmod 600 {self_key_file}',
    '{self_key_file} : clé maître invalide':
        '{self_key_file}: invalid master key',
    "aucune clé maître ({self_key_file}) : aucun secret n'a été enregistré":
        'no master key ({self_key_file}): no secret has been saved',
    '{self_store_file} : format inconnu':
        '{self_store_file}: unknown format',
    'secret inconnu : {name!r} (voir : any2s3 secret list)':
        'unknown secret: {name!r} (see: any2s3 secret list)',
    'secret inconnu : {name!r}':
        'unknown secret: {name!r}',
    'credentials: env, mais AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY ne sont pas définis. Le plus simple : enregistrer les clés dans Administration › Secrets (type « Clés S3 »), puis les choisir dans le profil, champ « Identifiants ». Sinon : les écrire dans /etc/any2s3/env puis systemctl restart any2s3':
        'credentials: env, but AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY are not set. The simplest: save the keys in Administration › Secrets (type "S3 keys"), then choose them in the profile, "Credentials" field. Otherwise: write them in /etc/any2s3/env then systemctl restart any2s3',
    "le secret {name!r} n'est pas une paire de clés S3":
        'the secret {name!r} is not an S3 key pair',
    "le secret {ref!r} n'est pas un identifiant proxy":
        'the secret {ref!r} is not a proxy credential',
    # --- units.py
    'taille invalide : {value!r}':
        'invalid size: {value!r}',
    'taille négative : {value}':
        'negative size: {value}',
    'taille invalide : {value!r} (exemples : 64MiB, 20MB, 20Mo, 1G)':
        'invalid size: {value!r} (examples: 64MiB, 20MB, 1G)',
    'durée invalide : {value!r} (exemples : 30s, 15m, 1h30m)':
        'invalid duration: {value!r} (examples: 30s, 15m, 1h30m)',
    'illimité':
        'unlimited',
    '« {value} » = {rate:g} octet(s) par seconde : beaucoup trop lent (unité oubliée ?). Écrire par exemple 20MB/s, 20Mo/s ou 500KB/s ; vide = illimité, pause = arrêt':
        '"{value}" = {rate:g} byte(s) per second: far too slow (unit forgotten?). Write for example 20MB/s or 500KB/s; empty = unlimited, pause = stop',
    # --- web/app.py
    'en-tête X-Requested-With manquant':
        'missing X-Requested-With header',
    'non connecté':
        'not signed in',
    'droit insuffisant (rôle {role} requis)':
        'insufficient rights (role {role} required)',
    'profil inconnu : {name}':
        'unknown profile: {name}',
    'profil illisible : {exc}':
        'unreadable profile: {exc}',
    'identifiant ou mot de passe incorrect':
        'wrong user name or password',
    'langue inconnue : {lang} (fr ou en)':
        'unknown language: {lang} (fr or en)',
    "la tâche de ce profil tourne : pendant la copie, seuls le débit et le planning peuvent changer (appliqués tout de suite) ; l'arrêter pour modifier le reste du profil":
        "this profile's task is running: during the copy, only the rate and the schedule can change (applied right away); stop it to change the rest of the profile",
    'la tâche de ce profil tourne':
        "this profile's task is running",
    'YAML invalide : {exc}':
        'invalid YAML: {exc}',
    'le profil doit être un objet YAML':
        'the profile must be a YAML object',
    'un profil « {p_name} » existe déjà':
        'a profile "{p_name}" already exists',
    'test inconnu ou expiré':
        'unknown or expired test',
    'statut inconnu':
        'unknown status',
    'attachment; filename="{name}-fichiers-{stamp}.csv"':
        'attachment; filename="{name}-files-{stamp}.csv"',
    'lancement inconnu':
        'unknown run',
    'journal introuvable':
        'log not found',
    'fichier inconnu dans le suivi de cette tâche':
        "file unknown in this task's tracking",
    'nom de secret invalide':
        'invalid secret name',
    'access_key et secret_key requis':
        'access_key and secret_key required',
    'username et password requis':
        'username and password required',
    'secret inconnu':
        'unknown secret',
    'impossible de retirer le dernier administrateur':
        'cannot remove the last administrator',
    'utilisateur inconnu':
        'unknown user',
    'impossible de supprimer son propre compte':
        'cannot delete your own account',
    'chemin hors des racines autorisées (browse_roots dans server.yaml)':
        'path outside the allowed roots (browse_roots in server.yaml)',
    'lecture impossible : {exc_strerror}':
        'read failed: {exc_strerror}',
    'Interface non construite : lancer « npm run build » dans web/. API : /api/docs':
        'Interface not built: run "npm run build" in web/. API: /api/docs',
    # --- web/jobs.py
    'copié':
        'copied',
    'identique':
        'identical',
    'échec':
        'failed',
    'en cours':
        'in progress',
    'exclu':
        'excluded',
    'reporté':
        'deferred',
    'disparu':
        'gone',
    'statut':
        'status',
    'chemin':
        'path',
    'clé S3':
        'S3 key',
    'taille':
        'size',
    'date de modification (source)':
        'modification date (source)',
    'début de copie':
        'copy start',
    'fin de copie':
        'copy end',
    'durée (s)':
        'duration (s)',
    'débit (o/s)':
        'rate (B/s)',
    'essais':
        'attempts',
    'erreur':
        'error',
    'reprise de %s impossible : profil illisible (%s)':
        'cannot resume %s: unreadable profile (%s)',
    "tâche %s interrompue par l'arrêt du serveur : reprise manuelle (réglage du profil)":
        'task %s interrupted by the server shutdown: manual resume (profile setting)',
    "tâche %s relancée après l'arrêt du serveur":
        'task %s restarted after the server shutdown',
    'reprise de %s impossible : %s':
        'cannot resume %s: %s',
    'la tâche « {profile_name} » tourne déjà':
        'the task "{profile_name}" is already running',
    'la source ou la destination a changé depuis le dernier lancement':
        'the source or the destination changed since the last run',
    'tâche %s':
        'task %s',
    'la tâche « {name} » ne tourne pas':
        'the task "{name}" is not running',
    "la tâche tourne : l'arrêter avant de réinitialiser son suivi":
        'the task is running: stop it before resetting its tracking',
    'suivi de la tâche %s réinitialisé':
        'tracking of task %s reset',
    'aucune réponse en {CHECK_TIMEOUT:.0f} s (montage NFS bloqué ?)':
        'no answer within {CHECK_TIMEOUT:.0f} s (NFS mount hung?)',
    'test de lecture réussi':
        'read test succeeded',
    'test de lecture : {lower} — {v}':
        'read test: {lower} — {v}',
    'la tâche tourne : relancer les échecs après son arrêt, ou utiliser « Relancer les échecs »':
        'the task is running: retry the failures after it stops, or use "Retry failures"',
    # --- web/store.py
    "nom d'utilisateur invalide (lettres, chiffres, . _ @ -)":
        'invalid user name (letters, digits, . _ @ -)',
    'rôle inconnu : {role} ({join})':
        'unknown role: {role} ({join})',
    'mot de passe trop court (10 caractères minimum)':
        'password too short (10 characters minimum)',
    "l'utilisateur {username} existe déjà":
        'the user {username} already exists',
    'rôle inconnu : {role}':
        'unknown role: {role}',
    "trop d'échecs de connexion : compte verrouillé quelques minutes":
        'too many failed sign-ins: account locked for a few minutes',
    'nom de profil invalide : {name!r}':
        'invalid profile name: {name!r}',
    # --- ajouts 0.10 (unités, durées)
    '{d} j {h} h':
        '{d} d {h} h',
    '{d}j {h:02d}h{m:02d}':
        '{d}d {h:02d}h{m:02d}',
    ' (+ {size} repris)':
        ' (+ {size} resumed)',
    'en cours : ':
        'in progress: ',
    'identiques':
        'identical',
    'exclus':
        'excluded',
    'disparus':
        'gone',
    'entre 1s et 1h':
        'between 1s and 1h',
    'source : {detail}':
        'source: {detail}',
    'sous « {prefix} »':
        'under "{prefix}"',
    '« {bucket} » accessible · {content}':
        '"{bucket}" accessible · {content}',
    ' · serveur {server}':
        ' · server {server}',
    '  rapport : {path}':
        '  report: {path}',
    '  journal : {path}':
        '  log: {path}',
    # --- 0.11 (historique d'activité)
    "historique d'activité non repris : %s":
        'activity history not imported: %s',
    "historique d'activité : %d lancement(s) repris des versions précédentes":
        'activity history: %d run(s) imported from previous versions',
    'conversion du suivi (une seule fois)': 'converting the tracking database (one time only)',
    'suivi de %s non converti : pas assez de place sur le disque': 'tracking of %s not converted: not enough disk space',
    'index de recherche reconstruit : il ne correspond plus au suivi (%s)': 'search index rebuilt: it no longer matches the tracking database (%s)',
    'date non reconnue : {v}': 'unrecognized date: {v}',
    'le suivi de cette tâche est en cours de conversion : réessayer dans quelques minutes': 'the tracking database of this task is being converted: try again in a few minutes',
    'entretien du suivi de %s : %s': 'tracking maintenance of %s: %s',
    'index de recherche de %s : construction pour %d fichiers': 'search index of %s: building for %d files',
    'index de recherche de %s non construit : pas assez de place sur le disque': 'search index of %s not built: not enough disk space',
    'suivi de %s converti pour la recherche rapide en %.0f s': 'tracking of %s converted for fast search in %.0f s',
    # --- sécurité (0.12.2)
    'adresse du proxy (http://hôte:port) : ':
        'proxy address (http://host:port): ',
    "adresse du proxy (http://hôte:port) : l'identifiant ne sera envoyé qu'à elle":
        'proxy address (http://host:port): the credential will only be sent to it',
    "{path} : répertoire interne d'any2s3 (réglages, secrets), il ne peut pas être copié":
        '{path}: internal any2s3 directory (settings, secrets), it cannot be copied',
    "répertoire interne d'any2s3, jamais copié":
        'internal any2s3 directory, never copied',
    'adresse de proxy invalide (attendu : http://proxy.mondomaine.fr:8080, sans identifiant)':
        'invalid proxy address (expected: http://proxy.mydomain.com:8080, without credentials)',
    "le secret {ref!r} n'est lié à aucune adresse de proxy : l'enregistrer à nouveau avec l'adresse du proxy (Administration › Secrets, ou any2s3 secret set)":
        'secret {ref!r} is not bound to any proxy address: save it again with the proxy address (Administration › Secrets, or any2s3 secret set)',
    'le secret {ref!r} est réservé au proxy {allowed}, pas à {asked}':
        'secret {ref!r} is reserved for proxy {allowed}, not {asked}',
    "pas d'identifiant dans l'adresse du proxy : l'enregistrer dans Administration › Secrets et le choisir dans « Identifiant proxy »":
        'no credentials in the proxy address: save them in Administration › Secrets and pick them in "Proxy credentials"',
    "suivi de la tâche impossible à écrire ({exc}) : vérifier la place et l'état du disque du serveur ({dir}), puis relancer":
        "task tracking cannot be written ({exc}): check the server's disk space and health ({dir}), then run again",
    "{left} fichier(s) n'ont pas pu être traités (erreur inattendue, voir le journal) : relancer la tâche":
        '{left} file(s) could not be processed (unexpected error, see the log): run the task again',
}
