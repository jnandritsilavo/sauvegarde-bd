"""Tests de la fenêtre. Ignorés s'il n'y a pas d'écran (Tk ne peut pas démarrer)."""

import unittest
from pathlib import Path

try:
    import tkinter as tk
    from sauvegarde_bd import gui
except ImportError:  # Python sans Tkinter
    tk = gui = None

from sauvegarde_bd import config as C
from sauvegarde_bd.execution import lire_journal

from .aides import DossierTemporaire, FauxLanceur, faux_outils
from .test_execution import FauxMySQL


@unittest.skipIf(tk is None, "Tkinter absent")
class Fenetre(unittest.TestCase):
    def setUp(self):
        self._dossier = DossierTemporaire()
        self.racine_tmp = self._dossier.__enter__()
        try:
            self.racine = tk.Tk()
        except tk.TclError as err:
            self._dossier.__exit__()
            self.skipTest(f"pas d'écran : {err}")
        self.racine.withdraw()
        self.fichier = self.racine_tmp / "taches.json"
        self.app = gui.Application(self.racine, self.fichier)
        self.messages = []
        self.app.informer = self.app.alerter = lambda *a: self.messages.append(a)
        self.app.confirmer = lambda *_a: True
        self.outils = faux_outils(self.racine_tmp / "outils", ["mysqldump", "mysql"])
        self.app.lanceur = FauxLanceur(FauxMySQL())

    def tearDown(self):
        self.racine.destroy()
        self._dossier.__exit__()

    def remplir(self, nom="Ventes"):
        v = self.app.v
        v["nom"].set(nom)
        v["type"].set(C.TYPES["mysql"])
        v["hote"].set("db.local")
        v["utilisateur"].set("sauvegarde")
        v["mot_de_passe"].set("secret")
        v["outil"].set(self.outils["mysqldump"])
        v["dossier"].set(str(self.racine_tmp / "sauvegardes"))
        v["exclure"].set("test_*")

    def test_demarrage_vide(self):
        self.assertEqual(self.app.liste.get_children(), ())
        self.assertEqual(self.app.v["nom"].get(), "Nouvelle sauvegarde")

    def test_enregistrer_et_relire(self):
        self.remplir()
        self.app.v["frequence"].set(gui.FREQUENCES["hebdomadaire"])
        self.app.jours[5].set(True)
        self.assertTrue(self.app.enregistrer())
        [t] = C.charger(self.fichier)
        self.assertEqual((t.nom, t.connexion.mot_de_passe, t.exclure), ("Ventes", "secret", ["test_*"]))
        self.assertEqual(t.planification.jours, [0, 1, 2, 3, 4, 5])
        self.assertEqual(self.app.liste.get_children(), ("Ventes",))
        self.assertIn("Le lundi, mardi, mercredi, jeudi, vendredi, samedi à 02:00",
                      self.app.liste.item("Ventes", "values"))
        # Renommer remplace la tâche au lieu d'en créer une deuxième.
        self.app.v["nom"].set("Ventes (soir)")
        self.assertTrue(self.app.enregistrer())
        self.assertEqual([t.nom for t in C.charger(self.fichier)], ["Ventes (soir)"])

    def test_tache_incomplete(self):
        self.app.v["nom"].set("")
        self.assertFalse(self.app.enregistrer())
        self.assertIn("Donnez un nom", self.messages[-1][1])

    def test_nom_en_double(self):
        self.remplir()
        self.app.enregistrer()
        self.app.nouvelle()
        self.remplir("ventes")
        self.assertFalse(self.app.enregistrer())
        self.assertIn("déjà", self.messages[-1][1])

    def test_dupliquer_supprimer(self):
        self.remplir()
        self.app.enregistrer()
        self.app.dupliquer()
        self.assertEqual(self.app.v["nom"].get(), "Ventes (copie)")
        self.assertTrue(self.app.enregistrer())
        self.assertEqual(len(C.charger(self.fichier)), 2)
        self.app.supprimer()
        self.assertEqual([t.nom for t in C.charger(self.fichier)], ["Ventes"])

    def test_tester_puis_sauvegarder(self):
        self.remplir()
        self.app.tester(synchrone=True)
        texte = self.app.resultat_test.get("1.0", "end")
        self.assertIn("MySQL 8.0.36", texte)
        self.assertIn("ventes, stock, test_a", texte)
        self.app.lancer(synchrone=True)
        self.assertIn("2 sauvegarde(s) réussie(s)", self.app.etat.cget("text"))
        self.assertEqual(len(list((self.racine_tmp / "sauvegardes").iterdir())), 2)
        self.assertEqual(len(self.app.journal.get_children()), 2)
        self.assertEqual(len(lire_journal()), 2)

    def test_erreur_affichee(self):
        self.remplir()
        self.app.v["outil"].set(str(self.racine_tmp / "absent" / "mysqldump"))
        self.app.tester(synchrone=True)
        self.assertIn("Échec", self.app.resultat_test.get("1.0", "end"))
        self.app.lancer(synchrone=True)
        self.assertIn("en erreur", self.messages[-1][1])

    def test_adapter_selon_le_type(self):
        self.app.v["type"].set(C.TYPES["sqlserver"])
        self.app._adapter()
        self.assertNotIn("disabled", self.app.case_windows.state())
        self.assertIn("serveur", self.app.aide_dossier.cget("text"))
        self.app.v["auth_windows"].set(True)
        self.app._adapter()
        self.assertIn("disabled", self.app.champ_utilisateur.state())
        self.app.v["type"].set(C.TYPES["postgresql"])
        self.app._adapter()
        self.assertIn("disabled", self.app.case_windows.state())
        self.assertNotIn("disabled", self.app.case_roles.state())
        self.assertIn("disabled", self.app.case_compresser.state())  # format custom déjà compressé

    def test_prochaine_affichee(self):
        self.app.v["frequence"].set(gui.FREQUENCES["mensuelle"])
        self.app.v["jour_mois"].set("dernier jour")
        self.app.v["heure"].set("23:30")
        self.app._adapter()
        self.assertIn("Chaque mois le dernier jour à 23:30 : prochaine le", self.app.texte_prochaine.cget("text"))
        self.app.v["heure"].set("99")
        self.app._adapter()
        self.assertEqual(self.app.texte_prochaine.cget("text"), "Planification invalide")


class SansFenetre(unittest.TestCase):
    @unittest.skipIf(tk is None, "Tkinter absent")
    def test_executer_tache_inconnue(self):
        with DossierTemporaire():
            self.assertEqual(gui.main(["--executer", "inconnue"]), 1)
            self.assertEqual(lire_journal()[0].message, "tâche introuvable dans taches.json")


if __name__ == "__main__":
    unittest.main()
