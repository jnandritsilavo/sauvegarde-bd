"""Les tâches de sauvegarde et leur enregistrement (taches.json).

Les mots de passe sont chiffrés avec DPAPI sous Windows : seul votre compte
Windows, sur cet ordinateur, peut les relire. Ailleurs, ils sont seulement
encodés (fichier lisible par vous seul) : préférez alors un compte en lecture seule.
"""

from __future__ import annotations

import base64
import json
import os
import re
import sys
import tempfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from .planification import Planification, probleme_planification

TYPES = {"mysql": "MySQL / MariaDB", "postgresql": "PostgreSQL", "sqlserver": "SQL Server"}
TYPES_SAUVEGARDE = {"complete": "Complète", "differentielle": "Différentielle", "journal": "Journal des transactions"}
FORMATS_PG = {"custom": "Personnalisé (.dump, pour pg_restore)", "plain": "SQL (.sql)"}
PORTS = {"mysql": 3306, "postgresql": 5432, "sqlserver": None}


@dataclass
class Connexion:
    type: str = "mysql"
    hote: str = "localhost"
    port: int | None = None           # vide = port habituel (3306, 5432, 1433 ou instance nommée)
    utilisateur: str = ""
    mot_de_passe: str = ""            # en clair en mémoire seulement
    auth_windows: bool = False        # SQL Server : authentification Windows (-E)
    confiance_certificat: bool = False  # SQL Server : sqlcmd -C (certificat auto-signé)
    outil: str = ""                   # chemin de mysqldump, pg_dump ou sqlcmd ; vide = recherche auto
    base_connexion: str = "postgres"  # PostgreSQL : base utilisée pour lister les autres

    def port_effectif(self) -> int | None:
        return self.port or PORTS.get(self.type)


@dataclass
class Tache:
    nom: str = ""
    connexion: Connexion = field(default_factory=Connexion)
    bases: list[str] = field(default_factory=list)    # vide = toutes les bases (hors système)
    exclure: list[str] = field(default_factory=list)
    dossier: str = ""
    type_sauvegarde: str = "complete"   # SQL Server : complete, differentielle, journal
    format_pg: str = "custom"           # PostgreSQL : custom ou plain
    compresser: bool = True
    verifier: bool = True
    copie_seule: bool = False           # SQL Server : COPY_ONLY
    roles_pg: bool = False              # PostgreSQL : pg_dumpall --globals-only en plus
    garder: int = 7                     # nombre de sauvegardes gardées par base (0 = toutes)
    garder_jours: int = 0               # supprimer au-delà de N jours (0 = jamais)
    planification: Planification = field(default_factory=Planification)
    active: bool = True


NOM_VALIDE = re.compile(r"^[\w .()\-]{1,80}$")


def problemes(tache: Tache) -> list[str]:
    """Ce qui empêche d'enregistrer ou de lancer la tâche, en phrases."""
    c, erreurs = tache.connexion, []
    if not tache.nom.strip():
        erreurs.append("Donnez un nom à la tâche.")
    elif not NOM_VALIDE.match(tache.nom) or tache.nom != tache.nom.strip():
        erreurs.append("Le nom ne peut contenir que lettres, chiffres, espaces, tirets, points et parenthèses.")
    if c.type not in TYPES:
        erreurs.append(f"Type de base inconnu : {c.type}.")
    if not c.hote.strip():
        erreurs.append("Indiquez le serveur (localhost s'il est sur cet ordinateur).")
    if c.port is not None and not 0 < c.port < 65536:
        erreurs.append("Le port doit être entre 1 et 65535.")
    if not c.utilisateur.strip() and not (c.type == "sqlserver" and c.auth_windows):
        erreurs.append("Indiquez l'utilisateur de la base.")
    if not tache.dossier.strip():
        erreurs.append("Choisissez le dossier où ranger les sauvegardes.")
    if tache.type_sauvegarde not in TYPES_SAUVEGARDE:
        erreurs.append(f"Type de sauvegarde inconnu : {tache.type_sauvegarde}.")
    elif tache.type_sauvegarde != "complete" and c.type != "sqlserver":
        erreurs.append("Les sauvegardes différentielles et du journal existent seulement pour SQL Server.")
    if tache.format_pg not in FORMATS_PG:
        erreurs.append(f"Format inconnu : {tache.format_pg}.")
    if tache.garder < 0 or tache.garder_jours < 0:
        erreurs.append("Les nombres de sauvegardes et de jours gardés ne peuvent pas être négatifs.")
    erreur = probleme_planification(tache.planification)
    if erreur:
        erreurs.append(erreur)
    return erreurs


# --- Mots de passe -------------------------------------------------------------

if os.name == "nt":  # pragma: no cover - testé sur la CI Windows
    import ctypes
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def _dpapi(donnees: bytes, chiffrer: bool) -> bytes:
        tampon = ctypes.create_string_buffer(donnees, len(donnees))
        entree = _Blob(len(donnees), ctypes.cast(tampon, ctypes.POINTER(ctypes.c_char)))
        sortie = _Blob()
        crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
        fonction = crypt32.CryptProtectData if chiffrer else crypt32.CryptUnprotectData
        if not fonction(ctypes.byref(entree), None, None, None, None, 0x1, ctypes.byref(sortie)):
            raise OSError(ctypes.GetLastError(), "DPAPI a refusé le mot de passe enregistré")
        try:
            return ctypes.string_at(sortie.pbData, sortie.cbData)
        finally:
            kernel32.LocalFree(sortie.pbData)


def proteger(mot_de_passe: str) -> str:
    if not mot_de_passe:
        return ""
    donnees = mot_de_passe.encode("utf-8")
    if os.name == "nt":
        return "dpapi:" + base64.b64encode(_dpapi(donnees, True)).decode("ascii")
    return "b64:" + base64.b64encode(donnees).decode("ascii")


def devoiler(valeur: str) -> str:
    if not valeur:
        return ""
    prefixe, _, reste = valeur.partition(":")
    if prefixe == "dpapi":
        if os.name != "nt":
            raise ValueError("ce mot de passe a été chiffré par Windows et ne se relit que sur cet ordinateur")
        return _dpapi(base64.b64decode(reste), False).decode("utf-8")
    if prefixe == "b64":
        return base64.b64decode(reste).decode("utf-8")
    raise ValueError("mot de passe enregistré illisible")


# --- Fichier taches.json -----------------------------------------------------------

def dossier_donnees() -> Path:
    """%APPDATA%\\SauvegardeBD sous Windows, ~/.config/sauvegarde-bd ailleurs."""
    if os.environ.get("SAUVEGARDE_BD_DOSSIER"):
        return Path(os.environ["SAUVEGARDE_BD_DOSSIER"])
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", Path.home())) / "SauvegardeBD"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "SauvegardeBD"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "sauvegarde-bd"


def fichier_taches() -> Path:
    return dossier_donnees() / "taches.json"


def vers_dict(tache: Tache) -> dict:
    d = asdict(tache)
    d["connexion"]["mot_de_passe"] = proteger(tache.connexion.mot_de_passe)
    return d


def _filtrer(classe, donnees: dict) -> dict:
    noms = {f.name for f in fields(classe)}
    return {k: v for k, v in (donnees or {}).items() if k in noms}


def depuis_dict(d: dict) -> Tache:
    connexion = Connexion(**_filtrer(Connexion, d.get("connexion", {})))
    try:
        connexion.mot_de_passe = devoiler(connexion.mot_de_passe)
    except (ValueError, OSError) as e:
        connexion.mot_de_passe = ""
        if sys.stderr:  # absent sous pythonw et dans SauvegardeBD.exe
            print(f"Tâche {d.get('nom')!r} : {e}. Saisissez de nouveau le mot de passe.", file=sys.stderr)
    planification = Planification(**_filtrer(Planification, d.get("planification", {})))
    reste = {k: v for k, v in _filtrer(Tache, d).items() if k not in ("connexion", "planification")}
    return Tache(connexion=connexion, planification=planification, **reste)


def charger(chemin: Path | None = None) -> list[Tache]:
    chemin = Path(chemin or fichier_taches())
    if not chemin.exists():
        return []
    donnees = json.loads(chemin.read_text(encoding="utf-8"))
    return [depuis_dict(d) for d in donnees.get("taches", [])]


def enregistrer(taches: list[Tache], chemin: Path | None = None) -> Path:
    """Écrit taches.json d'un coup (fichier provisoire puis remplacement)."""
    chemin = Path(chemin or fichier_taches())
    chemin.parent.mkdir(parents=True, exist_ok=True)
    texte = json.dumps({"version": 1, "taches": [vers_dict(t) for t in taches]}, ensure_ascii=False, indent=2)
    fd, provisoire = tempfile.mkstemp(dir=chemin.parent, prefix=".taches-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(texte)
        if os.name != "nt":
            os.chmod(provisoire, 0o600)
        os.replace(provisoire, chemin)
    except BaseException:
        if os.path.exists(provisoire):
            os.remove(provisoire)
        raise
    return chemin


def trouver_tache(taches: list[Tache], nom: str) -> Tache | None:
    for t in taches:
        if t.nom.lower() == nom.lower():
            return t
    return None
