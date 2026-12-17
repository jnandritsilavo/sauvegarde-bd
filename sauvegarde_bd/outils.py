"""Lancer les outils des bases (mysqldump, pg_dump, sqlcmd…) et les trouver sur le disque."""

from __future__ import annotations

import glob
import locale
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass


class ErreurSauvegarde(Exception):
    """Erreur expliquée à l'utilisateur (connexion refusée, outil absent…)."""


@dataclass
class Resultat:
    code: int
    sortie: str = ""
    erreurs: str = ""

    @property
    def texte(self) -> str:
        return "\n".join(t for t in (self.sortie.strip(), self.erreurs.strip()) if t)


def decoder(donnees: bytes) -> str:
    try:
        return donnees.decode("utf-8")
    except UnicodeDecodeError:
        return donnees.decode(locale.getpreferredencoding(False) or "cp1252", errors="replace")


class Lanceur:
    """Lance un programme et récupère sa sortie. Remplacé par un faux dans les tests."""

    def lancer(self, commande: list[str], env: dict | None = None, sortie=None,
               delai: float | None = None) -> Resultat:
        """Lance `commande`. Si `sortie` (fichier binaire ouvert) est donné, la sortie
        standard y est recopiée au fil de l'eau ; sinon elle est rendue en texte."""
        environnement = os.environ.copy()
        environnement.update(env or {})
        options = {}
        if os.name == "nt":  # pas de fenêtre noire quand on tourne depuis le Planificateur
            options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            with tempfile.TemporaryFile() as err:
                if sortie is None:
                    p = subprocess.run(commande, env=environnement, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=err, timeout=delai, **options)
                    texte = decoder(p.stdout)
                else:
                    with subprocess.Popen(commande, env=environnement, stdin=subprocess.DEVNULL,
                                          stdout=subprocess.PIPE, stderr=err, **options) as p:
                        for bloc in iter(lambda: p.stdout.read(1 << 20), b""):
                            sortie.write(bloc)
                    texte = ""
                err.seek(0)
                return Resultat(p.returncode, texte, decoder(err.read()))
        except FileNotFoundError:
            raise ErreurSauvegarde(f"programme introuvable : {commande[0]}") from None
        except PermissionError as e:
            raise ErreurSauvegarde(f"impossible de lancer {commande[0]} : {e}") from None
        except subprocess.TimeoutExpired:
            raise ErreurSauvegarde(f"{os.path.basename(commande[0])} ne répond pas après {delai:.0f} s "
                                   "(serveur injoignable ?)") from None


def nom_executable(nom: str) -> str:
    return nom + ".exe" if os.name == "nt" and not nom.lower().endswith(".exe") else nom


def _variables(motif: str) -> str:
    # %ProgramFiles% et %ProgramFiles(x86)% existent même s'ils ne sont pas définis ailleurs.
    valeurs = {
        "ProgramFiles": os.environ.get("ProgramFiles", r"C:\Program Files"),
        "ProgramFiles(x86)": os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        "SystemDrive": os.environ.get("SystemDrive", "C:"),
    }
    for cle, valeur in valeurs.items():
        motif = motif.replace(f"%{cle}%", valeur)
    return os.path.expandvars(motif)


def trouver(noms: list[str], dossiers: list[str]) -> list[str]:
    """Chemins des programmes `noms`, dans le PATH puis dans les dossiers d'installation
    habituels (motifs avec *). Sans doublons, dans l'ordre trouvé."""
    vus, trouves = set(), []

    def ajouter(chemin):
        if chemin and os.path.isfile(chemin):
            cle = os.path.normcase(os.path.realpath(chemin))
            if cle not in vus:
                vus.add(cle)
                trouves.append(chemin)

    for nom in noms:
        ajouter(shutil.which(nom))
    for motif in dossiers:
        for dossier in sorted(glob.glob(_variables(motif))):
            for nom in noms:
                ajouter(os.path.join(dossier, nom_executable(nom)))
    return trouves


def voisin(outil: str, noms: list[str]) -> str | None:
    """Un programme du même dossier que `outil` (psql à côté de pg_dump…), sinon du PATH."""
    dossier = os.path.dirname(outil)
    for nom in noms:
        if dossier:
            chemin = os.path.join(dossier, nom_executable(nom))
            if os.path.isfile(chemin):
                return chemin
    for nom in noms:
        chemin = shutil.which(nom)
        if chemin:
            return chemin
    return None


DOSSIERS_MYSQL = [
    r"%ProgramFiles%\MySQL\MySQL Server *\bin", r"%ProgramFiles(x86)%\MySQL\MySQL Server *\bin",
    r"%ProgramFiles%\MariaDB *\bin", r"%ProgramFiles(x86)%\MariaDB *\bin",
    r"%SystemDrive%\xampp\mysql\bin", r"%SystemDrive%\wamp64\bin\mysql\mysql*\bin",
    r"%SystemDrive%\wamp64\bin\mariadb\mariadb*\bin", r"%SystemDrive%\laragon\bin\mysql\*\bin",
    "/usr/local/mysql/bin", "/opt/homebrew/opt/mysql*/bin", "/usr/local/opt/mysql*/bin",
]

DOSSIERS_POSTGRESQL = [
    r"%ProgramFiles%\PostgreSQL\*\bin", r"%ProgramFiles(x86)%\PostgreSQL\*\bin",
    "/usr/lib/postgresql/*/bin", "/usr/pgsql-*/bin", "/opt/homebrew/opt/postgresql@*/bin",
    "/usr/local/opt/postgresql@*/bin", "/Applications/Postgres.app/Contents/Versions/*/bin",
]

DOSSIERS_SQLSERVER = [
    r"%ProgramFiles%\SqlCmd", r"%ProgramFiles%\Microsoft SQL Server\Client SDK\ODBC\*\Tools\Binn",
    r"%ProgramFiles%\Microsoft SQL Server\*\Tools\Binn", r"%ProgramFiles(x86)%\Microsoft SQL Server\*\Tools\Binn",
    "/opt/mssql-tools18/bin", "/opt/mssql-tools/bin",
]

if os.name != "nt":  # les motifs Windows ne servent à rien ailleurs
    DOSSIERS_MYSQL = [d for d in DOSSIERS_MYSQL if d.startswith("/")]
    DOSSIERS_POSTGRESQL = [d for d in DOSSIERS_POSTGRESQL if d.startswith("/")]
    DOSSIERS_SQLSERVER = [d for d in DOSSIERS_SQLSERVER if d.startswith("/")]
else:
    DOSSIERS_MYSQL = [d for d in DOSSIERS_MYSQL if not d.startswith("/")]
    DOSSIERS_POSTGRESQL = [d for d in DOSSIERS_POSTGRESQL if not d.startswith("/")]
    DOSSIERS_SQLSERVER = [d for d in DOSSIERS_SQLSERVER if not d.startswith("/")]


def masquer(texte: str, secrets) -> str:
    """Retire les mots de passe d'un message avant de l'afficher ou de le garder."""
    for s in secrets:
        if s:
            texte = texte.replace(s, "****")
    return texte


def resumer_erreur(texte: str, longueur: int = 600) -> str:
    """Les lignes utiles d'une sortie d'erreur, sans dépasser `longueur` caractères."""
    lignes = [l.strip() for l in (texte or "").splitlines() if l.strip()]
    utiles = [l for l in lignes if not l.lower().startswith(("mysqldump: [warning]", "mysql: [warning]",
                                                              "warning: using a password"))]
    texte = " | ".join(utiles or lignes)
    return texte if len(texte) <= longueur else "…" + texte[-longueur:]
