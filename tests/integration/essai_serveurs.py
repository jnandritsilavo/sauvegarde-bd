"""Essai sur de vrais serveurs, lancés avec Docker (Linux).

    python tests/integration/essai_serveurs.py [mysql] [postgresql] [sqlserver] [--garder]

Pour chaque serveur : des données d'exemple (accents, emoji, binaire, vue, procédure,
déclencheur…), un compte « sauvegarde » au mot de passe piégeux, puis des sauvegardes
avec plusieurs versions d'outils, une restauration et une vérification du contenu.
Les outils (mysqldump, pg_dump, sqlcmd) sont ceux des images Docker, appelés par de
petits scripts. Affiche un tableau Markdown des résultats.

Il faut Docker, environ 6 Go de mémoire pour SQL Server, et un accès au réseau.
"""

from __future__ import annotations

import gzip
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RACINE))

from sauvegarde_bd import moteurs  # noqa: E402
from sauvegarde_bd.config import Connexion, Tache  # noqa: E402
from sauvegarde_bd.execution import OK, executer  # noqa: E402

ADMIN = "Racine2026"
MDP = 'Sauve#garde"2026\\x'          # guillemet, dièse et antislash : les pièges des fichiers d'options
NOM_ACCENT = "Été à Nosy Be 🍍"
TRAVAIL = Path(os.environ.get("SBD_ESSAI_DOSSIER", Path.home() / "sbd-essai"))

MYSQL = [  # (conteneur, image, port, client de l'image)
    ("sbd-my55", "mysql:5.5", 33055, "mysql"), ("sbd-my56", "mysql:5.6", 33056, "mysql"),
    ("sbd-my57", "mysql:5.7", 33057, "mysql"), ("sbd-my80", "mysql:8.0", 33080, "mysql"),
    ("sbd-my84", "mysql:8.4", 33084, "mysql"), ("sbd-my9", "mysql:9", 33090, "mysql"),
    ("sbd-ma55", "mariadb:5.5", 33155, "mysql"), ("sbd-ma103", "mariadb:10.3", 33103, "mysql"),
    ("sbd-ma1011", "mariadb:10.11", 33111, "mariadb"), ("sbd-ma118", "mariadb:11.8", 33118, "mariadb"),
]
OUTILS_MYSQL = {  # dossier : (image, programmes)
    "mysql-5.5": ("mysql:5.5", ["mysql", "mysqldump"]), "mysql-5.7": ("mysql:5.7", ["mysql", "mysqldump"]),
    "mysql-8.0": ("mysql:8.0", ["mysql", "mysqldump"]), "mysql-8.4": ("mysql:8.4", ["mysql", "mysqldump"]),
    "mysql-9": ("mysql:9", ["mysql", "mysqldump"]), "mariadb-10.3": ("mariadb:10.3", ["mysql", "mysqldump"]),
    "mariadb-11.8": ("mariadb:11.8", ["mariadb", "mariadb-dump"]),
}
POSTGRESQL = [("sbd-pg91", "postgres:9.1", 54091), ("sbd-pg96", "postgres:9.6", 54096),
              ("sbd-pg12", "postgres:12", 54012), ("sbd-pg14", "postgres:14", 54014),
              ("sbd-pg16", "postgres:16", 54016), ("sbd-pg17", "postgres:17", 54017),
              ("sbd-pg18", "postgres:18", 54018)]
OUTILS_PG = {f"pg-{v}": (f"postgres:{v}", ["pg_dump", "psql", "pg_restore", "pg_dumpall"])
             for v in ("9.1", "9.6", "12", "14", "16", "17", "18")}
SQLSERVER = [("sbd-ms17", "mcr.microsoft.com/mssql/server:2017-latest", 14017, "Developer"),
             ("sbd-ms19", "mcr.microsoft.com/mssql/server:2019-latest", 14019, "Developer"),
             ("sbd-ms22", "mcr.microsoft.com/mssql/server:2022-latest", 14022, "Developer"),
             ("sbd-ms22x", "mcr.microsoft.com/mssql/server:2022-latest", 14122, "Express"),
             ("sbd-ms25", "mcr.microsoft.com/mssql/server:2025-latest", 14025, "Developer")]
OUTILS_SQLSERVER = {"sqlcmd-odbc17": ("mcr.microsoft.com/mssql/server:2017-latest", "/opt/mssql-tools/bin/sqlcmd"),
                    "sqlcmd-odbc18": ("mcr.microsoft.com/mssql/server:2022-latest", "/opt/mssql-tools18/bin/sqlcmd")}

resultats: list[tuple[str, str, str, str]] = []


def sh(*commande, entree: bytes | None = None, verifier=True) -> str:
    p = subprocess.run(commande, input=entree, capture_output=True)
    if verifier and p.returncode != 0:
        raise RuntimeError(f"{' '.join(commande[:6])}… : {(p.stdout + p.stderr).decode(errors='replace')[-800:]}")
    return p.stdout.decode(errors="replace")


def demarrer(nom, image, *args, env=()):
    sh("docker", "rm", "-f", nom, verifier=False)
    options = []
    for e in env:
        options += ["-e", e]
    sh("docker", "run", "-d", "--name", nom, "--network", "host", "-v", f"{TRAVAIL}:{TRAVAIL}", *options, image, *args)


def attendre(test, quoi, delai=180):
    fin = time.time() + delai
    while time.time() < fin:
        try:
            test()
            return
        except RuntimeError:
            time.sleep(2)
    raise RuntimeError(f"{quoi} ne démarre pas")


def emballer(dossier: Path, image: str, programmes: list[str], chemins: dict | None = None):
    """Petits scripts qui lancent l'outil de l'image Docker comme s'il était installé."""
    dossier.mkdir(parents=True, exist_ok=True)
    for prog in programmes:
        cible = (chemins or {}).get(prog, prog)
        script = dossier / prog
        script.write_text(
            "#!/bin/sh\nexec docker run --rm -i --network host "
            f"--user {os.getuid()}:{os.getgid()} -v {TRAVAIL}:{TRAVAIL} "
            "-e PGPASSWORD -e PGCONNECT_TIMEOUT -e PGCLIENTENCODING -e SQLCMDPASSWORD "
            f"--entrypoint {cible} {image} \"$@\"\n")
        script.chmod(0o755)


def noter(serveur, outil, etat, detail=""):
    resultats.append((serveur, outil, etat, detail))
    print(f"  {serveur:<22} {outil:<16} {etat:<8} {detail}", flush=True)


def tache(nom, connexion, dossier, **kw) -> Tache:
    return Tache(nom=nom, connexion=connexion, dossier=str(dossier), garder=2, **kw)


# --- MySQL / MariaDB --------------------------------------------------------------------

DONNEES_MYSQL = f"""
CREATE DATABASE boutique CHARACTER SET utf8mb4;
USE boutique;
CREATE TABLE produits (id INT PRIMARY KEY AUTO_INCREMENT, nom VARCHAR(100), prix DECIMAL(10,2), photo BLOB)
  ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
INSERT INTO produits (nom, prix, photo) VALUES ('Vanille de Sambava', 12.50, x'89504E470D0A'),
  ('{NOM_ACCENT}', 3.20, NULL), ('Guillemets " et \\\\ antislash', 1, NULL);
CREATE TABLE ventes (id INT PRIMARY KEY AUTO_INCREMENT, produit INT, quand DATETIME) ENGINE=InnoDB;
CREATE VIEW v_produits AS SELECT nom FROM produits;
CREATE TRIGGER t_ventes BEFORE INSERT ON ventes FOR EACH ROW SET NEW.quand = NOW();
CREATE PROCEDURE p_total() SELECT COUNT(*) FROM produits;
CREATE EVENT e_menage ON SCHEDULE EVERY 1 DAY DO DELETE FROM ventes WHERE quand < '2000-01-01';
INSERT INTO ventes (produit) VALUES (1), (2);
CREATE DATABASE compta;
CREATE TABLE compta.ecritures (id INT PRIMARY KEY, libelle VARCHAR(50));
INSERT INTO compta.ecritures VALUES (1, 'Ouverture'), (2, 'Achat');
CREATE USER 'sauvegarde'@'%' IDENTIFIED BY '{MDP.replace(chr(92), chr(92) * 2)}';
GRANT SELECT, SHOW VIEW, TRIGGER, EVENT, LOCK TABLES ON *.* TO 'sauvegarde'@'%';
"""

CONTROLE_MYSQL = ("SELECT CONCAT_WS('|', (SELECT COUNT(*) FROM boutique.produits), "
                  "(SELECT nom FROM boutique.produits WHERE id = 2), "
                  "(SELECT HEX(photo) FROM boutique.produits WHERE id = 1), "
                  "(SELECT COUNT(*) FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA = 'boutique'), "
                  "(SELECT COUNT(*) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA = 'boutique'), "
                  "(SELECT COUNT(*) FROM information_schema.EVENTS WHERE EVENT_SCHEMA = 'boutique'), "
                  "(SELECT COUNT(*) FROM information_schema.VIEWS WHERE TABLE_SCHEMA = 'boutique'))")
ATTENDU_MYSQL = f"3|{NOM_ACCENT}|89504E470D0A|1|1|1|1"


def mysql_admin(conteneur, client, sql, entree=None):
    args = ["docker", "exec", "-i", conteneur, client, "--default-character-set=utf8mb4", "-uroot", f"-p{ADMIN}", "-N"]
    return sh(*(args + (["-e", sql] if sql else [])), entree=entree).strip()


def essai_mysql():
    outils = TRAVAIL / "outils"
    for dossier, (image, progs) in OUTILS_MYSQL.items():
        emballer(outils / dossier, image, progs)
    moteurs.DOSSIERS_MYSQL = [str(outils / d) for d in OUTILS_MYSQL]  # recherche automatique parmi ces outils
    for conteneur, image, port, client in MYSQL:
        print(f"== {image}", flush=True)
        demarrer(conteneur, image, f"--port={port}", *(["--mysqlx=OFF"] if image.startswith("mysql:") and
                                                       image[6] in "89" else []),
                 env=[f"MYSQL_ROOT_PASSWORD={ADMIN}", f"MARIADB_ROOT_PASSWORD={ADMIN}"])
        attendre(lambda: sh("docker", "exec", conteneur, client, "-h127.0.0.1", f"-P{port}", "--protocol=TCP",
                            "-uroot", f"-p{ADMIN}", "-e", "SELECT 1"), image)
        mysql_admin(conteneur, client, None, entree=DONNEES_MYSQL.encode())
        for outil in ["auto", "mysql-5.7", "mysql-8.4", "mysql-9", "mariadb-10.3", "mariadb-11.8"]:
            dump = "" if outil == "auto" else str(outils / outil / OUTILS_MYSQL[outil][1][1])
            c = Connexion("mysql", "127.0.0.1", port, "sauvegarde", MDP, outil=dump)
            dossier = TRAVAIL / "sauvegardes" / conteneur / outil
            res = executer(tache("essai", c, dossier), journal=False, verrous=TRAVAIL)
            erreurs = [r for r in res if r.statut != OK]
            if erreurs:
                noter(image, outil, "ÉCHEC", erreurs[0].message[:160])
                continue
            fichier = next(r.fichier for r in res if r.base == "boutique")
            mysql_admin(conteneur, client, "DROP DATABASE boutique")
            try:  # restauration avec le client du serveur, comme on le ferait sur place
                mysql_admin(conteneur, client, None, entree=gzip.decompress(Path(fichier).read_bytes()))
            except RuntimeError as e:
                noter(image, outil, "ÉCHEC", "restauration avec le client du serveur : " + str(e)[-150:])
                mysql_admin(conteneur, client, None, entree=("DROP DATABASE IF EXISTS boutique;"
                            + DONNEES_MYSQL.split("CREATE DATABASE compta")[0]).encode())
                continue
            controle = mysql_admin(conteneur, client, CONTROLE_MYSQL)
            outil_choisi = Path(moteurs.creer_moteur(c).detecter().outil).parent.name if outil == "auto" else outil
            noter(image, outil, "OK" if controle == ATTENDU_MYSQL else "DIFFÉRENT",
                  f"{len(res)} bases, outil {outil_choisi}" if controle == ATTENDU_MYSQL else controle)
        if "--garder" not in sys.argv:
            sh("docker", "rm", "-f", conteneur, verifier=False)


# --- PostgreSQL --------------------------------------------------------------------------

DONNEES_PG = f"""
CREATE ROLE sauvegarde SUPERUSER LOGIN PASSWORD '{MDP}';
CREATE DATABASE boutique ENCODING 'UTF8' TEMPLATE template0;
CREATE DATABASE compta;
\\c boutique
CREATE TABLE produits (id serial PRIMARY KEY, nom text, prix numeric(10,2), photo bytea);
INSERT INTO produits (nom, prix, photo) VALUES ('Vanille de Sambava', 12.50, decode('89504e470d0a', 'hex')),
  ('{NOM_ACCENT}', 3.20, NULL), ('Guillemets " et \\ antislash', 1, NULL);
CREATE VIEW v_produits AS SELECT nom FROM produits;
CREATE FUNCTION f_total() RETURNS bigint AS 'SELECT count(*) FROM produits' LANGUAGE sql;
\\c compta
CREATE TABLE ecritures (id int PRIMARY KEY, libelle text);
INSERT INTO ecritures VALUES (1, 'Ouverture'), (2, 'Achat');
"""
CONTROLE_PG = ("SELECT (SELECT count(*) FROM produits) || '|' || (SELECT nom FROM produits WHERE id = 2) || '|' "
               "|| (SELECT encode(photo, 'hex') FROM produits WHERE id = 1) || '|' || f_total() || '|' "
               "|| (SELECT count(*) FROM v_produits)")
ATTENDU_PG = f"3|{NOM_ACCENT}|89504e470d0a|3|3"


def psql_admin(conteneur, port, sql=None, base="postgres", entree=None):
    args = ["docker", "exec", "-i", "-e", "PGCLIENTENCODING=UTF8", conteneur, "psql", "-q", "-X", "-A", "-t",
            "-p", str(port), "-U", "postgres", "-d", base, "-v", "ON_ERROR_STOP=1"]
    return sh(*(args + (["-c", sql] if sql else [])), entree=entree).strip()


def essai_postgresql():
    outils = TRAVAIL / "outils"
    for dossier, (image, progs) in OUTILS_PG.items():
        emballer(outils / dossier, image, progs)
    moteurs.DOSSIERS_POSTGRESQL = [str(outils / d) for d in OUTILS_PG]
    for conteneur, image, port in POSTGRESQL:
        print(f"== {image}", flush=True)
        demarrer(conteneur, image, "-c", f"port={port}", env=[f"POSTGRES_PASSWORD={ADMIN}"])
        attendre(lambda: sh("docker", "exec", conteneur, "psql", "-h", "127.0.0.1", "-p", str(port), "-U", "postgres",
                            "-c", "SELECT 1"), image)
        time.sleep(3)
        psql_admin(conteneur, port, entree=DONNEES_PG.encode())
        essais = [("auto", "", "custom"), ("auto", "", "plain"), ("pg-14", "pg-14", "custom"),
                  ("pg-18", "pg-18", "custom")]
        for libelle, outil, format_ in essais:
            dump = str(outils / outil / "pg_dump") if outil else ""
            c = Connexion("postgresql", "127.0.0.1", port, "sauvegarde", MDP, outil=dump)
            dossier = TRAVAIL / "sauvegardes" / conteneur / f"{libelle}-{format_}"
            t = tache("essai", c, dossier, format_pg=format_, roles_pg=True)
            res = executer(t, journal=False, verrous=TRAVAIL)
            erreurs = [r for r in res if r.statut != OK]
            nom = f"{libelle} {format_}"
            if erreurs:
                noter(image, nom, "REFUSÉ" if res[0].base == "*" else "ÉCHEC", erreurs[0].message[:200])
                continue
            m = moteurs.creer_moteur(c)
            m.detecter()
            fichier = next(r.fichier for r in res if r.base == "boutique")
            psql_admin(conteneur, port, "DROP DATABASE boutique")
            psql_admin(conteneur, port, "CREATE DATABASE boutique ENCODING 'UTF8' TEMPLATE template0")
            env = dict(os.environ, PGPASSWORD=MDP)
            connexion = ["-h", "127.0.0.1", "-p", str(port), "-U", "sauvegarde", "-d", "boutique"]
            if format_ == "custom":
                outil_restaure = Path(m.dump).with_name("pg_restore")
                p = subprocess.run([str(outil_restaure), *connexion, "--no-owner", fichier], env=env,
                                   capture_output=True)
            else:
                p = subprocess.run([str(Path(m.dump).with_name("psql")), *connexion, "-q", "-v", "ON_ERROR_STOP=1"],
                                   env=env, input=gzip.decompress(Path(fichier).read_bytes()), capture_output=True)
            if p.returncode != 0:
                noter(image, nom, "ÉCHEC", "restauration : " + p.stderr.decode(errors="replace")[-200:])
                continue
            controle = psql_admin(conteneur, port, CONTROLE_PG, base="boutique")
            noter(image, nom, "OK" if controle == ATTENDU_PG else "DIFFÉRENT",
                  f"{len(res)} fichiers (bases + rôles), {Path(m.dump).parent.name}" if controle == ATTENDU_PG
                  else controle)
        if "--garder" not in sys.argv:
            sh("docker", "rm", "-f", conteneur, verifier=False)


# --- SQL Server ------------------------------------------------------------------------------

DONNEES_SQLSERVER = f"""
CREATE DATABASE boutique;
GO
ALTER DATABASE boutique SET RECOVERY FULL;
GO
USE boutique;
CREATE TABLE produits (id int IDENTITY PRIMARY KEY, nom nvarchar(100), prix decimal(10,2), photo varbinary(max));
INSERT INTO produits (nom, prix, photo) VALUES (N'Vanille de Sambava', 12.50, 0x89504E470D0A),
  (N'{NOM_ACCENT}', 3.20, NULL), (N'Guillemets " et \\ antislash', 1, NULL);
GO
CREATE DATABASE compta;
GO
ALTER DATABASE compta SET RECOVERY SIMPLE;
GO
CREATE LOGIN sauvegarde WITH PASSWORD = N'{MDP}', CHECK_POLICY = OFF;
GO
ALTER SERVER ROLE sysadmin ADD MEMBER sauvegarde;
GO
"""


def sqlcmd_admin(conteneur, port, requete=None, entree=None, outil="/opt/mssql-tools18/bin/sqlcmd"):
    args = ["docker", "exec", "-i", conteneur, outil, "-S", f"127.0.0.1,{port}", "-U", "sa", "-P", ADMIN,
            "-C", "-b", "-h", "-1", "-W", "-x"]
    if outil.startswith("/opt/mssql-tools/"):
        args.remove("-C")
    return sh(*(args + (["-Q", "SET NOCOUNT ON; " + requete] if requete else ["-i", "/dev/stdin"])),
              entree=entree).strip()


def essai_sqlserver():
    outils = TRAVAIL / "outils"
    for dossier, (image, chemin) in OUTILS_SQLSERVER.items():
        emballer(outils / dossier, image, ["sqlcmd"], {"sqlcmd": chemin})
    rangement = TRAVAIL / "mssql"
    rangement.mkdir(parents=True, exist_ok=True)
    rangement.chmod(0o777)
    for conteneur, image, port, edition in SQLSERVER:
        print(f"== {image} {edition}", flush=True)
        demarrer(conteneur, image, env=["ACCEPT_EULA=Y", f"MSSQL_SA_PASSWORD={ADMIN}", f"MSSQL_PID={edition}",
                                        f"MSSQL_TCP_PORT={port}", "MSSQL_MEMORY_LIMIT_MB=2048"])
        outil_admin = "/opt/mssql-tools/bin/sqlcmd" if "2017" in image else "/opt/mssql-tools18/bin/sqlcmd"
        attendre(lambda: sqlcmd_admin(conteneur, port, "SELECT 1", outil=outil_admin), image, 240)
        sqlcmd_admin(conteneur, port, entree=DONNEES_SQLSERVER.encode("utf-8"), outil=outil_admin)
        nom_image = f"{image.split(':')[1].split('-')[0]} {edition}"
        for libelle in ["sqlcmd-odbc18", "sqlcmd-odbc17"]:
            c = Connexion("sqlserver", "127.0.0.1", port, "sauvegarde", MDP, confiance_certificat=libelle.endswith("18"),
                          outil=str(outils / libelle / "sqlcmd"))
            dossier = rangement / conteneur / libelle
            dossier.mkdir(parents=True, exist_ok=True)
            dossier.chmod(0o777)
            avant = int(sqlcmd_admin(conteneur, port, "SELECT COUNT(*) FROM boutique.dbo.produits", outil=outil_admin))
            complete = executer(tache("essai", c, dossier), journal=False, verrous=TRAVAIL)
            erreurs = [r for r in complete if r.statut != OK]
            if erreurs:
                noter(nom_image, libelle, "ÉCHEC", erreurs[0].message[:200])
                continue
            sqlcmd_admin(conteneur, port, "INSERT INTO boutique.dbo.produits (nom) VALUES (N'après complète')",
                         outil=outil_admin)
            diff = executer(tache("essai", c, dossier, type_sauvegarde="differentielle"), journal=False, verrous=TRAVAIL)
            sqlcmd_admin(conteneur, port, "INSERT INTO boutique.dbo.produits (nom) VALUES (N'après diff')",
                         outil=outil_admin)
            journal = executer(tache("essai", c, dossier, type_sauvegarde="journal"), journal=False, verrous=TRAVAIL)
            fichiers = {}
            for etape, res in (("complete", complete), ("diff", diff), ("journal", journal)):
                for r in res:
                    if r.base == "boutique" and r.statut == OK:
                        fichiers[etape] = r.fichier
            compta_journal = next((r for r in journal if r.base == "compta"), None)
            if len(fichiers) < 3:
                pb = [r for r in diff + journal if r.statut != OK and r.base == "boutique"]
                noter(nom_image, libelle, "ÉCHEC", pb[0].message[:200] if pb else "fichier manquant")
                continue
            sqlcmd_admin(conteneur, port, "ALTER DATABASE boutique SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
                                          "DROP DATABASE boutique", outil=outil_admin)
            sqlcmd_admin(conteneur, port,
                         f"RESTORE DATABASE boutique FROM DISK = N'{fichiers['complete']}' WITH NORECOVERY; "
                         f"RESTORE DATABASE boutique FROM DISK = N'{fichiers['diff']}' WITH NORECOVERY; "
                         f"RESTORE LOG boutique FROM DISK = N'{fichiers['journal']}' WITH RECOVERY", outil=outil_admin)
            controle = sqlcmd_admin(conteneur, port, "SELECT CAST(COUNT(*) AS varchar) + '|' + MAX(CASE WHEN id = 2 "
                                    "THEN nom END) FROM boutique.dbo.produits", outil=outil_admin)
            attendu = f"{avant + 2}|{NOM_ACCENT}"
            notes = next((r.message for r in complete if r.base == "boutique"), "")
            controle = controle.replace("\x00", "").strip()  # sqlcmd de l'image 2017 ajoute des octets nuls
            noter(nom_image, libelle, "OK" if controle == attendu else "DIFFÉRENT",
                  (f"complète + diff + journal restaurés ; compta (SIMPLE) : {compta_journal.statut if compta_journal else '?'}"
                   + (f" ; {notes}" if notes else "")) if controle == attendu else f"{controle!r} au lieu de {attendu!r}")
        if "--garder" not in sys.argv:
            sh("docker", "rm", "-f", conteneur, verifier=False)


def main():
    TRAVAIL.mkdir(parents=True, exist_ok=True)
    os.environ["TMPDIR"] = str(TRAVAIL / "tmp")  # fichiers d'options visibles par les conteneurs
    (TRAVAIL / "tmp").mkdir(exist_ok=True)
    tempfile.tempdir = None
    choix = [a for a in sys.argv[1:] if not a.startswith("--")] or ["mysql", "postgresql", "sqlserver"]
    for nom in choix:
        {"mysql": essai_mysql, "postgresql": essai_postgresql, "sqlserver": essai_sqlserver}[nom]()
    print("\n| Serveur | Outil | Résultat | Détail |\n|---|---|---|---|")
    for ligne in resultats:
        print("| " + " | ".join(x.replace("|", "/") for x in ligne) + " |")
    if "--garder" not in sys.argv:
        shutil.rmtree(TRAVAIL / "sauvegardes", ignore_errors=True)
    return 0 if all(r[2] in ("OK", "REFUSÉ") for r in resultats) else 1


if __name__ == "__main__":
    sys.exit(main())
