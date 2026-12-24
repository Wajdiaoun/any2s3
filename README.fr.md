# <img src="docs/images/logo.svg" alt="" width="44" align="absmiddle"> any2s3 : outil de migration NFS, SMB et S3 vers S3

[![Tests](https://github.com/Wajdiaoun/any2s3/actions/workflows/tests.yml/badge.svg)](https://github.com/Wajdiaoun/any2s3/actions/workflows/tests.yml) [![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

🇬🇧 [English](README.md) | 🇫🇷 Français

**Migrer des données NFS, SMB et S3 vers un stockage S3** (Scality RING / ARTESCA, MinIO, Ceph, AWS…) depuis une interface web ou en ligne de commande, **sans perte et sans limite de taille de fichier côté outil** : reprise après plantage à la partie près, vérification d'intégrité de bout en bout, planning du débit, proxy, tableaux de bord et rapport de migration en PDF. Un seul RPM hors ligne pour RHEL 9 et Rocky Linux 9, en français et en anglais.

![Tableau de bord any2s3 : tâches, activité, derniers lancements et ressources du serveur](docs/images/tests/tableau-fr.png)

- [Migrer des fichiers NFS vers S3, étape par étape](docs/MIGRER-NFS-VERS-S3.md)
- [Cas de test avec captures d'écran](docs/CAS-DE-TEST.md)
- [Comparaison avec rclone, AWS DataSync, Datadobi et d'autres](docs/COMPARAISON.md)
- [Télécharger](https://github.com/Wajdiaoun/any2s3/releases/latest) · [Historique des versions](CHANGELOG.md) · [Document de conception](docs/CONCEPTION.md)

> **any2s3 s'appelait nfs2s3** jusqu'à la version 0.6. Le nouveau nom annonce la suite : d'autres types de sources que NFS (SMB/CIFS, S3 vers S3). Une installation nfs2s3 se met à jour en installant simplement le RPM any2s3 (voir [Mise à jour depuis nfs2s3](#mise-à-jour-depuis-nfs2s3)) ; la commande `nfs2s3`, le service `nfs2s3`, les variables `NFS2S3_*` et les anciens chemins continuent de fonctionner.

## Garanties

- **Aucune suppression**, ni sur la source ni sur S3.
- **Reprise exacte** : chaque part confirmée par S3 est inscrite dans un journal SQLite. Après un `kill -9`, une coupure réseau ou un reboot, la relance reprend à la première part manquante, sans renvoyer le reste.
- **Intégrité** : chaque envoi porte un `Content-MD5` (S3 refuse une part altérée) ; l'ETag de chaque part et l'ETag final multipart sont recalculés et comparés. En mode `sha256` (défaut), le SHA-256 complet est calculé avant l'envoi et stocké en `x-amz-meta-sha256` ; en mode `download`, l'objet est relu intégralement.
- **Fichiers modifiés pendant la copie** : détectés (taille, date, et MD5 de chaque part relue) et jamais marqués comme copiés ; ils sont recopiés au passage suivant.
- **Idempotent** : relancer la même commande ne renvoie que ce qui manque ou a changé. Un objet déjà identique sur S3 (taille + date) est ignoré.
- **Dates d'origine conservées** : S3 date chaque objet du jour de son envoi (`Last-Modified`, non modifiable). La date de modification d'origine est donc gardée dans les métadonnées de l'objet, `x-amz-meta-mtime`, en secondes depuis 1970 au format de rclone (qui la restaure). Avec `copy.preserve_metadata` (activé par défaut) : aussi `btime` (date de création, si le système de fichiers la fournit : xfs, ext4 oui ; NFS selon le serveur), `atime`, `ctime`, `uid`, `gid` et `mode`.
- **Mémoire bornée** (`memory_budget`) quelle que soit la taille des fichiers : les parts plus grosses que le budget sont lues et envoyées en flux.
- **Coupures de la source ou du S3** : si la source (serveur NFS arrêté, partage démonté, réseau coupé, montage figé) ou le S3 (maintenance, panne) ne répond plus, aucun fichier n'est compté en échec : les fichiers en cours sont remis dans la file, et selon le profil la tâche attend le retour puis reprend seule, ou s'arrête pour une reprise manuelle. Une erreur sur un seul fichier (fichier abîmé, supprimé) reste un échec ordinaire : la racine de la source, ou le S3, est vérifiée pour faire la différence.
- **Redémarrage ou plantage du serveur any2s3** : la tâche reprend au démarrage (ou attend un clic, selon le profil) à la part près, sans renvoyer ce qui est déjà copié, et par défaut sans re-parcourir toute la source (reprise rapide).

### Taille des fichiers

L'outil n'impose aucune limite : la taille de part s'agrandit automatiquement pour rester sous 10 000 parts (par exemple environ 525 Mio pour un fichier de 5 Tio). La seule limite est celle du stockage cible pour **un objet** : 5 Tio sur AWS (réglage `copy.max_object_size`, à augmenter si votre stockage accepte plus). Un fichier qui la dépasse est signalé clairement, sans rien envoyer.

## ISO clé en main (Rocky Linux 9)

Les [releases](https://github.com/Wajdiaoun/any2s3/releases) 0.3.0 et 0.4.0 fournissent aussi une ISO (~1,8 Go, encore sous l'ancien nom : `nfs2s3-<version>-rocky9-x86_64.iso`, mot de passe root `nfs2s3`) ; les suivantes, `any2s3-<version>-rocky9-x86_64.iso`, seront produites une fois la solution validée, et une machine déjà installée se met à jour avec le RPM. C'est une installation complète de Rocky Linux 9 avec any2s3, sans aucune question et sans accès internet.

1. Démarrer une VM (2 vCPU, 4 Go de RAM, disque de 20 Go minimum) ou un serveur sur l'ISO. **Le premier disque est entièrement effacé** ; les disques suivants ne sont pas touchés.
2. L'installation dure environ 3 minutes, puis la machine redémarre.
3. La console affiche l'adresse de l'interface : `https://<adresse>/`.
4. Connexion console : `root` / `any2s3` (`nfs2s3` pour les ISO 0.3.0 et 0.4.0). Un nouveau mot de passe est demandé immédiatement.
5. Le compte `admin` de l'interface et son mot de passe aléatoire sont dans `/root/any2s3-admin.txt` (`/root/nfs2s3-admin.txt` pour les ISO 0.3.0 et 0.4.0).

Le réseau est en DHCP (à fixer ensuite avec `nmtui`), le clavier en français, le fuseau Europe/Paris. Le certificat HTTPS est autosigné et propre à chaque machine : le remplacer par celui de la CA interne dans `/etc/pki/tls/certs/any2s3.crt` et `/etc/pki/tls/private/any2s3.key`. Pour se connecter en SSH, créer un utilisateur (la connexion root par mot de passe reste désactivée, comme sur RHEL). Les firmwares matériels ne sont pas inclus pour garder l'ISO sous 2 Go : sur un serveur physique dont la carte réseau en a besoin, `dnf install linux-firmware`.

Construire l'ISO soi-même (sur Rocky/RHEL 9, en root) : `iso/build-iso.sh dist/any2s3-<version>-1.el9.x86_64.rpm`.

## OVA pour VMware

La release 0.4.0 fournit aussi une OVA (`nfs2s3-0.4.0-x86_64.ova`, sous l'ancien nom ; identifiants de l'ISO 0.4.0) : la même installation, déjà faite, à importer dans vCenter (« Déployer un modèle OVF »). Matériel : 2 vCPU, 4 Go de RAM, disque de 20 Go en allocation dynamique, contrôleur VMware Paravirtual, carte VMXNET3, open-vm-tools inclus.

À l'import, l'étape « Personnaliser le modèle » propose :

| Champ | Exemple | Vide |
|---|---|---|
| Nom de la machine | `any2s3-mrs` | `any2s3` |
| Adresse IP / masque | `10.10.10.50/24` | DHCP |
| Passerelle | `10.10.10.1` | |
| Serveurs DNS | `10.10.10.2,10.10.10.3` | ceux du DHCP |
| Domaine DNS | `mondomaine.fr` | |
| Serveurs NTP | `ntp1.mondomaine.fr` | serveurs publics Rocky |

Ces valeurs sont appliquées au premier démarrage (une valeur invalide est ignorée et notée dans le journal : `journalctl -u any2s3-firstboot`). Ensuite, mêmes identifiants que l'ISO : `root` / `any2s3` à changer à la première connexion, compte `admin` de l'interface dans `/root/any2s3-admin.txt`. Chaque VM déployée a son propre certificat, son propre mot de passe admin, ses propres clés SSH et son propre machine-id.

Sur un ESXi seul (sans vCenter), les champs ne sont pas toujours transmis : la VM démarre alors en DHCP, et l'adresse se règle avec `nmtui`. Pour agrandir le disque : l'agrandir dans vSphere, puis lancer `any2s3-agrandir-disque` (étend la partition, le LVM et `/`, sans arrêt).

Sous KVM / Proxmox, convertir le disque (`tar xf any2s3-*.ova && qemu-img convert -O qcow2 any2s3-*-disk1.vmdk any2s3.qcow2`) ; les mêmes paramètres peuvent être fournis par `-fw_cfg name=opt/any2s3/ovfenv,file=env.xml` (environnement OVF).

## Installation (RHEL 9)

Un seul paquet RPM, autonome : toutes les dépendances Python sont embarquées, aucun accès internet n'est nécessaire.

```bash
sudo dnf install ./any2s3-0.12.2-1.el9.x86_64.rpm      # tire seulement python3.11 depuis AppStream
sudo any2s3 user add admin --role admin               # compte de l'interface web
sudo systemctl enable --now any2s3                    # interface sur http://127.0.0.1:8080
```

Le paquet crée l'utilisateur système `any2s3`, le service `any2s3.service` (durci), la configuration `/etc/any2s3/server.yaml` et l'état dans `/var/lib/any2s3`. La commande `any2s3`, lancée en root, s'exécute sous l'utilisateur `any2s3` pour que le service puisse relire ce qu'elle crée. Une mise à jour (`dnf upgrade ./any2s3-*.rpm`) garde la configuration et l'état ; une désinstallation garde l'état. L'utilisateur `any2s3` doit pouvoir lire les répertoires sources (groupe ou ACL).

Le RPM de chaque version est sur la page [Releases](https://github.com/Wajdiaoun/any2s3/releases) (construit et testé dans Rocky Linux 9 par GitHub Actions), ou se construit à la main : `packaging/rpm/build-rpm.sh` (python3, pip et rpmbuild suffisent, sur n'importe quel Linux).

### Mise à jour depuis nfs2s3

Sur un serveur où nfs2s3 (0.6 ou avant, RPM, ISO ou OVA) est installé, il suffit d'installer le RPM any2s3 :

```bash
sudo dnf install ./any2s3-0.12.2-1.el9.x86_64.rpm      # remplace le paquet nfs2s3
```

Le paquet any2s3 remplace nfs2s3 et reprend tout, sans action manuelle :

- **utilisateur** : `nfs2s3` est renommé `any2s3` avec le même UID/GID et les mêmes groupes, donc les droits déjà donnés sur les sources (groupes, ACL, exports NFS) restent valables ;
- **état** (`/var/lib/nfs2s3` → `/var/lib/any2s3`) : comptes, profils, secrets chiffrés, journaux de copie et historique ;
- **réglages** (`/etc/nfs2s3` → `/etc/any2s3`) : `server.yaml` modifié et fichier `env`. Un lien est laissé à chaque ancien emplacement ;
- **service** : s'il était activé ou démarré, `any2s3.service` l'est à son tour (`systemctl status nfs2s3` répond toujours). Une copie en cours est arrêtée proprement le temps de la mise à jour, puis reprend à la part près ;
- **commande** : `nfs2s3` reste disponible (même programme), et les variables `NFS2S3_STATE_DIR`, `NFS2S3_PASSWORD`… sont toujours lues ;
- **scripts qui appellent l'API** avec l'en-tête `X-Requested-With: nfs2s3` : toujours acceptés.

Seule différence visible : l'interface demande de se reconnecter une fois (cookie de session renommé).

Sans RPM : `pip install "any2s3[web] @ git+https://github.com/Wajdiaoun/any2s3"` dans un environnement Python 3.11 ou 3.12.

## Langues

any2s3 parle **français et anglais**. Les codes techniques (`EACCES`, `AccessDenied`, statuts de l'API et valeurs du YAML) ne changent jamais : scripts et recherches fonctionnent dans les deux langues.

| Quoi | Langue |
|---|---|
| Interface web | choisie par chaque utilisateur (sélecteur en bas du menu, ou sur la page de connexion), enregistrée avec son compte ; par défaut, celle du navigateur |
| Messages du serveur (erreurs, test de connexion, diagnostic d'un fichier) | celle de l'utilisateur qui demande |
| Journal d'activité d'une tâche et historique des incidents de ses fichiers | réglée par profil : `logs.lang: en` (section 5 du formulaire, « Langue du journal ») ; français par défaut |
| Commande `any2s3` | `ANY2S3_LANG` (`fr` ou `en`), sinon la langue de la session (`LANG`, `LC_ALL`), sinon le français |

**À savoir** : sur beaucoup de serveurs RHEL, la session est en anglais (`LANG=en_US.UTF-8`) ; la commande `any2s3` répond alors en anglais. Pour la garder en français :

```bash
echo 'export ANY2S3_LANG=fr' | sudo tee /etc/profile.d/any2s3-lang.sh
```

Le service, lui, ne suit pas la langue du système : les journaux des profils existants restent en français tant que `logs.lang` n'est pas réglé. `ANY2S3_LANG=en` dans `/etc/any2s3/env` fait de l'anglais la langue par défaut du service (profils sans `logs.lang`, utilisateurs qui n'ont pas choisi).

Tailles en unités binaires : `Kio`, `Mio`, `Gio` en français, `KiB`, `MiB`, `GiB` en anglais ; l'affichage passe à l'unité suivante dès 1000 (« 0,98 Mio » plutôt que « 1000 Kio »). Les débits se saisissent avec leur unité (`20MB/s`, `500MiB/s`, `20Mo/s`).

## Source S3 (d'un bucket à un autre)

Une source peut être un bucket S3 au lieu d'un répertoire : changer de fournisseur (AWS vers Scality, MinIO vers Scality…), regrouper des buckets, rapatrier des données du cloud. Dans l'interface : **Type de source › Stockage S3** ; dans un profil :

```yaml
source:
  type: s3
  s3:
    endpoint: https://ancien-s3.exemple.local   # vide : AWS
    bucket: ancien-bucket
    prefix: projets/                            # ce qui est sous ce préfixe va sous le préfixe de la destination
    credentials: ref:s3-ancien                  # lecture seule suffit : s3:ListBucket et s3:GetObject
  exclude: ["*.tmp", ".snapshot"]
```

Les garanties sont les mêmes que pour des fichiers :

- **intégrité** : chaque morceau est lu par plage d'octets avec `If-Match` sur l'ETag de l'objet source, envoyé avec son `Content-MD5`, et le SHA-256 complet est vérifié sur la destination. Un objet remplacé pendant sa copie n'est jamais validé (l'envoi est annulé) et il est recopié au lancement suivant ;
- **reprise** à la part près après un arrêt ou un plantage, sans jamais mélanger les parts de deux versions d'un objet ;
- **relance** : seuls les objets nouveaux ou modifiés sont copiés (date et ETag de l'objet source, donc un objet réécrit dans la même seconde avec la même taille est aussi détecté). Une copie déjà présente et identique est reconnue même sans le suivi ;
- **métadonnées** : celles de l'objet source (`x-amz-meta-*`) et son type de contenu sont gardés. La date d'origine reste celle que l'objet portait (`x-amz-meta-mtime`, posée par rclone ou any2s3 lors d'une première migration depuis des fichiers), sinon sa date sur le S3 source. La copie porte aussi `x-amz-meta-src-etag` et `x-amz-meta-src-lastmodified` ;
- **coupure du S3 source** : même comportement que pour une source NFS (attendre puis reprendre seul, ou s'arrêter), sans compter d'échec. Un objet supprimé entre le scan et sa copie est un échec ordinaire de cet objet ;
- les « dossiers » créés par une console S3 (clés vides terminées par `/`) sont ignorés. Les objets archivés (GLACIER, DEEP_ARCHIVE) sont signalés comme à restaurer avant la copie.

Les données passent par le serveur any2s3 (lues sur la source, envoyées à la destination), y compris quand les deux buckets sont sur le même stockage : c'est ce qui permet le contrôle d'intégrité, le planning et la limite de débit. Le bouton **Tester** vérifie aussi la source : bucket joignable, liste et lecture d'un objet.

Les partages **SMB/CIFS** se copient déjà comme un répertoire, une fois montés sur le serveur (`mount -t cifs`).

## Coupures et reprise

Réglages du profil (section 6 du formulaire, ou `resilience:` dans le YAML) :

| Réglage | Valeurs | Défaut |
|---|---|---|
| Si la source ne répond plus | attendre son retour puis reprendre seul / arrêter la tâche | attendre |
| Si le S3 ne répond plus | attendre son retour puis reprendre seul / arrêter la tâche | attendre |
| Vérifier toutes les | de 1s à 1h | 30s |
| Attendre au plus | durée, `0` = sans limite ; ensuite arrêt (reprenable) | 24h |
| Après un redémarrage ou un plantage du serveur | reprendre automatiquement / attendre une reprise manuelle | automatique |
| Reprise rapide | reprendre avec la liste du dernier scan complet, sans re-parcourir la source | oui |
| Nouvelles tentatives des fichiers en échec | 0 à 10 passes en fin de copie | 1 |

Comment c'est détecté :
- la source est surveillée pendant le scan et la copie (lecture de sa racine, dans un fil à part et avec un délai : un montage NFS `hard` figé ne bloque jamais la tâche) ; une erreur de lecture sur un fichier déclenche aussi une vérification ;
- un partage NFS non remonté (après un redémarrage, le répertoire vide du disque local reste à sa place) est reconnu : le type et l'origine du montage sont enregistrés au premier scan ;
- si le serveur redémarre avant que le partage soit monté, la tâche attend la source au lieu de la croire vide ; une source vide alors que des fichiers étaient connus ne marque jamais ces fichiers comme disparus ;
- une coupure en plein scan fait refaire le scan au retour de la source ;
- le S3 est vérifié par une liste d'un objet ; une réponse d'erreur S3 (403, 404) compte comme « joignable ».

Pendant une coupure, l'interface affiche depuis quand, la raison, la prochaine vérification et l'heure d'abandon ; le graphique hachure la période, et le bilan de chaque lancement liste ses coupures. Un montage `hard` (recommandé pour la source) attend le serveur NFS : la lecture reprend exactement où elle en était.

Reprise rapide : après une interruption (arrêt, coupure, redémarrage), la tâche reprend la liste du dernier scan complet au lieu de re-parcourir des millions de fichiers. Un fichier modifié entre-temps est détecté au moment de sa copie et recopié ; les fichiers apparus depuis sont pris en compte au lancement complet suivant, ou tout de suite avec « Reprendre avec un scan complet » (`any2s3 run --full-scan`).

Le réglage serveur `resume_on_start: false` (`/etc/any2s3/server.yaml`) désactive toute reprise automatique au démarrage, quels que soient les profils.

## Fichier non copié : retrouver et comprendre

Le suivi de chaque tâche garde, pour chaque fichier, son état, l'heure de sa copie et l'**historique de ses incidents** (échecs avec leur code système, nouveaux essais, remises en file pendant une coupure, tests de lecture). Seuls les incidents sont notés : cet historique reste petit sur des millions de fichiers, et il ne s'efface pas avec la rotation des journaux.

Dans la tâche, onglet **Fichiers** : filtrer « En échec », chercher un nom, puis cliquer le fichier pour ouvrir sa **fiche** :

- ce que le scan a vu (taille, date, propriétaire, droits), la clé S3, le SHA-256 ;
- l'historique des incidents : date, lancement, étape (lecture, envoi, vérification), code (`EACCES`, `EIO`, `ESTALE`, `AccessDenied`…) ;
- une **explication** de la dernière erreur avec la commande à lancer. Par exemple, pour une lecture refusée : `setfacl -m u:any2s3:r <fichier>`. Pour une erreur d'entrée/sortie : `dd if=<fichier> of=/dev/null bs=1M` et `dmesg` ;
- **Tester la lecture** : relit le fichier tout de suite, avec le compte du service, sans rien copier. Le test vérifie chaque répertoire parent (et nomme celui qui bloque), l'ouverture, puis la lecture du début et de la fin. Pour une source S3, il relit l'objet ;
- **Relancer ce fichier** une fois la cause corrigée.

### Avec des millions de fichiers

La page **Fichiers** cherche dans tous les fichiers de la tâche : nom, morceau de chemin ou chemin complet collé tel quel, avec un répertoire, un statut et une période de copie. Mesures sur un suivi de 50 millions de fichiers (2 processeurs, 7 Gio de mémoire, disque de machine virtuelle) :

| Action | 0.11 | 0.12 |
|---|---|---|
| Ouvrir la page Fichiers | 71 s | 2 ms |
| Compteurs du suivi en direct | 18,6 s | moins de 1 ms |
| Chercher un nom de fichier | 20 s | 0,2 à 1,3 s (jusqu'à 6 s la première fois, cache disque vide) |

- **Index de recherche** : construit en arrière-plan après le scan, à partir de 100 000 fichiers (environ 10 min et 2,8 Gio pour 50 millions). En attendant, la recherche marche, plus lentement. Il n'est pas construit si le disque manque de place. Pour s'en passer : `tracking: {search_index: false}` dans le profil, ou section 5 du formulaire.
- **Suivi** : environ 0,45 Gio par million de fichiers, en plus de l'index.
- **Mise à jour depuis une version antérieure** : les suivis sont convertis en arrière-plan, sans rien recopier (2 min pour 50 millions de fichiers).
- Une recherche qui dépasse 10 s s'arrête et le signale ; l'export CSV est toujours complet.

## Journaux des grosses copies

Le journal d'activité d'un lancement est découpé en fichiers de `logs.max_size` (50 Mio par défaut). Les fichiers précédents sont compressés en gzip (environ 10 fois plus petits), et `logs.max_files` fichiers sont gardés par lancement (10 par défaut). Au niveau « Détaillé » (une ligne par fichier, environ 150 octets), 10 fichiers de 50 Mio couvrent environ 3 millions de fichiers. Pour plus, augmenter `max_files` : l'historique des incidents de la fiche de chaque fichier, lui, n'est jamais limité.

```yaml
logs:
  level: files        # errors | normal | files | debug
  max_size: 50MiB     # taille d'un fichier de journal (au moins 64KiB)
  max_files: 10       # fichiers gardés par lancement
  compress: true      # fichiers précédents compressés (gzip)
  keep_runs: 30       # lancements gardés
```

Onglet **Journal d'activité** : un lancement, ou **Tous les lancements** pour chercher dans tout ce qui est gardé, fichiers compressés compris, avec une plage de dates. **Exporter le résultat** donne toutes les lignes trouvées, dans l'ordre, préfixées par le lancement. **Télécharger** donne un lancement entier, décompressé, en un seul fichier.

## Dépannage : interface qui ne répond plus

Si l'interface ne répond plus (504 derrière nginx) alors que le service tourne, ces commandes écrivent dans le journal ce que fait chaque fil du programme à cet instant, sans l'arrêter :

```bash
sudo systemctl kill -s USR2 any2s3     # pile de chaque fil, avec son nom (tâche, envoi, interface…)
sudo systemctl kill -s USR1 any2s3     # même chose, même si Python lui-même est bloqué
journalctl -u any2s3 --since "-5 min" --no-pager
```

Joindre ce résultat à un signalement permet de voir exactement où le service est bloqué. `sudo systemctl restart any2s3` relance ensuite le service ; les copies reprennent là où elles en étaient.

## Interface web

`any2s3 serve` lance l'interface sur le serveur qui monte la source : la copie tourne sur le serveur, le navigateur ne fait que piloter (fermer l'onglet n'arrête rien). Elle s'utilise sur ordinateur comme sur téléphone (barre du haut compacte avec un bouton de menu, onglets qui défilent).

- **Tableau de bord** : tâches en cours avec ce qu'elles font à l'instant (connexion, scan avec le nombre de fichiers trouvés, copie), débit réel et courbe des 2 dernières minutes, volume restant, échecs.
- **Tâche**, en quatre onglets :
  - *Suivi* : étapes (connexion, scan, copie) avec leur durée, pourcentage, heure de fin (plages comprises), débit actuel, moyen et maximal, fichiers par seconde, courbe du débit seconde par seconde (avec le plafond du planning), et pour chaque fichier en cours ce qu'il se passe (comparaison, empreinte SHA-256 en %, envoi part par part, vérification). Un témoin « activité il y a 2 s » montre que la copie avance, même pendant l'empreinte d'un très gros fichier.
  - *Fichiers* : chaque fichier avec sa date d'origine, l'heure de sa copie, sa durée et son débit ; filtres (copiés, identiques, en échec, exclus…), recherche, tri, export CSV complet.
  - *Journal d'activité* : messages horodatés de chaque lancement, filtrables par niveau et par texte, suivis en direct, téléchargeables. Le niveau (erreurs, normal, détaillé avec une ligne par fichier, débogage) se choisit dans le profil.
  - *Historique* : tous les lancements avec durée, volumes, débit moyen, et la courbe de chacun.
- **Profils** : formulaire complet avec explorateur des répertoires du serveur, import et export YAML, et **test de connexion pas à pas** : source (montage NFS bloqué détecté en 5 s), adresse, DNS, port TCP, TLS et certificat, réponse du service S3 et décalage d'horloge, proxy (tunnel, authentification), identifiants, lecture du bucket, écriture avec contrôle ETag et métadonnées, envoi multipart. Chaque étape répond en quelques secondes au plus et donne un conseil précis en cas d'échec (port fermé, pare-feu, mauvais protocole, CA interne manquante, bucket inexistant, clé erronée…). Pour un nouveau profil, les sections avancées (réseau, journal, coupures) restent repliées avec un résumé de leurs valeurs par défaut ; Enregistrer et Tester restent à portée de main en bas de l'écran.
- **Planning** : grille de la semaine où l'on dessine les plages à la souris, avec heure de fin simulée.
- **Administration** : comptes (lecture seule, opérateur, administrateur), secrets chiffrés jamais réaffichés, journal d'audit.

Sécurité : mots de passe hachés (scrypt), verrouillage après 5 échecs, sessions en cookie `HttpOnly` + `SameSite=Strict`, en-tête anti-CSRF, explorateur limité aux racines déclarées, en-têtes CSP. Après un arrêt du service ou un reboot, les tâches interrompues repartent seules.

Si la source ou la destination d'une tâche change après une copie, l'interface montre l'avant et l'après et propose de repartir de zéro (les objets déjà identiques sur la nouvelle destination sont reconnus et ne sont pas renvoyés) ou, si seule l'adresse du S3 a changé, de garder le suivi. Si rien n'avait encore été copié (adresse corrigée après un premier essai), la tâche repart sans question.

Accès en HTTPS avec nginx et le certificat de la CA interne :

```bash
sudo cp /usr/share/doc/any2s3/nginx-any2s3.conf /etc/nginx/conf.d/any2s3.conf   # adapter nom et certificats
sudo sed -i 's/^secure_cookies: false/secure_cookies: true/' /etc/any2s3/server.yaml && sudo systemctl restart any2s3
sudo setsebool -P httpd_can_network_connect 1 && sudo systemctl reload nginx
sudo firewall-cmd --permanent --add-service=https && sudo firewall-cmd --reload
```

L'API est documentée sur `/api/docs` (une fois connecté).

Le journal d'audit est gardé sans limite ; `audit_days: 365` dans `/etc/any2s3/server.yaml` efface au démarrage du service les entrées de plus d'un an.


## Supervision

- **Activité** (tableau de bord) : volume et fichiers par tâche sur 6 h à 90 jours, comparés à la période précédente. L'historique est gardé 400 jours dans `activity.db`, indépendamment des journaux et du suivi.
- **Serveur** : processeur, mémoire, réseau et disque sur 2 heures, pour voir si la machine elle-même freine la copie.
- **Analyse** (onglet d'une tâche) : causes d'échec regroupées, avancement par répertoire, répartition par taille, type et année, copies les plus longues. Le calcul tourne à basse priorité ; sur des millions de fichiers, il est refait moins souvent (heure affichée).
- **Ce qui limite la copie** : part du temps des fils passée à lire la source, envoyer, contrôler, attendre la limite de débit ou la mémoire. L'attente d'un partage NFS lent compte dans « Lecture de la source ».
- **Rapport** : bouton « Rapport » d'une tâche, puis « Imprimer ou enregistrer en PDF ».
- Chaque graphique s'exporte en CSV et en PNG. Par API : `GET /api/overview?period=24h`, `/api/system`, `/api/jobs/<tâche>/insights`.

## Démarrage rapide (ligne de commande)

```bash
# 1. un profil modèle, à adapter
any2s3 profile init projets -o projets.yaml

# 2. les clés S3, chiffrées localement (le profil ne contient que « ref:s3-prod »)
any2s3 secret set s3-prod --s3 --access-key AKIA...
any2s3 secret set proxy-corp --proxy --proxy-url http://proxy.exemple.local:8080   # si besoin ; envoyé à cette adresse seulement

# 3. vérifier source, connexion, proxy et capacités du stockage
any2s3 test projets.yaml

# 4. simulation, puis copie
any2s3 run projets.yaml --dry-run
any2s3 run projets.yaml
```

Pour une longue copie, lancer sans terminal : `systemd-run --unit any2s3-projets /usr/local/bin/any2s3 run /etc/any2s3/projets.yaml --no-progress` (journal : `journalctl -u any2s3-projets`). `Ctrl-C` ou `SIGTERM` arrêtent proprement après les parts en cours ; la relance reprend.

## Profil

```yaml
version: 1
name: projets
source:
  path: /mnt/nfs/projets
  follow_symlinks: false          # liens ignorés (et signalés) par défaut
  min_age: 15m                    # ignore les fichiers modifiés il y a moins de 15 min
  exclude: ["*.tmp", ".snapshot"]
destination:
  endpoint: https://s3.exemple.local
  bucket: archive-projets
  prefix: projets/
  credentials: ref:s3-prod        # ou « env » (AWS_ACCESS_KEY_ID...) ou absent (~/.aws)
  ca_bundle: /etc/pki/tls/certs/ca-interne.pem
network:
  proxy: http://proxy.exemple.local:8080
  proxy_credentials: ref:proxy-corp
  no_proxy: ["10.0.0.0/8", "*.exemple.local"]
copy:
  workers: 8                      # fichiers en parallèle
  part_concurrency: 4             # parts en parallèle
  part_size: 64MiB
  memory_budget: 1GiB
  verify: sha256                  # none | size | sha256 | download
  overwrite: if-different         # never | if-different | always
  rate: 200MB/s                   # débit hors plages (illimité par défaut) ; 200Mo/s accepté ; toujours avec l'unité
  preserve_metadata: true         # dates de création et d'accès, uid, gid, mode en métadonnées
logs:
  level: files                    # errors | normal | files (une ligne par fichier) | debug
  keep_runs: 30                   # lancements gardés (journaux et rapports)
  lang: fr                        # langue du journal : fr (défaut) ou en
resilience:
  source_unavailable: wait        # wait (attendre puis reprendre seul) | stop
  s3_unavailable: wait
  check_every: 30s
  max_wait: 24h                   # 0 : sans limite
  after_restart: auto             # auto | manual
  quick_resume: true              # reprise sans nouveau scan
  retry_passes: 1
schedule:
  timezone: Europe/Paris
  windows:
    - { days: [mon-fri], from: "08:00", to: "19:00", rate: 20MB/s }
    - { days: [mon-fri], from: "19:00", to: "08:00", rate: unlimited }
    - { days: [sat],     from: "10:00", to: "14:00", rate: pause }
```

Un profil ne contient aucun secret : il s'exporte (`any2s3 profile export`) et se réutilise tel quel sur un autre serveur. Les champs inconnus ou les valeurs invalides sont refusés avec un message précis.

## Commandes

| Commande | Rôle |
|---|---|
| `any2s3 run PROFIL` | lancer ou reprendre (`--dry-run`, `--retry-failed`, `--reset`, `--keep-journal`, `--full-scan`, `--no-progress`) |
| `any2s3 status PROFIL` | état de la tâche (`--json`) |
| `any2s3 failed PROFIL` | fichiers en échec et leur cause |
| `any2s3 test PROFIL` | test pas à pas : source, DNS, port, TLS, proxy, identifiants, droits, ETag, avec conseils |
| `any2s3 abort-uploads PROFIL` | annuler les uploads multipart ouverts |
| `any2s3 profile init/validate/export` | profils |
| `any2s3 secret set/list/delete` | secrets chiffrés (AES-256-GCM, clé maître en 0600) |
| `any2s3 serve` | interface web (`--host`, `--port`, ou `server.yaml`) |
| `any2s3 user add/passwd/list/delete` | comptes de l'interface web |

Codes retour : `0` terminé, `1` terminé avec des échecs, `3` interrompu (reprenable), `64` erreur d'usage, `75` tâche déjà en cours.

État, journaux et rapports : `/var/lib/any2s3` (root) ou `~/.local/share/any2s3`, modifiable avec `--state-dir` ou `ANY2S3_STATE_DIR`. Chaque lancement écrit son journal d'activité (`jobs/<tâche>/logs/<lancement>.log`), un résumé JSON avec la courbe du débit et un CSV des fichiers en échec, exclus ou reportés. L'heure de copie de chaque fichier est gardée dans le journal SQLite de la tâche (onglet Fichiers, export CSV).

## Tests

```bash
pip install -e ".[test]"
pytest                          # ~100 tests : moteur, API, et parcours complet dans Chrome (Playwright)
ANY2S3_BIG_TEST=6 pytest tests/integration/test_big.py   # fichier de 6 Gio (> limite PutObject)
```

Interface : `cd web && npm ci && npm run build` (le résultat est livré dans `src/any2s3/web/static`, Node n'est pas nécessaire sur le serveur).

Les tests couvrent notamment : `kill -9` en plein multipart puis reprise sans renvoi, `SIGINT`, double lancement, upload purgé côté S3, coupures réseau aléatoires, proxy HTTP authentifié et `no_proxy`, limite de débit, pause planifiée, fichier modifié pendant l'envoi, liens, FIFO, noms non UTF-8, objets existants, coupe-circuit, et Python 3.9 à 3.13.

## Comparaison avec les autres outils

rclone, MinIO `mc`, s5cmd, AWS DataSync, Datadobi DobiMigrate, Komprise : ce que chacun fait mieux, où se place any2s3, ses limites et les pistes d'évolution, dans [docs/COMPARAISON.md](docs/COMPARAISON.md).

## Versions

Chaque évolution donne une nouvelle version, publiée sur la page [Releases](https://github.com/Wajdiaoun/any2s3/releases) avec son RPM : on choisit sa version et on télécharge le paquet correspondant. Le détail des changements est dans le [CHANGELOG](CHANGELOG.md).

Publier une version (mainteneur) : ajouter la section du CHANGELOG, puis `scripts/release.sh 0.2.1` et `git push origin main`. Dès qu'un nouveau numéro arrive sur `main`, GitHub Actions construit le RPM, l'installe dans Rocky Linux 9 pour le tester, puis crée le tag et la release avec le RPM.

## Ancien script

Le script Bash d'origine (basé sur rclone) reste disponible dans [`legacy/any2s3.sh`](legacy/any2s3.sh).

## Licence

MIT — voir [LICENSE](LICENSE).
