import json
import os
import unittest

from sauvegarde_bd import config as C
from sauvegarde_bd.planification import Planification

from .aides import DossierTemporaire


def tache(**kw):
    connexion = kw.pop("connexion", None) or C.Connexion("mysql", "localhost", None, "sauvegarde", "s3cr\"et\\x")
    base = dict(nom="Ventes", connexion=connexion, dossier="D:\\Sauvegardes")
    base.update(kw)
    return C.Tache(**base)


class Problemes(unittest.TestCase):
    def test_tache_correcte(self):
        self.assertEqual(C.problemes(tache()), [])

    def test_erreurs(self):
        t = tache(nom="a/b", dossier="", type_sauvegarde="differentielle", garder=-1,
                  planification=Planification("quotidienne", "26:00"))
        t.connexion.utilisateur = ""
        t.connexion.port = 70000
        erreurs = " ".join(C.problemes(t))
        for mot in ("nom", "dossier", "SQL Server", "négatifs", "Heure", "port", "utilisateur"):
            self.assertIn(mot, erreurs)

    def test_sqlserver_windows_sans_utilisateur(self):
        c = C.Connexion("sqlserver", "SERVEUR\\SQLEXPRESS", auth_windows=True)
        self.assertEqual(C.problemes(tache(connexion=c, type_sauvegarde="journal")), [])

    def test_ports(self):
        self.assertEqual(C.Connexion("mysql").port_effectif(), 3306)
        self.assertEqual(C.Connexion("postgresql").port_effectif(), 5432)
        self.assertEqual(C.Connexion("postgresql", port=5433).port_effectif(), 5433)
        self.assertIsNone(C.Connexion("sqlserver").port_effectif())


class Fichier(unittest.TestCase):
    def test_aller_retour(self):
        with DossierTemporaire() as d:
            t = tache(bases=["ventes", "stock"], planification=Planification("hebdomadaire", "03:00", jours=[5]))
            chemin = C.enregistrer([t])
            self.assertEqual(chemin, C.fichier_taches())
            brut = chemin.read_text(encoding="utf-8")
            self.assertNotIn("s3cr", brut)  # jamais en clair
            relu = C.charger()
            self.assertEqual(relu, [t])
            if os.name != "nt":
                self.assertEqual(oct(chemin.stat().st_mode & 0o777), "0o600")
            self.assertTrue(str(d) in str(chemin))

    def test_champs_inconnus_ignores(self):
        with DossierTemporaire() as d:
            chemin = d / "t.json"
            chemin.write_text(json.dumps({"taches": [{"nom": "A", "dossier": "x", "plus_tard": 1,
                                                      "connexion": {"type": "postgresql", "autre": 2},
                                                      "planification": {"frequence": "aucune", "x": 3}}]}),
                              encoding="utf-8")
            [t] = C.charger(chemin)
            self.assertEqual((t.nom, t.connexion.type, t.planification.frequence), ("A", "postgresql", "aucune"))

    def test_mot_de_passe_illisible(self):
        with DossierTemporaire() as d:
            chemin = d / "t.json"
            chemin.write_text(json.dumps({"taches": [{"nom": "A", "connexion": {"mot_de_passe": "zzz:1"}}]}),
                              encoding="utf-8")
            self.assertEqual(C.charger(chemin)[0].connexion.mot_de_passe, "")

    def test_absent(self):
        with DossierTemporaire():
            self.assertEqual(C.charger(), [])

    def test_trouver(self):
        self.assertEqual(C.trouver_tache([tache()], "VENTES").nom, "Ventes")
        self.assertIsNone(C.trouver_tache([tache()], "autre"))


class MotsDePasse(unittest.TestCase):
    def test_aller_retour(self):
        for mdp in ("", "simple", "Été 2026 \"'\\ 🍍"):
            protege = C.proteger(mdp)
            self.assertEqual(C.devoiler(protege), mdp)
            if mdp:
                self.assertTrue(protege.startswith("dpapi:" if os.name == "nt" else "b64:"))
                self.assertNotIn(mdp, protege)

    @unittest.skipIf(os.name == "nt", "seulement hors Windows")
    def test_dpapi_hors_windows(self):
        with self.assertRaises(ValueError):
            C.devoiler("dpapi:AAAA")


if __name__ == "__main__":
    unittest.main()
