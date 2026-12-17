"""Outils communs aux tests : un faux « lanceur » de programmes et de faux outils."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from sauvegarde_bd.outils import Resultat, nom_executable


class FauxLanceur:
    """Remplace subprocess : `repondre(commande, env)` donne (code, sortie, erreurs)
    et, pour les sauvegardes, les octets écrits dans `sortie`."""

    def __init__(self, repondre):
        self.repondre = repondre
        self.commandes: list[list[str]] = []
        self.envs: list[dict] = []

    def lancer(self, commande, env=None, sortie=None, delai=None):
        self.commandes.append(list(commande))
        self.envs.append(dict(env or {}))
        r = self.repondre(list(commande), dict(env or {}))
        code, texte, erreurs = r[0], r[1], r[2]
        if sortie is not None:
            sortie.write(texte.encode("utf-8") if isinstance(texte, str) else texte)
            texte = ""
        return Resultat(code, texte if isinstance(texte, str) else "", erreurs)

    def avec(self, morceau: str) -> list[list[str]]:
        return [c for c in self.commandes if any(morceau in x for x in c)]


def faux_outils(dossier: Path, noms: list[str]) -> dict[str, str]:
    """Crée des fichiers vides qui tiennent lieu de mysqldump, psql… et rend leurs chemins."""
    dossier.mkdir(parents=True, exist_ok=True)
    chemins = {}
    for nom in noms:
        chemin = dossier / nom_executable(nom)
        chemin.write_bytes(b"")
        chemins[nom] = str(chemin)
    return chemins


class DossierTemporaire:
    """Dossier temporaire, et SAUVEGARDE_BD_DOSSIER pointé dessus pendant le test."""

    def __enter__(self) -> Path:
        self._t = tempfile.TemporaryDirectory()
        self.ancien = os.environ.get("SAUVEGARDE_BD_DOSSIER")
        os.environ["SAUVEGARDE_BD_DOSSIER"] = os.path.join(self._t.name, "donnees")
        return Path(self._t.name)

    def __exit__(self, *_):
        if self.ancien is None:
            os.environ.pop("SAUVEGARDE_BD_DOSSIER", None)
        else:
            os.environ["SAUVEGARDE_BD_DOSSIER"] = self.ancien
        self._t.cleanup()
