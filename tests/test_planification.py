import unittest
import xml.etree.ElementTree as ET
from datetime import datetime

from sauvegarde_bd.planification import (Planification, commande_schtasks, decrire, due_entre, ligne_cron,
                                         planifier_windows, probleme_planification, prochaine, separer_action,
                                         xml_tache)

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
ACTION = '"C:\\Program Files\\SauvegardeBD\\SauvegardeBD.exe" --executer "Ventes & co"'


class Prochaine(unittest.TestCase):
    def test_quotidienne(self):
        p = Planification("quotidienne", "02:00")
        self.assertEqual(prochaine(p, datetime(2026, 12, 17, 1, 59)), datetime(2026, 12, 17, 2, 0))
        self.assertEqual(prochaine(p, datetime(2026, 12, 17, 2, 0)), datetime(2026, 12, 18, 2, 0))
        self.assertEqual(prochaine(p, datetime(2026, 12, 31, 23, 0)), datetime(2027, 1, 1, 2, 0))

    def test_horaire(self):
        p = Planification("horaire", "01:30", toutes_les=6)
        self.assertEqual(prochaine(p, datetime(2026, 12, 17, 0, 0)), datetime(2026, 12, 17, 1, 30))
        self.assertEqual(prochaine(p, datetime(2026, 12, 17, 8, 0)), datetime(2026, 12, 17, 13, 30))
        self.assertEqual(prochaine(p, datetime(2026, 12, 17, 20, 0)), datetime(2026, 12, 18, 1, 30))
        self.assertIsNotNone(probleme_planification(Planification("horaire", "01:00", toutes_les=5)))

    def test_hebdomadaire(self):
        p = Planification("hebdomadaire", "22:15", jours=[2, 5])  # mercredi et samedi
        # 17/12/2026 est un jeudi.
        self.assertEqual(prochaine(p, datetime(2026, 12, 17, 12, 0)), datetime(2026, 12, 19, 22, 15))
        self.assertEqual(prochaine(p, datetime(2026, 12, 19, 22, 15)), datetime(2026, 12, 23, 22, 15))
        self.assertIsNotNone(probleme_planification(Planification("hebdomadaire", "22:15", jours=[])))

    def test_mensuelle(self):
        p = Planification("mensuelle", "03:00", jour_mois=31)
        self.assertEqual(prochaine(p, datetime(2027, 1, 31, 4, 0)), datetime(2027, 3, 31, 3, 0))  # février sauté
        dernier = Planification("mensuelle", "03:00", jour_mois=0)
        self.assertEqual(prochaine(dernier, datetime(2027, 1, 31, 4, 0)), datetime(2027, 2, 28, 3, 0))
        self.assertEqual(prochaine(dernier, datetime(2028, 2, 1, 0, 0)), datetime(2028, 2, 29, 3, 0))

    def test_aucune_et_invalide(self):
        self.assertIsNone(prochaine(Planification("aucune"), datetime(2026, 1, 1)))
        self.assertIsNone(prochaine(Planification("quotidienne", "25:00"), datetime(2026, 1, 1)))
        self.assertEqual(decrire(Planification("quotidienne", "25:00")), "Planification invalide")

    def test_due_entre(self):
        p = Planification("quotidienne", "02:00")
        self.assertTrue(due_entre(p, datetime(2026, 12, 17, 1, 59, 30), datetime(2026, 12, 17, 2, 0, 0)))
        self.assertFalse(due_entre(p, datetime(2026, 12, 17, 2, 0, 0), datetime(2026, 12, 17, 2, 0, 30)))

    def test_decrire(self):
        self.assertEqual(decrire(Planification("quotidienne", "02:00")), "Tous les jours à 02:00")
        self.assertEqual(decrire(Planification("hebdomadaire", "02:00")), "Du lundi au vendredi à 02:00")
        self.assertEqual(decrire(Planification("hebdomadaire", "02:00", jours=[5, 6])), "Le samedi, dimanche à 02:00")
        self.assertEqual(decrire(Planification("mensuelle", "02:00", jour_mois=0)), "Chaque mois le dernier jour à 02:00")
        self.assertEqual(decrire(Planification("horaire", "00:15", toutes_les=4)), "Toutes les 4 h à partir de 00:15")


class Windows(unittest.TestCase):
    def lire(self, p, **kw):
        texte = xml_tache("Ventes & co", p, ACTION, datetime(2026, 12, 17, 15, 0), **kw)
        return ET.fromstring(texte.split("\n", 1)[1])

    def test_separer_action(self):
        self.assertEqual(separer_action(ACTION), ("C:\\Program Files\\SauvegardeBD\\SauvegardeBD.exe",
                                                  '--executer "Ventes & co"'))
        self.assertEqual(separer_action("python3 x.py executer a"), ("python3", "x.py executer a"))

    def test_xml_quotidien(self):
        x = self.lire(Planification("quotidienne", "02:30"))
        self.assertEqual(x.find(".//t:StartBoundary", NS).text, "2026-12-17T02:30:00")
        self.assertEqual(x.find(".//t:DaysInterval", NS).text, "1")
        self.assertEqual(x.find(".//t:DisallowStartIfOnBatteries", NS).text, "false")
        self.assertEqual(x.find(".//t:StartWhenAvailable", NS).text, "true")
        self.assertEqual(x.find(".//t:Command", NS).text, "C:\\Program Files\\SauvegardeBD\\SauvegardeBD.exe")
        self.assertEqual(x.find(".//t:Arguments", NS).text, '--executer "Ventes & co"')
        self.assertEqual(x.find(".//t:LogonType", NS).text, "InteractiveToken")
        self.assertIsNone(x.find(".//t:Repetition", NS))

    def test_xml_horaire_hebdo_mensuel(self):
        x = self.lire(Planification("horaire", "00:00", toutes_les=4))
        self.assertEqual(x.find(".//t:Repetition/t:Interval", NS).text, "PT4H")
        x = self.lire(Planification("hebdomadaire", "02:00", jours=[0, 4]))
        jours = [e.tag.split("}")[1] for e in x.find(".//t:DaysOfWeek", NS)]
        self.assertEqual(jours, ["Monday", "Friday"])
        x = self.lire(Planification("mensuelle", "02:00", jour_mois=0))
        self.assertEqual(x.find(".//t:DaysOfMonth/t:Day", NS).text, "Last")
        self.assertEqual(len(x.find(".//t:Months", NS)), 12)
        x = self.lire(Planification("mensuelle", "02:00", jour_mois=15), utilisateur="PC\\nhoufy")
        self.assertEqual(x.find(".//t:DaysOfMonth/t:Day", NS).text, "15")
        self.assertEqual(x.find(".//t:UserId", NS).text, "PC\\nhoufy")
        self.assertEqual(x.find(".//t:LogonType", NS).text, "Password")

    def test_refus(self):
        with self.assertRaises(ValueError):
            xml_tache("a", Planification("aucune"), ACTION)
        with self.assertRaises(ValueError):
            xml_tache("a", Planification("quotidienne", "2h"), ACTION)

    def test_commande(self):
        self.assertEqual(commande_schtasks("Ventes", "c:\\t.xml"),
                         ["schtasks", "/Create", "/F", "/TN", "SauvegardeBD\\Ventes", "/XML", "c:\\t.xml"])
        self.assertEqual(commande_schtasks("V", "t.xml", "PC\\moi", "s3cret")[-4:], ["/RU", "PC\\moi", "/RP", "s3cret"])

    def test_planifier_ecrit_un_xml_utf16(self):
        vu = {}

        def lancer(commande):
            chemin = commande[commande.index("/XML") + 1]
            with open(chemin, "rb") as f:
                vu["xml"] = f.read().decode("utf-16")
            return 0, "Opération réussie"
        self.assertEqual(planifier_windows("V", Planification(), ACTION, lancer=lancer), (0, "Opération réussie"))
        self.assertIn("<Task", vu["xml"])


class Cron(unittest.TestCase):
    def test_lignes(self):
        self.assertEqual(ligne_cron(Planification("quotidienne", "02:05"), "cmd"), "5 2 * * * cmd")
        self.assertEqual(ligne_cron(Planification("horaire", "01:00", toutes_les=8), "cmd"), "0 1,9,17 * * * cmd")
        self.assertEqual(ligne_cron(Planification("hebdomadaire", "02:00", jours=[0, 6]), "cmd"), "0 2 * * 0,1 cmd")
        self.assertEqual(ligne_cron(Planification("mensuelle", "02:00", jour_mois=10), "cmd"), "0 2 10 * * cmd")
        self.assertIn("28-31", ligne_cron(Planification("mensuelle", "02:00", jour_mois=0), "cmd"))
        with self.assertRaises(ValueError):
            ligne_cron(Planification("aucune"), "cmd")


if __name__ == "__main__":
    unittest.main()
