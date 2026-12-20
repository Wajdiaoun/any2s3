# Historique des versions

Chaque version est publiée sur la page [Releases](https://github.com/Wajdiaoun/nfs2s3/releases) avec son paquet RPM pour RHEL 9. Numérotation : `MAJEUR.MINEUR.CORRECTIF` (une correction incrémente le dernier chiffre, une nouvelle fonction le deuxième).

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
