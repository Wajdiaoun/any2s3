# Historique des versions

Chaque version est publiée sur la page [Releases](https://github.com/Wajdiaoun/nfs2s3/releases) avec son paquet RPM pour RHEL 9. Numérotation : `MAJEUR.MINEUR.CORRECTIF` (une correction incrémente le dernier chiffre, une nouvelle fonction le deuxième).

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
