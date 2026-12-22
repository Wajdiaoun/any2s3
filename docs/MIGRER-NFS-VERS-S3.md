# Migrer des fichiers NFS vers un stockage S3

🇬🇧 [English](MIGRATE-NFS-TO-S3.md) | 🇫🇷 Français

Ce guide déplace un partage NFS vers un bucket S3 (Scality, MinIO, Ceph, AWS…) avec any2s3, depuis un serveur RHEL 9 ou Rocky Linux 9 qui monte le partage. Les mêmes étapes valent pour un partage SMB/CIFS monté ou un répertoire local. Pour une migration d'un bucket à un autre, seule l'étape 3 change.

## 1. Monter le partage en lecture seule

```bash
sudo dnf install -y nfs-utils
sudo mkdir -p /mnt/projets
sudo mount -t nfs -o ro,hard nas.exemple.local:/projets /mnt/projets
```

any2s3 ne supprime et ne modifie jamais la source. Le montage en lecture seule le garantit aussi au niveau du système. Ajouter le montage à `/etc/fstab` pour qu'il revienne après un redémarrage : la copie reprend alors seule.

## 2. Installer any2s3

Télécharger le RPM de la [dernière version](https://github.com/Wajdiaoun/any2s3/releases/latest), puis :

```bash
sudo dnf install ./any2s3-*.el9.x86_64.rpm
sudo any2s3 user add admin --role admin
sudo systemctl enable --now any2s3
```

L'interface écoute sur `http://127.0.0.1:8080`. Le [README](https://github.com/Wajdiaoun/any2s3/blob/main/README.fr.md#interface-web) explique comment la publier en HTTPS avec nginx.

Le compte `any2s3` doit pouvoir lire les fichiers. En NFS, les droits sont vérifiés par le serveur NFS : le plus simple est souvent un groupe qui a déjà accès en lecture.

## 3. Créer le profil et tester la connexion

Dans l'interface, enregistrer les clés S3 dans **Administration › Secrets**, puis cliquer sur **Nouvelle tâche** : répertoire source, endpoint S3, bucket, préfixe. Derrière un proxy d'entreprise ou avec une autorité de certification interne, remplir la section 3 (réseau) et le certificat de CA.

Cliquer sur **Tester**. Chaque étape (DNS, port TCP, TLS, identifiants, lecture, écriture, envoi en plusieurs parties) répond en quelques secondes, avec un conseil en cas d'échec. Le test écrit un petit objet, le vérifie, puis le supprime.

## 4. Simuler

**Simuler** parcourt la source sans rien envoyer : nombre de fichiers, volume, et éléments qui ne peuvent pas être stockés sur S3 (fichiers spéciaux, noms invalides).

## 5. Limiter le débit en journée

Dans **Planning**, dessiner les heures de bureau et fixer une limite, par exemple `20MB/s`, ou une pause complète. Hors de ces plages, la copie tourne au débit du profil. Le planning se modifie pendant la copie.

## 6. Lancer la première copie

Cliquer sur **Lancer**. La page de la tâche montre le débit, les fichiers en cours, la fin estimée, et ce qui limite la copie : source, réseau, S3 ou limite de débit. Une coupure du NFS, une coupure du S3 ou un redémarrage du serveur n'oblige pas à recommencer : la copie reprend à la partie près.

## 7. Traiter les échecs

L'onglet **Fichiers**, filtre **En échec**, liste les fichiers non copiés. Chacun a une fiche avec la cause et la commande à lancer, souvent un droit de lecture manquant. Utiliser ensuite **Relancer les échecs**.

## 8. Dernière passe et bascule

1. Arrêter les écritures sur le partage (fenêtre de maintenance, export en lecture seule).
2. Relancer la tâche : seuls les fichiers nouveaux ou modifiés sont envoyés.
3. Vérifier que la tâche a 0 échec et 0 fichier restant, puis enregistrer le **Rapport** en PDF.
4. Faire pointer les applications vers le S3. Garder le partage NFS en lecture seule quelque temps avant de le supprimer.

## Ce que S3 ne conserve pas

- S3 date chaque objet du jour de son envoi. La date de modification d'origine est gardée dans les métadonnées de l'objet (`x-amz-meta-mtime`), au format de rclone.
- Le propriétaire et les droits sont gardés en métadonnées ; S3 ne les applique pas. Les ACL NFSv4 et SMB ne sont pas copiées. Les droits d'accès sont à redéfinir avec les politiques du bucket.
- Les liens et les fichiers spéciaux ne sont pas copiés tels quels. Ils sont signalés.

## Choisir un autre outil

any2s3 tourne sur un seul serveur. Pour des milliards de fichiers, ou des ACL SMB à préserver, un produit commercial convient mieux : voir le [comparatif](COMPARAISON.md).
