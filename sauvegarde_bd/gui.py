"""Fenêtre de SauvegardeBD (Tkinter, inclus avec Python)."""

from __future__ import annotations

import os
import queue
import sys
import threading
import tkinter as tk
from datetime import datetime
from tkinter import filedialog, messagebox, simpledialog, ttk

from . import __version__
from . import config as C
from .execution import ERREUR, IGNOREE, OK, executer, lire_journal, resume, taille_lisible
from .moteurs import creer_moteur
from .outils import ErreurSauvegarde
from .planification import (FREQUENCES, INTERVALLES, JOURS, Planification, decrire,
                            lancer_schtasks, ligne_cron, nom_windows, planifier_windows,
                            prochaine, xml_tache)

TYPES = list(C.TYPES.items())
FREQ = list(FREQUENCES.items())
TYPES_SAUV = list(C.TYPES_SAUVEGARDE.items())
FORMATS = list(C.FORMATS_PG.items())
JOURS_MOIS = ["dernier jour"] + [str(i) for i in range(1, 32)]


def _cle(paires, libelle, defaut=""):
    return next((k for k, v in paires if v == libelle), defaut)


def _libelle(paires, cle):
    return dict(paires).get(cle, paires[0][1])


class Application:
    def __init__(self, racine: tk.Tk, fichier=None):
        self.racine = racine
        self.fichier = fichier
        self.taches: list[C.Tache] = []
        self.courante: str | None = None  # nom de la tâche affichée dans le formulaire
        self.file: queue.Queue = queue.Queue()
        self.travail: threading.Thread | None = None
        self.lanceur = None  # remplacé dans les tests
        # Remplaçables dans les tests.
        self.confirmer = messagebox.askyesno
        self.informer = messagebox.showinfo
        self.alerter = messagebox.showerror
        self.demander_mot_de_passe = lambda titre, texte: simpledialog.askstring(titre, texte, show="•",
                                                                                 parent=racine)

        racine.title("SauvegardeBD – sauvegardes de bases de données planifiées")
        racine.geometry("1200x780")
        racine.minsize(980, 640)
        self._variables()
        self._construire()
        self.charger()
        self.racine.after(150, self._suivre)

    # --- Variables -------------------------------------------------------------
    def _variables(self):
        v = self.v = {}
        for nom in ("nom", "hote", "port", "utilisateur", "mot_de_passe", "outil", "base_connexion", "bases",
                    "exclure", "dossier", "heure"):
            v[nom] = tk.StringVar()
        v["type"] = tk.StringVar(value=TYPES[0][1])
        v["toutes"] = tk.BooleanVar(value=True)
        for nom in ("auth_windows", "confiance_certificat", "copie_seule", "roles_pg", "sans_session"):
            v[nom] = tk.BooleanVar(value=False)
        for nom in ("compresser", "verifier", "active"):
            v[nom] = tk.BooleanVar(value=True)
        v["type_sauvegarde"] = tk.StringVar(value=TYPES_SAUV[0][1])
        v["format_pg"] = tk.StringVar(value=FORMATS[0][1])
        v["frequence"] = tk.StringVar(value=FREQUENCES["quotidienne"])
        v["toutes_les"] = tk.StringVar(value="6")
        v["jour_mois"] = tk.StringVar(value="1")
        v["garder"] = tk.StringVar(value="7")
        v["garder_jours"] = tk.StringVar(value="0")
        self.jours = [tk.BooleanVar(value=i < 5) for i in range(7)]
        for nom in ("type", "frequence", "heure", "toutes_les", "jour_mois"):
            v[nom].trace_add("write", lambda *_: self._adapter())
        for j in self.jours:
            j.trace_add("write", lambda *_: self._adapter())

    # --- Construction ------------------------------------------------------------
    def _construire(self):
        haut = ttk.PanedWindow(self.racine, orient="horizontal")
        haut.pack(fill="both", expand=True, padx=8, pady=(8, 4))

        # Liste des tâches.
        gauche = ttk.Frame(haut)
        haut.add(gauche, weight=2)
        ttk.Label(gauche, text="Tâches", font=("TkDefaultFont", 11, "bold")).pack(anchor="w")
        colonnes = ("type", "planif", "prochaine")
        self.liste = ttk.Treeview(gauche, columns=colonnes, show="tree headings", selectmode="browse", height=12)
        self.liste.heading("#0", text="Nom")
        self.liste.column("#0", width=150)
        for col, titre, larg in (("type", "Base", 110), ("planif", "Quand", 170), ("prochaine", "Prochaine", 120)):
            self.liste.heading(col, text=titre)
            self.liste.column(col, width=larg)
        self.liste.pack(fill="both", expand=True, pady=4)
        self.liste.bind("<<TreeviewSelect>>", lambda _e: self._choisir())
        boutons = ttk.Frame(gauche)
        boutons.pack(fill="x")
        ttk.Button(boutons, text="Nouvelle tâche", command=self.nouvelle).pack(side="left")
        ttk.Button(boutons, text="Dupliquer", command=self.dupliquer).pack(side="left", padx=4)
        ttk.Button(boutons, text="Supprimer", command=self.supprimer).pack(side="left")

        # Formulaire.
        droite = ttk.Frame(haut)
        haut.add(droite, weight=3)
        self.onglets = ttk.Notebook(droite)
        self.onglets.pack(fill="both", expand=True)
        self._onglet_connexion()
        self._onglet_fichiers()
        self._onglet_planification()
        actions = ttk.Frame(droite)
        actions.pack(fill="x", pady=(6, 0))
        self.bouton_enregistrer = ttk.Button(actions, text="Enregistrer", command=self.enregistrer)
        self.bouton_enregistrer.pack(side="left")
        self.bouton_lancer = ttk.Button(actions, text="Sauvegarder maintenant", command=self.lancer)
        self.bouton_lancer.pack(side="left", padx=6)
        self.progression = ttk.Progressbar(actions, mode="indeterminate", length=140)
        self.progression.pack(side="left", padx=6)

        # Journal.
        bas = ttk.Frame(self.racine)
        bas.pack(fill="both", expand=False, padx=8, pady=(4, 0))
        ligne = ttk.Frame(bas)
        ligne.pack(fill="x")
        ttk.Label(ligne, text="Dernières sauvegardes", font=("TkDefaultFont", 11, "bold")).pack(side="left")
        ttk.Button(ligne, text="Ouvrir le dossier", command=self.ouvrir_dossier).pack(side="right")
        ttk.Button(ligne, text="Actualiser", command=self.rafraichir_journal).pack(side="right", padx=4)
        cols = ("date", "tache", "base", "resultat", "detail")
        self.journal = ttk.Treeview(bas, columns=cols, show="headings", height=8)
        for col, titre, larg in (("date", "Date", 130), ("tache", "Tâche", 140), ("base", "Base", 130),
                                 ("resultat", "Résultat", 80), ("detail", "Fichier ou message", 640)):
            self.journal.heading(col, text=titre)
            self.journal.column(col, width=larg, stretch=col == "detail")
        self.journal.tag_configure(ERREUR, foreground="#b00020")
        self.journal.tag_configure(IGNOREE, foreground="#8a6d00")
        self.journal.pack(fill="both", expand=True, pady=4)
        self.etat = ttk.Label(self.racine, text="", anchor="w", relief="sunken", padding=(6, 2))
        self.etat.pack(fill="x", side="bottom")

    def _grille(self, parent):
        f = ttk.Frame(parent, padding=10)
        f.columnconfigure(1, weight=1)
        return f

    def _ligne(self, f, rang, texte, widget, aide=""):
        ttk.Label(f, text=texte).grid(row=rang, column=0, sticky="w", pady=3, padx=(0, 8))
        widget.grid(row=rang, column=1, sticky="ew", pady=3)
        if aide:
            ttk.Label(f, text=aide, foreground="#666").grid(row=rang, column=2, sticky="w", padx=(8, 0))
        return widget

    def _onglet_connexion(self):
        f = self._grille(self.onglets)
        self.onglets.add(f, text="Connexion")
        v = self.v
        self._ligne(f, 0, "Nom de la tâche", ttk.Entry(f, textvariable=v["nom"]))
        self._ligne(f, 1, "Type de base", ttk.Combobox(f, textvariable=v["type"], state="readonly",
                                                       values=[l for _k, l in TYPES]))
        self._ligne(f, 2, "Serveur", ttk.Entry(f, textvariable=v["hote"]), "localhost, IP, ou SERVEUR\\INSTANCE")
        self.aide_port = ttk.Label(f, foreground="#666")
        self._ligne(f, 3, "Port", ttk.Entry(f, textvariable=v["port"], width=8))
        self.aide_port.grid(row=3, column=2, sticky="w", padx=(8, 0))
        self.case_windows = ttk.Checkbutton(f, text="Authentification Windows (sans mot de passe)",
                                            variable=v["auth_windows"], command=self._adapter)
        self.case_windows.grid(row=4, column=1, sticky="w")
        self.champ_utilisateur = self._ligne(f, 5, "Utilisateur", ttk.Entry(f, textvariable=v["utilisateur"]))
        self.champ_mdp = self._ligne(f, 6, "Mot de passe", ttk.Entry(f, textvariable=v["mot_de_passe"], show="•"),
                                     "chiffré pour votre compte Windows")
        self.case_certificat = ttk.Checkbutton(f, text="Faire confiance au certificat du serveur (sqlcmd -C)",
                                               variable=v["confiance_certificat"])
        self.case_certificat.grid(row=7, column=1, sticky="w")
        self.champ_base_connexion = self._ligne(f, 8, "Base de connexion",
                                                ttk.Entry(f, textvariable=v["base_connexion"]),
                                                "pour lister les bases (postgres)")
        outil = ttk.Frame(f)
        outil.columnconfigure(0, weight=1)
        ttk.Entry(outil, textvariable=v["outil"]).grid(row=0, column=0, sticky="ew")
        ttk.Button(outil, text="Parcourir…", command=self._choisir_outil).grid(row=0, column=1, padx=(4, 0))
        self._ligne(f, 9, "Outil de sauvegarde", outil)
        self.aide_outil = ttk.Label(f, foreground="#666", wraplength=520, justify="left")
        self.aide_outil.grid(row=10, column=1, columnspan=2, sticky="w")
        ttk.Button(f, text="Tester la connexion", command=self.tester).grid(row=11, column=1, sticky="w", pady=(10, 4))
        self.resultat_test = tk.Text(f, height=8, wrap="word", relief="flat", background=self.racine.cget("background"))
        self.resultat_test.grid(row=12, column=0, columnspan=3, sticky="nsew")
        self.resultat_test.configure(state="disabled")
        f.rowconfigure(12, weight=1)

    def _onglet_fichiers(self):
        f = self._grille(self.onglets)
        self.onglets.add(f, text="Bases et fichiers")
        v = self.v
        ttk.Radiobutton(f, text="Toutes les bases (sauf bases système)", variable=v["toutes"], value=True,
                        command=self._adapter).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Radiobutton(f, text="Seulement ces bases :", variable=v["toutes"], value=False,
                        command=self._adapter).grid(row=1, column=0, sticky="w")
        bases = ttk.Frame(f)
        bases.columnconfigure(0, weight=1)
        self.champ_bases = ttk.Entry(bases, textvariable=v["bases"])
        self.champ_bases.grid(row=0, column=0, sticky="ew")
        ttk.Button(bases, text="Choisir…", command=self.choisir_bases).grid(row=0, column=1, padx=(4, 0))
        bases.grid(row=1, column=1, sticky="ew", pady=3)
        self._ligne(f, 2, "Ne pas sauvegarder", ttk.Entry(f, textvariable=v["exclure"]), "ex. : test_*, demo")
        dossier = ttk.Frame(f)
        dossier.columnconfigure(0, weight=1)
        ttk.Entry(dossier, textvariable=v["dossier"]).grid(row=0, column=0, sticky="ew")
        ttk.Button(dossier, text="Parcourir…", command=self._choisir_dossier).grid(row=0, column=1, padx=(4, 0))
        self._ligne(f, 3, "Dossier des sauvegardes", dossier)
        self.aide_dossier = ttk.Label(f, foreground="#666", wraplength=520, justify="left")
        self.aide_dossier.grid(row=4, column=1, columnspan=2, sticky="w")
        self.choix_type = self._ligne(f, 5, "Type de sauvegarde", ttk.Combobox(
            f, textvariable=v["type_sauvegarde"], state="readonly", values=[l for _k, l in TYPES_SAUV]))
        self.choix_format = self._ligne(f, 6, "Format", ttk.Combobox(
            f, textvariable=v["format_pg"], state="readonly", values=[l for _k, l in FORMATS]))
        cases = ttk.Frame(f)
        cases.grid(row=7, column=1, sticky="w", pady=(6, 0))
        self.case_compresser = ttk.Checkbutton(cases, text="Compresser", variable=v["compresser"])
        self.case_compresser.pack(anchor="w")
        ttk.Checkbutton(cases, text="Vérifier chaque sauvegarde", variable=v["verifier"]).pack(anchor="w")
        self.case_copie = ttk.Checkbutton(cases, text="Copie seule (COPY_ONLY : ne change pas la chaîne des "
                                          "sauvegardes différentielles)", variable=v["copie_seule"])
        self.case_copie.pack(anchor="w")
        self.case_roles = ttk.Checkbutton(cases, text="Sauvegarder aussi les rôles et tablespaces (pg_dumpall)",
                                          variable=v["roles_pg"])
        self.case_roles.pack(anchor="w")

    def _onglet_planification(self):
        f = self._grille(self.onglets)
        self.onglets.add(f, text="Planification")
        v = self.v
        self._ligne(f, 0, "Fréquence", ttk.Combobox(f, textvariable=v["frequence"], state="readonly",
                                                    values=[l for _k, l in FREQ]))
        self._ligne(f, 1, "Heure", ttk.Entry(f, textvariable=v["heure"], width=8), "HH:MM")
        self.choix_intervalle = self._ligne(f, 2, "Toutes les (heures)", ttk.Combobox(
            f, textvariable=v["toutes_les"], state="readonly", values=[str(i) for i in INTERVALLES], width=6))
        jours = ttk.Frame(f)
        self.cases_jours = []
        for i, nom in enumerate(JOURS):
            c = ttk.Checkbutton(jours, text=nom[:3], variable=self.jours[i])
            c.pack(side="left")
            self.cases_jours.append(c)
        self._ligne(f, 3, "Jours", jours)
        self.choix_jour_mois = self._ligne(f, 4, "Jour du mois", ttk.Combobox(
            f, textvariable=v["jour_mois"], state="readonly", values=JOURS_MOIS, width=12),
            "un mois sans ce jour est sauté")
        ttk.Checkbutton(f, text="Tâche active", variable=v["active"]).grid(row=5, column=1, sticky="w", pady=4)
        self.texte_prochaine = ttk.Label(f, font=("TkDefaultFont", 10, "bold"))
        self.texte_prochaine.grid(row=6, column=0, columnspan=3, sticky="w", pady=(6, 10))

        ttk.Separator(f).grid(row=7, column=0, columnspan=3, sticky="ew", pady=6)
        ttk.Label(f, text="Garder", font=("TkDefaultFont", 10, "bold")).grid(row=8, column=0, sticky="w")
        self._ligne(f, 9, "Sauvegardes par base", ttk.Spinbox(f, from_=0, to=999, textvariable=v["garder"], width=6),
                    "0 = toutes")
        self._ligne(f, 10, "Supprimer après (jours)", ttk.Spinbox(f, from_=0, to=3650, textvariable=v["garder_jours"],
                                                                  width=6), "0 = jamais")
        ttk.Label(f, text="Avec les deux réglages, les dernières sauvegardes restent même anciennes. Seuls les "
                  "fichiers créés par SauvegardeBD sont supprimés.", foreground="#666", wraplength=560,
                  justify="left").grid(row=11, column=0, columnspan=3, sticky="w")

        ttk.Separator(f).grid(row=12, column=0, columnspan=3, sticky="ew", pady=8)
        windows = ttk.Frame(f)
        windows.grid(row=13, column=0, columnspan=3, sticky="w")
        texte = "Planifier dans Windows" if os.name == "nt" else "Afficher la ligne cron"
        ttk.Button(windows, text=texte, command=self.planifier).pack(side="left")
        if os.name == "nt":
            ttk.Button(windows, text="Retirer de Windows", command=self.deplanifier).pack(side="left", padx=4)
            ttk.Checkbutton(f, text="Lancer même si ma session Windows est fermée (votre mot de passe Windows "
                            "sera demandé)", variable=v["sans_session"]).grid(row=14, column=0, columnspan=3,
                                                                                sticky="w", pady=4)
        ttk.Label(f, text="Windows lance la tâche à l'heure prévue, même si cette fenêtre est fermée. "
                  "Pensez à cliquer de nouveau après avoir changé l'heure ou la fréquence.",
                  foreground="#666", wraplength=560, justify="left").grid(row=15, column=0, columnspan=3, sticky="w")

    # --- Formulaire <-> tâche ------------------------------------------------------
    def type_choisi(self) -> str:
        return _cle(TYPES, self.v["type"].get(), "mysql")

    def lire_formulaire(self) -> C.Tache:
        v = self.v
        port = v["port"].get().strip()
        jm = v["jour_mois"].get()

        def entier(nom, defaut=0):
            try:
                return int(str(v[nom].get()).strip())
            except ValueError:
                return defaut

        return C.Tache(
            nom=v["nom"].get().strip(),
            connexion=C.Connexion(
                type=self.type_choisi(), hote=v["hote"].get().strip(), port=int(port) if port.isdigit() else None,
                utilisateur=v["utilisateur"].get().strip(), mot_de_passe=v["mot_de_passe"].get(),
                auth_windows=v["auth_windows"].get(), confiance_certificat=v["confiance_certificat"].get(),
                outil=v["outil"].get().strip(), base_connexion=v["base_connexion"].get().strip() or "postgres"),
            bases=[] if v["toutes"].get() else [b.strip() for b in v["bases"].get().split(",") if b.strip()],
            exclure=[b.strip() for b in v["exclure"].get().split(",") if b.strip()],
            dossier=v["dossier"].get().strip(),
            type_sauvegarde=_cle(TYPES_SAUV, v["type_sauvegarde"].get(), "complete"),
            format_pg=_cle(FORMATS, v["format_pg"].get(), "custom"),
            compresser=v["compresser"].get(), verifier=v["verifier"].get(), copie_seule=v["copie_seule"].get(),
            roles_pg=v["roles_pg"].get(), garder=entier("garder", 7), garder_jours=entier("garder_jours", 0),
            planification=Planification(
                frequence=_cle(FREQ, v["frequence"].get(), "quotidienne"), heure=v["heure"].get().strip(),
                toutes_les=entier("toutes_les", 6), jours=[i for i, j in enumerate(self.jours) if j.get()],
                jour_mois=0 if jm == "dernier jour" else int(jm or 1)),
            active=v["active"].get())

    def remplir(self, t: C.Tache):
        v, c, p = self.v, t.connexion, t.planification
        v["nom"].set(t.nom)
        v["type"].set(_libelle(TYPES, c.type))
        v["hote"].set(c.hote)
        v["port"].set(str(c.port) if c.port else "")
        v["utilisateur"].set(c.utilisateur)
        v["mot_de_passe"].set(c.mot_de_passe)
        v["auth_windows"].set(c.auth_windows)
        v["confiance_certificat"].set(c.confiance_certificat)
        v["outil"].set(c.outil)
        v["base_connexion"].set(c.base_connexion)
        v["toutes"].set(not t.bases)
        v["bases"].set(", ".join(t.bases))
        v["exclure"].set(", ".join(t.exclure))
        v["dossier"].set(t.dossier)
        v["type_sauvegarde"].set(_libelle(TYPES_SAUV, t.type_sauvegarde))
        v["format_pg"].set(_libelle(FORMATS, t.format_pg))
        for nom in ("compresser", "verifier", "copie_seule", "roles_pg", "active"):
            v[nom].set(getattr(t, nom))
        v["garder"].set(str(t.garder))
        v["garder_jours"].set(str(t.garder_jours))
        v["frequence"].set(_libelle(FREQ, p.frequence))
        v["heure"].set(p.heure)
        v["toutes_les"].set(str(p.toutes_les))
        v["jour_mois"].set("dernier jour" if p.jour_mois == 0 else str(p.jour_mois))
        for i, j in enumerate(self.jours):
            j.set(i in p.jours)
        self._ecrire_test("")
        self._adapter()

    def _adapter(self):
        """Montre seulement les réglages qui ont un sens pour ce type de base."""
        if not hasattr(self, "aide_port"):
            return
        t = self.type_choisi()
        sql, pg = t == "sqlserver", t == "postgresql"
        windows = sql and self.v["auth_windows"].get()

        def etat(widget, actif):
            widget.state(["!disabled"] if actif else ["disabled"])

        etat(self.case_windows, sql)
        etat(self.case_certificat, sql)
        etat(self.case_copie, sql)
        etat(self.choix_type, sql)
        etat(self.champ_utilisateur, not windows)
        etat(self.champ_mdp, not windows)
        etat(self.champ_base_connexion, pg)
        etat(self.choix_format, pg)
        etat(self.case_roles, pg)
        etat(self.champ_bases, not self.v["toutes"].get())
        format_custom = pg and _cle(FORMATS, self.v["format_pg"].get(), "custom") == "custom"
        etat(self.case_compresser, not format_custom)
        self.aide_port.configure(text={"mysql": "vide = 3306", "postgresql": "vide = 5432",
                                       "sqlserver": "vide = 1433 ou instance nommée"}[t])
        self.aide_outil.configure(text={
            "mysql": "Vide : SauvegardeBD cherche mysqldump (MySQL, MariaDB, XAMPP, WAMP, Laragon) et choisit "
                     "le mieux adapté au serveur. MySQL 8.4 sait sauvegarder de MySQL 5.5 à 9 et MariaDB.",
            "postgresql": "Vide : SauvegardeBD cherche pg_dump dans C:\\Program Files\\PostgreSQL\\*\\bin et prend "
                          "la version la plus proche du serveur, sans être plus ancienne.",
            "sqlserver": "Vide : SauvegardeBD cherche sqlcmd (ou osql pour SQL Server 2000)."}[t])
        self.aide_dossier.configure(text="SQL Server écrit lui-même le fichier : indiquez un dossier du serveur "
                                    "où son compte de service peut écrire (ex. D:\\Sauvegardes ou \\\\NAS\\sql)."
                                    if sql else "")
        freq = _cle(FREQ, self.v["frequence"].get(), "quotidienne")
        etat(self.choix_intervalle, freq == "horaire")
        for c in self.cases_jours:
            etat(c, freq == "hebdomadaire")
        etat(self.choix_jour_mois, freq == "mensuelle")
        try:
            p = self.lire_formulaire().planification
            suivante = prochaine(p, datetime.now())
            texte = decrire(p) + (f" : prochaine le {suivante:%d/%m/%Y à %H:%M}" if suivante else "")
        except (ValueError, TypeError):
            texte = "Planification incomplète"
        self.texte_prochaine.configure(text=texte)

    # --- Liste des tâches ------------------------------------------------------------
    def charger(self):
        try:
            self.taches = C.charger(self.fichier)
        except (OSError, ValueError) as e:
            self.alerter("SauvegardeBD", f"Impossible de lire les tâches : {e}")
            self.taches = []
        self.rafraichir_liste()
        if self.taches:
            self.selectionner(self.taches[0].nom)
        else:
            self.nouvelle()
        self.rafraichir_journal()

    def rafraichir_liste(self):
        self.liste.delete(*self.liste.get_children())
        maintenant = datetime.now()
        for t in self.taches:
            suivante = prochaine(t.planification, maintenant) if t.active else None
            self.liste.insert("", "end", iid=t.nom, text=t.nom, values=(
                C.TYPES[t.connexion.type], decrire(t.planification) if t.active else "désactivée",
                f"{suivante:%d/%m %H:%M}" if suivante else "—"))

    def selectionner(self, nom: str):
        t = C.trouver_tache(self.taches, nom)
        if t is None:
            return
        self.courante = t.nom
        self.remplir(t)
        if self.liste.selection() != (t.nom,):
            self.liste.selection_set(t.nom)

    def _choisir(self):
        sel = self.liste.selection()
        if sel and sel[0] != self.courante:
            self.selectionner(sel[0])

    def nouvelle(self):
        self.courante = None
        self.liste.selection_remove(*self.liste.selection())
        t = C.Tache(nom=self._nom_libre("Nouvelle sauvegarde"))
        t.connexion.hote = "localhost"
        self.remplir(t)
        self.onglets.select(0)

    def dupliquer(self):
        t = self.lire_formulaire()
        t.nom = self._nom_libre(f"{t.nom} (copie)" if t.nom else "Copie")
        self.courante = None
        self.liste.selection_remove(*self.liste.selection())
        self.remplir(t)

    def _nom_libre(self, base):
        nom, i = base, 2
        while C.trouver_tache(self.taches, nom):
            nom, i = f"{base} {i}", i + 1
        return nom

    def enregistrer(self) -> bool:
        t = self.lire_formulaire()
        erreurs = C.problemes(t)
        autre = C.trouver_tache(self.taches, t.nom)
        if autre and autre.nom != self.courante:
            erreurs.append(f"Une autre tâche s'appelle déjà « {t.nom} ».")
        if erreurs:
            self.alerter("Tâche incomplète", "\n".join(erreurs))
            return False
        ancienne = C.trouver_tache(self.taches, self.courante) if self.courante else None
        if ancienne:
            self.taches[self.taches.index(ancienne)] = t
        else:
            self.taches.append(t)
        try:
            C.enregistrer(self.taches, self.fichier)
        except OSError as e:
            self.alerter("SauvegardeBD", f"Impossible d'enregistrer : {e}")
            return False
        if ancienne and ancienne.nom != t.nom and os.name == "nt":  # pragma: no cover - Windows
            lancer_schtasks(["schtasks", "/Delete", "/F", "/TN", nom_windows(ancienne.nom)])
        self.courante = t.nom
        self.rafraichir_liste()
        self.liste.selection_set(t.nom)
        self.etat.configure(text=f"Tâche « {t.nom} » enregistrée.")
        return True

    def supprimer(self):
        t = C.trouver_tache(self.taches, self.courante) if self.courante else None
        if t is None:
            self.nouvelle()
            return
        if not self.confirmer("Supprimer la tâche", f"Supprimer la tâche « {t.nom} » ?\n\nLes fichiers déjà "
                              f"sauvegardés restent dans {t.dossier}."):
            return
        self.taches.remove(t)
        C.enregistrer(self.taches, self.fichier)
        if os.name == "nt":  # pragma: no cover - Windows
            lancer_schtasks(["schtasks", "/Delete", "/F", "/TN", nom_windows(t.nom)])
        self.rafraichir_liste()
        if self.taches:
            self.selectionner(self.taches[0].nom)
        else:
            self.nouvelle()

    # --- Actions longues dans un fil séparé --------------------------------------------
    def _occupe(self) -> bool:
        if self.travail and self.travail.is_alive():
            self.informer("SauvegardeBD", "Une opération est déjà en cours, attendez qu'elle se termine.")
            return True
        return False

    def _en_fond(self, fonction, fin, synchrone=False):
        def tourner():
            try:
                self.file.put(("fin", fin, fonction()))
            except Exception as e:  # noqa: BLE001 - on affiche toute erreur à l'utilisateur
                self.file.put(("fin", fin, e))
        if synchrone:
            tourner()
            self._suivre(une_fois=True)
            return
        self.progression.start(12)
        self.travail = threading.Thread(target=tourner, daemon=True)
        self.travail.start()

    def _suivre(self, une_fois=False):
        try:
            while True:
                genre, *reste = self.file.get_nowait()
                if genre == "etat":
                    self.etat.configure(text=reste[0])
                else:
                    fin, resultat = reste
                    self.progression.stop()
                    fin(resultat)
        except queue.Empty:
            pass
        if not une_fois:
            self.racine.after(150, self._suivre)

    def _ecrire_test(self, texte):
        self.resultat_test.configure(state="normal")
        self.resultat_test.delete("1.0", "end")
        self.resultat_test.insert("1.0", texte)
        self.resultat_test.configure(state="disabled")

    def tester(self, synchrone=False):
        if self._occupe():
            return
        t = self.lire_formulaire()
        self._ecrire_test("Connexion en cours…")

        def faire():
            moteur = creer_moteur(t.connexion, self.lanceur)
            infos = moteur.detecter()
            return moteur, infos, moteur.lister_bases()

        def fin(r):
            if isinstance(r, Exception):
                self._ecrire_test(f"Échec : {r}")
                return
            moteur, infos, bases = r
            systeme = {s.lower() for s in moteur.bases_systeme()}
            self.bases_serveur = [b for b in bases if b.lower() not in systeme]
            lignes = [f"Serveur : {infos.serveur}", f"Outil : {infos.version_outil}  ({infos.outil})"]
            if infos.options:
                lignes.append("Options : " + " ".join(infos.options))
            lignes += [f"Attention : {n}" for n in infos.notes]
            lignes.append("Bases : " + (", ".join(self.bases_serveur) or "aucune base hors système"))
            self._ecrire_test("\n".join(lignes))
        self._en_fond(faire, fin, synchrone)

    def choisir_bases(self):
        bases = getattr(self, "bases_serveur", None)
        if not bases:
            self.informer("Choisir les bases", "Cliquez d'abord sur « Tester la connexion » (onglet Connexion) "
                          "pour lire la liste des bases du serveur.")
            return
        fenetre = tk.Toplevel(self.racine)
        fenetre.title("Choisir les bases")
        fenetre.transient(self.racine)
        liste = tk.Listbox(fenetre, selectmode="multiple", height=min(20, max(6, len(bases))), width=40)
        for b in bases:
            liste.insert("end", b)
        deja = {b.strip() for b in self.v["bases"].get().split(",")}
        for i, b in enumerate(bases):
            if b in deja:
                liste.selection_set(i)
        liste.pack(fill="both", expand=True, padx=8, pady=8)

        def valider():
            choix = [bases[i] for i in liste.curselection()]
            self.v["bases"].set(", ".join(choix))
            self.v["toutes"].set(not choix)
            self._adapter()
            fenetre.destroy()
        ttk.Button(fenetre, text="Valider", command=valider).pack(pady=(0, 8))

    def lancer(self, synchrone=False):
        if self._occupe():
            return
        t = self.lire_formulaire()
        erreurs = C.problemes(t)
        if erreurs:
            self.alerter("Tâche incomplète", "\n".join(erreurs))
            return
        self.etat.configure(text=f"Sauvegarde de « {t.nom} » en cours…")
        rapport = lambda texte: self.file.put(("etat", f"{t.nom} : {texte}"))  # noqa: E731

        def fin(resultats):
            if isinstance(resultats, Exception):
                self.alerter("SauvegardeBD", str(resultats))
                return
            self.rafraichir_journal()
            texte = f"« {t.nom} » : {resume(resultats)}."
            self.etat.configure(text=texte)
            erreurs = [r for r in resultats if r.statut == ERREUR]
            if erreurs:
                self.alerter("Sauvegarde", texte + "\n\n" + "\n".join(f"{r.base} : {r.message}" for r in erreurs[:5]))
        self._en_fond(lambda: executer(t, self.lanceur, rapport=rapport), fin, synchrone)

    # --- Planificateur de Windows ---------------------------------------------------------
    def planifier(self):
        t = C.trouver_tache(self.taches, self.courante) if self.courante else None
        if t is None or t != self.lire_formulaire():
            if not self.enregistrer():
                return
            t = C.trouver_tache(self.taches, self.courante)
        from .cli import action_planifiee
        action = action_planifiee(t.nom)
        try:
            if os.name != "nt":
                self.informer("Ligne cron", "Ajoutez cette ligne avec « crontab -e » :\n\n"
                              + ligne_cron(t.planification, action))
                return
            xml_tache(t.nom, t.planification, action)  # pragma: no cover - Windows
            utilisateur = mot_de_passe = None  # pragma: no cover - Windows
            if self.v["sans_session"].get():  # pragma: no cover - Windows
                utilisateur = os.environ.get("USERDOMAIN", "") + "\\" + os.environ.get("USERNAME", "")
                mot_de_passe = self.demander_mot_de_passe("Mot de passe Windows", "Mot de passe Windows de "
                                                          f"{utilisateur}, pour lancer la tâche session fermée :")
                if not mot_de_passe:
                    return
            code, texte = planifier_windows(t.nom, t.planification, action, utilisateur, mot_de_passe)
        except ValueError as e:
            self.alerter("Planifier", str(e))
            return
        if code == 0:  # pragma: no cover - Windows
            self.informer("Planifier", f"« {t.nom} » est planifiée dans Windows : {decrire(t.planification)}.\n\n"
                          "Vous la retrouvez dans le Planificateur de tâches, dossier SauvegardeBD.")
        else:  # pragma: no cover - Windows
            self.alerter("Planifier", f"Windows a refusé : {texte}")

    def deplanifier(self):  # pragma: no cover - Windows
        if not self.courante:
            return
        code, texte = lancer_schtasks(["schtasks", "/Delete", "/F", "/TN", nom_windows(self.courante)])
        if code == 0:
            self.informer("Retirer", f"« {self.courante} » n'est plus planifiée dans Windows.")
        else:
            self.alerter("Retirer", texte)

    # --- Journal et fichiers -------------------------------------------------------------
    def rafraichir_journal(self):
        self.journal.delete(*self.journal.get_children())
        for r in reversed(lire_journal(300)):
            detail = f"{r.fichier}  ({taille_lisible(r.taille)})" if r.statut == OK else r.message
            if r.statut == OK and r.message:
                detail += f"  – {r.message}"
            self.journal.insert("", "end", values=(r.debut.replace("T", " ")[:16], r.tache, r.base, r.statut, detail),
                                tags=(r.statut,))

    def ouvrir_dossier(self):
        dossier = self.v["dossier"].get().strip()
        if not dossier or not os.path.isdir(dossier):
            self.informer("Ouvrir", "Ce dossier n'existe pas (encore) sur cet ordinateur.")
            return
        if os.name == "nt":  # pragma: no cover
            os.startfile(dossier)  # noqa: S606

    def _choisir_dossier(self):
        d = filedialog.askdirectory(parent=self.racine, title="Dossier des sauvegardes")
        if d:
            self.v["dossier"].set(os.path.normpath(d))

    def _choisir_outil(self):
        types = [("Programmes", "*.exe"), ("Tous les fichiers", "*")] if os.name == "nt" else []
        f = filedialog.askopenfilename(parent=self.racine, title="mysqldump, pg_dump ou sqlcmd", filetypes=types)
        if f:
            self.v["outil"].set(os.path.normpath(f))


def executer_sans_fenetre(noms: list[str]) -> int:
    """Lancé par le Planificateur de Windows : sauvegarde sans rien afficher."""
    from .execution import ResultatBase, ecrire_journal

    def noter(nom, message, statut=ERREUR):
        ecrire_journal([ResultatBase(nom, "*", statut, datetime.now().isoformat(timespec="seconds"),
                                     message=message)])
    try:
        taches = C.charger()
    except (OSError, ValueError) as e:
        noter(" ".join(noms), f"taches.json illisible : {e}")
        return 1
    code = 0
    for nom in noms:
        t = C.trouver_tache(taches, nom)
        if t is None:
            noter(nom, "tâche introuvable dans taches.json")
            code = 1
            continue
        if not t.active:
            noter(nom, "tâche désactivée : rien n'a été sauvegardé", IGNOREE)
            continue
        if any(r.statut == ERREUR for r in executer(t)):
            code = 1
    return code


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--executer" in argv:
        i = argv.index("--executer")
        return executer_sans_fenetre(argv[i + 1:])
    if "--version" in argv:
        print(f"SauvegardeBD {__version__}")
        return 0
    racine = tk.Tk()
    try:
        racine.tk.call("tk", "scaling", max(1.0, racine.winfo_fpixels("1i") / 72))
    except tk.TclError:  # pragma: no cover
        pass
    Application(racine)
    racine.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
