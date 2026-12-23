# Historique des versions

Chaque version est publiée sur la page [Releases](https://github.com/Wajdiaoun/any2s3/releases) avec son paquet RPM pour RHEL 9. Numérotation : `MAJEUR.MINEUR.CORRECTIF` (une correction incrémente le dernier chiffre, une nouvelle fonction le deuxième).

## [0.12.2] - 2026-12-24

Audit de sécurité et de robustesse. Mise à jour conseillée.

### À faire après la mise à jour
- **Identifiants proxy** : chaque identifiant est maintenant lié à l'adresse de son proxy. Ceux enregistrés avant cette version sont à saisir une fois à nouveau, avec l'adresse, dans Administration › Secrets (ou `any2s3 secret set <nom> --proxy --proxy-url http://proxy:8080`). D'ici là, les tâches qui passent par un proxy avec identifiant s'arrêtent avec un message clair. Les autres tâches ne changent pas.

### Sécurité
- Les répertoires d'any2s3 (état, secrets, réglages) ne peuvent plus être la source d'une copie, ni directement, ni par un lien, ni depuis un répertoire parent : un opérateur pouvait obtenir les secrets enregistrés.
- Un identifiant proxy n'est envoyé qu'à l'adresse enregistrée avec lui.
- Un mot de passe écrit dans l'adresse du proxy est refusé à l'enregistrement du profil, et masqué dans les profils existants.
- Le verrouillage après 5 échecs tient aussi face à des essais simultanés ; longueur de l'identifiant et du mot de passe limitée à la connexion.
- Export CSV : un nom de fichier qui commence comme une formule (`=`, `+`, `-`, `@`) est précédé d'une apostrophe.
- `/api/docs` demande d'être connecté. Le cookie de session est marqué `Secure` dès que nginx annonce HTTPS.
- Noms d'utilisateur et de profil terminés par un retour à la ligne refusés.

### Corrigé
- Une tâche ne peut plus se terminer en « terminé » s'il reste des fichiers à copier. Si le suivi ne peut plus être écrit (disque plein ou en panne), la copie s'arrête tout de suite avec le motif.
- Relancer un fichier d'une tâche inconnue ne crée plus de suivi vide ; les valeurs extrêmes dans l'API ne donnent plus d'erreur 500.
- Un profil enregistré juste avant une coupure de courant n'est plus perdu.

### Ajouté
- `audit_days` dans `server.yaml` : durée de conservation du journal d'audit (0 par défaut : tout garder).
- Empreinte `SHA256SUMS` jointe à chaque version, et versions des bibliothèques Python figées dans le RPM.

## [0.12.1] - 2026-12-22

### Modifié
- Exemples neutres (adresses `10.10.10.x`, noms de profil) dans la documentation, le formulaire et la description de l'OVA. Aucun changement de fonctionnement.

## [0.12.0] - 2026-12-22

Recherche et suivi rapides avec des dizaines de millions de fichiers. Mesures sur 50 millions de fichiers dans le README.

### Ajouté
- **Page Fichiers** : la recherche passe en premier ; filtres par répertoire et par période de copie ; un chemin complet peut être collé tel quel ; nombre de fichiers trouvés.
- **Index de recherche** construit en arrière-plan (réglage `tracking.search_index`, activé par défaut), dans un fichier à part : la copie n'attend jamais. Il n'est pas construit si le disque manque de place.
- **Journaux** : une recherche sur une période ne lit que les fichiers concernés, les résultats s'affichent au fur et à mesure, et les lignes effacées par la limite de taille sont signalées.
- API : `GET /api/jobs/<tâche>/files/search`.

### Modifié
- Les compteurs (copiés, restants, échecs) sont tenus à jour au fil de la copie au lieu d'être recomptés à chaque actualisation.
- La liste des fichiers s'ouvre et défile sans trier toute la liste. L'export CSV ne ralentit plus au fil des lignes.
- Les suivis des versions antérieures sont convertis en arrière-plan, ou au lancement de la tâche. Rien n'est recopié.

### Corrigé
- Écriture du rapport : les fichiers exclus ou en échec sont lus par lots, sans charger toute la liste en mémoire.

## [0.11.1] - 2026-12-22

### Corrigé
- **Pause** : les parties déjà commencées se terminent au débit fixé. Elles partaient à pleine vitesse, au-delà de la limite.
- **Restants** (onglet Suivi) : un fichier interrompu en plein envoi est maintenant compté.
- **Analyse et rapport** : à la fin d'une copie, les chiffres sont recalculés tout de suite. Sur des millions de fichiers, ceux pris pendant la copie pouvaient rester affichés plusieurs minutes.
- Lien « Se déconnecter » collé au choix de la langue en anglais ; précision de la courbe affichée « 0 s » pour une copie très courte.

### Ajouté
- **Cas de test illustrés**, en français et en anglais : but, étapes, résultat vérifié et capture prise pendant le test automatique.
- **Guide de migration NFS vers S3**, étape par étape, en français et en anglais.
- Site public prêt pour GitHub Pages (dossier `docs/`), comparatif mis à jour, page d'accueil du dépôt plus claire.

## [0.11.0] - 2026-12-22

### Ajouté
- **Tableau de bord d'activité** : volume ou fichiers par tâche sur 6 h, 24 h, 7, 30 ou 90 jours, comparaison avec la période précédente, débit moyen et pic, temps de copie, lancements réussis ou en échec, coupures ; derniers lancements de toutes les tâches.
- **Historique durable** : volumes par tranche de 5 minutes (gardés 400 jours) et bilan de chaque lancement (`activity.db`), conservés après la rotation des journaux et la remise à zéro d'une tâche. Les lancements des versions précédentes encore présents sont repris à la mise à jour.
- **Ressources du serveur** : processeur (dont any2s3 et l'attente disque), mémoire, réseau envoyé et reçu sur 2 heures, place du disque de suivi avec alerte. Un bond ou un VLAN n'est pas compté deux fois.
- **Onglet Analyse** d'une tâche : périmètre copié / en échec / restant, causes d'échec regroupées avec leur explication, avancement par répertoire, répartition par taille (temps et débit par fichier), par type et par année, copies les plus longues.
- **Ce qui limite la copie**, en direct et pour chaque lancement : lecture de la source, envoi vers le S3, contrôles S3, limite de débit ou mémoire, d'après le temps réellement passé par les fils, avec le réglage à regarder.
- **Comparaison des lancements** dans l'historique : volume, débit, durée, échecs.
- **Rapport de migration** par tâche, à imprimer ou enregistrer en PDF : verdict, périmètre, intégrité, échecs, courbe, répartitions, lancements.
- API : `/api/overview`, `/api/system`, `/api/jobs/{nom}/insights`.

### Changé
- **Graphique du débit** : agrandissement d'une période à la souris, fichiers par seconde sur le même axe du temps, moyenne, médiane, plancher et maximum, heures rondes, valeurs en tableau, export CSV et image PNG.
- Tableau de bord : la ligne entière d'une tâche est cliquable, chemins longs raccourcis (complets au survol), mini-courbe plus lisible.
- L'onglet ouvert est dans l'adresse de la page : le lien se partage.
- Espace visible entre les milliers ; un nombre et son unité restent sur la même ligne.

### Corrigé
- La courbe pouvait contenir un nombre de fichiers par seconde négatif au début de la nouvelle passe sur les échecs.

### Tests
- Chaque chiffre est comparé à une référence indépendante : fichiers sur disque, contenu du bucket, bilan du lancement, exports CSV du navigateur.
- 2 millions de fichiers analysés en 12 s environ, à basse priorité, résultat gardé en mémoire. Aucun ralentissement mesurable de la copie par rapport à la 0.10.

## [0.10.0] - 2026-12-22

### Ajouté
- **Anglais** dans l'interface, les messages du serveur, les journaux et la commande :
  - l'interface est en français ou en anglais au choix de chaque utilisateur (sélecteur en bas du menu et sur la page de connexion), choix enregistré avec son compte ; sans choix, la langue du navigateur ;
  - les messages du serveur (erreurs, test de connexion pas à pas, explication d'un fichier en échec, test de lecture) suivent la langue de l'utilisateur qui demande ;
  - la langue du journal d'activité et de l'historique des fichiers se règle par profil (`logs.lang: en`, section 5 « Langue du journal ») ; **français par défaut**, comme avant ;
  - la commande `any2s3` suit `ANY2S3_LANG`, sinon la langue de la session (`LANG`), sinon le français ; le modèle de profil (`any2s3 profile init`) est commenté dans cette langue ;
  - les codes techniques (`EACCES`, `AccessDenied`, statuts, valeurs du YAML) restent identiques dans les deux langues ; l'explication d'une erreur reconnaît un historique écrit dans l'une ou l'autre langue.
- README anglais complet (installation, mise à jour depuis nfs2s3, langues, source S3, coupures, diagnostic d'un fichier, journaux, interface, commandes).

### Changé
- **Unités et nombres cohérents** partout (interface, journaux, commande) : une seule règle, passage à l'unité suivante dès 1000 (« 0,98 Mio » au lieu de « 1000 Kio »), trois chiffres significatifs au plus, zéros inutiles retirés ; `Kio/Mio` en français, `KiB/MiB` en anglais ; virgule décimale en français. Graduations rondes sur les graphiques du débit (0, 2, 4 Mio/s).
- **Pluriels corrects** : « 1 fichier », « 31 fichiers », « 4 fichiers × 4 parts », « 1 problème à corriger »…
- **Téléphone** : barre du haut compacte avec un bouton « Menu » (le menu se referme après un choix), onglets qui défilent sans déborder, texte des graphiques à 11 px réels (le graphique se dessine à la largeur de l'écran).
- **Formulaire du profil** : Enregistrer et Tester dans une barre toujours visible en bas de l'écran, avec l'état (« Modifications non enregistrées ») ; pour un nouveau profil, les sections avancées (3. Réseau, 5. Journal, 6. Coupures) sont repliées avec un résumé de leurs réglages, et s'ouvrent seules si un champ y est en erreur.

### À savoir
- Sur un serveur dont la session est en anglais (`LANG=en_US.UTF-8`, fréquent sous RHEL), la commande `any2s3` répond désormais en anglais. Pour la garder en français : `export ANY2S3_LANG=fr` (par exemple dans `/etc/profile.d/`). Le service et les journaux des profils existants ne changent pas.

### Tests
- Catalogues complets : chaque texte du code (serveur et interface) a sa traduction anglaise avec les mêmes paramètres, aucune entrée inutile.
- API en anglais (connexion refusée, profil inconnu, validation, test de connexion lancé dans un autre fil), langue enregistrée par utilisateur, prioritaire sur le navigateur.
- Copie réelle avec un profil en anglais (fichier illisible, lien ignoré) : journal et historique en anglais, explication dans la langue de l'utilisateur, export CSV avec en-têtes traduits ; même copie sans langue : tout en français comme avant.
- Commande en anglais et en français selon `LANG` et `ANY2S3_LANG`.
- Navigateur en anglais : aucune page ne garde de texte français (tableau de bord, profil, test, tâche, fichiers, fiche, journal, historique, planning, administration) ; retour au français depuis le menu, retrouvé depuis un autre navigateur.
- Téléphone (390 px) : barre compacte, menu, onglets défilants, texte des graphiques lisible, aucun débordement horizontal.

## [0.9.0] - 2026-12-22

### Ajouté
- **Fiche de chaque fichier** (onglet Fichiers, clic sur le nom) : ce que le scan a vu (taille, date, propriétaire, droits), clé S3, SHA-256, et **historique de ses incidents** (échecs avec code système EACCES / EIO / ESTALE / AccessDenied…, étape, lancement ; nouveaux essais ; remises en file pendant une coupure ; tests de lecture ; copie réussie après échec). Seuls les incidents sont notés, gardés dans le suivi de la tâche : rien ne s'efface avec la rotation des journaux, même sur des millions de fichiers.
- **Explication de l'erreur et conseil** : lecture refusée (compte du service, propriétaire et droits du fichier, commande setfacl prête), erreur d'entrée/sortie, référence NFS périmée, fichier disparu, modifié pendant la copie, nom non UTF-8 (convmv), objet archivé, accès refusé par S3…
- **Tester la lecture** : relit le fichier tout de suite avec le compte du service, sans rien copier (répertoires parents, en nommant celui qui bloque ; ouverture ; lecture du début et de la fin) ; pour une source S3, relit l'objet. Puis « Relancer ce fichier ».
- **Recherche dans tous les lancements** du journal d'activité, avec plage de dates, et export de toutes les lignes trouvées.

### Changé
- **Journaux des grosses copies** : découpés en fichiers de `logs.max_size` (50 Mio), les précédents **compressés en gzip**, `logs.max_files` fichiers gardés par lancement (10) ; réglables dans le profil (section 5). Auparavant : 4 fichiers de 50 Mio non compressés, et le début des copies de plus d'environ 1,3 million de fichiers était perdu au niveau « Détaillé ». La commande `any2s3 run` applique les mêmes règles.
- Le téléchargement d'un lancement décompresse et rassemble ses fichiers dans l'ordre.
- Suivi de la tâche : schéma v3 (historique des incidents), mis à jour automatiquement ; un suivi de la 0.8 reste lisible.

### Tests
- Fichier illisible : fiche, historique, explication, test de lecture, correction, relance ; erreur d'entrée/sortie ; répertoire parent fermé ; fichier spécial ; objet S3 supprimé.
- 3000 fichiers au niveau « Détaillé » avec des fichiers de journal de 64 Kio : rotation et compression, recherche d'une ligne dans un fichier compressé, recherche dans deux lancements avec plage de dates, export dans l'ordre, téléchargement complet, limites de taille.
- Parcours navigateur : fiche d'un fichier en échec, test de lecture, recherche dans tous les lancements.
- Test du RPM dans Rocky Linux 9 avec de vrais droits refusés au compte any2s3 (fichier 0600 de root, répertoire fermé) : code EACCES, conseil `setfacl -m u:any2s3:r …`, répertoire bloquant nommé, copie après correction.

## [0.8.0] - 2026-12-22

### Ajouté
- **Source S3 : copie d'un bucket vers un autre**, sur le même stockage ou d'un fournisseur à un autre (AWS, Scality, MinIO, Ceph, NetApp StorageGRID, Dell ECS…). Interface : « Type de source › Stockage S3 » ; profil : `source.type: s3` et `source.s3` (adresse, bucket, préfixe, identifiants, région, CA).
  - lecture par plages d'octets avec `If-Match` sur l'ETag : un objet remplacé pendant sa copie n'est jamais validé, il est recopié au lancement suivant ;
  - reprise à la part près, sans jamais mélanger les parts de deux versions d'un objet ;
  - relance : seuls les objets nouveaux ou modifiés sont copiés (date et ETag) ; une copie identique déjà présente est reconnue ;
  - métadonnées et type de contenu de l'objet source gardés, date d'origine conservée (`x-amz-meta-mtime` de la source, sinon sa date), version source notée (`src-etag`, `src-lastmodified`) ;
  - coupure du S3 source traitée comme une coupure NFS (attente puis reprise, ou arrêt) ;
  - « dossiers » de console S3 ignorés, objets archivés (GLACIER) signalés, liste paginée sans limite de nombre d'objets ;
  - bouton Tester : bucket source joignable, liste et lecture d'un objet, conseils en cas d'erreur.
- Tableau de bord et suivi : libellé `s3://bucket/préfixe (adresse)` pour une source S3, « objets » et « dossiers » pendant la liste du bucket.

### Corrigé
- **Interface figée (504 derrière nginx) après un changement de planning, une pause ou une reprise pendant une copie à faible débit.** Cas réel : « 20 » saisi sans unité dans le débit, soit 20 octets/s. Les fils d'envoi tournaient en boucle dans le limiteur de débit en gardant son verrou : le processeur était saturé (surtout sur une VM à 1 vCPU), et planning, pause et reprise attendaient ce verrou indéfiniment. Le limiteur attend maintenant d'avoir de quoi envoyer chaque morceau, en dormant, sans bloquer les changements de débit ; un envoi commencé avant une pause se termine au dernier débit.
- **Débit sans unité refusé** dans l'interface et l'API (« 20 » = 20 octets/s : « unité oubliée ? ») ; **unités françaises acceptées** : 20Mo/s, 500Ko/s, 1,5Go/s, 64Mio. Un profil existant qui contient un tel débit reste lisible et utilisable, et son planning peut toujours être enregistré.
- **Débit hors plages modifiable pendant la copie** depuis la page du profil, appliqué tout de suite (comme le planning) ; les autres réglages restent bloqués pendant la copie, avec un message qui le dit.
- Heure de fin d'un planning à plages : calculée segment par segment au lieu de minute par minute sur 60 jours à chaque rafraîchissement de l'écran (même résultat, environ 5000 fois plus rapide).
- Diagnostic d'un service figé : `systemctl kill -s USR2 any2s3` (ou `USR1`) écrit dans le journal la pile de chaque fil, sans arrêter le service (voir « Dépannage » dans le README).
- Source S3 : pendant une coupure déjà constatée, un objet en cours de lecture retourne immédiatement dans la file au lieu d'épuiser ses essais.

### Changé
- Le moteur lit la source à travers une interface commune (répertoire ou bucket S3) : d'autres sources pourront s'ajouter sans toucher à la reprise, à l'intégrité ni à l'interface. Comportement inchangé pour les répertoires.
- Un profil exporté sans source S3 reste lisible par les versions 0.7 et antérieures.

### Tests
- 28 tests réels de la source S3 (moto et serveur S3 sur disque) : copie complète avec gros objet en plusieurs parts, relance, objet réécrit dans la même seconde, objet remplacé pendant sa copie, objet supprimé après le scan, reprise d'un gros objet interrompu, coupure du S3 source pendant la copie et au démarrage, plus de 1000 objets, identifiants de la source dans le coffre, deux stockages différents, relecture complète, test de connexion.
- Parcours complet dans un navigateur : profil « bucket S3 » saisi dans le formulaire, testé, lancé et suivi.
- Test du RPM dans Rocky Linux 9 : copie de bucket à bucket avec le paquet installé.

## [0.7.0] - 2026-12-21

### Changé
- **nfs2s3 devient any2s3**, pour préparer d'autres types de sources (SMB/CIFS, S3 vers S3). Nouveau nom pour la commande, le paquet RPM (`any2s3-0.7.0-1.el9.x86_64.rpm`), le service, l'utilisateur système, les répertoires (`/etc/any2s3`, `/var/lib/any2s3`), les variables (`ANY2S3_*`) et le dépôt GitHub (les anciennes adresses redirigent).
- **Nouveau logo** (plusieurs flux qui se rejoignent dans un seau S3) : menu, page de connexion, icône d'onglet du navigateur et d'écran d'accueil, README.

### Mise à jour depuis nfs2s3
- Installer le RPM any2s3 sur un serveur nfs2s3 suffit : il remplace le paquet nfs2s3 et reprend son utilisateur (renommé, même UID/GID et mêmes groupes : les droits sur les sources restent valables), ses réglages (`server.yaml` modifié, fichier `env`), ses comptes, ses secrets chiffrés, ses profils, ses journaux de copie et son historique. Le service est réactivé et redémarré s'il l'était ; une copie en cours reprend à la part près. Des liens sont laissés à `/var/lib/nfs2s3` et `/etc/nfs2s3`.
- Restent valables : la commande `nfs2s3`, `systemctl … nfs2s3` (alias du service), les variables `NFS2S3_*`, l'en-tête `X-Requested-With: nfs2s3` des scripts qui appellent l'API, et un répertoire d'état `nfs2s3` existant pour une installation faite avec pip.
- Seul changement visible : il faut se reconnecter une fois à l'interface.

### Tests
- Mise à jour réelle testée à chaque version dans Rocky Linux 9 démarré avec systemd : nfs2s3 0.6.0 installé et en service, source lisible par un groupe, copie en cours, puis installation d'any2s3 ; vérification de l'utilisateur, des réglages, du compte, du secret, du service, de la reprise de la copie et des objets S3 octet par octet, puis réinstallation et désinstallation.
- État réel écrit par nfs2s3 0.6.0 (compte, secrets chiffrés) relu par any2s3 ; anciennes variables, ancienne commande et ancien en-tête d'API.

## [0.6.0] - 2026-12-21

### Ajouté
- **Coupure de la source** (serveur NFS arrêté, partage démonté, réseau coupé, montage figé) et **coupure du S3** (maintenance, panne) : aucun fichier n'est compté en échec, les fichiers en cours sont remis dans la file (un gros fichier garde ses parts déjà envoyées). Réglable par profil : attendre le retour puis reprendre seul, ou arrêter la tâche (reprise manuelle) ; vérification toutes les 30 s et abandon après 24 h par défaut (`0` : sans limite).
  - la source est surveillée pendant le scan et la copie, sans jamais bloquer la tâche, même sur un montage `hard` figé ;
  - un partage NFS non remonté (répertoire vide du disque local à sa place) est reconnu ;
  - au démarrage, une source absente fait attendre la tâche au lieu de la croire vide ; une source vide ne marque plus les fichiers connus comme disparus ;
  - une coupure pendant le scan fait refaire le scan au retour de la source ;
  - interface : bandeau « La source ne répond plus depuis… » avec raison, prochaine vérification et heure d'abandon ; statut « Source indisponible » ou « S3 indisponible » ; période hachurée sur le graphique ; coupures listées dans le bilan de chaque lancement.
- **Après un redémarrage ou un plantage du serveur nfs2s3** : reprise automatique au démarrage ou attente d'un clic, au choix par profil ; un bandeau indique la tâche interrompue et ce qui reste.
- **Reprise rapide** : une reprise après interruption repart de la liste du dernier scan complet, sans re-parcourir la source (activée par défaut). Bouton « Reprendre avec un scan complet » et `nfs2s3 run --full-scan` pour forcer le scan.
- Nombre de nouvelles tentatives des fichiers en échec en fin de copie, réglable (0 à 10).
- Section « 6. Coupures et reprise » dans le formulaire du profil, bloc `resilience:` dans le YAML.

### Modifié
- S3 injoignable : la tâche attend son retour par défaut (avant : arrêt) ; le réglage « arrêter » garde l'ancien comportement, sans compter les fichiers en échec.

## [0.5.0] - 2026-12-21

### Ajouté
- **Test de connexion pas à pas**, affiché en direct : source (montage NFS bloqué détecté en 5 s, type de montage), adresse, DNS, port TCP, TLS et certificat (expiration, CA interne, nom), réponse du service S3 et décalage d'horloge, proxy (tunnel, authentification 407), identifiants (clé masquée), lecture du bucket, écriture avec contrôle ETag et métadonnées, envoi multipart. Chaque étape répond en quelques secondes au plus et donne un conseil précis en cas d'échec ; les étapes suivantes sont marquées « non testé ». Même déroulé en ligne de commande (`nfs2s3 test`).
- **Suivi détaillé de chaque tâche** : étapes (connexion, scan, copie) avec leur durée ; pendant le scan, fichiers et volume trouvés et répertoire en cours ; débit actuel (5 s), moyen et maximal, fichiers par seconde ; pour chaque fichier en cours, ce qui se passe (comparaison avec S3, empreinte SHA-256 en %, envoi part par part, assemblage, vérification) ; témoin « activité il y a 2 s ». La progression compte aussi les octets en cours d'envoi.
- **Graphiques** : courbe du débit seconde par seconde (résolution adaptée pour les copies de plusieurs jours), bridage et plafond du planning, repères d'étapes, valeur au survol ; petite courbe par tâche sur le tableau de bord. La courbe de chaque lancement reste consultable après.
- **Journal d'activité** par lancement, au niveau choisi dans le profil (erreurs, normal, détaillé avec une ligne horodatée par fichier, débogage) : onglet dédié avec filtres, recherche, suivi en direct et téléchargement. Les journaux de deux tâches simultanées ne se mélangent plus.
- **Onglet Fichiers** : date d'origine, heure de copie, durée et débit de chaque fichier ; filtres, recherche, tri, export CSV complet.
- **Historique des lancements** avec durée, volumes, débit moyen et courbe de chacun.
- **Dates d'origine** : en plus de `mtime` (format rclone), date de création (`btime`, si le système de fichiers la fournit), `atime` et `ctime` dans les métadonnées S3 (option « Conserver les dates d'origine… »).
- Bouton « Réinitialiser le suivi » (repartir de zéro) sur la page d'une tâche.

### Corrigé
- Le bouton « Tester » pouvait rester bloqué plusieurs minutes quand le S3 ne répondait pas (délais et essais de la copie appliqués au test) : délais courts, test en arrière-plan, résultat étape par étape.
- « La source ou la destination du profil a changé… --reset » : l'option n'existait qu'en ligne de commande. Si rien n'a encore été copié (adresse corrigée après un premier essai), la tâche repart sans question ; sinon l'interface montre l'avant et l'après et propose de repartir de zéro, ou de garder le suivi si seule l'adresse du S3 a changé (`--keep-journal` en ligne de commande).
- Un profil inchangé peut être testé pendant que sa copie tourne.

### Modifié
- Les versions ne contiennent plus que le RPM ; l'ISO et l'OVA seront reconstruites une fois la solution validée. Une machine installée avec l'ISO ou l'OVA 0.4.0 se met à jour avec le RPM.

## [0.4.0] - 2026-12-20

### Ajouté
- OVA pour VMware vCenter / ESXi, jointe à chaque release : 2 vCPU, 4 Go, disque 20 Go dynamique, contrôleur VMware Paravirtual, carte VMXNET3.
  - nom, adresse IP fixe, passerelle, DNS, domaine et NTP saisis à l'import (propriétés OVF) ; sans adresse : DHCP ;
  - chaque VM déployée reçoit son certificat, son mot de passe admin, ses clés SSH et son machine-id ;
  - testée avant publication : démarrage avec un contrôleur pvscsi et une carte vmxnet3, en DHCP puis avec une adresse fixe.
- open-vm-tools installé (ISO et OVA) : adresse IP visible dans vSphere, arrêt propre depuis vCenter.
- Menu « Planning » dans l'interface : la semaine type de chaque profil en un coup d'œil, accès direct à son planning. Lien « Planning » aussi dans la liste des profils.
- Le planning se modifie pendant une copie et s'applique immédiatement (auparavant il fallait arrêter la tâche).
- Bouton « Ajouter une plage » dans le planning (en plus du glisser dans la grille).
- Disque agrandi dans l'hyperviseur : `/` est étendu automatiquement au premier démarrage, ou plus tard avec `nfs2s3-agrandir-disque`.

### Corrigé
- Le planning n'était accessible que depuis la fiche d'un profil existant : il était introuvable depuis le menu.
- Message d'erreur « credentials: env » plus clair : il indique comment enregistrer les clés S3 (Administration › Secrets, ou /etc/nfs2s3/env).

## [0.3.0] - 2026-12-20

### Ajouté
- ISO d'installation clé en main : Rocky Linux 9 + nfs2s3, installation entièrement automatique et hors ligne (environ 3 minutes), jointe à chaque release.
  - seul le premier disque est effacé, les autres ne sont pas touchés ;
  - mot de passe root par défaut `nfs2s3`, à changer obligatoirement à la première connexion ;
  - au premier démarrage : certificat HTTPS propre à la machine, nginx en HTTPS, compte `admin` de l'interface avec un mot de passe aléatoire (`/root/nfs2s3-admin.txt`), adresse affichée sur la console ;
  - SELinux actif, pare-feu limité à SSH, HTTP (redirigé) et HTTPS.
- Chaque ISO est testée avant publication : installation dans une VM, démarrage, interface HTTPS joignable.

### Corrigé
- Exemple de configuration nginx compatible avec nginx 1.20 (version de RHEL 9).

## [0.2.0] - 2026-12-20

### Ajouté
- Interface web (`nfs2s3 serve`) : tableau de bord, détail d'une tâche (progression, heure de fin, débit, échecs), profils avec explorateur de répertoires et test de connexion, import/export YAML, planning dessiné à la souris avec heure de fin simulée, administration (comptes, secrets chiffrés, journal d'audit).
- API REST documentée sur `/api/docs`, rôles lecture seule / opérateur / administrateur.
- Reprise automatique des tâches après un arrêt du service ou un reboot.
- Paquet RPM autonome pour RHEL 9 (dépendances embarquées, installation hors ligne), avec utilisateur système, service systemd durci et configuration dans `/etc/nfs2s3`.
- Commandes `nfs2s3 serve` et `nfs2s3 user`.

### Sécurité
- Mots de passe hachés (scrypt), verrouillage après 5 échecs, cookies `HttpOnly` et `SameSite=Strict`, en-tête anti-CSRF, CSP, explorateur limité aux racines autorisées.

## [0.1.0] - 2026-12-20

### Ajouté
- Moteur de copie Python : reprise multipart à la part près après `kill -9` ou coupure, Content-MD5 sur chaque envoi, contrôle des ETag, SHA-256 en métadonnée, vérification par relecture.
- Détection des fichiers modifiés pendant la copie.
- Taille de part automatique (jusqu'à 10 000 parts), mémoire bornée.
- Limite de débit, plages horaires, heure de fin simulée.
- Proxy HTTP(S) authentifié, `no_proxy`, CA interne.
- Coupe-circuit si S3 devient injoignable.
- Profils YAML validés, coffre de secrets chiffré (AES-256-GCM).
- Commande `nfs2s3` : `run`, `status`, `failed`, `test`, `abort-uploads`, `profile`, `secret`.
