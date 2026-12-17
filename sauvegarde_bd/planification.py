"""Quand lancer une tâche : calcul des prochaines dates, Planificateur de tâches
de Windows (schtasks), ligne cron, et boucle intégrée (commande « service »)."""

from __future__ import annotations

import calendar
import re
import subprocess
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

FREQUENCES = {
    "aucune": "Seulement à la main",
    "horaire": "Toutes les N heures",
    "quotidienne": "Tous les jours",
    "hebdomadaire": "Certains jours de la semaine",
    "mensuelle": "Une fois par mois",
}
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
JOURS_SCHTASKS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
INTERVALLES = (1, 2, 3, 4, 6, 8, 12)  # diviseurs de 24 : même rythme chaque jour
DOSSIER_SCHTASKS = "SauvegardeBD"


@dataclass
class Planification:
    frequence: str = "quotidienne"
    heure: str = "02:00"
    toutes_les: int = 6                 # horaire : toutes les N heures à partir de `heure`
    jours: list[int] = field(default_factory=lambda: [0, 1, 2, 3, 4])  # hebdomadaire : 0 = lundi
    jour_mois: int = 1                  # mensuelle : 1 à 31, 0 = dernier jour du mois


def lire_heure(texte: str) -> tuple[int, int]:
    m = re.fullmatch(r"\s*(\d{1,2})[:hH](\d{2})\s*", texte or "")
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ValueError(f"heure invalide : {texte!r} (exemple : 02:30)")
    return int(m.group(1)), int(m.group(2))


def probleme_planification(p: Planification) -> str | None:
    if p.frequence not in FREQUENCES:
        return f"Fréquence inconnue : {p.frequence}."
    if p.frequence == "aucune":
        return None
    try:
        lire_heure(p.heure)
    except ValueError:
        return f"Heure invalide : « {p.heure} ». Écrivez-la comme 02:30."
    if p.frequence == "horaire" and p.toutes_les not in INTERVALLES:
        return "L'intervalle doit être de 1, 2, 3, 4, 6, 8 ou 12 heures."
    if p.frequence == "hebdomadaire" and not [j for j in p.jours if 0 <= j <= 6]:
        return "Cochez au moins un jour de la semaine."
    if p.frequence == "mensuelle" and not 0 <= p.jour_mois <= 31:
        return "Le jour du mois doit être entre 1 et 31 (0 pour le dernier jour)."
    return None


def prochaine(p: Planification, apres: datetime) -> datetime | None:
    """Première exécution strictement après `apres` (heure locale), ou None."""
    if p.frequence == "aucune" or probleme_planification(p):
        return None
    h, m = lire_heure(p.heure)
    a_heure = lambda jour: datetime.combine(jour, datetime.min.time()).replace(hour=h, minute=m)  # noqa: E731
    if p.frequence == "horaire":
        t = a_heure(apres.date() - timedelta(days=1))
        pas = timedelta(hours=p.toutes_les)
        while t <= apres:
            t += pas
        return t
    if p.frequence == "quotidienne":
        t = a_heure(apres.date())
        return t if t > apres else t + timedelta(days=1)
    if p.frequence == "hebdomadaire":
        for i in range(8):
            jour = apres.date() + timedelta(days=i)
            if jour.weekday() in p.jours and a_heure(jour) > apres:
                return a_heure(jour)
        return None
    # mensuelle : un mois sans ce jour-là (31, 30, 29) est sauté, comme le fait Windows.
    annee, mois = apres.year, apres.month
    for _ in range(60):
        dernier = calendar.monthrange(annee, mois)[1]
        jour = dernier if p.jour_mois == 0 else p.jour_mois
        if jour <= dernier and a_heure(date(annee, mois, jour)) > apres:
            return a_heure(date(annee, mois, jour))
        annee, mois = (annee + 1, 1) if mois == 12 else (annee, mois + 1)
    return None


def due_entre(p: Planification, debut: datetime, fin: datetime) -> bool:
    """Vrai si une exécution tombe dans ]debut, fin]."""
    t = prochaine(p, debut)
    return t is not None and t <= fin


def decrire(p: Planification) -> str:
    if p.frequence == "aucune":
        return "À la main"
    if probleme_planification(p):
        return "Planification invalide"
    if p.frequence == "horaire":
        return (f"Toutes les {p.toutes_les} h à partir de {p.heure}" if p.toutes_les > 1
                else f"Toutes les heures à partir de {p.heure}")
    if p.frequence == "quotidienne":
        return f"Tous les jours à {p.heure}"
    if p.frequence == "hebdomadaire":
        jours = sorted(set(p.jours))
        if jours == [0, 1, 2, 3, 4]:
            texte = "Du lundi au vendredi"
        elif len(jours) == 7:
            texte = "Tous les jours"
        else:
            texte = "Le " + ", ".join(JOURS[j] for j in jours)
        return f"{texte} à {p.heure}"
    jour = "le dernier jour" if p.jour_mois == 0 else ("le 1er" if p.jour_mois == 1 else f"le {p.jour_mois}")
    return f"Chaque mois {jour} à {p.heure}"


# --- Planificateur de tâches de Windows ----------------------------------------------

def nom_windows(nom: str) -> str:
    return f"{DOSSIER_SCHTASKS}\\{nom}"


def separer_action(action: str) -> tuple[str, str]:
    """'"C:\\…\\SauvegardeBD.exe" --executer "nom"' → (programme, arguments)."""
    action = action.strip()
    if action.startswith('"'):
        fin = action.index('"', 1)
        return action[1:fin], action[fin + 1:].strip()
    programme, _, arguments = action.partition(" ")
    return programme, arguments.strip()


def _xml(texte: str) -> str:
    return (texte.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def xml_tache(nom: str, p: Planification, action: str, maintenant: datetime | None = None,
              utilisateur: str | None = None) -> str:
    """Définition XML de la tâche pour le Planificateur de tâches de Windows.

    Le XML permet des réglages que « schtasks /Create /SC … » ne donne pas :
    - lancer aussi sur batterie (sinon un portable ne sauvegarde jamais hors secteur) ;
    - rattraper une exécution manquée (ordinateur éteint à l'heure prévue) ;
    - ne pas lancer deux fois la même tâche en même temps ;
    - pas de limite de durée de 72 heures.
    """
    erreur = probleme_planification(p)
    if erreur:
        raise ValueError(erreur)
    if p.frequence == "aucune":
        raise ValueError("Cette tâche se lance seulement à la main : rien à planifier.")
    programme, arguments = separer_action(action)
    h, m = lire_heure(p.heure)
    debut = (maintenant or datetime.now()).replace(hour=h, minute=m, second=0, microsecond=0)
    debut_texte = debut.strftime("%Y-%m-%dT%H:%M:%S")
    if p.frequence in ("horaire", "quotidienne"):
        planif = "<ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>"
    elif p.frequence == "hebdomadaire":
        noms = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        jours = "".join(f"<{noms[j]} />" for j in sorted(set(p.jours)))
        planif = f"<ScheduleByWeek><DaysOfWeek>{jours}</DaysOfWeek><WeeksInterval>1</WeeksInterval></ScheduleByWeek>"
    else:
        mois = "".join(f"<{x} />" for x in ("January", "February", "March", "April", "May", "June", "July",
                                             "August", "September", "October", "November", "December"))
        jour = "<Day>Last</Day>" if p.jour_mois == 0 else f"<Day>{p.jour_mois}</Day>"
        planif = f"<ScheduleByMonth><DaysOfMonth>{jour}</DaysOfMonth><Months>{mois}</Months></ScheduleByMonth>"
    repetition = ""
    if p.frequence == "horaire" and p.toutes_les < 24:
        repetition = (f"<Repetition><Interval>PT{p.toutes_les}H</Interval><Duration>P1D</Duration>"
                      "<StopAtDurationEnd>false</StopAtDurationEnd></Repetition>")
    if utilisateur:  # session fermée : Windows garde le mot de passe donné à schtasks /RP
        principal = f"<UserId>{_xml(utilisateur)}</UserId>\n      <LogonType>Password</LogonType>"
    else:
        principal = "<LogonType>InteractiveToken</LogonType>"
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Author>SauvegardeBD</Author>
    <Description>{_xml(f"Sauvegarde « {nom} » : {decrire(p)}")}</Description>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      {repetition}<StartBoundary>{debut_texte}</StartBoundary>
      <Enabled>true</Enabled>
      {planif}
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      {principal}
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{_xml(programme)}</Command>
      <Arguments>{_xml(arguments)}</Arguments>
    </Exec>
  </Actions>
</Task>
"""


def commande_schtasks(nom: str, fichier_xml: str, utilisateur: str | None = None,
                      mot_de_passe: str | None = None) -> list[str]:
    """Arguments de schtasks.exe pour créer (ou remplacer) la tâche Windows depuis son XML.

    Sans `utilisateur`, la tâche tourne quand vous êtes connecté. Avec, elle tourne
    même session fermée (Windows garde alors le mot de passe de ce compte).
    """
    cmd = ["schtasks", "/Create", "/F", "/TN", nom_windows(nom), "/XML", fichier_xml]
    if utilisateur:
        cmd += ["/RU", utilisateur, "/RP", mot_de_passe or ""]
    return cmd


def planifier_windows(nom: str, p: Planification, action: str, utilisateur: str | None = None,
                      mot_de_passe: str | None = None, lancer=None) -> tuple[int, str]:
    """Crée la tâche dans le Planificateur de Windows. Rend (code, message de schtasks)."""
    import os
    import tempfile
    contenu = xml_tache(nom, p, action, utilisateur=utilisateur)
    fd, chemin = tempfile.mkstemp(prefix="sauvegarde-bd-", suffix=".xml")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(contenu.encode("utf-16"))
        return (lancer or lancer_schtasks)(commande_schtasks(nom, chemin, utilisateur, mot_de_passe))
    finally:
        try:
            os.remove(chemin)
        except OSError:
            pass


def lancer_schtasks(arguments: list[str]) -> tuple[int, str]:  # pragma: no cover - Windows seulement
    p = subprocess.run(arguments, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    from .outils import decoder
    return p.returncode, (decoder(p.stdout) + decoder(p.stderr)).strip()


def ligne_cron(p: Planification, action: str) -> str:
    """La même planification pour cron (Linux, macOS)."""
    if probleme_planification(p) or p.frequence == "aucune":
        raise ValueError("Cette tâche n'a pas de planification valide.")
    h, m = lire_heure(p.heure)
    if p.frequence == "horaire":
        heures = ",".join(str(x) for x in sorted({(h + i * p.toutes_les) % 24 for i in range(24 // p.toutes_les)}))
        return f"{m} {heures} * * * {action}"
    if p.frequence == "quotidienne":
        return f"{m} {h} * * * {action}"
    if p.frequence == "hebdomadaire":
        jours = ",".join(str(j) for j in sorted({(j + 1) % 7 for j in p.jours}))  # cron : 0 = dimanche
        return f"{m} {h} * * {jours} {action}"
    if p.jour_mois == 0:  # cron n'a pas de « dernier jour » : on vérifie que demain est le 1er
        return f'{m} {h} 28-31 * * [ "$(date -d tomorrow +\\%d)" = 01 ] && {action}'
    return f"{m} {h} {p.jour_mois} * * {action}"
