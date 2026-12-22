# Outils de migration NFS vers S3 : any2s3, rclone, AWS DataSync, Datadobi

🇬🇧 [English](COMPARISON.md) | 🇫🇷 Français

*État des lieux : décembre 2026, comparé à any2s3 0.11. Les fonctions des autres outils évoluent : vérifiez leur documentation avant de décider.*

any2s3 vise un besoin précis : **migrer un partage de fichiers (NFS, SMB monté, disque local) ou un bucket S3 vers un stockage S3 sur site** (Scality RING / ARTESCA, MinIO, Ceph…), avec une interface web, sans licence, et une installation hors ligne sur RHEL 9. Ce document le situe face aux outils existants, avec ses forces et ses limites.

## Les familles d'outils

### Outils libres en ligne de commande

| Outil | Ce qu'il fait bien | Limites pour ce besoin |
|---|---|---|
| **rclone** | La référence multi-stockages ; interface web officielle (`rclone gui` depuis la v1.74, ou `rclone rcd --rc-web-gui`) et nombreuses interfaces communautaires. | L'interface sert surtout à explorer et lancer des copies : pas de planning hebdomadaire du débit, pas de test de connexion détaillé, pas de comptes avec rôles. Débit depuis un montage NFS à régler (concurrence, taille des morceaux, RAM). |
| **MinIO `mc mirror`** | Synchronisation type rsync d'un système de fichiers ou d'un S3 vers un S3 compatible, mode `--watch`. | Pas d'interface graphique ; une copie interrompue se reprend en relançant la commande (à scripter soi-même). |
| **AWS File Mover Express** | Publié par AWS en 2026 (Apache 2.0) : interface de bureau et ligne de commande, pause et reprise, contrôle d'intégrité, surveillance de dossiers. | Annoncé pour des transferts de postes locaux vers Amazon S3 ; vérifier sa documentation avant de l'utiliser avec un autre S3. |
| **s5cmd** | Débit brut très élevé (Go, forte parallélisation), idéal pour des millions de petits fichiers. | Outil purement technique : pas de journal de reprise, pas d'interface, pas de suivi. |

### Services cloud

| Outil | Ce qu'il fait bien | Limites pour ce besoin |
|---|---|---|
| **AWS DataSync** | Console, planification, vérification d'intégrité, agent sur site, très grande échelle. | Conçu pour échanger avec des services AWS : un stockage objet auto-hébergé n'est utilisable qu'avec un service AWS de l'autre côté. Une copie NFS sur site → Scality sur site sans AWS n'est pas son cas d'usage ; compte AWS et facturation au volume. |

### Logiciels commerciaux de migration

| Outil | Ce qu'il fait bien | Limites pour ce besoin |
|---|---|---|
| **Datadobi DobiMigrate** | Migrations NAS et objet de très grande taille (milliards de fichiers), NFS v3/v4, SMB, S3 → S3, planification, limitation de débit, traçabilité de chaque fichier. | Licence commerciale, souvent vendue avec du conseil ; surdimensionné pour une migration de quelques dizaines de To. |
| **Komprise Elastic Data Migration** | Parallélisme réparti sur plusieurs appliances, analyse des données avant migration, conservation des permissions, MD5 par fichier. | Même positionnement : puissant, mais licence et infrastructure dédiées. |

## Tableau comparatif

| | **any2s3 0.11** | rclone + interface web | mc / s5cmd | AWS DataSync | Datadobi / Komprise |
|---|---|---|---|---|---|
| NFS → S3 sur site | ✅ | ✅ | ✅ | ❌ sans AWS | ✅ |
| Interface web complète (suivi, historique) | ✅ | Partielle | ❌ | ✅ (console AWS) | ✅ |
| Reprise à la part près après un plantage | ✅ journal SQLite | ❌ (S3, à notre connaissance) | Manuelle | ✅ | ✅ |
| Attente automatique si la source NFS ou le S3 tombe | ✅ | Nouvelles tentatives | Nouvelles tentatives | ✅ | ✅ |
| Planning hebdomadaire du débit | ✅ | `--bwlimit` horaire | ❌ | ✅ | ✅ |
| Test de connexion pas à pas (DNS, TLS, CA interne, proxy, droits) | ✅ | ❌ | ❌ | Partiel | Partiel |
| Rapport de fin de migration imprimable (PDF) | ✅ non signé | ❌ | ❌ | Rapports de tâche JSON | Rapport de traçabilité |
| Comptes, rôles, journal d'audit | ✅ | Basique | ❌ | IAM | ✅ |
| Vérification d'intégrité | SHA-256 ou relecture complète | Hash optionnel | MD5 | ✅ | ✅ avec traçabilité |
| Montée en charge sur plusieurs nœuds | ❌ | ❌ | ❌ | Plusieurs agents | ✅ |
| SMB natif et ACL | ❌ (SMB monté) | ❌ | ❌ | ✅ | ✅ |
| S3 → S3 | ✅ depuis la 0.8 | ✅ | ✅ | ✅ | ✅ |
| Installation | 1 RPM hors ligne, ISO, OVA | 1 binaire | 1 binaire | Agent + compte AWS | Appliance + licence |
| Prix | Gratuit (MIT) | Gratuit | Gratuit | Au volume | Licence |

## Quand choisir quoi

- **any2s3** : une équipe d'infrastructure qui migre un NAS vers un S3 sur site, sans budget de licence, qui veut une interface pour suivre et reprendre la copie sans surveiller un terminal, et une installation sans accès internet.
- **rclone / s5cmd / mc** : un administrateur à l'aise en ligne de commande, une copie ponctuelle, ou un besoin de débit maximal sur des millions de petits fichiers.
- **AWS DataSync** : la destination est AWS.
- **Datadobi / Komprise** : migration de plusieurs centaines de To ou de milliards de fichiers, SMB avec ACL à préserver, exigence de traçabilité contractuelle et besoin de support éditeur.

## Limites connues de any2s3 et pistes

| Limite | Piste |
|---|---|
| Un seul nœud : débit et nombre de fichiers plafonnés par la machine | Mode multi-workers (plusieurs VM se partagent les répertoires d'une même tâche) |
| Pas de SMB natif ni d'ACL | Lecture SMB native, conservation des ACL en métadonnées |
| Le rapport de migration n'est pas signé et ne liste pas chaque empreinte | Rapport signé avec empreintes, pour les audits |
| Pas encore de mesures publiées | Benchmarks face à rclone et s5cmd sur un vrai RING Scality |

## Sources

- rclone : [GUI](https://rclone.org/gui/), [`rclone gui`](https://rclone.org/commands/rclone_gui/)
- MinIO : [`mc mirror`](https://docs.min.io/aistor/reference/cli/mc-mirror/), [discussion sur la reprise automatique](https://github.com/minio/mc/issues/2046)
- AWS File Mover Express : [annonce (InfoQ)](https://infoq.com/news/2026/11/aws-s3-file-transfer)
- s5cmd : [comparaison avec l'AWS CLI (DoiT)](https://www.doit.com/blog/save-time-and-money-on-s3-data-transfers-surpass-aws-cli-performance-by-up-to-80x)
- AWS DataSync : [emplacements pris en charge](https://docs.aws.amazon.com/datasync/latest/userguide/working-with-locations.html), [stockage objet auto-hébergé](https://docs.aws.amazon.com/datasync/latest/userguide/create-object-location.html)
- Datadobi : [DobiMigrate 5.9, S3 → S3 (TechTarget)](https://www.techtarget.com/searchstorage/news/252485966/Data-migration-specialist-Datadobi-adds-S3-to-S3-support), [migration NAS (Blocks & Files)](https://blocksandfiles.com/2020/01/21/datadobi-nas-to-nas-storage-migration/)
- Komprise : [Elastic Data Migration](https://www.komprise.com/glossary_terms/nfs-data-migration/), [migration NAS et objet](https://www.komprise.com/use-cases/migrate-nas-and-s3-data/)
