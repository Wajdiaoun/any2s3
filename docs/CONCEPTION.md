# any2s3 – Document de conception (v1 à v3)

20 décembre 2026 · Wajdi

## Contexte et objectifs

any2s3 devient une application web auto-hébergée sur RHEL 9 qui migre des données fichier (NFS, SMB monté, disque local) vers tout stockage S3, avec reprise, planification, preuve d’intégrité et orchestration de plusieurs serveurs de copie.

**Point de départ.** Le dépôt [Wajdiaoun/any2s3](https://github.com/Wajdiaoun/any2s3) contient aujourd’hui un script Bash de 255 lignes (`any2s3.sh`) qui pilote rclone : copie sans suppression, reprise automatique avec attente croissante, limite de débit par plage horaire, vérification size/checksum/download, journal et rapport. Ses limites connues : un fichier interrompu repart de zéro, pas d’interface, pas de profils, un seul serveur.

**Objectifs du projet**

- Remplacer rclone par un moteur Python maîtrisé (boto3), qui reprend un fichier au milieu d’un envoi multipart.
- Piloter tout depuis un navigateur, sans que la copie dépende du poste de l’opérateur.
- Garantir l’intégrité de bout en bout et la prouver par un certificat vérifiable.
- Apporter des fonctions absentes des outils open source : échéance de fin, adaptation à la charge de production, audit avant migration, assistant de bascule.
- Servir de vitrine d’architecte système sur GitHub (licence MIT conservée).

**Hors périmètre** : migration de bases de données ou de volumes bloc, synchronisation bidirectionnelle permanente, envoi depuis le poste du navigateur.

## Périmètre par version

La v1 livre un outil complet sur un seul serveur ; la v2 le rend intelligent ; la v3 le rend distribué, prouvable et assisté.

| Domaine | v1 – Socle | v2 – Intelligence | v3 – Distribué et prouvable |
| --- | --- | --- | --- |
| Copie | Scan, workers parallèles, multipart avec reprise à la part près, retries avec backoff | Delta rapide par mtime des répertoires, déduplication par hash (CopyObject) | Regroupement des petits fichiers en tar indexés |
| Débit et planning | Limite globale, plages horaires (pause ou limite) par jour | Mode « finir avant une date », migration polie, auto-réglage | Débit réparti entre plusieurs movers |
| Intégrité | SHA-256 en option, stocké en métadonnée, vérification après envoi | Vérification par échantillonnage continue | Certificat de migration signé (arbre de Merkle) |
| Préparation | Simulation (dry-run), filtres include/exclude | Audit avant migration et règles de correction | Mode canary |
| Bascule | Passes de delta manuelles | Estimation du delta restant | Assistant de bascule orchestré |
| Échelle | Un serveur | Un serveur | Coordinateur + agents movers, work-stealing |
| Interface | Profils, tâches, progression, heure de fin, journal | Tableau de bord de charge et de tendance | Vue multi-movers, assistant IA |
| Exploitation | Rapport CSV/HTML, service systemd | Prometheus, notifications Teams/mail/webhook | Carte thermique des données, rapport PDF |

## Architecture générale

Tout le travail se fait sur le serveur RHEL qui monte la source : le navigateur ne fait que piloter, et la copie continue quand il est fermé.

![Architecture any2s3 : navigateur, nginx, serveur coordinateur (API, moteur, planificateur, bases), agents movers, source NFS et stockage S3](images/architecture.png)

L’API reçoit les ordres, le planificateur fixe à chaque minute le débit et le nombre de workers, et le moteur lit la source NFS puis écrit vers le S3, en notant chaque fichier et chaque part dans le journal de la tâche. En v3, des agents movers passent par le même point d’entrée HTTPS (mTLS) pour recevoir des unités de travail du coordinateur.

## Moteur de copie

Le moteur est une bibliothèque Python sans dépendance à l’interface : la même tâche tourne depuis l’API, la CLI ou un agent mover.

**Cycle d’une tâche**

1. **Scan** : parcours parallèle de la source (`os.scandir`, un thread par sous-arborescence), écriture par lots de 10 000 entrées dans le journal SQLite. On connaît ainsi le volume total dès la fin du scan.
2. **Planification** : chaque fichier reçoit un statut (`pending`, `skipped`, `excluded`) selon les filtres, l’âge minimal et la comparaison avec la destination (taille + mtime stocké en métadonnée, ou hash).
3. **Transfert** : un pool de workers prend les fichiers en `pending`. En dessous du seuil multipart (64 Mio par défaut) : un `PutObject`. Au-dessus : `CreateMultipartUpload`, puis des parts de taille fixe, chacune enregistrée (numéro, ETag) dès sa réussite.
4. **Vérification** : selon le profil, taille seule, SHA-256 comparé à la métadonnée, ou relecture complète.
5. **Clôture** : rapport, statistiques, et en v3 calcul du certificat.

**Reprise.** Au redémarrage, les fichiers `in_progress` sont repris : pour un multipart, `ListParts` confirme les parts déjà présentes, et l’envoi continue à la part suivante. Si la source a changé entre-temps (taille ou mtime), l’upload est annulé (`AbortMultipartUpload`) et le fichier recommence. Les uploads orphelins sont nettoyés en fin de tâche.

**Fichiers modifiés pendant la copie.** Taille et mtime sont relus après l’envoi ; s’ils ont bougé, le fichier repasse en `pending` pour la passe suivante.

**Limiteur de débit.** Un token bucket partagé par tous les workers d’un processus. Le planificateur modifie son débit à chaud ; un débit nul met les workers en pause entre deux parts.

**Erreurs.** Retries avec backoff exponentiel et jitter (5 tentatives par part). Les erreurs sont classées : réseau et 5xx = réessayables ; 403, 404 bucket, clé invalide = fatales pour le fichier ; erreur source (droits, fichier disparu) = journalisée, fichier en `failed`.

**Proxy et TLS.** Proxy HTTP/HTTPS par profil, avec authentification et liste d’exceptions, passé à botocore (`proxies`). Bundle CA personnalisé pour les proxys qui inspectent le SSL ; option « ne pas vérifier » réservée aux tests et signalée dans le rapport.

**Métadonnées conservées.** `x-amz-meta-mtime`, `-uid`, `-gid`, `-mode`, `-sha256`. Elles permettent la comparaison incrémentale et une restauration fidèle vers un système de fichiers.

**Bibliothèques** : boto3 / botocore, threads (le transfert et `hashlib` libèrent le GIL), SQLite en mode WAL.

## Modèle de données

Deux niveaux de stockage : une base centrale `any2s3.db` (profils, tâches, utilisateurs) et un journal SQLite par tâche (`jobs/<id>.db`), pour qu’une tâche de 100 millions de fichiers ne ralentisse pas le reste.

| Table | Base | Contenu principal | Version |
| --- | --- | --- | --- |
| `profile` | centrale | Nom, source, destination (endpoint, bucket, préfixe), options de copie, référence du secret, proxy, planning (JSON) | v1 |
| `secret` | centrale | Clés S3 et mot de passe proxy chiffrés (AES-GCM) | v1 |
| `job` | centrale | Profil, statut, mover, dates, compteurs (fichiers, octets), échéance cible | v1 |
| `user`, `audit_log` | centrale | Comptes, rôles, qui a lancé / modifié / arrêté quoi | v1 |
| `file` | journal | Chemin, taille, mtime, statut, clé S3, sha256, nb d’essais, dernière erreur | v1 |
| `upload` | journal | Fichier, UploadId, taille de part, parts envoyées (numéro, ETag) | v1 |
| `dir_state` | journal | Répertoire, mtime au dernier scan (delta rapide) | v2 |
| `audit_issue` | journal | Chemin, type de problème, règle appliquée, clé finale | v2 |
| `metric` | journal | Débit, latence source, taux d’erreur S3, nb de workers, par minute | v2 |
| `mapping` | journal | Ancien chemin → clé S3 (table réversible) | v2 |
| `merkle_node` | journal | Arbre de hash par répertoire, racine signée | v3 |
| `work_unit` | centrale | Lot de répertoires attribué à un agent, bail (lease) et état | v3 |
| `agent` | centrale | Mover, version, capacités, dernier battement de cœur | v3 |

Index indispensables sur `file(status)` et `file(path)`. Le journal est en mode WAL, écrit par lots, pour tenir plusieurs milliers de mises à jour par seconde. Au-delà de quelques centaines de millions de fichiers, ou en v3 avec beaucoup d’agents, la base centrale peut passer à PostgreSQL sans changer le code (SQLAlchemy).

## Profils, import/export et secrets

Un profil décrit une copie de façon complète et portable ; il s’exporte en YAML lisible et se réimporte sur un autre serveur, sans jamais contenir de secret en clair.

```yaml
version: 1
name: projets-marseille
source:
  path: /mnt/nfs/projets
  follow_symlinks: false
  min_age: 15m
  exclude: ["*.tmp", ".snapshot/**"]
destination:
  endpoint: https://s3.exemple.local
  bucket: archive-projets
  prefix: marseille/
  credentials: ref:s3-marseille     # référence, pas la clé
  storage_class: STANDARD
network:
  proxy: http://proxy.exemple.local:8080
  proxy_credentials: ref:proxy-corp
  no_proxy: ["10.0.0.0/8", "*.exemple.local"]
  ca_bundle: /etc/pki/tls/certs/ca-interne.pem
copy:
  mode: copy                        # copy | sync | sync-delete
  workers: 16
  part_size: 64MiB
  verify: sha256                    # none | size | sha256 | download
  overwrite: if-different           # never | if-different | always
schedule:
  timezone: Europe/Paris
  windows:
    - { days: [mon-fri], from: "08:00", to: "19:00", rate: 20MB/s }
    - { days: [mon-fri], from: "19:00", to: "08:00", rate: unlimited }
    - { days: [sat], from: "10:00", to: "14:00", rate: pause }
  deadline: 2027-01-15T06:00        # v2, facultatif
```

**Secrets.** Les clés S3 et mots de passe proxy sont stockés chiffrés côté serveur (AES-GCM) avec une clé maître lue dans un fichier `0600` hors base, ou dans le trousseau système. L’API ne les renvoie jamais au navigateur ; elle indique seulement « défini ». À l’export, un profil contient `ref:<nom>` ; à l’import, l’interface demande de relier chaque référence à un secret existant ou d’en saisir un.

**Export avec secrets (option).** Pour migrer un serveur entier : archive chiffrée par une phrase de passe saisie à l’export, jamais stockée.

**Validation.** Le YAML importé passe par un schéma (Pydantic) ; un champ inconnu ou une version plus récente est signalé avant l’enregistrement. Un bouton « Tester » vérifie l’accès source, la connexion S3 à travers le proxy, le droit d’écriture (objet test créé puis supprimé) et l’heure du serveur.

## Planification et débit

Un planificateur réévalue chaque minute le débit autorisé et le nombre de workers, à partir de trois entrées : les plages horaires (v1), l’échéance (v2) et la santé de la production (v2). Le résultat le plus restrictif l’emporte.

### Plages horaires (v1)

Chaque plage a des jours, une heure de début et de fin (une plage peut passer minuit), et une action : `pause`, un débit en Mo/s, ou `unlimited`. Hors plage, le débit par défaut du profil s’applique. Le fuseau est celui du profil, ce qui gère les changements d’heure. Une pause laisse les fichiers en cours finir leur part en cours, puis tout s’arrête proprement.

**Heure de fin estimée.** Elle ne divise pas simplement le reste par le débit actuel : le moteur simule les prochains jours, plage par plage, avec le débit réellement observé dans chaque type de plage (moyenne glissante sur 30 minutes). Une copie en pause chaque nuit affiche donc une date de fin réaliste.

### Mode « finir avant une date » (v2)

L’opérateur fixe une échéance au lieu d’un débit. Le planificateur calcule le débit nécessaire sur les heures encore ouvertes au transfert :

```latex
D_{requis} = \frac{V_{restant} \times (1 + m)}{\sum_{plages\ ouvertes} durée \times facteur_{plage}}
```

`m` est une marge de sécurité (15 % par défaut) et le facteur reflète le plafond de chaque plage. Le moteur copie au débit requis, pas plus vite, pour ne pas peser inutilement sur la production. Il alerte dès que l’échéance devient intenable, avec une proposition chiffrée : ouvrir une plage, augmenter le plafond de jour, ajouter des workers ou un mover.

### Migration polie (v2)

Le moteur mesure en continu la latence de la source (temps de `stat` et de lecture de 1 Mio, comparé à une référence prise au calme), les réponses S3 `503 SlowDown` et les timeouts. Il ajuste le nombre de workers comme TCP ajuste sa fenêtre (AIMD) :

- santé correcte pendant 2 minutes → +1 worker, jusqu’au plafond du profil ;
- latence source au-delà de 2× la référence, ou plus de 1 % d’erreurs S3 → workers divisés par 2 (minimum 1) ;
- chaque décision est tracée dans la table `metric` et visible sur un graphique.

Sur un serveur NFS, la commande `nfsiostat` du mover sert de second indicateur quand elle est disponible.

### Auto-réglage (v2)

Avant la copie, un banc d’essai de 3 à 5 minutes envoie un échantillon réel (petits et gros fichiers) vers un préfixe temporaire, en faisant varier les workers (4 à 64) et la taille de part (8 à 128 Mio). Il retient la meilleure combinaison, l’enregistre dans le profil, puis supprime l’échantillon.

## Audit avant migration

L’audit s’appuie sur le scan, ne transfère rien, et rend la liste de tout ce qui posera problème en S3, avec une règle de traitement par catégorie choisie avant le lancement.

| Problème détecté | Pourquoi c’est un problème | Règles proposées |
| --- | --- | --- |
| Clé de plus de 1024 octets | Refusée par S3 | Raccourcir avec un hash + table de correspondance, ou ignorer |
| Nom non UTF-8 | Clé illisible ou refusée | Transcoder depuis Latin-1 / CP1252, ou encoder en pourcentage |
| Caractères à risque (`\`, contrôle, `//`, espace final) | Problèmes d’outils et d’URL | Remplacer par une séquence définie |
| Lien symbolique | N’existe pas en S3 | Suivre, ignorer, ou stocker la cible en métadonnée |
| Hard links | Données copiées plusieurs fois | Copier une fois + `CopyObject` côté serveur pour les autres |
| Fichier creux (sparse) | Le volume réel envoyé explose | Signaler le volume apparent et réel, copier ou ignorer |
| Fichier spécial (socket, FIFO, périphérique) | Non copiable | Ignorer et journaliser |
| Droits insuffisants | Échec en cours de copie | Lister, corriger avant, ou ignorer |
| Fichier modifié récemment | Copie incohérente | Report via l’âge minimal |
| Collision après transformation | Deux fichiers vers la même clé | Suffixe numéroté, signalé en rouge |
| Objet déjà présent et différent | Écrasement possible | Ne jamais écraser, écraser, ou versionner |

**Résultat.** Un tableau de synthèse (nombre et volume par catégorie), la liste détaillée exportable en CSV, et un aperçu des clés finales pour un échantillon. Chaque transformation est inscrite dans la table de correspondance, qui fait partie du rapport final : on retrouve toujours où un fichier est parti.

**Profil de la donnée** (fourni en même temps) : répartition par taille, âge, extension et propriétaire, nombre de petits fichiers, profondeur maximale. Ces chiffres alimentent l’auto-réglage et l’estimation de durée.

## Intégrité et certificat de migration

L’intégrité repose sur un SHA-256 calculé à la lecture de la source, jamais sur l’ETag : l’ETag d’un objet multipart n’est pas le MD5 du fichier.

### Niveaux de vérification (v1)

| Niveau | Ce qui est vérifié | Coût |
| --- | --- | --- |
| `none` | Rien au-delà du succès de l’envoi | Aucun |
| `size` | Taille de l’objet (`HeadObject`) | Très faible |
| `sha256` | Hash calculé pendant la lecture, stocké en `x-amz-meta-sha256` ; checksums S3 additionnels (CRC32C/SHA256 par part) quand le stockage les accepte | CPU à la lecture, pas de relecture |
| `download` | Relecture complète de l’objet et recalcul du hash | Double le trafic |

La prise en charge des checksums S3 additionnels varie selon les stockages (Scality RING, ARTESCA, MinIO, AWS) : le bouton « Tester » du profil la détecte, et le moteur revient à la seule métadonnée sinon.

### Vérification continue (v2)

Après la migration, une tâche planifiée relit chaque jour un échantillon aléatoire (0,1 % des objets par défaut, plafonné en volume) et compare le hash. Elle détecte une corruption silencieuse ou un objet supprimé côté stockage.

### Certificat de migration (v3)

En fin de tâche, le moteur construit un arbre de Merkle qui suit l’arborescence : chaque feuille est le hash d’un fichier (chemin, clé S3, taille, SHA-256), chaque répertoire le hash de ses enfants triés, et la racine résume toute la migration en 32 octets.

Le certificat contient la racine, les compteurs, les dates, le profil (sans secret), la version de l’outil et l’identité de l’opérateur. Il est signé en Ed25519 par la clé du serveur et livré en trois pièces :

- `certificate.json` : le certificat signé ;
- `manifest.jsonl.zst` : une ligne par fichier, compressée ;
- `certificate.pdf` : la version lisible pour un auditeur ou un client.

La vérification se fait sans l’application, avec la CLI seule : `any2s3 cert verify` contrôle la signature, recalcule la racine depuis le manifeste et, au choix, relit tout ou un échantillon d’objets. Pour prouver qu’un fichier précis faisait partie de la migration, la CLI fournit sa preuve de Merkle (une vingtaine de hash), sans révéler le reste du manifeste.

Option : déposer le certificat dans un bucket avec Object Lock (mode compliance), pour qu’il ne puisse plus être modifié ni supprimé.

## Assistant de bascule

L’assistant transforme la bascule, aujourd’hui faite à la main avec des scripts, en une procédure guidée dont la durée d’interruption est connue avant de couper les écritures.

**Préparation (en continu).** Après la copie initiale, des passes de delta tournent automatiquement (delta rapide v2). Chaque passe mesure le volume modifié par heure ; l’écran affiche en permanence :

- le delta restant (fichiers, octets) et son rythme de création ;
- la durée estimée du gel : « si les écritures s’arrêtent maintenant, la passe finale prendra environ 12 min » ;
- la convergence : si le delta grossit plus vite qu’il n’est rattrapé, l’assistant le signale et propose plus de débit pendant les heures creuses.

**Déroulé de la bascule**

1. L’opérateur choisit un créneau ; l’assistant vérifie que la durée estimée y tient.
2. Checklist personnalisable à cocher : applications arrêtées, export NFS passé en lecture seule, sauvegarde faite. Chaque case est horodatée avec son auteur.
3. Passe finale à pleine vitesse, plages horaires ignorées, progression en direct.
4. Vérification : comparaison complète source/destination (liste, taille, hash si demandé). Toute différence bloque l’étape suivante.
5. Rapport de bascule et certificat (v3), puis checklist de remise en service côté applications.
6. Plan de retour arrière documenté : la source n’est jamais modifiée, il suffit de la repasser en lecture-écriture.

**Mode canary (v3).** Avant la migration complète, l’outil sélectionne un échantillon représentatif (environ 1 %, réparti par taille, type et profondeur) dans un préfixe dédié, pour que les équipes applicatives testent leur code S3 sur des données réelles.

## Plusieurs movers coordonnés

En v3, un serveur any2s3 joue le rôle de coordinateur et répartit une tâche entre plusieurs agents movers RHEL qui montent tous la même source ; le débit total croît presque linéairement jusqu’à la limite du NAS ou du S3.

**Rôles**

- **Coordinateur** : l’application complète (interface, API, base centrale). Il découpe le scan en unités de travail (un sous-répertoire ou un lot d’environ 10 000 fichiers / 50 Gio) et suit leur état.
- **Agent** : le même paquet lancé en mode `any2s3 agent`, sans interface. Il demande une unité, la copie avec le moteur standard, renvoie ses compteurs et métriques, puis en demande une autre.

**Protocole.** Les agents initient toutes les connexions vers le coordinateur (HTTPS + WebSocket), ce qui évite d’ouvrir des ports sur les movers. Chaque agent s’enregistre avec un jeton d’inscription à usage unique, puis s’authentifie par certificat client (mTLS).

**Bail (lease) et work-stealing.** Une unité est attribuée avec un bail de 5 minutes, renouvelé par le battement de cœur. Un agent qui ne répond plus perd ses unités, reprises par d’autres grâce au journal par fichier : rien n’est recopié inutilement. Un agent qui a fini prend la moitié du travail restant de l’unité la plus lente.

**Débit et politesse répartis.** Le plafond de débit et l’échéance s’appliquent à la tâche entière : le coordinateur répartit le budget entre agents en fonction de leur débit observé. La migration polie consolide les mesures de latence de tous les agents, car c’est le même NAS qui souffre.

**Secrets.** Les clés S3 sont transmises à l’agent au moment de l’attribution, chiffrées pour lui, et gardées en mémoire seulement.

**Prérequis côté agent** : même point de montage pour la source (contrôlé par un fichier témoin), même accès réseau au S3, horloge synchronisée (chrony).

## Assistant IA

L’assistant aide l’opérateur à comprendre et configurer, mais n’agit jamais seul : toute action qu’il propose (modifier un profil, relancer des fichiers) passe par un bouton de confirmation.

**Fonctions**

- **Expliquer une erreur** en langage clair, avec la correction : « 403 AccessDenied sur `PutObject` → la politique du bucket n’autorise pas ce compte ; vérifier la policy ou le rôle IAM ».
- **Analyser une tâche** terminée ou en échec : regroupement des erreurs par cause, fichiers concernés, actions conseillées.
- **Créer un planning à partir d’une phrase** : « pause en heures ouvrées du lundi au vendredi, pleine vitesse le week-end » devient des plages prêtes à valider.
- **Répondre aux questions** sur la tâche : « pourquoi ça ralentit depuis 14 h ? », en s’appuyant sur les métriques (migration polie, erreurs S3).
- **Résumer l’audit** avant migration et proposer les règles de correction adaptées.

**Fournisseur au choix**

- **Local** : Ollama sur le serveur ou le réseau interne. Aucune donnée ne sort, adapté aux données sensibles.
- **API externe** : un fournisseur compatible, avec passage par le proxy du profil.
- **Désactivé** par défaut.

**Ce qui est envoyé au modèle.** Seulement des statistiques, des messages d’erreur et des extraits de journal. Les chemins de fichiers peuvent être masqués (option activée par défaut avec une API externe) ; le contenu des fichiers et les secrets ne sont jamais envoyés.

**Mise en œuvre.** Le modèle appelle des outils en lecture seule de l’API interne (`get_job_stats`, `get_errors`, `get_metrics`) ; les actions retournent une proposition que l’interface affiche pour validation.

## Interface web et API

L’interface est une application React (Vite + TypeScript) servie par le backend ; tout ce qu’elle fait passe par une API REST publique et documentée (OpenAPI généré par FastAPI), donc scriptable.

**Écrans**

- **Tableau de bord** : tâches en cours, débit total, heure de fin de chacune, alertes (échéance menacée, erreurs).
- **Profils** : liste, création guidée, explorateur des chemins du serveur, test de connexion, import/export YAML.
- **Tâche** : progression globale et par fichier en cours, débit et workers dans le temps, heure de fin, boutons pause / reprise / arrêt, fichiers en échec relançables.
- **Planning** : grille hebdomadaire où l’on dessine les plages à la souris, avec l’échéance et la date de fin simulée.
- **Audit** (v2) : synthèse par catégorie, choix des règles, aperçu des clés.
- **Bascule** (v3) : delta restant, durée de gel estimée, checklist, passe finale.
- **Movers** (v3) : agents, état, unités en cours, débit par agent.
- **Rapports et certificats**, **Administration** (utilisateurs, rôles, paramètres, journal d’audit).

**Temps réel.** Un WebSocket par tâche pousse un état agrégé chaque seconde (pas un message par fichier), ce qui reste léger même à des milliers de fichiers par seconde.

**Principales routes**

| Méthode et route | Rôle |
| --- | --- |
| `GET/POST /api/profiles`, `GET/PUT/DELETE /api/profiles/{id}` | Gérer les profils |
| `POST /api/profiles/{id}/test` | Tester source, S3, proxy |
| `POST /api/profiles/import`, `GET /api/profiles/{id}/export` | Import / export YAML |
| `POST /api/jobs` | Lancer une tâche (copie, audit, vérification, dry-run) |
| `POST /api/jobs/{id}/pause`, `/resume`, `/cancel`, `/retry-failed` | Piloter une tâche |
| `GET /api/jobs/{id}/files?status=failed` | Lister les fichiers par statut |
| `WS /api/jobs/{id}/stream` | Progression en direct |
| `GET /api/jobs/{id}/report`, `/certificate` | Rapport, certificat |
| `POST /api/agents/register`, `WS /api/agents/{id}` | Agents movers (v3) |
| `GET /metrics` | Métriques Prometheus |

**CLI.** `any2s3` reprend les mêmes fonctions (`profile`, `job`, `audit`, `cert`, `agent`) et parle soit au moteur local, soit à l’API d’un serveur distant. Le script Bash actuel reste disponible dans `legacy/` pour ceux qui l’utilisent déjà.

## Sécurité

L’outil détient des clés S3 et lit des données métier : il est traité comme un composant d’infrastructure sensible, fermé par défaut.

- **Authentification** : comptes locaux (mot de passe hashé en Argon2id, verrouillage après 5 échecs) ; LDAP / Active Directory en v2 ; OIDC (SSO) en option v3. Pas de compte par défaut : le premier administrateur est créé par `any2s3 admin create`.
- **Rôles** : `admin` (tout), `operator` (lancer et piloter les tâches, gérer les profils), `viewer` (lecture seule). Les secrets ne sont visibles par personne, seulement remplaçables par un admin.
- **Session** : cookie `HttpOnly`, `Secure`, `SameSite=Strict`, protection CSRF, expiration après inactivité.
- **Transport** : HTTPS obligatoire via nginx, certificat de la CA interne, TLS 1.2 minimum. mTLS entre coordinateur et agents (v3).
- **Explorateur de fichiers** : limité à une liste de racines autorisées (`/mnt/...`) ; aucun accès à `/etc`, `/root` ou aux autres chemins système.
- **Moindre privilège** : le service tourne sous un utilisateur dédié `any2s3`, sans root. Les droits de lecture sur la source passent par un groupe ou des ACL, et le service unit systemd est durci (`ProtectSystem=strict`, `NoNewPrivileges=yes`, `ReadWritePaths` limités).
- **Journal d’audit** : connexions, création ou modification de profil, lancement, pause, arrêt, export, bascule ; non modifiable depuis l’interface.
- **Côté S3** : recommander un compte dédié à la migration avec une policy limitée aux buckets cibles (`PutObject`, `GetObject`, `ListBucket`, multipart), sans `DeleteObject` sauf en mode sync avec suppression.
- **Chaîne logicielle** : dépendances verrouillées, scan `pip-audit` et `npm audit` dans la CI, image conteneur signée.

## Observabilité et notifications

Chaque tâche est suivable hors de l’interface : par métriques, par journaux structurés et par notifications.

**Métriques Prometheus (v2)** exposées sur `/metrics` (lecture protégée par jeton) :

| Métrique | Type | Sens |
| --- | --- | --- |
| `any2s3_bytes_transferred_total{job}` | compteur | Octets envoyés |
| `any2s3_files_total{job,status}` | compteur | Fichiers par statut |
| `any2s3_throughput_bytes{job}` | jauge | Débit instantané |
| `any2s3_workers{job}` | jauge | Workers actifs (migration polie) |
| `any2s3_source_latency_seconds{job}` | histogramme | Latence de la source |
| `any2s3_s3_errors_total{job,code}` | compteur | Erreurs S3 par code |
| `any2s3_eta_timestamp{job}` | jauge | Heure de fin estimée |
| `any2s3_deadline_margin_seconds{job}` | jauge | Avance ou retard sur l’échéance |

Un tableau de bord Grafana prêt à importer est fourni dans `deploy/grafana/`.

**Journaux.** JSON structuré sur la sortie standard (récupéré par journald), un fichier par tâche, rotation automatique. Niveau réglable à chaud.

**Notifications (v2).** E-mail (SMTP), Microsoft Teams, Slack ou webhook générique, choisis par profil. Événements : fin de tâche, échec, taux d’erreur anormal, échéance menacée, agent perdu, bascule prête.

**Rapports.** CSV et HTML en v1 (copiés, ignorés, en échec, débit moyen, durée) ; PDF en v3, avec le certificat.

**Carte thermique (v3).** Vue de la source par âge, taille, propriétaire et type, construite à partir du scan, pour décider ce qu’on migre, ce qu’on archive et ce qu’on supprime.

## Déploiement sur RHEL 9

Deux modes d’installation, avec le même comportement : un conteneur Podman géré par systemd (recommandé), ou une installation native en environnement virtuel Python.

**Mode conteneur (Podman + Quadlet)**

- Image unique contenant l’API, le moteur et l’interface compilée ; le même binaire sert de coordinateur ou d’agent selon la commande.
- Fichier `/etc/containers/systemd/any2s3.container` : démarrage au boot, redémarrage automatique, volumes `/var/lib/any2s3` (bases, journaux, certificats) et sources NFS montées en lecture seule (`:ro`).
- Mise à jour : nouvelle image, `systemctl restart any2s3` ; les tâches reprennent seules grâce au journal.

**Mode natif**

- Python 3.12 de l’AppStream RHEL 9, venv dans `/opt/any2s3`, utilisateur système `any2s3`, unité systemd durcie fournie. Un RPM est prévu en v2.

**nginx en frontal** (paquet RHEL) : TLS avec le certificat de la CA interne, redirection HTTP vers HTTPS, proxy vers `127.0.0.1:8080`, support WebSocket, taille d’en-têtes et timeouts adaptés.

**SELinux et pare-feu**

```bash
firewall-cmd --permanent --add-service=https && firewall-cmd --reload
setsebool -P httpd_can_network_connect 1     # nginx -> backend local
setsebool -P virt_use_nfs 1                  # conteneur -> montages NFS (à valider selon container-selinux)
```

**Montages NFS recommandés pour la lecture** : `ro,hard,nconnect=8,rsize=1048576,vers=4.1` (ou `vers=3` selon le NAS), `noatime` pour ne pas modifier la source en la lisant.

**Dimensionnement indicatif d’un mover** : 8 vCPU, 16 Go de RAM, 2 × 10 GbE (bond LACP), disque local de 50 Go pour les journaux SQLite. Le hash SHA-256 consomme environ un cœur par 1 Go/s ; au-delà, ajouter des cœurs ou des movers.

**Sauvegarde** : `/var/lib/any2s3` (bases et clé de signature) ; la clé maître des secrets se sauvegarde à part.

## Structure du dépôt

Le dépôt existant `Wajdiaoun/any2s3` garde son nom et sa licence MIT ; le script actuel passe dans `legacy/` et la nouvelle application s’organise ainsi :

```text
any2s3/
├── legacy/any2s3.sh            # script Bash actuel (rclone), conservé
├── src/any2s3/
│   ├── core/                   # moteur : aucune dépendance web
│   │   ├── scanner.py          # parcours parallèle, delta par mtime de répertoire
│   │   ├── transfer.py         # PutObject / multipart avec reprise
│   │   ├── journal.py          # SQLite par tâche
│   │   ├── ratelimit.py        # token bucket
│   │   ├── verify.py           # SHA-256, checksums S3, relecture
│   │   ├── audit.py            # problèmes S3 et règles de correction
│   │   ├── merkle.py           # arbre, preuves, signature
│   │   └── s3client.py         # boto3, proxy, CA, détection des capacités
│   ├── scheduler/              # plages, échéance, migration polie, auto-réglage
│   ├── profiles/               # schémas Pydantic, import/export YAML, secrets
│   ├── api/                    # FastAPI : routes, WebSocket, auth
│   ├── cluster/                # coordinateur, agent, baux, work-stealing (v3)
│   ├── assistant/              # outils et fournisseurs IA (v3)
│   └── cli.py                  # commande any2s3
├── web/                        # React + Vite + TypeScript
├── deploy/
│   ├── Containerfile
│   ├── quadlet/any2s3.container
│   ├── systemd/any2s3.service
│   ├── nginx/any2s3.conf
│   └── grafana/dashboard.json
├── tests/
│   ├── unit/
│   └── integration/            # contre MinIO en conteneur, et fautes injectées
├── docs/                       # architecture, exploitation, ce document
├── pyproject.toml
├── README.md / README.fr.md
└── LICENSE
```

**Intégration continue (GitHub Actions)** : ShellCheck pour `legacy/` (déjà en place), ruff + mypy + pytest pour Python, lint et build pour `web/`, tests d’intégration contre MinIO, construction de l’image et publication sur GitHub Container Registry à chaque version.

**Tests de robustesse** essentiels : coupure réseau en plein multipart, arrêt brutal du processus (`kill -9`), fichier modifié pendant l’envoi, erreurs 503 simulées, proxy qui refuse, noms de fichiers pathologiques. Un proxy de test (toxiproxy) injecte latence et coupures.

## Feuille de route et risques

Le moteur passe en premier, testé en CLI sur un vrai RHEL avant toute interface ; chaque version se termine par une migration réelle de bout en bout.

**Étapes et critères de sortie**

1. **Moteur v1 en CLI** : scan, journal, multipart avec reprise, limiteur, proxy, SHA-256. Sortie : 1 To et 1 million de fichiers copiés vers Scality, avec `kill -9` et coupure réseau en cours de route, zéro fichier manquant ou corrompu.
2. **API + planificateur v1** : profils, import/export, plages horaires, heure de fin simulée. Sortie : une tâche pilotée entièrement par l’API.
3. **Interface web v1 + déploiement** : écrans tableau de bord, profils, tâche, planning ; image Podman, nginx, SELinux. Sortie : installation sur un RHEL vierge en moins de 15 minutes avec le README.
4. **v2** : audit avant migration, échéance, migration polie, auto-réglage, delta rapide, Prometheus, notifications, LDAP.
5. **v3** : certificat de migration, assistant de bascule, canary, coordinateur et agents, assistant IA, PDF, carte thermique.

**Risques principaux**

| Risque | Effet | Parade |
| --- | --- | --- |
| Journal SQLite trop lent au-delà de 100 millions de fichiers | Scan et mises à jour qui ralentissent | Écritures par lots, WAL, index ciblés ; journal partitionné par sous-arborescence si besoin |
| Compatibilité S3 variable (checksums, ListParts, Object Lock) | Fonction indisponible sur certains stockages | Détection des capacités au test du profil, repli automatique, matrice de compatibilité publiée |
| Coupures et cas limites mal reproduits | Perte ou doublon de données en production | Tests d’injection de fautes (toxiproxy, kill -9) dans la CI |
| Périmètre trop large pour un développeur seul | v3 jamais terminée | Livrer et publier chaque version utilisable seule ; v3 découpée en fonctions indépendantes |
| Mesures de latence source peu fiables | Migration polie qui freine à tort ou trop tard | Référence prise au calme, lissage, décisions tracées et plafond manuel toujours prioritaire |
| Gestion des secrets | Fuite de clés S3 | Chiffrement, jamais renvoyés à l’interface, compte S3 dédié à droits minimaux |

**Questions ouvertes**

- Version et options exactes du RING / ARTESCA cible (checksums additionnels, Object Lock) à confirmer.
- SMB en source native (sans montage) : utile ou hors périmètre ?
- Faut-il une restauration S3 → fichiers dans l’outil, en s’appuyant sur les métadonnées POSIX conservées ?
