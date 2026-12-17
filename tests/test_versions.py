import unittest

from sauvegarde_bd import versions as V
from sauvegarde_bd.versions import VersionMySQL as M


class LectureMySQL(unittest.TestCase):
    def test_serveurs(self):
        self.assertEqual(V.lire_version_serveur_mysql("8.0.36"), M((8, 0, 36)))
        self.assertEqual(V.lire_version_serveur_mysql("5.5.62-log"), M((5, 5, 62)))
        self.assertEqual(V.lire_version_serveur_mysql("10.11.6-MariaDB-1:10.11.6+maria~ubu2204"),
                         M((10, 11, 6), True))
        self.assertEqual(V.lire_version_serveur_mysql("5.5.5-10.3.39-MariaDB"), M((10, 3, 39), True))
        self.assertEqual(V.lire_version_serveur_mysql("5.5.68-MariaDB"), M((5, 5, 68), True))

    def test_outils(self):
        self.assertEqual(V.lire_version_mysqldump("mysqldump  Ver 8.0.36 for Linux on x86_64 (MySQL Community "
                                                  "Server - GPL)"), M((8, 0, 36)))
        self.assertEqual(V.lire_version_mysqldump("mysqldump  Ver 10.13 Distrib 5.7.44, for Linux (x86_64)"),
                         M((5, 7, 44)))
        self.assertEqual(V.lire_version_mysqldump("mysqldump  Ver 10.19 Distrib 10.11.6-MariaDB, for "
                                                  "debian-linux-gnu (x86_64)"), M((10, 11, 6), True))
        self.assertEqual(V.lire_version_mysqldump("mariadb-dump from 11.8.2-MariaDB, client 10.19 for "
                                                  "debian-linux-gnu (x86_64)"), M((11, 8, 2), True))
        self.assertEqual(V.lire_version_mysqldump(r"C:\xampp\mysql\bin\mysqldump.exe  Ver 10.19 Distrib "
                                                  "10.4.32-MariaDB, for Win64 (AMD64)"), M((10, 4, 32), True))
        with self.assertRaises(ValueError):
            V.lire_version_mysqldump("rien")


class ChoixMySQL(unittest.TestCase):
    def meilleur(self, serveur, *outils):
        return max(outils, key=lambda o: V.note_client_mysql(serveur, o))

    def test_mysqldump_recent_pour_mysql(self):
        for serveur in (M((5, 5, 62)), M((5, 7, 44)), M((8, 0, 36)), M((9, 1, 0))):
            self.assertEqual(self.meilleur(serveur, M((5, 7, 44)), M((8, 4, 3)), M((9, 1, 0))), M((9, 1, 0)))

    def test_mariadb_le_plus_proche(self):
        serveur = M((10, 3, 39), True)
        self.assertEqual(self.meilleur(serveur, M((10, 3, 39), True), M((11, 8, 2), True)), M((10, 3, 39), True))
        self.assertEqual(self.meilleur(M((10, 11, 6), True), M((10, 3, 39), True), M((11, 8, 2), True)),
                         M((11, 8, 2), True))

    def test_mariadb_recent_ne_lit_pas_les_vieux_serveurs(self):
        self.assertIsNotNone(V.probleme_client_mysql(M((5, 5, 62)), M((11, 8, 2), True)))
        self.assertIsNotNone(V.probleme_client_mysql(M((5, 5, 68), True), M((10, 11, 6), True)))
        self.assertIsNone(V.probleme_client_mysql(M((5, 5, 68), True), M((10, 6, 18), True)))
        self.assertIsNone(V.probleme_client_mysql(M((5, 7, 44)), M((11, 8, 2), True)))
        self.assertEqual(self.meilleur(M((5, 5, 68), True), M((11, 8, 2), True), M((8, 4, 3))), M((8, 4, 3)))

    def test_vieux_client_et_caching_sha2(self):
        self.assertIsNotNone(V.probleme_client_mysql(M((8, 0, 36)), M((5, 5, 62))))
        self.assertIsNone(V.probleme_client_mysql(M((8, 0, 36)), M((5, 7, 44))))
        self.assertIsNone(V.probleme_client_mysql(M((9, 1, 0)), M((8, 4, 3))))

    def test_options(self):
        o = V.options_mysqldump(M((8, 0, 36)), M((8, 4, 3)))
        for attendu in ("--single-transaction", "--routines", "--events", "--default-character-set=utf8mb4",
                        "--no-tablespaces", "--set-gtid-purged=OFF", "--hex-blob"):
            self.assertIn(attendu, o)
        self.assertNotIn("--column-statistics=0", o)
        self.assertIn("--column-statistics=0", V.options_mysqldump(M((5, 7, 44)), M((8, 4, 3))))
        self.assertIn("--column-statistics=0", V.options_mysqldump(M((10, 6, 0), True), M((8, 4, 3))))
        o = V.options_mysqldump(M((10, 11, 6), True), M((10, 11, 6), True))
        self.assertNotIn("--set-gtid-purged=OFF", o)
        self.assertNotIn("--column-statistics=0", o)
        o = V.options_mysqldump(M((5, 0, 96)), M((5, 0, 96)))
        self.assertIn("--default-character-set=utf8", o)
        self.assertNotIn("--events", o)

    def test_avertissements(self):
        self.assertTrue(V.avertissements_mysql(M((8, 0, 36)), M((5, 7, 44))))
        self.assertTrue(V.avertissements_mysql(M((8, 0, 36)), M((11, 8, 2), True)))
        self.assertFalse(V.avertissements_mysql(M((8, 0, 36)), M((8, 4, 3))))


class PostgreSQL(unittest.TestCase):
    def test_lecture(self):
        self.assertEqual(V.lire_version_pg("pg_dump (PostgreSQL) 16.4 (Ubuntu 16.4-1.pgdg22.04+1)"), (16, 4))
        self.assertEqual(V.lire_version_pg("pg_dump (PostgreSQL) 9.6.24"), (9, 6, 24))
        self.assertEqual(V.lire_version_pg(") 18.1 (Debian 18.1-1.pgdg13+2)"), (18, 1))
        self.assertEqual(V.majeure_pg((9, 6, 24)), (9, 6))
        self.assertEqual(V.majeure_pg((16, 4)), (16,))

    def test_compatibilite(self):
        self.assertIsNone(V.pg_dump_compatible((16, 4), (12, 3)))
        self.assertIsNotNone(V.pg_dump_compatible((12, 3), (16, 4)))
        self.assertIsNotNone(V.pg_dump_compatible((9, 5, 1), (9, 6, 2)))
        self.assertIsNotNone(V.pg_dump_compatible((15, 0), (9, 1, 24)))
        self.assertIsNone(V.pg_dump_compatible((14, 10), (9, 1, 24)))
        self.assertIsNone(V.pg_dump_compatible((14, 10), (8, 4, 22)))

    def test_le_plus_proche(self):
        outils = {"a": (9, 6, 24), "b": (14, 10), "c": (18, 1)}
        self.assertEqual(V.choisir_pg_dump(outils, (12, 3)), "b")
        self.assertEqual(V.choisir_pg_dump(outils, (9, 1, 24)), "a")
        self.assertEqual(V.choisir_pg_dump({"b": (14, 10), "c": (18, 1)}, (9, 1, 24)), "b")
        self.assertEqual(V.choisir_pg_dump(outils, (9, 6, 1)), "a")
        self.assertEqual(V.choisir_pg_dump(outils, (17, 2)), "c")
        self.assertIsNone(V.choisir_pg_dump({"a": (14, 10)}, (16, 1)))

    def test_options(self):
        self.assertEqual(V.options_pg_dump((16, 4), "custom"), ["--format=custom", "--no-password"])
        self.assertEqual(V.options_pg_dump((8, 3), "plain"), ["--format=plain"])


class SQLServer(unittest.TestCase):
    def test_noms(self):
        noms = {"8.00.2039": "2000", "9.00.5000.00": "2005", "10.0.6000.29": "2008", "10.50.6000.34": "2008 R2",
                "11.0.7001.0": "2012", "12.0.6024.0": "2014", "13.0.5026.0": "2016", "14.0.3456.2": "2017",
                "15.0.4123.1": "2019", "16.0.4135.4": "2022", "17.0.1000.7": "2025"}
        for version, nom in noms.items():
            self.assertEqual(V.lire_version_sqlserver(version + "|Standard Edition|2").nom, "SQL Server " + nom)
        self.assertEqual(V.lire_version_sqlserver("18.0.1|Enterprise|3").nom, "SQL Server 18.0.1")

    def test_compression(self):
        lire = V.lire_version_sqlserver
        self.assertTrue(lire("16.0.1|Developer Edition (64-bit)|3").compression)
        self.assertTrue(lire("10.50.1|Standard Edition|2").compression)
        self.assertFalse(lire("10.0.1|Standard Edition|2").compression)
        self.assertTrue(lire("10.0.1|Enterprise Edition|3").compression)
        self.assertFalse(lire("16.0.1|Express Edition (64-bit)|4").compression)
        self.assertFalse(lire("13.0.1|Web Edition|2").compression)
        self.assertFalse(lire("9.0.1|Enterprise Edition|3").compression)

    def test_clauses(self):
        s2000 = V.lire_version_sqlserver("8.00.2039|Standard Edition|2")
        clauses, notes = V.options_backup_sqlserver(s2000, "complete", True, True, True)
        self.assertEqual(clauses, ["INIT"])
        self.assertEqual(len(notes), 2)
        s2022 = V.lire_version_sqlserver("16.0.1|Developer Edition|3")
        clauses, notes = V.options_backup_sqlserver(s2022, "complete", True, True, True)
        self.assertEqual(clauses, ["INIT", "COPY_ONLY", "CHECKSUM", "COMPRESSION"])
        self.assertEqual(notes, [])
        clauses, _ = V.options_backup_sqlserver(s2022, "differentielle", False, True, True)
        self.assertEqual(clauses, ["INIT", "DIFFERENTIAL", "CHECKSUM"])
        express = V.lire_version_sqlserver("16.0.1|Express Edition|4")
        clauses, notes = V.options_backup_sqlserver(express, "journal", True, False, False)
        self.assertEqual(clauses, ["INIT"])
        self.assertTrue(notes)


if __name__ == "__main__":
    unittest.main()
