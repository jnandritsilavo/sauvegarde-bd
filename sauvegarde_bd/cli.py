"""Ligne de commande : sauvegarde-bd --help"""

from __future__ import annotations

import argparse
import getpass
import os
import shlex
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from . import __version__
from . import config as C
from .execution import ERREUR, OK, executer, lire_journal, resume, taille_lisible
from .moteurs import creer_moteur
from .outils import ErreurSauvegarde
from .planification import (FREQUENCES, JOURS, Planification, decrire, due_entre,
                            lancer_schtasks, ligne_cron, nom_windows, planifier_windows,
                            prochaine, xml_tache)

RACINE = Path(__file__).resolve().parent.parent


def _liste(texte: str | None) -> list[str]:
    return [x.strip() for x in (texte or "").split(",") if x.strip()]


def _jours(texte: str) -> list[int]:
    jours = []
    for mot in _liste(texte):
        mot = mot.lower()
        trouves = [i for i, j in enumerate(JOURS) if j.startswith(mot[:3])] if not mot.isdigit() else [int(mot) - 1]
        if not trouves or not 0 <= trouves[0] <= 6:
            raise argparse.ArgumentTypeError(f"jour inconnu : {mot}")
        jours.append(trouves[0])
    return jours


def action_planifiee(nom: str) -> str:
    """La ligne que Windows (ou cron) lance pour exécuter la tâche, sans fenêtre."""
    if os.name == "nt":
        if getattr(sys, "frozen", False):
            dossier = Path(sys.executable).parent
            exe = dossier / "SauvegardeBD.exe"
            programme = str(exe if exe.exists() else sys.executable)
            return f'"{programme}" --executer "{nom}"'
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        python = str(pythonw if pythonw.exists() else sys.executable)
        script = RACINE / "SauvegardeBD.pyw"
        if script.exists():
            return f'"{python}" "{script}" --executer "{nom}"'
        return f'"{python}" -m sauvegarde_bd --executer "{nom}"'
    script = RACINE / "sauvegarde-bd-cli.py"
    debut = f"{shlex.quote(sys.executable)} {shlex.quote(str(script))}" if script.exists() \
        else f"{shlex.quote(sys.executable)} -m sauvegarde_bd --cli"
    return f"{debut} executer {shlex.quote(nom)}"


def _charger(args):
    return C.charger(args.fichier)


def _tache(taches, nom):
    t = C.trouver_tache(taches, nom)
    if t is None:
        raise SystemExit(f"Tâche inconnue : {nom}. Les tâches : {', '.join(x.nom for x in taches) or 'aucune'}.")
    return t


# --- Commandes ----------------------------------------------------------------------

def cmd_liste(args):
    taches = _charger(args)
    if not taches:
        print("Aucune tâche. Ajoutez-en une avec « sauvegarde-bd ajouter --help » ou depuis la fenêtre.")
        return 0
    maintenant = datetime.now()
    for t in taches:
        suivante = prochaine(t.planification, maintenant) if t.active else None
        c = t.connexion
        port = f":{c.port}" if c.port else ""
        print(f"{t.nom}\n  {C.TYPES[c.type]} sur {c.hote}{port}, bases : {', '.join(t.bases) or 'toutes'}"
              f"\n  {decrire(t.planification)}{'' if t.active else ' (désactivée)'}"
              f"{', prochaine le ' + suivante.strftime('%d/%m/%Y à %H:%M') if suivante else ''}"
              f"\n  Dossier : {t.dossier}")
    return 0


def cmd_ajouter(args):
    taches = _charger(args)
    existante = C.trouver_tache(taches, args.nom)
    if existante and not args.remplacer:
        raise SystemExit(f"La tâche {args.nom} existe déjà (ajoutez --remplacer pour la remplacer).")
    mot_de_passe = args.mot_de_passe or os.environ.get("SAUVEGARDE_BD_MOT_DE_PASSE", "")
    if args.demander_mot_de_passe:
        mot_de_passe = getpass.getpass(f"Mot de passe de {args.utilisateur} : ")
    p = Planification(frequence=args.frequence, heure=args.heure, toutes_les=args.toutes_les,
                      jours=args.jours if args.jours is not None else [0, 1, 2, 3, 4], jour_mois=args.jour_mois)
    t = C.Tache(
        nom=args.nom,
        connexion=C.Connexion(type=args.type, hote=args.hote, port=args.port, utilisateur=args.utilisateur or "",
                              mot_de_passe=mot_de_passe, auth_windows=args.auth_windows,
                              confiance_certificat=args.certificat, outil=args.outil or "",
                              base_connexion=args.base_connexion),
        bases=_liste(args.bases), exclure=_liste(args.exclure), dossier=args.dossier,
        type_sauvegarde=args.type_sauvegarde, format_pg=args.format, compresser=not args.sans_compression,
        verifier=not args.sans_verification, copie_seule=args.copie_seule, roles_pg=args.roles,
        garder=args.garder, garder_jours=args.garder_jours, planification=p, active=not args.desactivee)
    erreurs = C.problemes(t)
    if erreurs:
        raise SystemExit("\n".join(erreurs))
    if existante:
        taches[taches.index(existante)] = t
    else:
        taches.append(t)
    chemin = C.enregistrer(taches, args.fichier)
    print(f"Tâche {t.nom} enregistrée dans {chemin}.")
    if t.planification.frequence != "aucune":
        print(f"{decrire(t.planification)}. Pour que Windows la lance : sauvegarde-bd planifier \"{t.nom}\"")
    return 0


def cmd_supprimer(args):
    taches = _charger(args)
    t = _tache(taches, args.nom)
    taches.remove(t)
    C.enregistrer(taches, args.fichier)
    print(f"Tâche {t.nom} supprimée (les fichiers de sauvegarde restent dans {t.dossier}).")
    if os.name == "nt":
        lancer_schtasks(["schtasks", "/Delete", "/F", "/TN", nom_windows(t.nom)])
    return 0


def cmd_tester(args):
    t = _tache(_charger(args), args.nom)
    moteur = creer_moteur(t.connexion)
    try:
        infos = moteur.detecter()
        bases = moteur.lister_bases()
    except ErreurSauvegarde as e:
        print(f"Échec : {e}", file=sys.stderr)
        return 1
    systeme = {s.lower() for s in moteur.bases_systeme()}
    print(f"Serveur : {infos.serveur}")
    print(f"Outil : {infos.version_outil} ({infos.outil})")
    if infos.options:
        print(f"Options : {' '.join(infos.options)}")
    for note in infos.notes:
        print(f"Attention : {note}")
    print("Bases : " + ", ".join(b + (" (système)" if b.lower() in systeme else "") for b in bases))
    return 0


def cmd_executer(args):
    taches = _charger(args)
    choisies = [t for t in taches if t.active] if args.toutes else [_tache(taches, n) for n in args.noms]
    if not choisies:
        print("Aucune tâche à lancer.")
        return 0
    code = 0
    for t in choisies:
        erreurs = C.problemes(t)
        if erreurs:
            print(f"{t.nom} : {' '.join(erreurs)}", file=sys.stderr)
            code = 1
            continue
        print(f"== {t.nom}")
        resultats = executer(t, rapport=None if args.silencieux else lambda texte: print("  " + texte, flush=True))
        for r in resultats:
            if r.statut == OK:
                print(f"  OK      {r.base} → {r.fichier} ({taille_lisible(r.taille)}, {r.duree} s)"
                      + (f"\n          {r.message}" if r.message else ""))
            else:
                print(f"  {r.statut.upper():7} {r.base} : {r.message}")
        print(f"  {resume(resultats)}")
        if any(r.statut == ERREUR for r in resultats):
            code = 1
    return code


def cmd_planifier(args):
    taches = _charger(args)
    choisies = [t for t in taches if t.active and t.planification.frequence != "aucune"] if args.toutes \
        else [_tache(taches, n) for n in args.noms]
    code = 0
    for t in choisies:
        action = action_planifiee(t.nom)
        try:
            if os.name != "nt":
                print(f"# {t.nom} : {decrire(t.planification)}\n{ligne_cron(t.planification, action)}")
                continue
            mot_de_passe = None
            xml_tache(t.nom, t.planification, action)  # vérifie la planification avant de demander quoi que ce soit
            if args.sans_session:
                mot_de_passe = getpass.getpass(f"Mot de passe Windows de {args.sans_session} : ")
            retour, texte = planifier_windows(t.nom, t.planification, action, args.sans_session, mot_de_passe)
        except ValueError as e:
            print(f"{t.nom} : {e}", file=sys.stderr)
            code = 1
            continue
        if retour == 0:
            print(f"{t.nom} : planifiée dans Windows ({decrire(t.planification)}).")
        else:
            print(f"{t.nom} : Windows a refusé : {texte}", file=sys.stderr)
            code = 1
    if os.name != "nt" and choisies:
        print("# Ajoutez ces lignes avec « crontab -e », ou laissez tourner « sauvegarde-bd service ».")
    return code


def cmd_deplanifier(args):
    if os.name != "nt":
        print("Retirez la ligne de cette tâche avec « crontab -e ».")
        return 0
    retour, texte = lancer_schtasks(["schtasks", "/Delete", "/F", "/TN", nom_windows(args.nom)])
    print(f"{args.nom} : retirée du Planificateur de tâches." if retour == 0 else f"{args.nom} : {texte}")
    return 0 if retour == 0 else 1


def boucle(charger, lancer, horloge=datetime.now, dormir=time.sleep, intervalle: float = 30, tours=None,
           afficher=print):
    """Lance chaque tâche active à son heure, tant que le programme tourne."""
    depuis = horloge()
    n = 0
    while tours is None or n < tours:
        dormir(intervalle)
        maintenant = horloge()
        try:
            taches = charger()
        except (OSError, ValueError) as e:
            afficher(f"{maintenant:%d/%m %H:%M} taches.json illisible : {e}")
            taches = []
        for t in taches:
            if t.active and due_entre(t.planification, depuis, maintenant):
                afficher(f"{maintenant:%d/%m %H:%M} {t.nom} : démarrage")
                afficher(f"{datetime.now():%d/%m %H:%M} {t.nom} : {resume(lancer(t))}")
        depuis = maintenant
        n += 1


def cmd_service(args):
    print("Les tâches seront lancées à leur heure tant que cette fenêtre reste ouverte (Ctrl+C pour arrêter).")
    maintenant = datetime.now()
    for t in _charger(args):
        suivante = prochaine(t.planification, maintenant) if t.active else None
        if suivante:
            print(f"  {t.nom} : prochaine le {suivante:%d/%m/%Y à %H:%M}")
    try:
        boucle(lambda: _charger(args), lambda t: executer(t), intervalle=args.intervalle)
    except KeyboardInterrupt:
        print("Arrêté.")
    return 0


def cmd_journal(args):
    for r in lire_journal(args.nombre):
        debut = r.debut.replace("T", " ")[:16]
        detail = f"{r.fichier} ({taille_lisible(r.taille)})" if r.statut == OK else r.message
        print(f"{debut}  {r.tache:<20} {r.base:<20} {r.statut:<8} {detail}")
    return 0


# --- Analyse des arguments -------------------------------------------------------------

def analyseur() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="sauvegarde-bd", description="Planifier les sauvegardes de bases MySQL, "
                                "MariaDB, PostgreSQL et SQL Server.")
    p.add_argument("--version", action="version", version=f"SauvegardeBD {__version__}")
    p.add_argument("--fichier", type=Path, help="fichier des tâches (par défaut : taches.json dans "
                   f"{C.dossier_donnees()})")
    s = p.add_subparsers(dest="commande", required=True, metavar="COMMANDE")

    s.add_parser("liste", help="afficher les tâches").set_defaults(f=cmd_liste)

    a = s.add_parser("ajouter", help="ajouter ou remplacer une tâche")
    a.set_defaults(f=cmd_ajouter)
    a.add_argument("--nom", required=True)
    a.add_argument("--type", required=True, choices=list(C.TYPES))
    a.add_argument("--hote", default="localhost", help="serveur (SQL Server : SERVEUR\\INSTANCE possible)")
    a.add_argument("--port", type=int)
    a.add_argument("--utilisateur")
    a.add_argument("--mot-de-passe", help="ou la variable SAUVEGARDE_BD_MOT_DE_PASSE, ou --demander-mot-de-passe")
    a.add_argument("--demander-mot-de-passe", action="store_true")
    a.add_argument("--auth-windows", action="store_true", help="SQL Server : authentification Windows")
    a.add_argument("--certificat", action="store_true", help="SQL Server : faire confiance au certificat du serveur")
    a.add_argument("--outil", help="chemin de mysqldump, pg_dump ou sqlcmd (sinon recherche automatique)")
    a.add_argument("--base-connexion", default="postgres", help="PostgreSQL : base pour lister les autres")
    a.add_argument("--bases", help="bases séparées par des virgules (par défaut : toutes sauf système)")
    a.add_argument("--exclure", help="bases à ne pas sauvegarder, * et ? permis")
    a.add_argument("--dossier", required=True, help="où ranger les sauvegardes (SQL Server : dossier vu par le serveur)")
    a.add_argument("--type-sauvegarde", default="complete", choices=list(C.TYPES_SAUVEGARDE))
    a.add_argument("--format", default="custom", choices=list(C.FORMATS_PG), help="PostgreSQL")
    a.add_argument("--sans-compression", action="store_true")
    a.add_argument("--sans-verification", action="store_true")
    a.add_argument("--copie-seule", action="store_true", help="SQL Server : COPY_ONLY")
    a.add_argument("--roles", action="store_true", help="PostgreSQL : sauvegarder aussi les rôles")
    a.add_argument("--garder", type=int, default=7, help="sauvegardes gardées par base (0 = toutes)")
    a.add_argument("--garder-jours", type=int, default=0, help="supprimer au-delà de N jours (0 = jamais)")
    a.add_argument("--frequence", default="quotidienne", choices=list(FREQUENCES))
    a.add_argument("--heure", default="02:00")
    a.add_argument("--toutes-les", type=int, default=6, help="horaire : toutes les N heures")
    a.add_argument("--jours", type=_jours, help="hebdomadaire : lundi,mercredi,vendredi")
    a.add_argument("--jour-mois", type=int, default=1, help="mensuelle : 1 à 31, 0 = dernier jour")
    a.add_argument("--desactivee", action="store_true")
    a.add_argument("--remplacer", action="store_true")

    for nom, aide, f in (("supprimer", "supprimer une tâche", cmd_supprimer),
                         ("tester", "tester la connexion et voir les versions", cmd_tester),
                         ("deplanifier", "retirer la tâche du Planificateur de Windows", cmd_deplanifier)):
        x = s.add_parser(nom, help=aide)
        x.add_argument("nom")
        x.set_defaults(f=f)

    e = s.add_parser("executer", help="lancer des tâches maintenant")
    e.add_argument("noms", nargs="*")
    e.add_argument("--toutes", action="store_true")
    e.add_argument("--silencieux", action="store_true")
    e.set_defaults(f=cmd_executer)

    pl = s.add_parser("planifier", help="créer la tâche dans le Planificateur de Windows (ailleurs : ligne cron)")
    pl.add_argument("noms", nargs="*")
    pl.add_argument("--toutes", action="store_true")
    pl.add_argument("--sans-session", metavar="UTILISATEUR",
                    help="lancer même session fermée, avec ce compte Windows (son mot de passe est demandé)")
    pl.set_defaults(f=cmd_planifier)

    sv = s.add_parser("service", help="lancer les tâches à leur heure tant que le programme tourne")
    sv.add_argument("--intervalle", type=float, default=30, help=argparse.SUPPRESS)
    sv.set_defaults(f=cmd_service)

    j = s.add_parser("journal", help="voir les dernières sauvegardes")
    j.add_argument("-n", "--nombre", type=int, default=30)
    j.set_defaults(f=cmd_journal)
    return p


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        for flux in (sys.stdout, sys.stderr):
            try:
                flux.reconfigure(errors="replace")
            except (AttributeError, ValueError):
                pass
    args = analyseur().parse_args(argv)
    if args.commande in ("executer", "planifier") and not args.noms and not args.toutes:
        analyseur().error("donnez un nom de tâche, ou --toutes")
    try:
        return args.f(args)
    except ErreurSauvegarde as e:
        print(f"Erreur : {e}", file=sys.stderr)
        return 1
    except subprocess.SubprocessError as e:  # pragma: no cover
        print(f"Erreur : {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
