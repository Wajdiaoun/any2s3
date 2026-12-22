# Cas de test de any2s3

🇬🇧 [English](TEST-CASES.md) | 🇫🇷 Français

Chacun des 21 cas ci-dessous est un test automatique, rejoué avant chaque version dans un vrai navigateur, avec un vrai serveur any2s3 et deux serveurs S3 de test différents. Les captures sont prises pendant ces tests, sur de petites données d'essai : les débits affichés ne sont pas des mesures de performance.

## Sommaire

1. [Connexion refusée avec un mauvais mot de passe](#connexion)
2. [Test de connexion : adresse S3 injoignable](#test-echec)
3. [Test de connexion : tout est prêt](#test-ok)
4. [Copie complète d'un répertoire vers S3](#copie)
5. [Heure de copie de chaque fichier](#fichiers)
6. [Suivi en direct d'une copie bridée](#en-cours)
7. [Mise en pause et reprise](#pause)
8. [Arrêt propre, reprenable](#arret)
9. [La source disparaît pendant la copie](#coupure)
10. [Retour de la source : reprise automatique](#coupure-bilan)
11. [Copie d'un bucket S3 vers un autre](#s3-s3)
12. [Fichier illisible : la cause et la solution](#fiche)
13. [Recherche dans les journaux de tous les lancements](#journaux)
14. [Destination modifiée après une copie](#destination)
15. [Débit limité pendant les heures de bureau](#planning)
16. [Ce qui limite la copie, en direct](#frein)
17. [Courbe de débit : zoom et export](#zoom)
18. [Analyse de la migration](#analyse)
19. [Rapport de migration à imprimer ou en PDF](#rapport)
20. [Tableau de bord de toutes les tâches](#tableau)
21. [Clés S3 chiffrées et journal d'audit](#audit)

<a id="connexion"></a>

## 1. Connexion refusée avec un mauvais mot de passe

**But :** S'assurer que l'interface n'est accessible qu'avec un compte.

**Étapes**

1. Ouvrir l'interface
2. Saisir un utilisateur existant et un mauvais mot de passe
3. Se connecter

**Vérifié automatiquement**

- Message « identifiant ou mot de passe incorrect »
- Le bon mot de passe ouvre ensuite le tableau de bord

Test : [`test_full_journey`](../tests/e2e/test_ui.py)

![Connexion refusée avec un mauvais mot de passe](images/tests/connexion-fr.png)

<a id="test-echec"></a>

## 2. Test de connexion : adresse S3 injoignable

**But :** Savoir en quelques secondes pourquoi le S3 ne répond pas, sans bouton bloqué.

**Étapes**

1. Créer un profil avec un port S3 fermé
2. Cliquer sur « Tester »

**Vérifié automatiquement**

- Réponse en moins de 12 secondes
- L'étape « Port TCP » est en échec, avec un conseil
- Les étapes suivantes sont indiquées comme non testées

Test : [`test_full_journey`](../tests/e2e/test_ui.py)

![Test de connexion : adresse S3 injoignable](images/tests/test-echec-fr.png)

<a id="test-ok"></a>

## 3. Test de connexion : tout est prêt

**But :** Vérifier la source, le réseau, les droits et l'écriture avant de lancer une vraie copie.

**Étapes**

1. Corriger l'adresse du S3
2. Relancer le test

**Vérifié automatiquement**

- « Tout est prêt »
- Les 9 vérifications applicables réussissent, aucune en échec

Test : [`test_full_journey`](../tests/e2e/test_ui.py)

![Test de connexion : tout est prêt](images/tests/test-ok-fr.png)

<a id="copie"></a>

## 4. Copie complète d'un répertoire vers S3

**But :** Copier 31 fichiers, dont un de 9 Mio envoyé en plusieurs parties.

**Étapes**

1. Ouvrir la tâche
2. Cliquer sur « Lancer »

**Vérifié automatiquement**

- État « Terminée », aucun échec
- Le bucket contient exactement 31 objets

Test : [`test_full_journey`](../tests/e2e/test_ui.py)

![Copie complète d'un répertoire vers S3](images/tests/copie-fr.png)

<a id="fichiers"></a>

## 5. Heure de copie de chaque fichier

**But :** Retrouver un fichier, même parmi des millions, et savoir quand il a été copié.

**Étapes**

1. Onglet « Fichiers »
2. Rechercher « f1 »
3. Coller un chemin complet, puis limiter à un répertoire

**Vérifié automatiquement**

- 11 fichiers trouvés (f1, f10 à f19), et eux seuls
- Un seul fichier pour le chemin complet, 30 pour le répertoire
- Taille, dates, durée, débit et statut de chacun

Test : [`test_full_journey`](../tests/e2e/test_ui.py)

![Heure de copie de chaque fichier](images/tests/fichiers-fr.png)

<a id="en-cours"></a>

## 6. Suivi en direct d'une copie bridée

**But :** Voir ce qui se passe pendant la copie : étape, débit, fichiers en cours, fin estimée.

**Étapes**

1. Limiter le débit à 1 Mio/s
2. Lancer la copie

**Vérifié automatiquement**

- État « Bridée », étape « Copie »
- Le fichier en cours d'envoi et le débit actuel sont affichés

Test : [`test_pause_resume_stop_from_ui`](../tests/e2e/test_ui.py)

![Suivi en direct d'une copie bridée](images/tests/en-cours-fr.png)

<a id="pause"></a>

## 7. Mise en pause et reprise

**But :** Libérer le réseau un moment sans perdre le travail fait.

**Étapes**

1. Cliquer sur « Pause » pendant la copie
2. Cliquer sur « Reprendre »

**Vérifié automatiquement**

- État « En pause », puis de nouveau « Bridée »
- La partie déjà commencée se termine sans dépasser le débit fixé (test_pause_never_speeds_up_uploads_in_progress)

Test : [`test_pause_resume_stop_from_ui`](../tests/e2e/test_ui.py)

![Mise en pause et reprise](images/tests/pause-fr.png)

<a id="arret"></a>

## 8. Arrêt propre, reprenable

**But :** Arrêter une copie sans repartir de zéro ensuite.

**Étapes**

1. Cliquer sur « Arrêter » pendant l'envoi d'un gros fichier

**Vérifié automatiquement**

- État « Interrompue »
- Les 32 fichiers restants sont comptés, y compris celui interrompu en plein envoi

Test : [`test_pause_resume_stop_from_ui`](../tests/e2e/test_ui.py)

![Arrêt propre, reprenable](images/tests/arret-fr.png)

<a id="coupure"></a>

## 9. La source disparaît pendant la copie

**But :** Un serveur NFS qui s'arrête ne doit ni mettre les fichiers en échec, ni arrêter la tâche.

**Étapes**

1. Lancer la copie
2. Rendre le répertoire source introuvable

**Vérifié automatiquement**

- Bandeau « La source ne répond plus », avec la reprise automatique annoncée
- État « Source indisponible »

Test : [`test_source_outage_from_ui`](../tests/e2e/test_ui.py)

![La source disparaît pendant la copie](images/tests/coupure-fr.png)

<a id="coupure-bilan"></a>

## 10. Retour de la source : reprise automatique

**But :** La copie repart seule et garde la trace de la coupure.

**Étapes**

1. Remettre le répertoire source en place
2. Ne rien faire d'autre

**Vérifié automatiquement**

- La tâche se termine sans intervention
- La coupure figure dans le bilan du lancement

Test : [`test_source_outage_from_ui`](../tests/e2e/test_ui.py)

![Retour de la source : reprise automatique](images/tests/coupure-bilan-fr.png)

<a id="s3-s3"></a>

## 11. Copie d'un bucket S3 vers un autre

**But :** Migrer d'un stockage S3 à un autre avec la même interface.

**Étapes**

1. Choisir « Stockage S3 » comme source
2. Tester, puis lancer

**Vérifié automatiquement**

- 21 objets copiés
- Type de contenu et date d'origine conservés

Test : [`test_s3_source_from_ui`](../tests/e2e/test_ui.py)

![Copie d'un bucket S3 vers un autre](images/tests/s3-s3-fr.png)

<a id="fiche"></a>

## 12. Fichier illisible : la cause et la solution

**But :** Comprendre pourquoi un fichier n'a pas été copié.

**Étapes**

1. Copier un répertoire dont un fichier refuse la lecture
2. Ouvrir la fiche du fichier
3. Cliquer sur « Tester la lecture »

**Vérifié automatiquement**

- Explication « Lecture refusée au compte du service » et commande à lancer
- Le test montre l'étape en échec : « Ouverture en lecture »

Test : [`test_failed_file_sheet_and_log_search`](../tests/e2e/test_ui.py)

![Fichier illisible : la cause et la solution](images/tests/fiche-fr.png)

<a id="journaux"></a>

## 13. Recherche dans les journaux de tous les lancements

**But :** Retrouver les traces d'un fichier, même des semaines plus tard.

**Étapes**

1. Onglet « Journal d'activité », « Tous les lancements »
2. Rechercher « secret.pdf »

**Vérifié automatiquement**

- Seulement les 2 lignes de ce fichier
- Le même résultat dans l'export

Test : [`test_failed_file_sheet_and_log_search`](../tests/e2e/test_ui.py)

![Recherche dans les journaux de tous les lancements](images/tests/journaux-fr.png)

<a id="destination"></a>

## 14. Destination modifiée après une copie

**But :** Ne jamais croire copiés des fichiers qui ne sont pas dans le nouveau bucket.

**Étapes**

1. Changer le préfixe de destination
2. Cliquer sur « Lancer / reprendre »

**Vérifié automatiquement**

- La question est posée, avec l'avant et l'après
- « Repartir de zéro » recopie les 31 fichiers vers la nouvelle destination

Test : [`test_full_journey`](../tests/e2e/test_ui.py)

![Destination modifiée après une copie](images/tests/destination-fr.png)

<a id="planning"></a>

## 15. Débit limité pendant les heures de bureau

**But :** Laisser le réseau aux utilisateurs la journée.

**Étapes**

1. Dessiner une plage le mardi de 8 h à 19 h
2. Fixer 20 Mo/s et enregistrer

**Vérifié automatiquement**

- Le profil contient exactement cette plage
- L'heure de fin est recalculée en tenant compte du planning

Test : [`test_full_journey`](../tests/e2e/test_ui.py)

![Débit limité pendant les heures de bureau](images/tests/planning-fr.png)

<a id="frein"></a>

## 16. Ce qui limite la copie, en direct

**But :** Savoir s'il faut regarder la source, le réseau, le S3 ou le réglage du débit.

**Étapes**

1. Limiter le débit
2. Lancer la copie

**Vérifié automatiquement**

- « La limite de débit freine la copie », affiché pendant la copie

Test : [`test_supervision_screens`](../tests/e2e/test_ui.py)

![Ce qui limite la copie, en direct](images/tests/frein-fr.png)

<a id="zoom"></a>

## 17. Courbe de débit : zoom et export

**But :** Examiner une période précise et réutiliser les chiffres.

**Étapes**

1. Exporter la courbe en CSV et en PNG
2. Glisser la souris sur une période

**Vérifié automatiquement**

- Le volume recalculé depuis le CSV correspond au volume copié, à 2 % près
- La période agrandie n'affiche que ses propres mesures

Test : [`test_supervision_screens`](../tests/e2e/test_ui.py)

![Courbe de débit : zoom et export](images/tests/zoom-fr.png)

<a id="analyse"></a>

## 18. Analyse de la migration

**But :** Voir où en est chaque répertoire, et quels fichiers prennent du temps.

**Étapes**

1. Onglet « Analyse » de la tâche

**Vérifié automatiquement**

- Le répertoire « docs » : 30 fichiers, 100 % copiés
- Un clic sur un fichier ouvre sa fiche

Test : [`test_supervision_screens`](../tests/e2e/test_ui.py)

![Analyse de la migration](images/tests/analyse-fr.png)

<a id="rapport"></a>

## 19. Rapport de migration à imprimer ou en PDF

**But :** Remettre une preuve de fin de migration.

**Étapes**

1. Cliquer sur « Rapport »

**Vérifié automatiquement**

- Verdict « Migration complète » et contrôle d'intégrité indiqué
- Menu et boutons absents à l'impression

Test : [`test_supervision_screens`](../tests/e2e/test_ui.py)

![Rapport de migration à imprimer ou en PDF](images/tests/rapport-fr.png)

<a id="tableau"></a>

## 20. Tableau de bord de toutes les tâches

**But :** Suivre l'activité sur 6 heures à 90 jours, et l'état du serveur.

**Étapes**

1. Ouvrir le tableau de bord
2. Changer de période, exporter en CSV

**Vérifié automatiquement**

- Le total exporté est égal, à l'octet près, à la taille des objets dans le bucket

Test : [`test_supervision_screens`](../tests/e2e/test_ui.py)

![Tableau de bord de toutes les tâches](images/tests/tableau-fr.png)

<a id="audit"></a>

## 21. Clés S3 chiffrées et journal d'audit

**But :** Protéger les clés, et savoir qui a fait quoi.

**Étapes**

1. Enregistrer une clé S3 dans « Secrets »
2. Ouvrir le journal d'audit

**Vérifié automatiquement**

- La clé secrète n'est jamais réaffichée
- L'enregistrement figure dans le journal d'audit

Test : [`test_full_journey`](../tests/e2e/test_ui.py)

![Clés S3 chiffrées et journal d'audit](images/tests/audit-fr.png)

## Tests sans écran

Une sélection des tests du moteur et de l'API. L'installation du RPM, la mise à jour depuis nfs2s3 0.6 et la désinstallation sont testées dans Rocky Linux 9 par [test-upgrade.sh](https://github.com/Wajdiaoun/any2s3/blob/main/packaging/rpm/test-upgrade.sh).

| Situation | Test |
|---|---|
| Copie tuée par `kill -9`, puis relancée : les parties déjà envoyées ne sont pas renvoyées | [`test_kill9_then_resume_without_resending`](../tests/integration/test_crash.py) |
| Redémarrage du service pendant une copie : la tâche reprend seule | [`test_jobs_resume_after_service_restart`](../tests/integration/test_web.py) |
| Fichier de plus de 5 Gio, la limite S3 d'un envoi simple | [`test_file_larger_than_5gib`](../tests/integration/test_big.py) |
| Le S3 de destination tombe, puis revient : attente, puis reprise | [`test_s3_outage_waits_then_resumes`](../tests/integration/test_reprise.py) |
| Réseau instable : la copie va au bout | [`test_flaky_network_still_completes`](../tests/integration/test_copy.py) |
| Fichier modifié pendant sa copie : jamais marqué comme copié | [`test_source_modified_during_copy_is_not_validated`](../tests/integration/test_copy.py) |
| S3 derrière un proxy avec authentification | [`test_http_proxy_with_auth_and_no_proxy`](../tests/integration/test_copy.py) |
| Montage NFS figé : l'outil ne se bloque pas avec lui | [`test_stuck_mount_never_blocks`](../tests/integration/test_reprise.py) |
| Limite de débit respectée | [`test_rate_limit_is_respected`](../tests/integration/test_copy.py) |
| Index de recherche : construit en arrière-plan, nouveaux fichiers trouvés avant même d'être indexés | [`test_background_conversion_and_index`](../tests/integration/test_recherche.py) |
| Lignes de journal effacées par la limite de taille : signalées | [`test_erased_log_lines_are_announced_and_search_comes_in_steps`](../tests/integration/test_recherche.py) |
| Rôles et protection des requêtes de l'interface | [`test_auth_roles_and_csrf`](../tests/integration/test_web.py) |

## Rejouer les tests

```bash
pip install -e ".[web,test]"
(cd web && npm ci && npm run build)
python3 -m pytest
ANY2S3_UI_SHOTS=/tmp/captures python3 -m pytest tests/e2e
```
