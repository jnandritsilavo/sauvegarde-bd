"""Versions des serveurs et des outils, et ce que chaque version permet.

Rien ici ne lance de programme : on lit des textes de version et on en déduit
les options à passer à mysqldump, pg_dump ou BACKUP DATABASE. C'est ce qui
permet de sauvegarder aussi bien un vieux serveur qu'un récent.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


def extraire_version(texte: str) -> tuple[int, ...]:
    """Premier numéro de version trouvé : « 10.11.6-MariaDB » → (10, 11, 6)."""
    m = re.search(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", texte or "")
    if not m:
        raise ValueError(f"aucun numéro de version dans : {texte!r}")
    return tuple(int(x) for x in m.groups() if x is not None)


def en_texte(version: tuple[int, ...]) -> str:
    return ".".join(str(x) for x in version)


# --- MySQL et MariaDB --------------------------------------------------------

@dataclass(frozen=True)
class VersionMySQL:
    """Version d'un serveur ou d'un outil MySQL ou MariaDB."""

    version: tuple[int, ...]
    mariadb: bool = False

    def __str__(self) -> str:
        return f"{'MariaDB' if self.mariadb else 'MySQL'} {en_texte(self.version)}"

    def au_moins(self, *v: int) -> bool:
        return self.version >= v


def lire_version_serveur_mysql(texte: str) -> VersionMySQL:
    """Lit le résultat de SELECT VERSION().

    « 8.0.36 », « 5.5.62-log », « 10.11.6-MariaDB-1:10.11.6+maria~ubu2204 »,
    ou « 5.5.5-10.3.39-MariaDB » (préfixe que MariaDB 10 montre aux anciens clients).
    """
    texte = (texte or "").strip()
    mariadb = "mariadb" in texte.lower()
    if mariadb and texte.startswith("5.5.5-"):
        texte = texte[len("5.5.5-"):]
    return VersionMySQL(extraire_version(texte), mariadb)


def lire_version_mysqldump(texte: str) -> VersionMySQL:
    """Lit le résultat de « mysqldump --version » ou « mariadb-dump --version ».

    - « mysqldump  Ver 8.0.36 for Linux on x86_64 (MySQL Community Server - GPL) »
    - « mysqldump  Ver 10.13 Distrib 5.7.44, for Linux (x86_64) »
    - « mysqldump  Ver 10.19 Distrib 10.11.6-MariaDB, for debian-linux-gnu (x86_64) »
    - « mariadb-dump from 11.8.2-MariaDB, client 10.19 for debian-linux-gnu (x86_64) »
    """
    texte = (texte or "").strip()
    mariadb = "mariadb" in texte.lower()
    m = re.search(r"Distrib\s+([\d.]+)", texte) or re.search(r"\bfrom\s+([\d.]+)", texte) \
        or re.search(r"\bVer\s+([\d.]+)", texte)
    if not m:
        raise ValueError(f"version de mysqldump illisible : {texte!r}")
    return VersionMySQL(extraire_version(m.group(1)), mariadb)


# Schémas système : jamais sauvegardés avec « toutes les bases ».
BASES_SYSTEME_MYSQL = {"information_schema", "performance_schema", "sys", "mysql", "ndbinfo"}


def _sans_colonnes_generees(serveur: VersionMySQL) -> bool:
    """information_schema.COLUMNS n'a pas GENERATION_EXPRESSION : MySQL < 5.7, MariaDB < 10.2."""
    return not serveur.au_moins(10, 2) if serveur.mariadb else not serveur.au_moins(5, 7)


def probleme_client_mysql(serveur: VersionMySQL, client: VersionMySQL) -> str | None:
    """Raison pour laquelle cet outil ne marchera sans doute pas avec ce serveur, ou None.

    Constaté sur de vrais serveurs :
    - mysqldump 5.5 est refusé par MySQL 8.0 et 9.7 : il ne connaît pas
      caching_sha2_password (mysqldump 5.7.44 passe) ;
    - mariadb-dump 10.11.20 et 11.8.10 échouent sur MySQL 5.5, 5.6 et MariaDB 5.5
      (colonne GENERATION_EXPRESSION absente) ; mariadb-dump 10.6.28 passe.
    """
    if not serveur.mariadb and serveur.au_moins(8) and not client.mariadb and not client.au_moins(5, 7, 23):
        return (f"{client} ne connaît pas caching_sha2_password, utilisé par défaut par {serveur} : "
                "utilisez mysqldump 8.0 ou plus récent (ou un compte en mysql_native_password)")
    if client.mariadb and client.au_moins(10, 11) and _sans_colonnes_generees(serveur):
        return (f"{client} ne sait plus lire {serveur} : utilisez mysqldump 8.4, "
                "ou mysqldump de MariaDB 10.6 ou plus ancien")
    return None


def note_client_mysql(serveur: VersionMySQL, client: VersionMySQL) -> int:
    """Classement des outils trouvés : le plus haut est choisi (négatif = à éviter).

    - MySQL : le mysqldump le plus récent (8.4 et 9.x lisent MySQL 5.5 à 9 et MariaDB).
    - MariaDB : le mariadb-dump le plus proche du serveur sans être plus ancien, car
      les plus récents écrivent en tête une ligne (« sandbox mode ») que les clients
      mariadb antérieurs à mai 2024 refusent à la restauration.
    """
    note = -10000 if probleme_client_mysql(serveur, client) else 0
    v = client.version + (0,) * (3 - len(client.version))
    if client.mariadb == serveur.mariadb:
        note += 1000  # même famille : options et types connus
    if client.version[:2] >= serveur.version[:2]:
        note += 500   # au moins aussi récent que le serveur
        if client.mariadb and serveur.mariadb:
            return note + 400 - (v[0] * 10 + v[1])  # le plus proche
    return note + v[0] * 10 + v[1]


def options_mysqldump(serveur: VersionMySQL, client: VersionMySQL) -> list[str]:
    """Options de mysqldump adaptées au serveur et à l'outil."""
    opts = ["--single-transaction", "--quick", "--triggers", "--hex-blob"]
    if serveur.au_moins(5, 0, 13):
        opts.append("--routines")
    if serveur.au_moins(5, 1, 8):
        opts.append("--events")
    # utf8mb4 existe depuis MySQL 5.5.3 (et MariaDB 5.5).
    opts.append("--default-character-set=" + ("utf8mb4" if serveur.au_moins(5, 5, 3) else "utf8"))
    if client.au_moins(5, 1):
        opts.append("--no-tablespaces")  # évite d'exiger le droit PROCESS (MySQL 5.7.31+, 8.0.21+)
    if not client.mariadb and client.au_moins(5, 6):
        opts.append("--set-gtid-purged=OFF")  # restaurable sur un autre serveur
    if not client.mariadb and client.au_moins(8) and (serveur.mariadb or not serveur.au_moins(8)):
        opts.append("--column-statistics=0")  # sinon erreur « Unknown table COLUMN_STATISTICS »
    return opts


def avertissements_mysql(serveur: VersionMySQL, client: VersionMySQL) -> list[str]:
    notes = []
    if client.mariadb == serveur.mariadb and client.version[:2] < serveur.version[:2]:
        notes.append(f"{client} est plus ancien que le serveur {serveur} : préférez un outil au moins aussi récent")
    if client.mariadb and not serveur.mariadb and serveur.au_moins(8):
        notes.append(f"mariadb-dump avec {serveur} : préférez mysqldump 8.0 ou 8.4")
    return notes


# --- PostgreSQL ----------------------------------------------------------------

def majeure_pg(version: tuple[int, ...]) -> tuple[int, ...]:
    """Version majeure : 9.6.24 → (9, 6) ; 16.4 → (16,). Avant la 10, la majeure a deux chiffres."""
    return tuple(version[:2]) if version[0] < 10 else tuple(version[:1])


def lire_version_pg(texte: str) -> tuple[int, ...]:
    """« pg_dump (PostgreSQL) 16.4 (Ubuntu 16.4-1) », « 9.6.24 », « 18.1 (Debian 18.1-1) »."""
    m = re.search(r"\)\s*(\d[\d.]*)", texte or "")  # après « (PostgreSQL) »
    return extraire_version(m.group(1) if m else texte)


def pg_dump_compatible(outil: tuple[int, ...], serveur: tuple[int, ...]) -> str | None:
    """Raison pour laquelle ce pg_dump ne peut pas sauvegarder ce serveur, ou None.

    - pg_dump doit être au moins de la même version majeure que le serveur.
    - Depuis la version 15, pg_dump ne sait plus lire les serveurs antérieurs à 9.2.
    """
    o, s = majeure_pg(outil), majeure_pg(serveur)
    if o < s:
        return f"pg_dump {en_texte(o)} est plus ancien que le serveur PostgreSQL {en_texte(s)}"
    if s < (9, 2) and o >= (15,):
        return f"pg_dump {en_texte(o)} ne sait plus lire PostgreSQL {en_texte(s)} : utilisez pg_dump 14 ou plus ancien"
    return None


def choisir_pg_dump(outils: dict[str, tuple[int, ...]], serveur: tuple[int, ...]) -> str | None:
    """Parmi {chemin: version}, le pg_dump compatible le plus proche du serveur.

    Le plus proche plutôt que le plus récent : une sauvegarde au format custom
    faite par un pg_dump récent ne se relit pas avec un pg_restore plus ancien.
    """
    bons = [(majeure_pg(v), c) for c, v in outils.items() if pg_dump_compatible(v, serveur) is None]
    return min(bons)[1] if bons else None


def options_pg_dump(outil: tuple[int, ...], format_: str) -> list[str]:
    opts = ["--format=custom" if format_ == "custom" else "--format=plain"]
    if outil >= (8, 4):
        opts.append("--no-password")  # jamais de question : le mot de passe vient de PGPASSWORD
    return opts


BASES_SYSTEME_PG = {"template0", "template1"}


# --- SQL Server ------------------------------------------------------------------

NOMS_SQLSERVER = {
    (8, 0): "2000", (9, 0): "2005", (10, 0): "2008", (10, 50): "2008 R2", (11, 0): "2012",
    (12, 0): "2014", (13, 0): "2016", (14, 0): "2017", (15, 0): "2019", (16, 0): "2022",
    (17, 0): "2025",
}

BASES_SYSTEME_SQLSERVER = {"master", "model", "msdb", "tempdb"}


@dataclass(frozen=True)
class VersionSQLServer:
    version: tuple[int, ...]       # 16.0.4135.4 → (16, 0, 4135)
    edition: str = ""              # « Developer Edition (64-bit) », « Express Edition »…
    moteur: int = 0                # SERVERPROPERTY('EngineEdition') : 2 Standard, 3 Enterprise, 4 Express…

    @property
    def nom(self) -> str:
        cle = tuple(self.version[:2])
        nom = NOMS_SQLSERVER.get(cle) or NOMS_SQLSERVER.get((cle[0], 0))
        return f"SQL Server {nom}" if nom else f"SQL Server {en_texte(self.version)}"

    def __str__(self) -> str:
        ed = f", {self.edition}" if self.edition else ""
        return f"{self.nom} ({en_texte(self.version)}{ed})"

    @property
    def compression(self) -> bool:
        """BACKUP … WITH COMPRESSION : 2008 Enterprise, puis 2008 R2 et plus en Standard aussi.

        Jamais en Express ni en Web.
        """
        ed = self.edition.lower()
        if "express" in ed or "web" in ed or self.moteur == 4:
            return False
        if tuple(self.version[:2]) >= (10, 50):
            return self.moteur in (2, 3, 8) or "standard" in ed or "enterprise" in ed or "developer" in ed
        if tuple(self.version[:2]) >= (10, 0):
            return self.moteur == 3 or "enterprise" in ed or "developer" in ed
        return False

    @property
    def checksum(self) -> bool:  # WITH CHECKSUM et COPY_ONLY : depuis 2005
        return self.version >= (9,)


def lire_version_sqlserver(ligne: str) -> VersionSQLServer:
    """Lit « 16.0.4135.4|Developer Edition (64-bit)|3 »."""
    morceaux = [m.strip() for m in ligne.split("|")]
    version = tuple(int(x) for x in re.findall(r"\d+", morceaux[0])[:3])
    if not version:
        raise ValueError(f"version de SQL Server illisible : {ligne!r}")
    edition = morceaux[1] if len(morceaux) > 1 else ""
    try:
        moteur = int(morceaux[2]) if len(morceaux) > 2 else 0
    except ValueError:
        moteur = 0
    return VersionSQLServer(version, edition, moteur)


def options_backup_sqlserver(serveur: VersionSQLServer, type_sauvegarde: str, compresser: bool,
                             verifier: bool, copie_seule: bool) -> tuple[list[str], list[str]]:
    """Clauses WITH de BACKUP et notes sur ce qui n'a pas pu être demandé."""
    clauses, notes = ["INIT"], []
    if type_sauvegarde == "differentielle":
        clauses.append("DIFFERENTIAL")
    if copie_seule and type_sauvegarde != "differentielle":
        if serveur.checksum:
            clauses.append("COPY_ONLY")
        else:
            notes.append("COPY_ONLY n'existe pas avant SQL Server 2005")
    if verifier and serveur.checksum:
        clauses.append("CHECKSUM")
    if compresser:
        if serveur.compression:
            clauses.append("COMPRESSION")
        else:
            notes.append(f"pas de compression sur {serveur.nom} {serveur.edition}".strip())
    return clauses, notes
