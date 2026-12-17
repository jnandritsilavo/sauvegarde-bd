"""Lancer une tâche : chaque base dans son fichier daté, puis le ménage des
anciennes sauvegardes et une ligne par base dans le journal."""

from __future__ import annotations

import fnmatch
import json
import os
import re
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .config import Tache, dossier_donnees
from .moteurs import Moteur, PostgreSQL, creer_moteur
from .outils import ErreurSauvegarde, Lanceur

OK, ERREUR, IGNOREE = "ok", "erreur", "ignorée"
FORMAT_DATE = "%Y-%m-%d_%H%M%S"
SUFFIXES = {"complete": "complete", "differentielle": "diff", "journal": "journal"}


@dataclass
class ResultatBase:
    tache: str
    base: str
    statut: str
    debut: str
    duree: float = 0.0
    fichier: str = ""
    taille: int | None = None
    message: str = ""


def nom_sur(texte: str) -> str:
    """Nom de base utilisable dans un nom de fichier Windows."""
    texte = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", texte).strip(" .")
    return texte or "_"


def nom_fichier(base: str, quand: datetime, type_sauvegarde: str, extension: str) -> str:
    return f"{nom_sur(base)}_{quand.strftime(FORMAT_DATE)}_{SUFFIXES[type_sauvegarde]}{extension}"


def motif_fichiers(base: str, type_sauvegarde: str, extension: str) -> re.Pattern:
    return re.compile(re.escape(nom_sur(base)) + r"_(\d{4}-\d{2}-\d{2}_\d{6})_"
                      + re.escape(SUFFIXES[type_sauvegarde]) + re.escape(extension) + "$")


def a_supprimer(fichiers: dict[str, datetime], garder: int, garder_jours: int, maintenant: datetime) -> list[str]:
    """Fichiers à supprimer parmi {nom: date}.

    - garder = N : on garde les N plus récents.
    - garder_jours = J : on supprime ceux de plus de J jours…
    - … mais avec les deux réglages, les N plus récents restent même s'ils sont vieux
      (une tâche en panne depuis un mois ne vide donc pas le dossier).
    - Le plus récent n'est jamais supprimé.
    """
    tries = sorted(fichiers, key=fichiers.get, reverse=True)
    limite = maintenant - timedelta(days=garder_jours) if garder_jours > 0 else None
    resultat = []
    for rang, nom in enumerate(tries):
        if rang == 0:
            continue
        trop = garder > 0 and rang >= garder
        vieux = limite is not None and fichiers[nom] < limite
        if garder > 0 and limite is not None:
            supprimer = trop and vieux
        else:
            supprimer = trop or vieux
        if supprimer:
            resultat.append(nom)
    return resultat


def nettoyer(dossier: str, base: str, type_sauvegarde: str, extension: str, garder: int, garder_jours: int,
             maintenant: datetime) -> list[str]:
    """Supprime les anciennes sauvegardes de cette base, et seulement les fichiers créés
    par SauvegardeBD (nom reconnu). Rend la liste des fichiers supprimés."""
    if (garder <= 0 and garder_jours <= 0) or not os.path.isdir(dossier):
        return []
    motif = motif_fichiers(base, type_sauvegarde, extension)
    fichiers = {}
    for nom in os.listdir(dossier):
        m = motif.match(nom)
        if m:
            try:
                fichiers[nom] = datetime.strptime(m.group(1), FORMAT_DATE)
            except ValueError:
                continue
    supprimes = []
    for nom in a_supprimer(fichiers, garder, garder_jours, maintenant):
        try:
            os.remove(os.path.join(dossier, nom))
            supprimes.append(nom)
        except OSError:
            pass
    return supprimes


def choisir_bases(tache: Tache, moteur: Moteur) -> list[str]:
    """Les bases nommées dans la tâche, ou toutes celles du serveur hors bases système
    et hors exclusions (les exclusions acceptent * et ?)."""
    exclure = [e.strip().lower() for e in tache.exclure if e.strip()]
    if tache.bases:
        bases = [b.strip() for b in tache.bases if b.strip()]
        if moteur.type == "sqlserver":
            moteur.lister_bases()  # pour connaître l'état et le mode de récupération
    else:
        systeme = {s.lower() for s in moteur.bases_systeme()}
        bases = [b for b in moteur.lister_bases() if b.lower() not in systeme]
    return [b for b in bases if not any(fnmatch.fnmatchcase(b.lower(), e) for e in exclure)]


# --- Verrou : une même tâche ne tourne pas deux fois en même temps ----------------------

class Verrou:
    def __init__(self, nom: str, dossier: Path | None = None, age_max: float = 12 * 3600):
        self.chemin = Path(dossier or dossier_donnees()) / f"en-cours-{nom_sur(nom)}.verrou"
        self.age_max = age_max

    def __enter__(self):
        self.chemin.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.chemin, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, f"{os.getpid()} {datetime.now().isoformat()}".encode())
                os.close(fd)
                return self
            except FileExistsError:
                try:
                    age = time.time() - self.chemin.stat().st_mtime
                except OSError:
                    continue
                if age > self.age_max:  # reste d'un arrêt brutal
                    self.chemin.unlink(missing_ok=True)
                    continue
                raise ErreurSauvegarde("cette tâche est déjà en cours") from None
        raise ErreurSauvegarde("cette tâche est déjà en cours")

    def __exit__(self, *_):
        self.chemin.unlink(missing_ok=True)


# --- Journal ------------------------------------------------------------------------

def fichier_journal() -> Path:
    return dossier_donnees() / "journal.jsonl"


def ecrire_journal(resultats: list[ResultatBase], chemin: Path | None = None, maximum: int = 5000):
    chemin = Path(chemin or fichier_journal())
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with open(chemin, "a", encoding="utf-8") as f:
        for r in resultats:
            f.write(json.dumps(asdict(r), ensure_ascii=False) + "\n")
    lignes = chemin.read_text(encoding="utf-8").splitlines()
    if len(lignes) > maximum:
        chemin.write_text("\n".join(lignes[-maximum:]) + "\n", encoding="utf-8")


def lire_journal(nombre: int = 200, chemin: Path | None = None) -> list[ResultatBase]:
    chemin = Path(chemin or fichier_journal())
    if not chemin.exists():
        return []
    resultats = []
    for ligne in chemin.read_text(encoding="utf-8").splitlines()[-nombre:]:
        try:
            resultats.append(ResultatBase(**json.loads(ligne)))
        except (ValueError, TypeError):
            continue
    return resultats


# --- La tâche complète ------------------------------------------------------------------

def executer(tache: Tache, lanceur: Lanceur | None = None, maintenant: datetime | None = None,
             journal: Path | None | bool = None, verrous: Path | None = None, rapport=None) -> list[ResultatBase]:
    """Sauvegarde toutes les bases de la tâche. Ne lève pas d'exception : chaque erreur
    devient une ligne « erreur » dans le résultat (et dans le journal).

    `rapport(texte)` reçoit l'avancement (pour la fenêtre ou la console)."""
    maintenant = maintenant or datetime.now()
    debut_texte = maintenant.isoformat(timespec="seconds")
    dire = rapport or (lambda _t: None)
    resultats: list[ResultatBase] = []

    def erreur(base, message, t0):
        resultats.append(ResultatBase(tache.nom, base, ERREUR, debut_texte, round(time.monotonic() - t0, 1),
                                      message=message))
        dire(f"{base} : erreur, {message}")

    t0 = time.monotonic()
    try:
        with Verrou(tache.nom, verrous):
            moteur = creer_moteur(tache.connexion, lanceur)
            dire(f"Connexion à {tache.connexion.hote}…")
            infos = moteur.detecter()
            dire(f"{infos.serveur}, avec {infos.version_outil}")
            bases = choisir_bases(tache, moteur)
            if not bases:
                raise ErreurSauvegarde("aucune base à sauvegarder (vérifiez la liste et les exclusions)")
            if moteur.type != "sqlserver":  # SQL Server écrit lui-même, dans un dossier vu par le serveur
                os.makedirs(tache.dossier, exist_ok=True)
            extension = moteur.extension_pour(tache)
            for base in bases:
                t1 = time.monotonic()
                nom = nom_fichier(base, maintenant, tache.type_sauvegarde, extension)
                dire(f"{base} : sauvegarde en cours…")
                try:
                    s = moteur.sauvegarder(base, tache.dossier, nom, tache)
                except ErreurSauvegarde as e:
                    erreur(base, str(e), t1)
                    continue
                except OSError as e:
                    erreur(base, f"écriture impossible : {e}", t1)
                    continue
                duree = round(time.monotonic() - t1, 1)
                if s.ignoree:
                    resultats.append(ResultatBase(tache.nom, base, IGNOREE, debut_texte, duree, message=s.ignoree))
                    dire(f"{base} : ignorée, {s.ignoree}")
                    continue
                notes = list(infos.notes) + s.notes
                supprimes = nettoyer(tache.dossier, base, tache.type_sauvegarde, extension, tache.garder,
                                     tache.garder_jours, maintenant)
                if supprimes:
                    notes.append(f"{len(supprimes)} ancienne(s) sauvegarde(s) supprimée(s)")
                resultats.append(ResultatBase(tache.nom, base, OK, debut_texte, duree, s.chemin, s.taille,
                                              " ; ".join(notes)))
                dire(f"{base} : terminé ({taille_lisible(s.taille)})")
            if tache.roles_pg and isinstance(moteur, PostgreSQL):
                t1 = time.monotonic()
                extension_roles = ".sql.gz" if tache.compresser else ".sql"
                try:
                    s = moteur.sauvegarder_roles(tache.dossier, nom_fichier("_roles", maintenant, "complete",
                                                                            extension_roles), tache)
                    nettoyer(tache.dossier, "_roles", "complete", extension_roles, tache.garder,
                             tache.garder_jours, maintenant)
                    resultats.append(ResultatBase(tache.nom, "(rôles)", OK, debut_texte,
                                                  round(time.monotonic() - t1, 1), s.chemin, s.taille))
                except (ErreurSauvegarde, OSError) as e:
                    erreur("(rôles)", str(e), t1)
    except ErreurSauvegarde as e:
        erreur("*", str(e), t0)
    except OSError as e:
        erreur("*", f"erreur du système : {e}", t0)
    if journal is not False:
        try:
            ecrire_journal(resultats, journal or None)
        except OSError:
            pass
    return resultats


def taille_lisible(octets: int | None) -> str:
    if octets is None:
        return "taille inconnue"
    for unite in ("octets", "Ko", "Mo", "Go"):
        if octets < 1024 or unite == "Go":
            return f"{octets:.0f} {unite}" if unite == "octets" else f"{octets:.1f} {unite}".replace(".", ",")
        octets /= 1024
    return ""


def resume(resultats: list[ResultatBase]) -> str:
    ok = sum(r.statut == OK for r in resultats)
    err = sum(r.statut == ERREUR for r in resultats)
    ign = sum(r.statut == IGNOREE for r in resultats)
    morceaux = [f"{ok} sauvegarde(s) réussie(s)"]
    if err:
        morceaux.append(f"{err} en erreur")
    if ign:
        morceaux.append(f"{ign} ignorée(s)")
    return ", ".join(morceaux)
