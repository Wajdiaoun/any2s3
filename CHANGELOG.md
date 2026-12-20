# Historique des versions

Chaque version est publiée sur la page [Releases](https://github.com/Wajdiaoun/nfs2s3/releases) avec son paquet RPM pour RHEL 9. Numérotation : `MAJEUR.MINEUR.CORRECTIF` (une correction incrémente le dernier chiffre, une nouvelle fonction le deuxième).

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
