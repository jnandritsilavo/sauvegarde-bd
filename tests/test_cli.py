import contextlib
import io
import os
import unittest
from datetime import datetime, timedelta
from unittest import mock

from sauvegarde_bd import cli
from sauvegarde_bd import config as C
from sauvegarde_bd.execution import ResultatBase
from sauvegarde_bd.planification import Planification

from .aides import DossierTemporaire


def lancer(*args):
    sortie, erreurs = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(sortie), contextlib.redirect_stderr(erreurs):
        try:
            code = cli.main(list(args))
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else (print(e.code, file=erreurs) or 1)
    return code, sortie.getvalue(), erreurs.getvalue()


class Commandes(unittest.TestCase):
    def setUp(self):
        self._d = DossierTemporaire()
        self.dossier = self._d.__enter__()

    def tearDown(self):
        self._d.__exit__()

    def ajouter(self, *plus):
        return lancer("ajouter", "--nom", "Ventes", "--type", "postgresql", "--utilisateur", "sauvegarde",
                      "--mot-de-passe", "secret", "--dossier", str(self.dossier / "s"), *plus)

    def test_ajouter_lister_supprimer(self):
        code, sortie, _ = self.ajouter("--frequence", "hebdomadaire", "--jours", "lundi,jeudi", "--heure", "21:00",
                                       "--roles", "--garder", "3")
        self.assertEqual(code, 0)
        self.assertIn("planifier", sortie)
        [t] = C.charger()
        self.assertEqual((t.planification.jours, t.roles_pg, t.garder, t.connexion.mot_de_passe),
                         ([0, 3], True, 3, "secret"))
        code, sortie, _ = lancer("liste")
        self.assertIn("Le lundi, jeudi à 21:00", sortie)
        self.assertEqual(self.ajouter()[0], 1)  # existe déjà
        self.assertEqual(self.ajouter("--remplacer", "--frequence", "aucune")[0], 0)
        self.assertEqual(C.charger()[0].planification.frequence, "aucune")
        with mock.patch.object(cli, "lancer_schtasks", return_value=(0, "")):
            self.assertEqual(lancer("supprimer", "ventes")[0], 0)
        self.assertEqual(C.charger(), [])
        self.assertIn("Aucune tâche", lancer("liste")[1])

    def test_mot_de_passe_par_variable(self):
        with mock.patch.dict(os.environ, {"SAUVEGARDE_BD_MOT_DE_PASSE": "depuis-env"}):
            lancer("ajouter", "--nom", "A", "--type", "mysql", "--utilisateur", "u", "--dossier", "x")
        self.assertEqual(C.charger()[0].connexion.mot_de_passe, "depuis-env")

    def test_erreurs_de_saisie(self):
        code, _, erreurs = lancer("ajouter", "--nom", "A", "--type", "mysql", "--utilisateur", "u", "--dossier", "x",
                                  "--type-sauvegarde", "journal")
        self.assertNotEqual(code, 0)
        self.assertIn("seulement pour SQL Server", erreurs)
        self.assertEqual(lancer("ajouter", "--nom", "A", "--type", "mysql", "--dossier", "x", "--jours", "lxx")[0], 2)
        self.assertEqual(lancer("executer")[0], 2)
        self.assertNotEqual(lancer("executer", "inconnue")[0], 0)

    def test_executer(self):
        self.ajouter()
        faux = [ResultatBase("Ventes", "ventes", "ok", "", 1.2, "/s/ventes.dump", 2048),
                ResultatBase("Ventes", "stock", "erreur", "", message="refusé")]
        with mock.patch.object(cli, "executer", return_value=faux) as executer:
            code, sortie, _ = lancer("executer", "Ventes", "--silencieux")
        self.assertEqual(code, 1)
        self.assertEqual(executer.call_args[0][0].nom, "Ventes")
        self.assertIn("OK      ventes → /s/ventes.dump (2,0 Ko, 1.2 s)", sortie)
        self.assertIn("ERREUR  stock : refusé", sortie)
        with mock.patch.object(cli, "executer", return_value=faux[:1]):
            self.assertEqual(lancer("executer", "--toutes")[0], 0)

    @unittest.skipIf(os.name == "nt", "cron hors Windows")
    def test_planifier_cron(self):
        self.ajouter("--heure", "03:15")
        code, sortie, _ = lancer("planifier", "Ventes")
        self.assertEqual(code, 0)
        self.assertIn("15 3 * * * ", sortie)
        self.assertIn("executer Ventes", sortie)

    def test_planifier_windows(self):
        self.ajouter()
        class OsWindows:
            name = "nt"

            def __getattr__(self, nom):
                return getattr(os, nom)
        with mock.patch.object(cli, "os", OsWindows()), \
                mock.patch.object(cli, "action_planifiee", return_value='"C:\\S\\SauvegardeBD.exe" --executer "Ventes"'), \
                mock.patch.object(cli, "planifier_windows", return_value=(0, "OK")) as planifier:
            code, sortie, _ = lancer("planifier", "Ventes")
        self.assertEqual(code, 0)
        self.assertIn("planifiée dans Windows", sortie)
        self.assertEqual(planifier.call_args[0][0], "Ventes")

    def test_journal_et_version(self):
        self.assertIn("SauvegardeBD 1.0.0", lancer("--version")[1])
        self.assertEqual(lancer("journal")[0], 0)

    def test_action_planifiee(self):
        action = cli.action_planifiee("Ventes (soir)")
        if os.name == "nt":
            self.assertIn('--executer "Ventes (soir)"', action)
        else:
            self.assertTrue(action.endswith("executer 'Ventes (soir)'"))


class Boucle(unittest.TestCase):
    def test_lance_a_l_heure(self):
        debut = datetime(2026, 12, 17, 1, 59, 0)
        horloge = iter([debut + timedelta(seconds=30 * i) for i in range(10)])
        taches = [C.Tache("A", planification=Planification("quotidienne", "02:00")),
                  C.Tache("B", planification=Planification("quotidienne", "03:00")),
                  C.Tache("C", planification=Planification("quotidienne", "02:00"), active=False)]
        lancees = []
        cli.boucle(lambda: taches, lambda t: lancees.append(t.nom) or [], horloge=lambda: next(horloge),
                   dormir=lambda _s: None, tours=6, afficher=lambda _t: None)
        self.assertEqual(lancees, ["A"])

    def test_fichier_illisible(self):
        messages = []

        def charger():
            raise ValueError("JSON cassé")
        cli.boucle(charger, lambda t: [], dormir=lambda _s: None, tours=1, afficher=messages.append)
        self.assertIn("illisible", messages[0])


if __name__ == "__main__":
    unittest.main()
