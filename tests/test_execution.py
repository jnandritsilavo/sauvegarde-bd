import gzip
import os
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from sauvegarde_bd import config as C
from sauvegarde_bd import moteurs
from sauvegarde_bd.execution import (ERREUR, IGNOREE, OK, Verrou, a_supprimer, executer, lire_journal,
                                     nom_fichier, resume, taille_lisible)
from sauvegarde_bd.outils import ErreurSauvegarde, masquer, resumer_erreur

from .aides import DossierTemporaire, FauxLanceur, faux_outils

MAINTENANT = datetime(2026, 12, 17, 2, 0, 0)
MDP = "s3cr\"et\\x"


def valeur(commande, prefixe):
    return next(x[len(prefixe):] for x in commande if x.startswith(prefixe))


class FauxMySQL:
    """Répond comme mysqldump / mysql. `serveur` est le résultat de SELECT VERSION()."""

    def __init__(self, serveur="8.0.36", version_dump="mysqldump  Ver 8.4.3 for Linux on x86_64 (MySQL Community "
                 "Server - GPL)", bases="information_schema\nmysql\nperformance_schema\nsys\nventes\nstock\ntest_a\n"):
        self.serveur, self.version_dump, self.bases = serveur, version_dump, bases
        self.options_lues = []
        self.refuser_tls = False
        self.couper = set()

    def __call__(self, commande, env):
        if commande[1:] == ["--version"]:
            return 0, self.version_dump, ""
        options = valeur(commande, "--defaults-extra-file=")
        self.options_lues.append(Path(options).read_text(encoding="utf-8"))
        if self.refuser_tls and "--skip-ssl" not in commande:
            return 1, "", "ERROR 2026 (HY000): TLS/SSL error: SSL is required, but the server does not support it"
        if "-e" in commande:
            sql = commande[commande.index("-e") + 1]
            if sql == "SELECT VERSION()":
                return 0, self.serveur + "\n", ""
            if sql == "SHOW DATABASES":
                return 0, self.bases, ""
        base = commande[commande.index("--databases") + 1]
        if base == "panne":
            return 2, "-- début", f"mysqldump: Got error: 1045: Access denied for user (using password: {MDP})"
        fin = "" if base in self.couper else "-- Dump completed on 2026-12-17  2:00:01\n"
        return 0, f"-- MySQL dump\nCREATE DATABASE `{base}`;\n{fin}", "mysqldump: [Warning] Using a password"


class Base(unittest.TestCase):
    def setUp(self):
        self._dossier = DossierTemporaire()
        self.racine = self._dossier.__enter__()
        self.sorties = self.racine / "sauvegardes"
        self.outils = self.racine / "outils"

    def tearDown(self):
        self._dossier.__exit__()

    def tache(self, type_="mysql", **kw):
        reglages = dict(hote="db.exemple.local", utilisateur="sauvegarde", mot_de_passe=MDP, outil=kw.pop("outil", ""))
        reglages.update(kw.pop("connexion", {}))
        c = C.Connexion(type_, **reglages)
        kw.setdefault("dossier", str(self.sorties))
        return C.Tache("Essai", c, **kw)


class MySQL(Base):
    def setUp(self):
        super().setUp()
        self.chemins = faux_outils(self.outils, ["mysqldump", "mysql"])
        self.faux = FauxMySQL()
        self.lanceur = FauxLanceur(self.faux)

    def lancer(self, **kw):
        kw.setdefault("outil", self.chemins["mysqldump"])
        return executer(self.tache(**kw), self.lanceur, MAINTENANT, verrous=self.racine)

    def test_toutes_les_bases(self):
        res = self.lancer(exclure=["test_*"])
        self.assertEqual([(r.base, r.statut) for r in res], [("ventes", OK), ("stock", OK)])
        fichier = self.sorties / "ventes_2026-12-17_020000_complete.sql.gz"
        self.assertEqual(res[0].fichier, str(fichier))
        with gzip.open(fichier, "rt", encoding="utf-8") as f:
            self.assertIn("CREATE DATABASE `ventes`", f.read())
        self.assertEqual(res[0].taille, fichier.stat().st_size)
        dump = self.lanceur.avec("--databases")[0]
        for option in ("--single-transaction", "--routines", "--events", "--set-gtid-purged=OFF",
                       "--port=3306", "--protocol=TCP", "--host=db.exemple.local"):
            self.assertIn(option, dump)
        # Le mot de passe passe par un fichier d'options, jamais par la ligne de commande.
        self.assertFalse(any(MDP in " ".join(c) for c in self.lanceur.commandes))
        self.assertIn('password=\'s3cr"et\\\\x\'', self.faux.options_lues[0])
        self.assertFalse(list(self.racine.glob("**/*.cnf")) + list(Path(os.environ.get("TMP", "/tmp")).glob(
            "sauvegarde-bd-*.cnf")))
        journal = lire_journal()
        self.assertEqual([r.base for r in journal], ["ventes", "stock"])

    def test_bases_nommees_sans_compression(self):
        res = self.lancer(bases=["ventes"], compresser=False)
        self.assertEqual(len(res), 1)
        self.assertTrue((self.sorties / "ventes_2026-12-17_020000_complete.sql").read_text().startswith("-- MySQL"))
        self.assertFalse(self.lanceur.avec("SHOW DATABASES"))

    def test_sauvegarde_coupee(self):
        self.faux.couper.add("stock")
        res = self.lancer(bases=["ventes", "stock"])
        self.assertEqual([r.statut for r in res], [OK, ERREUR])
        self.assertIn("incomplète", res[1].message)
        self.assertEqual(sorted(p.name for p in self.sorties.iterdir()), ["ventes_2026-12-17_020000_complete.sql.gz"])

    def test_erreur_sans_mot_de_passe(self):
        res = self.lancer(bases=["panne"])
        self.assertEqual(res[0].statut, ERREUR)
        self.assertNotIn(MDP, res[0].message)
        self.assertIn("Access denied", res[0].message)
        self.assertEqual(list(self.sorties.iterdir()), [])

    def test_menage(self):
        self.sorties.mkdir()
        for jours in range(1, 6):
            nom = nom_fichier("ventes", MAINTENANT - timedelta(days=jours), "complete", ".sql.gz")
            (self.sorties / nom).write_bytes(b"x")
        (self.sorties / "ventes_a_moi.sql.gz").write_bytes(b"a garder")
        res = self.lancer(bases=["ventes"], garder=3)
        self.assertIn("3 ancienne(s) sauvegarde(s) supprimée(s)", res[0].message)
        noms = sorted(p.name for p in self.sorties.iterdir())
        self.assertEqual(len(noms), 4)
        self.assertIn("ventes_a_moi.sql.gz", noms)

    def test_mariadb_sans_tls(self):
        chemins = faux_outils(self.outils / "mariadb", ["mariadb-dump", "mariadb"])
        self.faux.version_dump = "mariadb-dump from 11.8.2-MariaDB, client 10.19 for Win64 (AMD64)"
        self.faux.serveur = "5.5.68-MariaDB"
        self.faux.refuser_tls = True
        res = self.lancer(bases=["ventes"], outil=chemins["mariadb-dump"])
        self.assertEqual(res[0].statut, OK, res[0].message)
        self.assertIn("--skip-ssl", self.lanceur.avec("--databases")[-1])
        self.assertIn("ne sait plus lire", res[0].message)  # prévenu : mariadb-dump 11.8 et vieux serveur

    def test_choix_automatique(self):
        vieux = faux_outils(self.outils / "5.7", ["mysqldump", "mysql"])
        recent = faux_outils(self.outils / "8.4", ["mysqldump", "mysql"])

        def repondre(commande, env):
            if commande[1:] == ["--version"]:
                v = "5.7.44" if "5.7" in commande[0] else "8.4.3"
                return 0, f"mysqldump  Ver 10.13 Distrib {v}, for Win64", ""
            return self.faux(commande, env)
        lanceur = FauxLanceur(repondre)
        moteur = moteurs.creer_moteur(self.tache(outil="").connexion, lanceur)
        moteur._candidats = lambda: [vieux["mysqldump"], recent["mysqldump"]]
        infos = moteur.detecter()
        self.assertEqual(infos.outil, recent["mysqldump"])
        self.assertEqual(infos.serveur, "MySQL 8.0.36")

    def test_localhost_sans_port(self):
        moteur = moteurs.creer_moteur(C.Connexion("mysql", "localhost", None, "u", ""), self.lanceur)
        self.assertEqual(moteur._connexion("f"), ["--defaults-extra-file=f", "--host=localhost"])

    def test_outil_absent(self):
        res = self.lancer(outil=str(self.outils / "absent" / "mysqldump.exe"))
        self.assertEqual(res[0].statut, ERREUR)
        self.assertEqual(res[0].base, "*")


class PostgreSQL(Base):
    def setUp(self):
        super().setUp()
        self.anciens = faux_outils(self.outils / "12", ["pg_dump", "psql", "pg_restore", "pg_dumpall"])
        self.recents = faux_outils(self.outils / "17", ["pg_dump", "psql", "pg_restore", "pg_dumpall"])
        self.serveur = "16.2 (Debian 16.2-1.pgdg120+2)"
        self.lanceur = FauxLanceur(self.repondre)

    def repondre(self, commande, env):
        programme = Path(commande[0]).stem
        version = "17.2" if os.sep + "17" + os.sep in commande[0] else "12.19"
        if commande[1:] == ["--version"]:
            return 0, f"{programme} (PostgreSQL) {version}", ""
        if programme != "pg_restore":
            self.assertEqual(env.get("PGPASSWORD"), MDP)
        if programme == "psql":
            sql = commande[commande.index("-c") + 1]
            if sql == "SHOW server_version":
                return 0, self.serveur + "\n", ""
            return 0, "postgres\nventes\ntemplate1\n", ""
        if programme == "pg_dump":
            if "--format=custom" in commande:
                Path(commande[commande.index("--file") + 1]).write_bytes(b"PGDMP" + b"\0" * 10)
                return 0, "", ""
            return 0, "-- PostgreSQL database dump\nSELECT 1;\n-- PostgreSQL database dump complete\n", ""
        if programme == "pg_restore":
            return 0, "; Archive created at", ""
        if programme == "pg_dumpall":
            return 0, "CREATE ROLE ventes;\n-- PostgreSQL database cluster dump complete\n", ""
        raise AssertionError(commande)

    def tache(self, **kw):
        return super().tache("postgresql", **kw)

    def test_custom_et_roles(self):
        moteurs_avant = moteurs.DOSSIERS_POSTGRESQL
        moteurs.DOSSIERS_POSTGRESQL = [str(self.outils / "*")]
        try:
            res = executer(self.tache(roles_pg=True), self.lanceur, MAINTENANT, verrous=self.racine)
        finally:
            moteurs.DOSSIERS_POSTGRESQL = moteurs_avant
        self.assertEqual([(r.base, r.statut) for r in res], [("postgres", OK), ("ventes", OK), ("(rôles)", OK)])
        # pg_dump 17 choisi (12 est trop ancien pour un serveur 16), et une note sur la restauration.
        self.assertTrue(all("17" in c[0] for c in self.lanceur.avec("--format=custom")))
        self.assertIn("pg_restore 17", res[0].message)
        self.assertTrue((self.sorties / "ventes_2026-12-17_020000_complete.dump").read_bytes().startswith(b"PGDMP"))
        self.assertTrue((self.sorties / "_roles_2026-12-17_020000_complete.sql.gz").exists())
        self.assertTrue(self.lanceur.avec("--list"))
        self.assertFalse(any(MDP in " ".join(c) for c in self.lanceur.commandes))
        self.assertFalse(list(self.sorties.glob("*.partiel")))

    def test_texte(self):
        res = executer(self.tache(format_pg="plain", bases=["ventes"], outil=self.recents["pg_dump"]), self.lanceur,
                       MAINTENANT, verrous=self.racine)
        self.assertEqual(res[0].statut, OK, res[0].message)
        with gzip.open(self.sorties / "ventes_2026-12-17_020000_complete.sql.gz", "rt") as f:
            self.assertIn("dump complete", f.read())

    def test_pg_dump_trop_ancien(self):
        res = executer(self.tache(outil=self.anciens["pg_dump"]), self.lanceur, MAINTENANT, verrous=self.racine)
        self.assertEqual(res[0].statut, ERREUR)
        self.assertIn("plus ancien que le serveur", res[0].message)


class SQLServer(Base):
    def setUp(self):
        super().setUp()
        self.sqlcmd = faux_outils(self.outils, ["sqlcmd", "osql"])
        self.version = "16.0.4135.4|Developer Edition (64-bit)|3"
        self.lanceur = FauxLanceur(self.repondre)

    def repondre(self, commande, env):
        requete = commande[-1]
        if "SERVERPROPERTY" in requete:
            return 0, "SBD|" + self.version + "\n", ""
        if "sysdatabases" in requete:
            return 0, ("SBD|master|ONLINE|SIMPLE\nSBD|model|ONLINE|FULL\nSBD|ventes|ONLINE|FULL\n"
                       "SBD|archive|OFFLINE|FULL\nSBD|petite]base|ONLINE|SIMPLE\n"), ""
        if requete.startswith("SET NOCOUNT ON; BACKUP") or "VERIFYONLY" in requete:
            return 0, "", ""
        raise AssertionError(requete)

    def tache(self, **kw):
        return super().tache("sqlserver", outil=kw.pop("outil", self.sqlcmd["sqlcmd"]),
                             connexion=kw.pop("connexion", {"port": 1433, "confiance_certificat": True}), **kw)

    def lancer(self, **kw):
        kw.setdefault("dossier", "D:\\Sauvegardes SQL")
        t = self.tache(**kw)
        return executer(t, self.lanceur, MAINTENANT, verrous=self.racine)

    def test_complete(self):
        res = self.lancer()
        self.assertEqual([(r.base, r.statut) for r in res],
                         [("ventes", OK), ("archive", IGNOREE), ("petite]base", OK)])
        self.assertIn("OFFLINE", res[1].message)
        backup = [c[-1] for c in self.lanceur.commandes if "BACKUP DATABASE [petite" in c[-1]]
        self.assertIn("BACKUP DATABASE [petite]]base] TO DISK = N'D:\\Sauvegardes SQL\\petite]base_2026-12-17_020000"
                      "_complete.bak' WITH INIT, CHECKSUM, COMPRESSION", backup[0])
        self.assertTrue(any("RESTORE VERIFYONLY" in c[-1] and "WITH CHECKSUM" in c[-1] for c in self.lanceur.commandes))
        commande = self.lanceur.commandes[0]
        self.assertEqual(commande[1:3], ["-S", "db.exemple.local,1433"])
        self.assertIn("-C", commande)
        self.assertIn("-x", commande)
        self.assertNotIn(MDP, commande)
        self.assertEqual(self.lanceur.envs[0]["SQLCMDPASSWORD"], MDP)
        self.assertFalse(Path("D:\\Sauvegardes SQL").exists() and os.name != "nt")

    def test_journal_et_differentielle(self):
        res = self.lancer(type_sauvegarde="journal", bases=["ventes", "petite]base"])
        self.assertEqual([(r.base, r.statut) for r in res], [("ventes", OK), ("petite]base", IGNOREE)])
        self.assertTrue(res[0].fichier.endswith("_journal.trn"))
        self.assertIn("SIMPLE", res[1].message)
        res = self.lancer(type_sauvegarde="differentielle", bases=["master", "ventes"], copie_seule=True)
        self.assertEqual([r.statut for r in res], [IGNOREE, OK])
        backup = [c[-1] for c in self.lanceur.commandes if "DIFFERENTIAL" in c[-1]]
        self.assertNotIn("COPY_ONLY", backup[0])

    def test_express_2005_windows_osql(self):
        self.version = "9.00.5000.00|Express Edition|4"
        res = self.lancer(outil=self.sqlcmd["osql"], connexion={"auth_windows": True}, bases=["ventes"])
        self.assertEqual(res[0].statut, OK)
        self.assertIn("pas de compression", res[0].message)
        commande = self.lanceur.commandes[0]
        self.assertIn("-E", commande)
        self.assertIn("-n", commande)
        self.assertNotIn("-U", commande)

    def test_chemin_linux(self):
        res = self.lancer(dossier="/var/opt/mssql/sauvegardes", bases=["ventes"])
        self.assertEqual(res[0].fichier, "/var/opt/mssql/sauvegardes/ventes_2026-12-17_020000_complete.bak")

    def test_refus(self):
        def refuser(commande, env):
            return 1, "", "Sqlcmd: Error: Login failed for user 'sauvegarde'."
        res = executer(self.tache(dossier="D:\\x"), FauxLanceur(refuser), MAINTENANT, verrous=self.racine)
        self.assertEqual(res[0].statut, ERREUR)
        self.assertIn("Login failed", res[0].message)


class Divers(unittest.TestCase):
    def test_a_supprimer(self):
        maintenant = datetime(2026, 12, 17)
        fichiers = {f"f{i}": maintenant - timedelta(days=i) for i in range(10)}
        self.assertEqual(a_supprimer(fichiers, 7, 0, maintenant), ["f7", "f8", "f9"])
        self.assertEqual(a_supprimer(fichiers, 0, 5, maintenant), ["f6", "f7", "f8", "f9"])
        self.assertEqual(a_supprimer(fichiers, 8, 5, maintenant), ["f8", "f9"])
        self.assertEqual(a_supprimer(fichiers, 0, 0, maintenant), [])
        vieux = {f"f{i}": maintenant - timedelta(days=100 + i) for i in range(4)}
        self.assertEqual(a_supprimer(vieux, 2, 30, maintenant), ["f2", "f3"])  # les 2 derniers restent
        self.assertEqual(a_supprimer(vieux, 0, 30, maintenant), ["f1", "f2", "f3"])  # le dernier reste

    def test_nom_fichier(self):
        self.assertEqual(nom_fichier('a:b/c?"', MAINTENANT, "journal", ".trn"), "a_b_c___2026-12-17_020000_journal.trn")

    def test_verrou(self):
        with DossierTemporaire() as d:
            with Verrou("x", d):
                with self.assertRaises(ErreurSauvegarde):
                    with Verrou("x", d):
                        pass
            with Verrou("x", d):
                pass
            # Un verrou abandonné depuis longtemps ne bloque pas.
            (d / "en-cours-y.verrou").write_text("123")
            os.utime(d / "en-cours-y.verrou", (0, 0))
            with Verrou("y", d):
                pass

    def test_tache_deja_en_cours(self):
        with DossierTemporaire() as d:
            t = C.Tache("Essai", C.Connexion("mysql", "h", None, "u", ""), dossier=str(d))
            with Verrou("Essai", d):
                res = executer(t, FauxLanceur(lambda c, e: (0, "", "")), journal=False, verrous=d)
            self.assertEqual((res[0].statut, res[0].message), (ERREUR, "cette tâche est déjà en cours"))

    def test_textes(self):
        self.assertEqual(taille_lisible(None), "taille inconnue")
        self.assertEqual(taille_lisible(512), "512 octets")
        self.assertEqual(taille_lisible(1536), "1,5 Ko")
        self.assertEqual(taille_lisible(3 * 1024 ** 3), "3,0 Go")
        self.assertEqual(masquer("mdp=abc", ["abc", ""]), "mdp=****")
        self.assertEqual(resumer_erreur("mysqldump: [Warning] Using a password\nerreur 1\n\nerreur 2"),
                         "erreur 1 | erreur 2")
        self.assertTrue(resumer_erreur("x" * 1000, 50).startswith("…"))

    def test_resume(self):
        from sauvegarde_bd.execution import ResultatBase
        r = [ResultatBase("t", "a", OK, ""), ResultatBase("t", "b", ERREUR, ""), ResultatBase("t", "c", IGNOREE, "")]
        self.assertEqual(resume(r), "1 sauvegarde(s) réussie(s), 1 en erreur, 1 ignorée(s)")

    def test_journal_limite(self):
        from sauvegarde_bd.execution import ResultatBase, ecrire_journal
        with DossierTemporaire() as d:
            chemin = d / "j.jsonl"
            for i in range(5):
                ecrire_journal([ResultatBase("t", f"b{i}", OK, "")], chemin, maximum=3)
            self.assertEqual([r.base for r in lire_journal(10, chemin)], ["b2", "b3", "b4"])
            chemin.write_text(chemin.read_text() + "pas du json\n")
            self.assertEqual(len(lire_journal(10, chemin)), 3)


if __name__ == "__main__":
    unittest.main()
