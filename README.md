# SauvegardeBD

**Planifier les sauvegardes de vos bases MySQL, MariaDB, PostgreSQL et SQL Server sous Windows, des anciennes versions jusqu'aux plus récentes.**

*English summary [below](#english).*

![Fenêtre de SauvegardeBD](docs/capture.png)

- **Quatre moteurs** : MySQL 5.0 à 9.x, MariaDB 5.5 à 11.x, PostgreSQL 8.4 à 18, SQL Server 2000 à 2025.
- **Le bon outil choisi pour vous** : SauvegardeBD lit la version du serveur, cherche les outils installés (`mysqldump`, `mariadb-dump`, `pg_dump`, `sqlcmd`) et prend celui qui sait lire ce serveur, avec les options qui conviennent à cette version.
- **Planification Windows** : chaque tâche devient une tâche du Planificateur de tâches (dossier `SauvegardeBD`), qui tourne aussi sur batterie et rattrape une sauvegarde manquée quand l'ordinateur était éteint. Toutes les heures, chaque jour, certains jours de la semaine ou chaque mois.
- **Sauvegardes vérifiées** : un fichier n'est gardé que si l'outil a fini sans erreur et que la sauvegarde est complète. Sinon, rien ne remplace les sauvegardes précédentes.
- **Rotation** : garder les N dernières sauvegardes par base, ou supprimer celles de plus de N jours.
- **Mots de passe protégés** : chiffrés pour votre compte Windows (DPAPI), jamais écrits sur une ligne de commande pour MySQL, PostgreSQL et `sqlcmd`.
- **Journal** : chaque sauvegarde (réussie, en erreur ou ignorée) est notée et visible dans la fenêtre.
- **Sans dépendance** : Python et sa bibliothèque standard seulement, ou un `.exe` qui n'a besoin de rien. Les outils de sauvegarde viennent avec votre base de données.

## Versions prises en charge et comment

| Base | Versions | Outil | Ce que fait SauvegardeBD |
|---|---|---|---|
| MySQL | 5.0 à 9.x | `mysqldump` | Sauvegarde cohérente sans bloquer les tables InnoDB (`--single-transaction`), procédures, déclencheurs et événements selon la version, `utf8mb4` dès 5.5.3. Prend le `mysqldump` le plus récent trouvé (8.4 et 9.x savent lire MySQL 5.5 à 9). Écarte `mysqldump` 5.5/5.6 pour MySQL 8 et plus (ils ne connaissent pas `caching_sha2_password`). Ajoute `--column-statistics=0` et `--set-gtid-purged=OFF` quand il le faut. |
| MariaDB | 5.5 à 11.x | `mariadb-dump` ou `mysqldump` | Prend l'outil MariaDB le plus proche du serveur sans être plus ancien. Écarte `mariadb-dump` 10.11 et plus pour MariaDB avant 10.2 et MySQL avant 5.7, qu'ils ne savent plus lire. |
| PostgreSQL | 8.4 à 18 | `pg_dump` | Prend le `pg_dump` le plus proche du serveur sans être plus ancien (un `pg_dump` plus ancien que le serveur est refusé ; `pg_dump` 15 et plus ne lisent plus PostgreSQL avant 9.2). Format personnalisé (`.dump`, compressé, pour `pg_restore`) ou SQL (`.sql.gz`). Les rôles et tablespaces peuvent être sauvegardés à part avec `pg_dumpall --globals-only`. |
| SQL Server | 2000 à 2025, toutes éditions dont Express et LocalDB | `sqlcmd` (ou `osql`) | `BACKUP DATABASE` complète ou différentielle, `BACKUP LOG` pour le journal, puis `RESTORE VERIFYONLY`. `CHECKSUM` et `COPY_ONLY` dès 2005, `COMPRESSION` seulement là où l'édition la permet (2008 Enterprise, 2008 R2 et plus hors Express et Web). Les bases en mode de récupération SIMPLE sont ignorées pour le journal, les bases hors ligne aussi, avec un message. |

Les bases système (`mysql`, `sys`, `information_schema`, `performance_schema`, `ndbinfo`, `template0`, `template1`, `master`, `model`, `msdb`, `tempdb`) ne sont jamais prises avec « toutes les bases ».

### Ce qui a été essayé sur de vrais serveurs

Sauvegardé puis restauré avec succès (dans des conteneurs Docker, voir `tests/integration`) :

- **MySQL** 5.5, 5.6, 5.7, 8.0, 8.4 et 9.7, avec `mysqldump` 5.7, 8.4, 9 et `mariadb-dump` 10.3 et 11.8.
- **MariaDB** 5.5, 10.3, 10.11 et 11.8.
- **PostgreSQL** 9.1, 9.6, 12, 14, 16, 17 et 18, avec `pg_dump` 9.6 à 18, formats personnalisé et SQL.
- **SQL Server** 2017, 2019, 2022 (Developer et Express) et 2025, avec `sqlcmd` des pilotes ODBC 17 et 18 : sauvegarde complète, différentielle et du journal, puis restauration de la chaîne.

Pas essayé sur un vrai serveur : SQL Server 2000 à 2016 (seulement sous Windows), MySQL 5.0 et 5.1, PostgreSQL avant 9.1, `osql`. Les commandes utilisées pour ces versions suivent leur documentation, et les tests vérifient les options choisies pour chacune.

## Installer sous Windows

### Option 1 : la version prête à l'emploi (sans Python)

1. Téléchargez `SauvegardeBD-windows.zip` dans les [Releases](https://github.com/jnandritsilavo/sauvegarde-bd/releases) du dépôt.
2. Clic droit sur le zip > *Extraire tout*.
3. Double-cliquez sur `installer.bat`, puis ouvrez **SauvegardeBD** depuis le menu Démarrer.

L'installation se fait pour vous seul, sans droits administrateur, dans `%LOCALAPPDATA%\Programs\SauvegardeBD`. Elle ajoute SauvegardeBD au menu Démarrer et la commande `sauvegarde-bd` au PATH. Pour l'enlever : *Paramètres > Applications > SauvegardeBD > Désinstaller*. La désinstallation retire aussi les tâches planifiées de SauvegardeBD, mais garde vos réglages (`%APPDATA%\SauvegardeBD`) et ne touche jamais à vos sauvegardes.

> Windows peut afficher « Windows a protégé votre ordinateur », comme pour tout programme non signé par un éditeur payant. Cliquez sur *Informations complémentaires* puis *Exécuter quand même*. Le `.exe` est construit par GitHub Actions à partir de ce code (voir `.github/workflows/windows.yml`).

### Option 2 : depuis le code source (avec Python)

Il faut [Python 3.9 ou plus récent](https://www.python.org/downloads/) (cochez *Add python.exe to PATH* à l'installation).

1. *Code* > *Download ZIP* sur cette page, puis *Extraire tout*.
2. Pour essayer sans installer : double-cliquez sur `SauvegardeBD.pyw`.
3. Pour installer (menu Démarrer, `sauvegarde-bd`) : double-cliquez sur `windows\installer.bat`.

### Option 3 : avec pip

```
pip install "git+https://github.com/jnandritsilavo/sauvegarde-bd"
SauvegardeBD
```

### Options de l'installateur

```
powershell -ExecutionPolicy Bypass -File installer.ps1 [-Bureau] [-SansPath] [-Destination "D:\Outils\SauvegardeBD"]
powershell -ExecutionPolicy Bypass -File desinstaller.ps1 [-AvecDonnees]
```

`-AvecDonnees` supprime aussi vos tâches et le journal. Les fichiers de sauvegarde restent.

### Les outils de sauvegarde

SauvegardeBD les cherche dans le PATH et dans les dossiers d'installation habituels (`C:\Program Files\MySQL\…`, `MariaDB …`, XAMPP, WAMP, Laragon, `C:\Program Files\PostgreSQL\*\bin`, outils de SQL Server). Vous pouvez aussi indiquer un chemin avec *Parcourir…*.

- **MySQL / MariaDB** : installés avec le serveur, ou avec *MySQL Shell / Client* ou le client MariaDB.
- **PostgreSQL** : installés avec le serveur. Pour un serveur distant, l'installateur PostgreSQL permet de ne prendre que les *Command Line Tools*. Gardez une version au moins égale à celle du serveur.
- **SQL Server** : `sqlcmd` vient avec SQL Server et SSMS, ou s'installe seul (*sqlcmd* de Microsoft, ou les *Command Line Utilities*).

## Utiliser

1. **Nouvelle tâche**, puis l'onglet **Connexion** : type de base, serveur, utilisateur, mot de passe. **Tester la connexion** affiche la version du serveur, l'outil choisi et les bases trouvées.
2. Onglet **Bases et fichiers** : toutes les bases ou certaines (**Choisir…**), bases à exclure (`test*` par exemple), dossier de destination, type de sauvegarde, compression et nombre de sauvegardes à garder.
3. Onglet **Planification** : fréquence et heure, puis **Planifier dans Windows**. Cochez *Lancer même session fermée* pour qu'elle tourne sans que vous soyez connecté (Windows demande alors le mot de passe de votre compte).
4. **Sauvegarder maintenant** lance la tâche tout de suite. Le résultat apparaît dans *Dernières sauvegardes*.

Les fichiers sont nommés `base_2026-12-17_020003_complete.sql.gz` (ou `_diff`, `_journal`, avec `.dump`, `.bak` ou `.trn`).

**SQL Server** : le dossier de destination est vu par le **serveur**, pas par votre ordinateur (c'est le serveur qui écrit le fichier). Sur un serveur distant, indiquez un dossier du serveur ou un partage réseau auquel son compte de service a accès. La rotation ne marche que si ce dossier est aussi visible depuis votre ordinateur.

### Droits conseillés

Un compte réservé aux sauvegardes suffit :

- MySQL / MariaDB : `SELECT, SHOW VIEW, TRIGGER, LOCK TABLES, EVENT`.
- PostgreSQL : lecture de toutes les tables, par exemple le rôle `pg_read_all_data` (14 et plus) ; un superutilisateur pour sauvegarder aussi les rôles (`--roles`).
- SQL Server : rôle `db_backupoperator` dans chaque base, ou `sysadmin`.

## Restaurer

```
# MySQL / MariaDB
gunzip -c boutique_2026-12-17_020003_complete.sql.gz | mysql -u root -p boutique

# PostgreSQL, format personnalisé (pg_restore de la même version que pg_dump ou plus récent)
createdb compta
pg_restore -d compta compta_2026-12-16_213000_complete.dump

# PostgreSQL, format SQL
gunzip -c compta_2026-12-16_213000_complete.sql.gz | psql -d compta
```

Sous Windows sans `gunzip`, ouvrez le `.gz` avec 7-Zip, ou : `python -c "import gzip,shutil,sys; shutil.copyfileobj(gzip.open(sys.argv[1]), sys.stdout.buffer)" fichier.sql.gz | mysql …`

SQL Server, dans SSMS ou `sqlcmd` : la complète, puis la dernière différentielle, puis les journaux dans l'ordre.

```sql
RESTORE DATABASE ERP FROM DISK = 'E:\Backup\ERP_…_complete.bak' WITH NORECOVERY, REPLACE;
RESTORE DATABASE ERP FROM DISK = 'E:\Backup\ERP_…_diff.bak' WITH NORECOVERY;
RESTORE LOG ERP FROM DISK = 'E:\Backup\ERP_…_journal.trn' WITH NORECOVERY;
RESTORE DATABASE ERP WITH RECOVERY;
```

Une sauvegarde faite par un `mariadb-dump` sorti depuis mai 2024 commence par une ligne « sandbox mode » qu'un client `mysql` plus ancien refuse : restaurez avec un client aussi récent, ou supprimez cette première ligne.

## En ligne de commande

```
sauvegarde-bd ajouter --nom Boutique --type mysql --hote 192.168.1.10 --utilisateur sauvegarde --demander-mot-de-passe --dossier D:\Sauvegardes\MySQL --frequence quotidienne --heure 02:00 --garder 14
sauvegarde-bd ajouter --nom Compta --type postgresql --hote localhost --utilisateur sauvegarde --demander-mot-de-passe --exclure "test*" --dossier D:\Sauvegardes\PostgreSQL --frequence hebdomadaire --jours lundi,mercredi,vendredi --heure 21:30
sauvegarde-bd ajouter --nom ERP-journal --type sqlserver --hote SRV01\SQLEXPRESS --auth-windows --bases ERP --type-sauvegarde journal --dossier E:\Backup --frequence horaire --toutes-les 4 --heure 08:00 --garder-jours 7
sauvegarde-bd tester Boutique
sauvegarde-bd executer Boutique
sauvegarde-bd executer --toutes
sauvegarde-bd planifier --toutes
sauvegarde-bd planifier ERP-journal --sans-session MONDOMAINE\sauvegarde
sauvegarde-bd deplanifier Compta
sauvegarde-bd liste
sauvegarde-bd journal -n 50
sauvegarde-bd service
sauvegarde-bd --help
```

- `planifier` crée la tâche dans le Planificateur de Windows ; sous Linux et macOS, il affiche la ligne à mettre dans `crontab -e`.
- `service` lance les tâches à leur heure tant qu'il tourne, sans le Planificateur.
- Le mot de passe peut aussi venir de la variable `SAUVEGARDE_BD_MOT_DE_PASSE`.
- `--fichier` (ou la variable `SAUVEGARDE_BD_DOSSIER`) utilise un autre fichier de tâches que `%APPDATA%\SauvegardeBD\taches.json`.

Depuis le code source : `python sauvegarde-bd-cli.py …` ou `python -m sauvegarde_bd --cli …`.

Codes de sortie de `executer` : `0` tout va bien, `1` au moins une sauvegarde en erreur ou une tâche inconnue, `2` mauvaise commande.

## Comment c'est fait

- `sauvegarde_bd/versions.py` : lecture des versions, choix de l'outil et des options pour chaque version.
- `sauvegarde_bd/moteurs.py` : MySQL/MariaDB, PostgreSQL et SQL Server (connexion, liste des bases, sauvegarde, vérification).
- `sauvegarde_bd/execution.py` : lancement d'une tâche, fichiers provisoires `.partiel`, rotation, verrou contre deux lancements en même temps, journal.
- `sauvegarde_bd/planification.py` : prochaine exécution, tâche XML du Planificateur de Windows, ligne cron.
- `sauvegarde_bd/config.py` : `taches.json` et chiffrement des mots de passe.
- `sauvegarde_bd/gui.py` : la fenêtre (Tkinter, inclus avec Python).
- `sauvegarde_bd/cli.py` : la ligne de commande.
- `windows/` : installateur et désinstallateur PowerShell.

## Tests

```
python -m unittest discover -s tests -t .
```

Les tests tournent sur Windows (Python 3.9 et 3.13) et Linux (3.10 et 3.13) à chaque envoi (GitHub Actions). Sur `main`, la version Windows est construite, puis essayée contre le PostgreSQL de la machine de test (sauvegarde, Planificateur de tâches, installation et désinstallation). Quand une release est publiée, `SauvegardeBD-windows.zip` y est ajouté automatiquement.

Les essais contre de vrais serveurs se lancent à la main (*Actions > Serveurs > Run workflow*) ou en local avec Docker :

```
python tests/integration/essai_serveurs.py mysql
python tests/integration/essai_serveurs.py postgresql
python tests/integration/essai_serveurs.py sqlserver
```

## Licence

[MIT](LICENSE)

---

## English

**SauvegardeBD** schedules backups of MySQL, MariaDB, PostgreSQL and SQL Server databases on Windows (it also runs on Linux and macOS with Python), from old versions to the latest.

- Supports MySQL 5.0 to 9.x, MariaDB 5.5 to 11.x, PostgreSQL 8.4 to 18 and SQL Server 2000 to 2025 (including Express and LocalDB).
- Reads the server version, finds the installed native tools (`mysqldump`, `mariadb-dump`, `pg_dump`, `sqlcmd`/`osql`) and picks the one that can read that server, with options suited to that version.
- Creates Windows Task Scheduler tasks (folder `SauvegardeBD`) that also run on battery and catch up missed runs: hourly, daily, weekly or monthly. On Linux and macOS it prints a cron line, or `sauvegarde-bd service` runs the schedule itself.
- Keeps a file only when the tool succeeded and the dump is complete; SQL Server backups are checked with `RESTORE VERIFYONLY`. Retention by count or by age.
- Passwords are encrypted for your Windows account (DPAPI) and never passed on a command line for MySQL, PostgreSQL and `sqlcmd`.
- Tested against real MySQL 5.5 to 9.7, MariaDB 5.5 to 11.8, PostgreSQL 9.1 to 18 and SQL Server 2017 to 2025 servers (backup and restore).

**Install:** download `SauvegardeBD-windows.zip` from Releases, extract it and run `installer.bat` (per-user, no admin rights, no Python needed). Or, with Python 3.9+, run `SauvegardeBD.pyw` from the source, or `pip install git+https://github.com/jnandritsilavo/sauvegarde-bd`.

The interface is in French. Licence: MIT.
