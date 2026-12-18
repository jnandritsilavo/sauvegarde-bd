"""Un moteur par type de base : il trouve l'outil, lit la version du serveur,
liste les bases et fait la sauvegarde d'une base."""

from __future__ import annotations

import contextlib
import gzip
import ntpath
import os
import posixpath
import shutil
import tempfile
from dataclasses import dataclass, field

from . import versions as V
from .config import Connexion, Tache
from .outils import (DOSSIERS_MYSQL, DOSSIERS_POSTGRESQL, DOSSIERS_SQLSERVER, ErreurSauvegarde,
                     Lanceur, masquer, resumer_erreur, trouver, voisin)

DELAI_CONNEXION = 60  # secondes, pour les petites requêtes (version, liste des bases)
SANS_TLS = "SSL is required, but the server does not support it"


def outil_indique(chemin: str) -> str:
    """Chemin de l'outil indiqué dans la tâche, s'il existe (un nom seul est cherché dans le PATH)."""
    if os.path.isfile(chemin):
        return chemin
    if not os.path.dirname(chemin):
        trouve = shutil.which(chemin)
        if trouve:
            return trouve
    raise ErreurSauvegarde(f"outil introuvable : {chemin}. Vérifiez le chemin indiqué dans la tâche.")


@dataclass
class Infos:
    """Ce qu'on a appris en se connectant : affiché par « Tester la connexion »."""

    serveur: str = ""
    outil: str = ""
    version_outil: str = ""
    options: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class Sauvegarde:
    """Résultat d'une base : chemin final, taille, et ce qui mérite d'être signalé."""

    chemin: str
    taille: int | None = None
    notes: list[str] = field(default_factory=list)
    ignoree: str = ""  # raison si la base a été sautée (journal d'une base en mode SIMPLE…)


class Ecrivain:
    """Reçoit la sortie de mysqldump ou pg_dump : compresse si demandé et garde la fin
    du texte pour vérifier que le fichier est complet."""

    def __init__(self, chemin: str, compresser: bool):
        self.fichier = gzip.open(chemin, "wb", compresslevel=6) if compresser else open(chemin, "wb")
        self.fin = b""

    def write(self, bloc: bytes):
        self.fichier.write(bloc)
        self.fin = (self.fin + bloc)[-4096:]

    def close(self):
        self.fichier.close()


def _supprimer(chemin: str):
    with contextlib.suppress(OSError):
        os.remove(chemin)


class Moteur:
    type = ""
    extension = ".sql"

    def __init__(self, connexion: Connexion, lanceur: Lanceur | None = None):
        self.c = connexion
        self.lanceur = lanceur or Lanceur()
        self.infos: Infos | None = None

    # À fournir par chaque moteur.
    def detecter(self) -> Infos:
        raise NotImplementedError

    def lister_bases(self) -> list[str]:
        raise NotImplementedError

    def bases_systeme(self) -> set[str]:
        return set()

    def sauvegarder(self, base: str, dossier: str, nom: str, tache: Tache) -> Sauvegarde:
        raise NotImplementedError

    def extension_pour(self, tache: Tache) -> str:
        return self.extension

    # Outils communs.
    def _erreur(self, quoi: str, resultat) -> ErreurSauvegarde:
        texte = masquer(resultat.texte, [self.c.mot_de_passe])
        return ErreurSauvegarde(f"{quoi} : {resumer_erreur(texte) or f'code de sortie {resultat.code}'}")

    def _vers_fichier(self, commande, env, chemin_final, compresser, marque_fin, verifier):
        """Lance un outil qui écrit la sauvegarde sur sa sortie standard."""
        partiel = chemin_final + ".partiel"
        ecrivain = Ecrivain(partiel, compresser)
        try:
            resultat = self.lanceur.lancer(commande, env=env, sortie=ecrivain)
        except BaseException:
            ecrivain.close()
            _supprimer(partiel)
            raise
        ecrivain.close()
        if resultat.code != 0:
            _supprimer(partiel)
            raise self._erreur(f"{os.path.basename(commande[0])} a échoué", resultat)
        if verifier and marque_fin not in ecrivain.fin:
            _supprimer(partiel)
            raise ErreurSauvegarde("la sauvegarde est incomplète (pas de marque de fin) : "
                                   + (resumer_erreur(masquer(resultat.erreurs, [self.c.mot_de_passe])) or "sans message"))
        os.replace(partiel, chemin_final)
        notes = [resumer_erreur(masquer(resultat.erreurs, [self.c.mot_de_passe]), 300)] if resultat.erreurs.strip() else []
        return Sauvegarde(chemin_final, os.path.getsize(chemin_final), [n for n in notes if n])


# --- MySQL et MariaDB ------------------------------------------------------------------

class MySQL(Moteur):
    type = "mysql"

    def bases_systeme(self):
        return V.BASES_SYSTEME_MYSQL

    def extension_pour(self, tache):
        return ".sql.gz" if tache.compresser else ".sql"

    @contextlib.contextmanager
    def _fichier_options(self):
        """Utilisateur et mot de passe dans un fichier provisoire, lisible par vous seul,
        plutôt que sur la ligne de commande où d'autres programmes pourraient les voir."""
        mdp = self.c.mot_de_passe
        guillemet = '"' if '"' not in mdp else "'"
        lignes = ["[client]", f"user={self.c.utilisateur}"]
        if mdp:
            lignes.append(f"password={guillemet}{mdp.replace(chr(92), chr(92) * 2)}{guillemet}")
        fd, chemin = tempfile.mkstemp(prefix="sauvegarde-bd-", suffix=".cnf")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write("\n".join(lignes) + "\n")
            yield chemin
        finally:
            _supprimer(chemin)

    sans_ssl = False  # le serveur ne propose pas TLS

    def _connexion(self, options_fichier, skip_ssl=False):
        args = [f"--defaults-extra-file={options_fichier}", f"--host={self.c.hote}"]
        if self.c.hote not in ("localhost", "") or self.c.port:
            args += [f"--port={self.c.port_effectif()}", "--protocol=TCP"]
        if skip_ssl:
            args.append("--skip-ssl")
        return args

    def _lancer(self, fabriquer, **kw):
        """Les clients MariaDB 11.4 et plus exigent TLS par défaut : face à un serveur
        qui ne le propose pas (MariaDB 5.5…), on recommence avec --skip-ssl."""
        with self._fichier_options() as f:
            r = self.lanceur.lancer(fabriquer(f, False), **kw)
        if r.code != 0 and SANS_TLS in r.texte:
            self.sans_ssl = True
            with self._fichier_options() as f:
                r = self.lanceur.lancer(fabriquer(f, True), **kw)
        return r

    def _candidats(self):
        if self.c.outil:
            return [outil_indique(self.c.outil)]
        trouves = trouver(["mysqldump", "mariadb-dump"], DOSSIERS_MYSQL)
        if not trouves:
            raise ErreurSauvegarde("mysqldump introuvable. Installez les outils clients de MySQL (8.4 de préférence) "
                                   "ou indiquez le chemin de mysqldump.exe dans la tâche.")
        return trouves

    def _client(self, dump):
        noms = ["mariadb", "mysql"] if "mariadb" in os.path.basename(dump).lower() else ["mysql", "mariadb"]
        return voisin(dump, noms)

    def _requete(self, client, sql):
        r = self._lancer(lambda f, sans: [client, *self._connexion(f, sans), "--connect-timeout=15", "-N", "-B",
                                          "-e", sql], delai=DELAI_CONNEXION)
        if r.code != 0:
            raise self._erreur("connexion à MySQL refusée", r)
        return [l for l in r.sortie.splitlines() if l.strip()]

    def detecter(self):
        candidats = self._candidats()
        versions_outils = {}
        for chemin in candidats:
            r = self.lanceur.lancer([chemin, "--version"], delai=DELAI_CONNEXION)
            if r.code == 0:
                with contextlib.suppress(ValueError):
                    versions_outils[chemin] = V.lire_version_mysqldump(r.sortie or r.erreurs)
        if not versions_outils:
            raise ErreurSauvegarde(f"impossible de lancer {candidats[0]} --version")
        # Version du serveur, avec le premier client qui arrive à se connecter.
        derniere_erreur = None
        serveur = None
        ordre = sorted(versions_outils, key=lambda c: versions_outils[c].version, reverse=True)
        for dump in ordre:
            client = self._client(dump)
            if not client:
                continue
            try:
                serveur = V.lire_version_serveur_mysql(self._requete(client, "SELECT VERSION()")[0])
                break
            except ErreurSauvegarde as e:
                derniere_erreur = e
        if serveur is None:
            raise derniere_erreur or ErreurSauvegarde("client mysql introuvable à côté de mysqldump")
        notes_par_outil = {c: V.note_client_mysql(serveur, v) for c, v in versions_outils.items()}
        meilleur = max(notes_par_outil, key=notes_par_outil.get)
        client = versions_outils[meilleur]
        notes = V.avertissements_mysql(serveur, client)
        probleme = V.probleme_client_mysql(serveur, client)
        if probleme:
            notes.insert(0, probleme)
        self.dump, self.client_sql = meilleur, self._client(meilleur)
        self.serveur, self.version_dump = serveur, client
        self.infos = Infos(str(serveur), meilleur, str(client), V.options_mysqldump(serveur, client), notes)
        return self.infos

    def lister_bases(self):
        return self._requete(self.client_sql or self._client(self.dump), "SHOW DATABASES")

    def sauvegarder(self, base, dossier, nom, tache):
        chemin = os.path.join(dossier, nom)
        for sans in ([False, True] if not self.sans_ssl else [True]):
            with self._fichier_options() as f:
                commande = [self.dump, *self._connexion(f, sans and self.version_dump.mariadb),
                            *self.infos.options, "--databases", base]
                try:
                    return self._vers_fichier(commande, None, chemin, tache.compresser, b"-- Dump completed",
                                              tache.verifier)
                except ErreurSauvegarde as e:
                    if sans or not self.version_dump.mariadb or SANS_TLS not in str(e):
                        raise
                    self.sans_ssl = True


# --- PostgreSQL ---------------------------------------------------------------------

class PostgreSQL(Moteur):
    type = "postgresql"

    def bases_systeme(self):
        return V.BASES_SYSTEME_PG

    def extension_pour(self, tache):
        if tache.format_pg == "custom":
            return ".dump"
        return ".sql.gz" if tache.compresser else ".sql"

    def _env(self):
        env = {"PGCONNECT_TIMEOUT": "15", "PGCLIENTENCODING": "UTF8"}
        if self.c.mot_de_passe:
            env["PGPASSWORD"] = self.c.mot_de_passe
        return env

    def _connexion(self):
        return ["-h", self.c.hote, "-p", str(self.c.port_effectif()), "-U", self.c.utilisateur]

    def _outils(self):
        candidats = [outil_indique(self.c.outil)] if self.c.outil else trouver(["pg_dump"], DOSSIERS_POSTGRESQL)
        if not candidats:
            raise ErreurSauvegarde("pg_dump introuvable. Installez PostgreSQL (ou seulement ses outils clients) "
                                   "ou indiquez le chemin de pg_dump.exe dans la tâche.")
        versions_outils = {}
        for chemin in candidats:
            r = self.lanceur.lancer([chemin, "--version"], delai=DELAI_CONNEXION)
            if r.code == 0:
                with contextlib.suppress(ValueError):
                    versions_outils[chemin] = V.lire_version_pg(r.sortie)
        if not versions_outils:
            raise ErreurSauvegarde(f"impossible de lancer {candidats[0]} --version")
        return versions_outils

    def _psql(self, psql, version, sql, base=None):
        args = [psql, *self._connexion(), "-d", base or self.c.base_connexion or "postgres", "-X", "-A", "-t", "-c", sql]
        if version >= (8, 4):
            args.insert(-2, "-w")
        r = self.lanceur.lancer(args, env=self._env(), delai=DELAI_CONNEXION)
        if r.code != 0 and base is None and "postgres" in (self.c.base_connexion or "postgres") \
                and "does not exist" in r.texte:
            return self._psql(psql, version, sql, base="template1")  # très vieux serveurs sans base postgres
        if r.code != 0:
            raise self._erreur("connexion à PostgreSQL refusée", r)
        return [l.strip() for l in r.sortie.splitlines() if l.strip()]

    def detecter(self):
        outils = self._outils()
        derniere_erreur, serveur = None, None
        for chemin in sorted(outils, key=lambda c: outils[c], reverse=True):  # psql le plus récent d'abord
            psql = voisin(chemin, ["psql"])
            if not psql:
                continue
            try:
                serveur = V.lire_version_pg(") " + self._psql(psql, outils[chemin], "SHOW server_version")[0])
                self.psql, self.version_psql = psql, outils[chemin]
                break
            except ErreurSauvegarde as e:
                derniere_erreur = e
        if serveur is None:
            raise derniere_erreur or ErreurSauvegarde("psql introuvable à côté de pg_dump")
        choisi = V.choisir_pg_dump(outils, serveur)
        if choisi is None:
            raisons = "; ".join(V.pg_dump_compatible(v, serveur) for v in outils.values())
            raise ErreurSauvegarde(f"aucun pg_dump ne convient pour PostgreSQL {V.en_texte(serveur)} ({raisons}). "
                                   "Installez les outils clients de la même version que le serveur.")
        self.dump, self.version_dump, self.serveur = choisi, outils[choisi], serveur
        notes = []
        if V.majeure_pg(self.version_dump) > V.majeure_pg(serveur):
            notes.append(f"pg_dump {V.en_texte(self.version_dump)} : restaurez avec pg_restore "
                         f"{V.en_texte(V.majeure_pg(self.version_dump))} ou plus récent")
        self.infos = Infos(f"PostgreSQL {V.en_texte(serveur)}", choisi, f"pg_dump {V.en_texte(self.version_dump)}",
                           V.options_pg_dump(self.version_dump, "custom"), notes)
        return self.infos

    def lister_bases(self):
        return self._psql(self.psql, self.version_psql,
                          "SELECT datname FROM pg_database WHERE datallowconn AND NOT datistemplate ORDER BY 1")

    def sauvegarder(self, base, dossier, nom, tache):
        chemin = os.path.join(dossier, nom)
        options = V.options_pg_dump(self.version_dump, tache.format_pg)
        if tache.format_pg == "plain":
            commande = [self.dump, *self._connexion(), *options, base]
            return self._vers_fichier(commande, self._env(), chemin, tache.compresser,
                                      b"PostgreSQL database dump complete", tache.verifier)
        partiel = chemin + ".partiel"
        commande = [self.dump, *self._connexion(), *options, "--file", partiel, base]
        r = self.lanceur.lancer(commande, env=self._env())
        if r.code != 0:
            _supprimer(partiel)
            raise self._erreur("pg_dump a échoué", r)
        if tache.verifier:
            pg_restore = voisin(self.dump, ["pg_restore"])
            if pg_restore:
                v = self.lanceur.lancer([pg_restore, "--list", partiel], delai=600)
                if v.code != 0:
                    _supprimer(partiel)
                    raise self._erreur("pg_restore ne relit pas la sauvegarde", v)
        os.replace(partiel, chemin)
        notes = [resumer_erreur(masquer(r.erreurs, [self.c.mot_de_passe]), 300)] if r.erreurs.strip() else []
        return Sauvegarde(chemin, os.path.getsize(chemin), notes)

    def sauvegarder_roles(self, dossier, nom, tache):
        """Rôles et tablespaces (pg_dumpall --globals-only), qu'une sauvegarde de base ne contient pas."""
        pg_dumpall = voisin(self.dump, ["pg_dumpall"])
        if not pg_dumpall:
            raise ErreurSauvegarde("pg_dumpall introuvable à côté de pg_dump")
        commande = [pg_dumpall, *self._connexion(), "--globals-only"]
        if self.version_dump >= (8, 4):
            commande.append("--no-password")
        return self._vers_fichier(commande, self._env(), os.path.join(dossier, nom), tache.compresser,
                                  b"PostgreSQL database cluster dump complete", tache.verifier)


# --- SQL Server ------------------------------------------------------------------------

MARQUE = "SBD|"


def identifiant(nom: str) -> str:
    return "[" + nom.replace("]", "]]") + "]"


def chaine(texte: str) -> str:
    return "N'" + texte.replace("'", "''") + "'"


def joindre_serveur(dossier: str, nom: str) -> str:
    """Chemin vu par le serveur SQL Server (Windows ou Linux)."""
    windows = "\\" in dossier or (len(dossier) > 1 and dossier[1] == ":")
    return (ntpath if windows else posixpath).join(dossier, nom)


class SQLServer(Moteur):
    type = "sqlserver"

    def bases_systeme(self):
        return V.BASES_SYSTEME_SQLSERVER

    def extension_pour(self, tache):
        return ".trn" if tache.type_sauvegarde == "journal" else ".bak"

    @property
    def osql(self) -> bool:
        return os.path.basename(self.outil).lower().startswith("osql")

    def _trouver_outil(self):
        if self.c.outil:
            return outil_indique(self.c.outil)
        trouves = trouver(["sqlcmd"], DOSSIERS_SQLSERVER) or trouver(["osql"], DOSSIERS_SQLSERVER)
        if not trouves:
            raise ErreurSauvegarde("sqlcmd introuvable. Installez « sqlcmd » (outils en ligne de commande de "
                                   "SQL Server) ou indiquez son chemin dans la tâche.")
        return trouves[0]

    def _commande(self, requete):
        serveur = f"{self.c.hote},{self.c.port}" if self.c.port else self.c.hote
        args = [self.outil, "-S", serveur, "-b", "-l", "15"]
        env = {}
        if self.c.auth_windows:
            args.append("-E")
        else:
            args += ["-U", self.c.utilisateur]
            if self.osql:
                args += ["-P", self.c.mot_de_passe]  # osql ne lit pas SQLCMDPASSWORD
            else:
                env["SQLCMDPASSWORD"] = self.c.mot_de_passe
        if self.osql:
            args += ["-h-1", "-w", "4000", "-n"]
        else:
            args += ["-h", "-1", "-W", "-w", "4000", "-x"]  # -x : pas de remplacement des $(variables)
            if self.c.confiance_certificat:
                args.append("-C")
        return args + ["-Q", "SET NOCOUNT ON; " + requete], env

    def _requete(self, requete, delai=DELAI_CONNEXION):
        commande, env = self._commande(requete)
        r = self.lanceur.lancer(commande, env=env, delai=delai)
        if r.code != 0:
            raise self._erreur("SQL Server a refusé", r)
        return [l.strip()[len(MARQUE):] for l in r.sortie.splitlines() if l.strip().startswith(MARQUE)]

    def detecter(self):
        self.outil = self._trouver_outil()
        lignes = self._requete(
            f"SELECT '{MARQUE}' + CAST(SERVERPROPERTY('ProductVersion') AS varchar(32)) + '|' "
            "+ CAST(SERVERPROPERTY('Edition') AS varchar(128)) + '|' + CAST(SERVERPROPERTY('EngineEdition') AS varchar(8))")
        if not lignes:
            raise ErreurSauvegarde("SQL Server n'a pas donné sa version")
        self.serveur = V.lire_version_sqlserver(lignes[0])
        notes = []
        if self.osql:
            notes.append("osql passe le mot de passe sur la ligne de commande : préférez sqlcmd")
        self.infos = Infos(str(self.serveur), self.outil, os.path.basename(self.outil), [], notes)
        return self.infos

    def etats(self) -> dict[str, tuple[str, str]]:
        """{base: (état, mode de récupération)}. master..sysdatabases existe de 2000 à 2025."""
        lignes = self._requete(
            f"SELECT '{MARQUE}' + name + '|' + CAST(DATABASEPROPERTYEX(name, 'Status') AS varchar(30)) + '|' "
            "+ CAST(DATABASEPROPERTYEX(name, 'Recovery') AS varchar(30)) FROM master..sysdatabases "
            "WHERE name <> 'tempdb' ORDER BY name")
        etats = {}
        for ligne in lignes:
            nom, etat, recuperation = ligne.rsplit("|", 2)
            etats[nom] = (etat, recuperation)
        return etats

    def lister_bases(self):
        """Toutes les bases sauf tempdb ; une base hors ligne sera notée « ignorée »."""
        self._etats = self.etats()
        return list(self._etats)

    def sauvegarder(self, base, dossier, nom, tache):
        etat, recuperation = getattr(self, "_etats", {}).get(base, ("ONLINE", ""))
        chemin = joindre_serveur(dossier, nom)
        if etat != "ONLINE":
            return Sauvegarde(chemin, ignoree=f"base dans l'état {etat}")
        if tache.type_sauvegarde == "journal" and recuperation == "SIMPLE":
            return Sauvegarde(chemin, ignoree="mode de récupération SIMPLE : pas de journal à sauvegarder")
        if tache.type_sauvegarde == "differentielle" and base.lower() == "master":
            return Sauvegarde(chemin, ignoree="SQL Server ne fait pas de sauvegarde différentielle de master")
        clauses, notes = V.options_backup_sqlserver(self.serveur, tache.type_sauvegarde, tache.compresser,
                                                    tache.verifier, tache.copie_seule)
        quoi = "LOG" if tache.type_sauvegarde == "journal" else "DATABASE"
        libelle = chaine(f"SauvegardeBD {base}")
        self._requete(f"BACKUP {quoi} {identifiant(base)} TO DISK = {chaine(chemin)} "
                      f"WITH {', '.join(clauses)}, NAME = {libelle}", delai=None)
        if tache.verifier:
            avec = " WITH CHECKSUM" if "CHECKSUM" in clauses else ""
            try:
                self._requete(f"RESTORE VERIFYONLY FROM DISK = {chaine(chemin)}{avec}", delai=None)
            except ErreurSauvegarde as e:
                raise ErreurSauvegarde(f"la sauvegarde ne passe pas la vérification : {e}") from None
        taille = os.path.getsize(chemin) if os.path.isfile(chemin) else None
        return Sauvegarde(chemin, taille, notes)


MOTEURS = {"mysql": MySQL, "postgresql": PostgreSQL, "sqlserver": SQLServer}


def creer_moteur(connexion: Connexion, lanceur: Lanceur | None = None) -> Moteur:
    try:
        return MOTEURS[connexion.type](connexion, lanceur)
    except KeyError:
        raise ErreurSauvegarde(f"type de base inconnu : {connexion.type}") from None
