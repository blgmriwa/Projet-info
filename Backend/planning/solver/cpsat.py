"""
Solveur CI (S5 à S8) — Google OR-Tools CP-SAT.

Référence : Modele_CI_solveur_v3.xlsx (feuilles Ensembles, Parametres, Contraintes_dures,
Contraintes_souples, Objectifs, Phases, Controles). Les identifiants (E.., P.., C.., S.., Z.., K..)
du classeur sont repris dans les commentaires.

Aucune dépendance Django : `resoudre(entrees, parametres)` reçoit le dictionnaire produit par
adapter.construire_entrees(payload) et renvoie un dictionnaire JSON-sérialisable.

Format de `entrees`
-------------------
{
  "jours": ["2027-02-01", ...],                 # E01 : jours ouvrés lun-ven (P11), index d = 0..D-1
  "lib":  {"S6": [0/1] * 4D, "S8": [...]},      # P01 : Lib(d,c) par semestre, index s = 4d + (c-1)
  "dispo_prof": {"12": [0/1] * 4D},             # P06 : absent = disponible partout
  "pref_prof":  {"12": [0/1] * 4D},             # S06 : 1 = le professeur préfère éviter ce créneau
  "fixes": [{"matiere": "S6:145", "modalite": "145-0" | None, "jour": d,
             "creneau": 1..4 | None, "periode": "matin" | "apres_midi" | None, "source": "..."}],  # P07 / C08
  "matieres": [{
      "id": "S6:145", "nom": "...", "sem": "S6", "coef": 3.0, "prof": "12", "profs": ["12"],
      "modalites": [{"id": "145-0", "nom": "Cours", "L": 2, "T": 29}],          # P02, P04
      "evaluations": [{"id": "145-x", "type": "examen", "n": 1, "L": 2,          # P09
                       "regle": "libre|apres_progress|apres_enseignement|periode",
                       "seuil": 30 | [30, 60] | None,                            # P10 (%)
                       "bloque_journee": False, "fenetre": [dmin, dmax] | None,  # C10
                       "ecart_min": None,                                        # P16 (jours), sinon valeur globale
                       "requis": ["S6:146"]}]                                    # C10 prérequis (optionnel)
  }],
  "prefixes": [{"matiere": "S6:145", "sem": "S6", "nature": "seance|quiz|ds|soutenance|examen",
                "jour": d, "creneau": 1..4, "nb_creneaux": n, "modalite": None, "source": "..."}],
                # programmation fixe « Cours » / « Évaluation » : séances PRÉ-PLACÉES (contraintes dures).
                # Les cours fixes sont déduits du volume à programmer ; leurs créneaux sont retirés de Lib
                # (semestre) et de la disponibilité du professeur ; un examen fixe borne la fin des cours (C13).
  "controles": [...]   # contrôles déjà produits par l'adaptateur (K08, K09, ...)
}
"""
from __future__ import annotations

import copy
import math
import time
from collections import Counter, defaultdict
from datetime import date

from ortools.sat.python import cp_model

from .commun import (CRENEAUX, DUREES_AUTORISEES, REGLES_EVALUATION, TYPES_EVALUATION,
                     debuts_evaluation, debuts_possibles)

# --------------------------------------------------------------------------------------------
# Paramètres (feuille Parametres + Contraintes_souples). Toute valeur peut être surchargée.
# --------------------------------------------------------------------------------------------
PARAMETRES_DEFAUT = {
    "t1": 120,                      # P17 : temps limite phase 1 / 1D (s)
    "t2": 240,                      # P18 : temps limite phase 2 (s)
    "workers": 8,
    "seed": 0,
    "facteur_poids": 1.0,           # P05 : w(m) = max(coef × facteur ; w_min)
    "w_min": 1.0,
    "j_max": 3,                     # P13
    "creneau_tardif": 4,            # P14
    "rep_max": 3,                   # P15
    "ecart_min_jours": None,        # P16 (à saisir) : None = S08 inactif sauf ecart_min propre à l'évaluation
    # S09 : remplir d'abord les disponibilités ponctuelles (période, date, chaque mois) ;
    # S10 : préférence « séances successives » saisie avec une disponibilité.
    "poids": {"S01": 3, "S02": 2, "S03": 2, "S04": 2, "S05": 1, "S06": 1, "S07": 0, "S08": 1, "S09": 6, "S10": 6},
    "actifs": {"S01": 1, "S02": 1, "S03": 1, "S04": 1, "S05": 1, "S06": 1, "S07": 0, "S08": 1, "S09": 1, "S10": 1},
    "resolution_s01": 1000,         # S01 est une somme de fractions : comptée en millièmes (arrondi par excès)
    "autoriser_complement": True,   # Decisions n°3 : T non multiple de L -> complément en séances plus courtes
    "exiger_evaluations": False,    # True : une matière sans évaluation est bloquante
    "fenetre_obligatoire": False,   # True : K07 exige une fenêtre pour toute évaluation (sinon : seulement "periode")
    # C06 : évaluations qui occupent le professeur (le classeur compte toutes les évaluations de m)
    "types_occupant_prof": ["quiz", "ds", "soutenance", "examen", "autre"],
    "diagnostic_causes": True,      # si tout est infaisable : chercher quelle famille de contraintes bloque
    "t_causes": 20,
}

NIV_B, NIV_A, NIV_I = "bloquant", "avertissement", "info"


def _params(p):
    P = {k: (dict(v) if isinstance(v, dict) else v) for k, v in PARAMETRES_DEFAUT.items()}
    for k, v in (p or {}).items():
        if isinstance(v, dict) and isinstance(P.get(k), dict):
            P[k].update(v)
        else:
            P[k] = v
    return P


def _ctl(liste, id_, niveau, message, **extra):
    liste.append({"id": id_, "niveau": niveau, "message": message, **extra})


# --------------------------------------------------------------------------------------------
# Préparation : découpage des volumes en durées (P02, P04, K02)
# --------------------------------------------------------------------------------------------
def _durees(T, L, complement):
    """Renvoie {durée: nombre imposé ou None (libre)} pour placer exactement T créneaux.
    Si T n'est pas multiple de L et que le complément est autorisé, le reste r = T mod L est
    placé en séances plus courtes autorisées (2 puis 1), en nombre minimal et imposé."""
    r = T % L
    if r == 0:
        return {L: None}
    if not complement:
        return None
    res = {L: None}
    for l in (2, 1):
        if l < L and r >= l:
            res[l] = res.get(l, 0) + r // l
            r %= l
    return res


class _Prep:
    def __init__(self, E, P):
        self.E, self.P = E, P
        self.jours = [date.fromisoformat(j) for j in E["jours"]]
        self.D = len(self.jours)
        self.N = self.D * CRENEAUX
        self.lib = {k: list(v) for k, v in E["lib"].items()}
        self.sems = sorted(self.lib)
        self.dispo = E.get("dispo_prof") or {}
        self.occupe = defaultdict(set)          # professeur -> créneaux pris par une séance fixe
        self.ctl_prefixes = []
        self.prefixes = []                      # séances fixes retenues (avec modalité attribuée)
        matieres_src = self._appliquer_prefixes(copy.deepcopy(E["matieres"]), E.get("prefixes") or [])
        self.pref = E.get("pref_prof") or {}
        self.prio = E.get("prio_prof") or {}
        self.succ = E.get("succ_prof") or {}
        self.hebdo = set(E.get("hebdo_prof") or [])
        # ordinal calendaire du jour (S08 compte en jours calendaires)
        self.ord = [(j - self.jours[0]).days for j in self.jours] if self.jours else []
        # semaines (S01) : jours regroupés par lundi
        sem_idx = {}
        self.semaine = []
        for j in self.jours:
            lundi = j.toordinal() - j.weekday()
            self.semaine.append(sem_idx.setdefault(lundi, len(sem_idx)))
        self.nb_semaines = len(sem_idx)
        self.matieres = []
        self.mod_durees = {}
        for m in matieres_src:
            mods = [md for md in m["modalites"] if int(md["T"]) > 0]       # E05 / K03
            self.matieres.append({**m, "modalites": mods})
            for md in mods:
                L = int(md["L"])
                self.mod_durees[(m["id"], md["id"])] = (
                    _durees(int(md["T"]), L, bool(P["autoriser_complement"])) if L in DUREES_AUTORISEES else {})
        self.par_id = {m["id"]: m for m in self.matieres}

    # ------------------------------------------------------------ programmation fixe pré-placée
    def _appliquer_prefixes(self, matieres, prefixes):
        """Pré-place les cours et évaluations fixes. Modifie `matieres` (copie) : volume restant T,
        nombre d'évaluations restant à placer, constantes de progression, borne de fin (examen fixe)."""
        par_id = {m["id"]: m for m in matieres}
        ctl = self.ctl_prefixes
        occ_sem, occ_prof = {}, {}
        evals_fixes = defaultdict(lambda: defaultdict(set))
        for i, f in enumerate(prefixes):
            m = par_id.get(f["matiere"])
            if m is None:
                _ctl(ctl, "K09", NIV_B, f"Programmation fixe {f.get('source', '')} : matière {f['matiere']} inconnue.")
                continue
            sem, prof = m["sem"], m.get("prof")
            if sem not in self.lib:
                continue
            x0, n = int(f["jour"]) * CRENEAUX + int(f["creneau"]) - 1, int(f["nb_creneaux"])
            date_txt = self.E["jours"][int(f["jour"])]
            credit = bool(f.get("credit_ferie"))      # jour férié : réputé enseigné, rien n'est placé
            for x in ([] if credit else range(x0, x0 + n)):
                lab = f"{date_txt} créneau {x % CRENEAUX + 1}"
                if (sem, x) in occ_sem:
                    _ctl(ctl, "K09", NIV_B, f"{m['nom']} : deux programmations fixes de {sem} se chevauchent le {lab} "
                                            f"({occ_sem[(sem, x)]}).", matiere=m["id"])
                occ_sem[(sem, x)] = f.get("source") or m["nom"]
                if prof is not None:
                    if (prof, x) in occ_prof and occ_prof[(prof, x)][0] != i:
                        _ctl(ctl, "C06", NIV_B, f"Professeur {prof} : deux séances fixes simultanées le {lab} "
                                                f"({occ_prof[(prof, x)][1]} et {m['nom']}).", prof=prof)
                    occ_prof[(prof, x)] = (i, m["nom"])
                    self.occupe[prof].add(x)
                    if prof in self.dispo and len(self.dispo[prof]) == self.N and not self.dispo[prof][x]:
                        # Une date fixée par l'utilisateur prime sur la disponibilité du professeur.
                        _ctl(ctl, "K09", NIV_I, f"{m['nom']} : séance fixe le {lab} placée bien que le professeur "
                                                f"{prof} soit indiqué indisponible.", matiere=m["id"])
                self.lib[sem][x] = 0                       # créneau pris : rien d'autre dans le semestre (C04)
            g = dict(f, x=x0)
            if f["nature"] == "seance":
                m["fixe_total"] = m.get("fixe_total", 0) + n
                m.setdefault("fixe_mods", set()).add(str(f.get("modalite") or "*"))
                m.setdefault("fixe_cum", {})
                m["fixe_cum"][x0] = m["fixe_cum"].get(x0, 0) + n
                # retrait du volume restant à programmer : modalité demandée d'abord, sinon dans l'ordre
                mods = sorted(m["modalites"], key=lambda md: str(md["id"]) != str(f.get("modalite") or ""))
                reste = n
                g["modalite"], g["modalite_nom"] = None, None
                for md in mods:
                    pris = min(int(md["T"]), reste)
                    if pris and g["modalite"] is None:
                        g["modalite"], g["modalite_nom"] = md["id"], md["nom"]
                    md["T"] = int(md["T"]) - pris
                    reste -= pris
                if reste:
                    # Un enseignement fixé est placé tel quel, quel que soit son volume en base.
                    if g.get("modalite") is None and m["modalites"]:
                        g["modalite"], g["modalite_nom"] = m["modalites"][0]["id"], m["modalites"][0]["nom"]
            else:
                evals_fixes[m["id"]][f["nature"]].add(int(f["jour"]))
                if f["nature"] == "examen":
                    m["fin_max"] = min(m.get("fin_max", self.N), x0)
            if credit:
                continue
            self.prefixes.append(g)
        # Une matière dont des cours sont fixés n'est plus programmée ailleurs : elle se comporte comme un
        # événement fixe (placée seulement aux dates indiquées, sans comparaison avec son volume).
        # Si la programmation fixe vise une partie (Cours, TD…), seule cette partie est concernée.
        for m in matieres:
            mods = m.get("fixe_mods") or set()
            for md in m["modalites"]:
                if "*" in mods or str(md["id"]) in mods:
                    md["T"] = 0
            m.pop("fixe_mods", None)
        # évaluations déclarées : les instances déjà fixées ne sont pas replacées par le solveur
        for mid, types in evals_fixes.items():
            m = par_id[mid]
            m["evaluations_fixes"] = sum(len(j) for j in types.values())
            garde = []
            for e in m.get("evaluations") or []:
                deja = len(types.get(e.get("type"), ()))
                if deja:
                    pris = min(deja, int(e.get("n") or 1))
                    types[e["type"]] = set(sorted(types[e["type"]])[pris:])
                    e["n"] = int(e.get("n") or 1) - pris
                if e["n"] > 0:
                    garde.append(e)
            m["evaluations"] = garde
        # C13 : un cours fixe ne peut pas suivre l'examen fixe de sa matière
        for g in self.prefixes:
            m = par_id.get(g["matiere"])
            if g["nature"] == "seance" and m and g["x"] + int(g["nb_creneaux"]) > m.get("fin_max", self.N):
                _ctl(ctl, "C13", NIV_B, f"{m['nom']} : un cours fixe ({self.E['jours'][int(g['jour'])]}) est placé "
                                        "après l'examen fixe de la matière.", matiere=m["id"])
        return matieres

    def ok(self, sem, prof, avec_dispo=True):
        lib = list(self.lib[sem])
        if prof is None:
            return lib
        for x in self.occupe.get(prof, ()):            # professeur déjà pris par une séance fixe (C06)
            lib[x] = 0
        if not avec_dispo or prof not in self.dispo:
            return lib
        d = self.dispo[prof]
        return [lib[s] * d[s] for s in range(self.N)]

    def dispo_de(self, prof):
        if prof is None:
            return None
        d = self.dispo.get(prof)
        occ = self.occupe.get(prof)
        if not occ:
            return d
        d = list(d) if d is not None else [1] * self.N
        for x in occ:
            d[x] = 0
        return d

    def poids_matiere(self, m):  # P05
        return max(float(m.get("coef") or 0) * float(self.P["facteur_poids"]), float(self.P["w_min"]))


# --------------------------------------------------------------------------------------------
# Phase 0 : contrôles préalables K01 à K11 (+ quelques contrôles de cohérence)
# --------------------------------------------------------------------------------------------
def controles(E, P, prep=None):
    P = _params(P) if "poids" not in (P or {}) else P
    prep = prep or _Prep(E, P)
    out = list(E.get("controles") or []) + list(prep.ctl_prefixes)
    N = prep.N

    if not prep.D:
        _ctl(out, "E01", NIV_B, "Aucun jour ouvré dans la période du calendrier.")
        return out
    # E03 / E04 : un calendrier = {S5, S7} ou {S6, S8} ; jamais de semestre CPI
    nums = []
    for s in prep.sems:
        try:
            nums.append(int(str(s).upper().lstrip("S")))
        except ValueError:
            nums.append(-1)
    if any(n not in (5, 6, 7, 8) for n in nums):
        _ctl(out, "E04", NIV_B, f"Semestres hors cycle CI : {prep.sems}. Ce solveur ne traite que S5 à S8.")
    elif len({n % 2 for n in nums}) > 1:
        _ctl(out, "E03", NIV_B, f"Les semestres {prep.sems} n'appartiennent pas au même calendrier "
                                 "(impairs S5+S7, pairs S6+S8).")
    for s, lib in prep.lib.items():
        if len(lib) != N:
            _ctl(out, "P01", NIV_B, f"Lib({s}) a {len(lib)} valeurs au lieu de {N}.")
    for p, d in prep.dispo.items():
        if len(d) != N:
            _ctl(out, "P06", NIV_B, f"Disponibilités du professeur {p} : {len(d)} valeurs au lieu de {N}.")

    # K10 : fériés
    if not (E.get("meta") or {}).get("feries_nb"):
        _ctl(out, "K10", NIV_A, "Aucun jour férié transmis : vérifier que les fériés du semestre sont dans le calendrier.")

    profs_sans_dispo = set()
    for m in prep.matieres:
        nom = m["nom"]
        # K05 : un seul professeur
        profs = [p for p in (m.get("profs") or ([m["prof"]] if m.get("prof") else [])) if p is not None]
        if not profs and not m["modalites"] and not m.get("evaluations"):
            # entièrement fixée (programmation fixe) ou sans volume : rien à placer, aucun professeur requis
            _ctl(out, "K05", NIV_I, f"{nom} ({m['sem']}) : aucun professeur affecté, sans effet "
                                     "(rien à placer par le solveur).", matiere=m["id"])
        elif not profs:
            _ctl(out, "K05", NIV_B, f"{nom} ({m['sem']}) : aucun professeur affecté (Gestion des professeurs > "
                                     "Matières affectées).", matiere=m["id"])
        elif len(set(profs)) != 1 or m.get("prof") is None:
            _ctl(out, "K05", NIV_B, f"{nom} ({m['sem']}) : {len(set(profs))} professeur(s) au lieu d'un seul.",
                 matiere=m["id"])
        elif m["prof"] not in prep.dispo:
            profs_sans_dispo.add(m["prof"])
        if m["sem"] not in prep.lib:
            _ctl(out, "E04", NIV_B, f"{nom} : semestre {m['sem']} absent du calendrier.", matiere=m["id"])
            continue
        # K04 : coefficient nul
        if not float(m.get("coef") or 0):
            _ctl(out, "K04", NIV_A, f"{nom} : coefficient nul, poids w_min = {P['w_min']} appliqué (P05).",
                 matiere=m["id"])
        # K03 : volume nul
        orig = next((x for x in E["matieres"] if x["id"] == m["id"]), m)
        if not m["modalites"] and m.get("fixe_total"):
            _ctl(out, "K03", NIV_I, f"{nom} : volume entièrement couvert par la programmation fixe, "
                                     "rien à placer par le solveur.", matiere=m["id"])
        elif not m["modalites"]:
            _ctl(out, "K03", NIV_A, f"{nom} : volume nul, matière ignorée par le solveur.", matiere=m["id"])
        for md in orig["modalites"]:
            if int(md["T"]) <= 0 and m["modalites"]:
                _ctl(out, "K03", NIV_A, f"{nom} / {md['nom']} : volume nul, modalité ignorée.", matiere=m["id"])
        for md in m["modalites"]:
            L, T = int(md["L"]), int(md["T"])
            if L not in DUREES_AUTORISEES:
                _ctl(out, "P02", NIV_B, f"{nom} / {md['nom']} : durée de séance {L} créneaux non autorisée (1, 2 ou 4).",
                     matiere=m["id"])
                continue
            # K02 : volume compatible avec la durée
            d = prep.mod_durees[(m["id"], md["id"])]
            if d is None:
                _ctl(out, "K02", NIV_B, f"{nom} / {md['nom']} : {T} créneaux ne sont pas un multiple de L = {L} "
                                         "(séances indivisibles) et le complément est interdit.", matiere=m["id"])
            elif len(d) > 1:
                extra = ", ".join(f"{n} séance(s) de {l} créneau(x)" for l, n in d.items() if n)
                _ctl(out, "K02", NIV_A, f"{nom} / {md['nom']} : {T} créneaux non multiple de L = {L} ; "
                                         f"complément imposé : {extra} (Decisions n°3).", matiere=m["id"])
        # K07 : évaluations complètes
        # Une matière peut ne pas avoir d'évaluation (TD, stage...) : ce n'est pas une anomalie.
        if P["exiger_evaluations"] and not m.get("evaluations") and not m.get("evaluations_fixes"):
            _ctl(out, "K07", NIV_B, f"{nom} : aucune évaluation saisie (C09 à C13 sans objet).", matiere=m["id"])
        types = defaultdict(list)
        for e in m.get("evaluations") or []:
            lab = f"{nom} / évaluation {e.get('id')}"
            types[e.get("type")].append(e)
            if e.get("type") not in TYPES_EVALUATION:
                _ctl(out, "K07", NIV_B, f"{lab} : type « {e.get('type')} » inconnu.", matiere=m["id"])
            if e.get("L") not in DUREES_AUTORISEES:
                _ctl(out, "K07", NIV_B, f"{lab} : durée {e.get('L')} créneaux non autorisée (1, 2 ou 4).", matiere=m["id"])
                continue
            if not isinstance(e.get("n"), int) or e["n"] < 1:
                _ctl(out, "K07", NIV_B, f"{lab} : nombre d'instances invalide ({e.get('n')}).", matiere=m["id"])
                continue
            if e.get("regle") not in REGLES_EVALUATION:
                _ctl(out, "K07", NIV_B, f"{lab} : règle de placement « {e.get('regle')} » inconnue.", matiere=m["id"])
            if e.get("regle") == "apres_progress":
                seuils = e.get("seuil") if isinstance(e.get("seuil"), list) else [e.get("seuil")]
                if any(s is None or not 0 <= float(s) <= 100 for s in seuils) or \
                        (isinstance(e.get("seuil"), list) and len(seuils) != e["n"]):
                    _ctl(out, "K07", NIV_B, f"{lab} : seuil de progression manquant ou invalide (P10).", matiere=m["id"])
            fen = e.get("fenetre")
            if e.get("regle") == "periode" and not fen:
                _ctl(out, "K07", NIV_B, f"{lab} : règle « periode » sans fenêtre de dates.", matiere=m["id"])
            elif not fen:
                _ctl(out, "K07", NIV_B if P["fenetre_obligatoire"] else NIV_I,
                     f"{lab} : pas de fenêtre de dates, tout le semestre est autorisé.", matiere=m["id"])
            if fen and fen[0] > fen[1]:
                _ctl(out, "K07", NIV_B, f"{lab} : fenêtre vide (aucun jour ouvré entre les dates).", matiere=m["id"])
                continue
            for r in e.get("requis") or []:
                if r not in prep.par_id:
                    _ctl(out, "K07", NIV_B, f"{lab} : enseignement requis {r} introuvable.", matiere=m["id"])
            # Évaluation impossible à placer (fenêtre + Lib + dispo pour la soutenance)
            debuts = debuts_evaluation(e, prep.lib[m["sem"]], prep.dispo_de(m.get("prof")))
            if len(debuts) < e["n"]:
                _ctl(out, "C09", NIV_B, f"{lab} : {len(debuts)} position(s) possible(s) pour {e['n']} instance(s) "
                                         "(fenêtre, périodes bloquées" +
                     (", disponibilités du professeur" if e["type"] == "soutenance" else "") + ").", matiere=m["id"])
        # K11 : soutenance avant examen réalisable
        for es in types.get("soutenance", []):
            for ex in types.get("examen", []):
                if es.get("L") not in DUREES_AUTORISEES or ex.get("L") not in DUREES_AUTORISEES:
                    continue
                ds = debuts_evaluation(es, prep.lib[m["sem"]], prep.dispo_de(m.get("prof")))
                dx = debuts_evaluation(ex, prep.lib[m["sem"]], None)
                if ds and dx and min(ds) + es["L"] > max(dx):
                    _ctl(out, "K11", NIV_B, f"{nom} : la soutenance ne peut pas précéder l'examen (fenêtres incompatibles, C12).",
                         matiere=m["id"])
    # K06
    for p in sorted(profs_sans_dispo):
        _ctl(out, "K06", NIV_A, f"Professeur {p} : aucune disponibilité saisie, disponible partout (P06).", prof=p)

    # K01 : capacité par semestre (volumes + TOUTES les évaluations, car chacune occupe le semestre, C04)
    for s in prep.sems:
        libres = sum(prep.lib[s])
        besoin = sum(int(md["T"]) for m in prep.matieres if m["sem"] == s for md in m["modalites"])
        besoin += sum(int(e.get("n") or 0) * int(e.get("L") or 0) for m in prep.matieres if m["sem"] == s
                      for e in m.get("evaluations") or [])
        if besoin > libres:
            _ctl(out, "K01", NIV_B, f"{s} : {besoin} créneaux demandés (cours + évaluations) pour {libres} créneaux "
                                     f"libres ({besoin / 2:g} DJ pour {libres / 2:g} DJ).", semestre=s)
        else:
            _ctl(out, "K01", NIV_I, f"{s} : {besoin} créneaux demandés pour {libres} libres.", semestre=s)
    # Capacité par professeur (condition nécessaire, avertissement : la phase 1D chiffrera les écarts)
    charge = defaultdict(int)
    for m in prep.matieres:
        if m.get("prof") is not None:
            charge[m["prof"]] += sum(int(md["T"]) for md in m["modalites"])
    for p, c in charge.items():
        if p in prep.dispo:
            union = [0] * N
            for m in prep.matieres:
                if m.get("prof") == p and m["sem"] in prep.lib:
                    union = [max(u, l) for u, l in zip(union, prep.lib[m["sem"]])]
            cap = sum(u * d for u, d in zip(union, prep.dispo[p]))
            if c > cap:
                _ctl(out, "C07", NIV_A, f"Professeur {p} : {c} créneaux de cours pour {cap} créneaux disponibles "
                                         "(volumes impossibles : mode diagnostic attendu).", prof=p)
    # K09 : séances imposées
    for f in E.get("fixes") or []:
        m = prep.par_id.get(f["matiere"])
        if m is None:
            _ctl(out, "K09", NIV_B, f"Séance imposée {f.get('source', '')} : matière {f['matiere']} inconnue.")
            continue
        if not _candidats_fixe(prep, m, f, avec_dispo=False):
            _ctl(out, "K09", NIV_B, f"{m['nom']} : séance imposée le {prep.jours[f['jour']]} sur une période bloquée "
                                     "ou à une position incompatible avec la durée des séances.", matiere=m["id"])
        elif not _candidats_fixe(prep, m, f, avec_dispo=True):
            _ctl(out, "K09", NIV_I, f"{m['nom']} : séance imposée le {prep.jours[f['jour']]} placée bien que le "
                                     "professeur soit indiqué indisponible.", matiere=m["id"])
    return out


def _candidats_fixe(prep, m, f, avec_dispo=True):
    """(modalité, durée, départ) pouvant réaliser la séance imposée f."""
    res = []
    for md in m["modalites"]:
        if f.get("modalite") and str(f["modalite"]) != str(md["id"]):
            continue
        durees = prep.mod_durees.get((m["id"], md["id"])) or {}
        for L in durees:
            for x in debuts_possibles(L, prep.ok(m["sem"], m.get("prof"), avec_dispo)):
                if x + L > m.get("fin_max", prep.N):
                    continue
                if _fixe_couvre(f, x):
                    res.append((md["id"], L, x))
    return res


def _fixe_couvre(f, x):
    if x // CRENEAUX != f["jour"]:
        return False
    c = x % CRENEAUX + 1
    if f.get("creneau"):
        return c == int(f["creneau"])
    if f.get("periode") in ("matin", "morning"):
        return c in (1, 2)
    if f.get("periode") in ("apres_midi", "afternoon"):
        return c in (3, 4)
    return True


# --------------------------------------------------------------------------------------------
# Construction du modèle CP-SAT
# --------------------------------------------------------------------------------------------
class _Modele:
    """mode : "normal" (C01 exacte) ou "diagnostic" (e+ / e- libres, phase 1D).
    relax : familles désactivées pour l'analyse des causes (jamais utilisé pour produire un planning)."""

    def __init__(self, prep, mode="normal", objectif=None, z1_max=None, relax=frozenset()):
        self.prep, self.mode, self.relax = prep, mode, relax
        P = prep.P
        self.m = m = cp_model.CpModel()
        N = prep.N
        self.y = {}           # (mat, mod, L, x) -> BoolVar   (y(m,d,c) du classeur)
        self.v = {}           # (mat, ev, k, x) -> BoolVar    (v(e,k,d,c))
        self.ecarts = {}      # (mat, mod) -> (e+, e-)
        cov_sem = {s: [[] for _ in range(N)] for s in prep.sems}
        cov_prof = defaultdict(lambda: [[] for _ in range(N)])
        self.cov_ens = {s: [[] for _ in range(N)] for s in prep.sems}   # séances seulement (S05, S06)
        cov_prof_ens = defaultdict(lambda: [[] for _ in range(N)])
        par_depart = defaultdict(lambda: defaultdict(list))              # mat -> x -> [(var, L)]
        self.par_mod_jour = defaultdict(lambda: defaultdict(list))       # (mat,mod) -> d -> [(var,L)]
        self.par_mod_semaine = defaultdict(lambda: defaultdict(list))
        avec_dispo = "C07" not in relax
        occupe_prof = set(P["types_occupant_prof"])

        # ---- Séances d'enseignement : C01, C02, C03, C07
        for mat in prep.matieres:
            sem, prof = mat["sem"], mat.get("prof")
            ok = prep.ok(sem, prof, avec_dispo)
            for md in mat["modalites"]:
                key = (mat["id"], md["id"])
                durees = prep.mod_durees[key]
                vol = []
                for L, nb in durees.items():
                    vars_L = []
                    for x in debuts_possibles(L, ok):
                        if x + L > mat.get("fin_max", N):       # C13 : examen fixe -> cours terminés avant
                            continue
                        b = m.NewBoolVar(f"y|{mat['id']}|{md['id']}|{L}|{x}")
                        self.y[(mat["id"], md["id"], L, x)] = b
                        vars_L.append(b)
                        vol.append((b, L))
                        par_depart[mat["id"]][x].append((b, L))
                        self.par_mod_jour[key][x // CRENEAUX].append((b, L))
                        self.par_mod_semaine[key][prep.semaine[x // CRENEAUX]].append((b, L))
                        for k in range(L):
                            cov_sem[sem][x + k].append(b)
                            self.cov_ens[sem][x + k].append(b)
                            if prof is not None and "C06" not in relax:
                                cov_prof[prof][x + k].append(b)
                                cov_prof_ens[prof][x + k].append(b)
                    if nb is not None:                      # complément imposé (K02)
                        if mode == "normal":
                            m.Add(sum(vars_L) == nb)
                        else:
                            m.Add(sum(vars_L) <= nb)
                expr = sum(L * b for b, L in vol)
                T = int(md["T"])
                if mode == "normal":                      # C01 exacte
                    m.Add(expr == T)
                else:                                     # Phase 1D : C01 avec e+ et e-
                    ep = m.NewIntVar(0, N, f"e+|{key}")
                    em = m.NewIntVar(0, T, f"e-|{key}")
                    m.Add(expr + em - ep == T)
                    self.ecarts[key] = (ep, em)
        self.cov_prof_ens = cov_prof_ens

        # ---- Disponibilité « chaque semaine » : la matière est placée un seul jour par semaine (par exemple
        # le lundi matin), jamais un second jour de la même semaine. Les créneaux des disponibilités
        # ponctuelles (période, date précise, chaque mois) ne sont pas concernés.
        if "HEBDO" not in relax and prep.hebdo:
            par_jour = defaultdict(list)
            hebdo_mat = {mat["id"]: mat.get("prof") for mat in prep.matieres if mat.get("prof") in prep.hebdo}
            for (mid, _mo, _L, x), b in self.y.items():
                if mid in hebdo_mat and not (prep.prio.get(hebdo_mat[mid]) or [0] * N)[x]:
                    par_jour[(mid, x // CRENEAUX)].append(b)
            par_sem = defaultdict(list)
            for (mid, d), lst in par_jour.items():
                j = m.NewBoolVar("")
                m.AddMaxEquality(j, lst)
                par_sem[(mid, prep.semaine[d])].append(j)
            for lst in par_sem.values():
                if len(lst) > 1:
                    m.Add(sum(lst) <= 1)

        # ---- C08 : séances imposées
        if "C08" not in relax:
            for f in prep.E.get("fixes") or []:
                mat = prep.par_id.get(f["matiere"])
                if mat is None:
                    continue
                # une séance imposée ne dépend pas de la disponibilité du professeur
                cands = [self.y[(mat["id"], mo, L, x)] for mo, L, x in _candidats_fixe(prep, mat, f, False)
                         if (mat["id"], mo, L, x) in self.y]
                m.Add(sum(cands) >= 1) if cands else m.AddBoolOr([])   # liste vide => infaisable (K09)

        # ---- Progression cumulée par matière (C11, C13, apres_enseignement)
        self.cum = {}

        def cum(mid):
            if mid not in self.cum:
                mat_ = prep.par_id[mid]
                const = mat_.get("fixe_cum") or {}             # cours fixes : déjà réalisés à leur date
                tot = sum(int(md["T"]) for md in mat_["modalites"]) + int(mat_.get("fixe_total") or 0)
                hi = N if mode != "normal" else tot
                cv = [m.NewConstant(0)]
                for x in range(N):
                    nxt = m.NewIntVar(0, hi, f"cum|{mid}|{x + 1}")
                    m.Add(nxt == cv[-1] + sum(L * b for b, L in par_depart[mid][x]) + const.get(x, 0))
                    cv.append(nxt)
                self.cum[mid] = cv
            return self.cum[mid]

        # ---- Évaluations : C09, C10, C11, C12, C13
        self.instances = []          # (mat, ev, k, {x: var}, start_expr)
        bloque = []                  # (sem, {x: var})
        if "EVAL" not in relax:
            regles = "REGLES" not in relax
            for mat in prep.matieres:
                sem, prof = mat["sem"], mat.get("prof")
                tot = sum(int(md["T"]) for md in mat["modalites"]) + int(mat.get("fixe_total") or 0)
                sout, exam = [], []
                for e in mat.get("evaluations") or []:
                    debuts = debuts_evaluation(e, prep.lib[sem], prep.dispo_de(prof) if avec_dispo else None)
                    occ = prep.occupe.get(prof) if prof is not None and e["type"] in occupe_prof else None
                    if occ:                                     # C06 : pas sur une séance fixe du professeur
                        debuts = [x for x in debuts if not any(x + j in occ for j in range(e["L"]))]
                    prec = None
                    for k in range(e["n"]):
                        vs = {x: m.NewBoolVar(f"v|{mat['id']}|{e['id']}|{k}|{x}") for x in debuts}
                        for x, b in vs.items():
                            self.v[(mat["id"], e["id"], k, x)] = b
                            for j in range(e["L"]):
                                cov_sem[sem][x + j].append(b)                       # C04
                                if prof is not None and e["type"] in occupe_prof and "C06" not in relax:
                                    cov_prof[prof][x + j].append(b)                 # C06
                        m.AddExactlyOne(vs.values()) if vs else m.AddBoolOr([])   # C09
                        start = sum(x * b for x, b in vs.items())
                        if prec is not None:                                        # ordre des instances
                            m.Add(start >= prec + e["L"])
                        prec = start
                        self.instances.append((mat, e, k, vs, start))
                        if e.get("bloque_journee") and "BLOQUE" not in relax:
                            bloque.append((sem, vs))
                        if e["type"] == "soutenance":
                            sout.append((start, e["L"]))
                        if e["type"] == "examen":
                            exam.append(start)
                        if not regles:
                            continue
                        # C11 : apres_progress  (Σ avant ≥ σ/100 · volume de la matière)
                        if e["regle"] == "apres_progress" and tot:
                            sig = e["seuil"][k] if isinstance(e["seuil"], list) else e["seuil"]
                            sig = float(sig)
                            cv = cum(mat["id"])
                            for x, b in vs.items():
                                if mode == "normal":
                                    m.Add(cv[x] >= math.ceil(sig * tot / 100 - 1e-9)).OnlyEnforceIf(b)
                                else:
                                    m.Add(100 * cv[x] >= round(sig) * cv[N]).OnlyEnforceIf(b)
                        # apres_enseignement / C13 (examen) : tout l'enseignement terminé avant
                        termine = [mat["id"]] if (e["regle"] == "apres_enseignement" or e["type"] == "examen") and tot else []
                        if e["regle"] == "apres_enseignement":
                            termine += [r for r in e.get("requis") or [] if r in prep.par_id]
                        elif e.get("requis"):
                            termine += [r for r in e["requis"] if r in prep.par_id]
                        for mid in dict.fromkeys(termine):
                            if not prep.par_id[mid]["modalites"] and not prep.par_id[mid].get("fixe_total"):
                                continue
                            cv = cum(mid)
                            for x, b in vs.items():
                                m.Add(cv[x] >= cv[N]).OnlyEnforceIf(b)
                # C12 : soutenance terminée avant l'examen
                if regles:
                    for st, L in sout:
                        for sx in exam:
                            m.Add(st + L <= sx)

        # ---- C04 : une activité à la fois par semestre ; C06 : un professeur à la fois
        for s in prep.sems:
            for lst in cov_sem[s]:
                if len(lst) > 1:
                    m.AddAtMostOne(lst)
        for p, cov in cov_prof.items():
            for lst in cov:
                if len(lst) > 1:
                    m.AddAtMostOne(lst)
        # ---- C10 bloque_journee : aucune autre activité du semestre le jour de l'évaluation
        for sem, vs in bloque:
            par_jour = defaultdict(list)
            for x, b in vs.items():
                par_jour[x // CRENEAUX].append(b)
            propres = set(id(b) for b in vs.values())
            for d, bs in par_jour.items():
                flag = sum(bs)
                for c in range(CRENEAUX):
                    autres = [b for b in cov_sem[sem][d * CRENEAUX + c] if id(b) not in propres]
                    if autres:
                        m.Add(sum(autres) + flag <= 1)
        self.cov_sem = cov_sem

        # ---- Objectifs
        self.z1 = None
        if mode == "diagnostic":
            self.z1 = sum(round(100 * prep.poids_matiere(prep.par_id[k[0]])) * (ep + em)
                          for k, (ep, em) in self.ecarts.items())
            if z1_max is not None:
                m.Add(self.z1 <= z1_max)                     # G2 : Z1 ≤ Z1*
        if objectif == "z1":
            m.Minimize(self.z1)
        elif objectif == "z2":
            m.Minimize(self._z2())

    # ---------------------------------------------------------------- Z2 (S01 à S08)
    def _z2(self):
        prep, m, P = self.prep, self.m, self.prep.P
        R = int(P["resolution_s01"])
        w = {k: (P["poids"].get(k, 0) if P["actifs"].get(k, 0) else 0) for k in P["poids"]}
        termes = []
        N = prep.N
        # Occupation du semestre U(d,c)
        U = {}
        for s in prep.sems:
            for x in range(N):
                lst = self.cov_sem[s][x]
                if lst:
                    u = m.NewBoolVar(f"U|{s}|{x}")
                    m.Add(u == sum(lst))
                    U[(s, x)] = u
        z = lambda s, x: U.get((s, x), 0)

        # S01 : Σ_{m,sem} |vol(m,sem) − T(m)·Lib_sem/ΣLib| / T(m)   (sem = semaine ; en 1/R)
        if w.get("S01"):
            for mat in prep.matieres:
                lib = prep.lib[mat["sem"]]
                tot_lib = sum(lib)
                lib_sem = defaultdict(int)
                for x in range(N):
                    lib_sem[prep.semaine[x // CRENEAUX]] += lib[x]
                for md in mat["modalites"]:
                    T = int(md["T"])
                    key = (mat["id"], md["id"])
                    for sw in range(prep.nb_semaines):
                        vol = sum(L * b for b, L in self.par_mod_semaine[key].get(sw, []))
                        diff = vol * tot_lib - T * lib_sem[sw]
                        borne = max(T * tot_lib, 1) * 2
                        dev = m.NewIntVar(0, borne, "")
                        m.Add(dev >= diff)
                        m.Add(dev >= -diff)
                        t = m.NewIntVar(0, R * (N // max(T, 1) + 2), "")
                        m.Add(t * (T * tot_lib) >= R * dev)
                        termes.append(w["S01"] * t)
        # S02 : Σ_{m,d} max(0 ; Σ_c u(m,d,c) − rep_max)  (m = modalité)
        if w.get("S02"):
            rep = int(P["rep_max"])
            for key, jours in self.par_mod_jour.items():
                for d, lst in jours.items():
                    if sum(L for _, L in lst) <= rep:
                        continue
                    ex = m.NewIntVar(0, CRENEAUX, "")
                    m.Add(ex >= sum(L * b for b, L in lst) - rep)
                    termes.append(w["S02"] * R * ex)
        # S03 : heures creuses  hc ≥ av + ap + (1 − U) − 2
        if w.get("S03"):
            for s in prep.sems:
                lib = prep.lib[s]
                for d in range(prep.D):
                    base = d * CRENEAUX
                    for c in range(1, CRENEAUX - 1):
                        if not lib[base + c] or (s, base + c) not in U:
                            continue
                        av = [U[(s, base + t)] for t in range(c) if (s, base + t) in U]
                        ap = [U[(s, base + t)] for t in range(c + 1, CRENEAUX) if (s, base + t) in U]
                        if not av or not ap:
                            continue
                        a1, a2 = m.NewBoolVar(""), m.NewBoolVar("")
                        for u in av:
                            m.Add(a1 >= u)
                        for u in ap:
                            m.Add(a2 >= u)
                        hc = m.NewBoolVar("")
                        m.Add(hc >= a1 + a2 - U[(s, base + c)] - 1)
                        termes.append(w["S03"] * R * hc)
        # S04 : Σ_d max(0 ; Σ_c U(d,c) − J_max)
        if w.get("S04"):
            jm = int(P["j_max"])
            for s in prep.sems:
                for d in range(prep.D):
                    us = [z(s, d * CRENEAUX + c) for c in range(CRENEAUX) if (s, d * CRENEAUX + c) in U]
                    if len(us) <= jm:
                        continue
                    ex = m.NewIntVar(0, CRENEAUX, "")
                    m.Add(ex >= sum(us) - jm)
                    termes.append(w["S04"] * R * ex)
        # S05 : Σ_{m,d} u(m,d,P14)  (séances d'enseignement seulement)
        if w.get("S05"):
            ct = int(P["creneau_tardif"]) - 1
            for s in prep.sems:
                for d in range(prep.D):
                    termes.append(w["S05"] * R * sum(self.cov_ens[s][d * CRENEAUX + ct]))
        # S06 : Σ pen(p,d,c) · u(m,d,c)
        if w.get("S06"):
            for p, pen in prep.pref.items():
                cov = self.cov_prof_ens.get(p)
                if cov is None:
                    continue
                for x in range(N):
                    if pen[x] and cov[x]:
                        termes.append(w["S06"] * R * sum(cov[x]))
        # S09 : créneaux des disponibilités ponctuelles (période, date précise, chaque mois) utilisés en
        # priorité : chaque créneau prioritaire occupé par une séance du professeur diminue le coût.
        if w.get("S09"):
            for p, pr in prep.prio.items():
                cov = self.cov_prof_ens.get(p)
                if cov is None:
                    continue
                for x in range(N):
                    if pr[x] and cov[x]:
                        termes.append(-w["S09"] * R * sum(cov[x]))
        # S10 : séances successives : sur les jours de la préférence, la demi-journée choisie est utilisée
        # et deux jours consécutifs de la même semaine sont occupés ensemble (pas de trou entre eux).
        if w.get("S10"):
            for p, lst in prep.succ.items():
                cov = self.cov_prof_ens.get(p)
                if cov is None:
                    continue
                occ = {}
                for d, cr in lst:
                    vs = [v for k in cr for v in cov[d * CRENEAUX + k]]
                    b = m.NewBoolVar("")
                    if vs:
                        m.AddMaxEquality(b, vs)
                    else:
                        m.Add(b == 0)
                    occ[d] = b
                    for k in range(CRENEAUX):                 # séance hors de la demi-journée choisie
                        if k not in cr and cov[d * CRENEAUX + k]:
                            termes.append(w["S10"] * R * sum(cov[d * CRENEAUX + k]))
                for d, b in occ.items():
                    b2 = occ.get(d + 1)
                    if b2 is None or (prep.jours[d + 1] - prep.jours[d]).days != 1:
                        continue
                    t = m.NewBoolVar("")
                    m.Add(t >= b - b2)
                    m.Add(t >= b2 - b)
                    termes.append(w["S10"] * R * t)
        # S07 : désactivé dans le classeur (Actif = 0, définition « à décider ») -> non construit.
        # S08 : Σ max(0 ; P16 − (t(e,k+1) − t(e,k)))  en jours calendaires
        if w.get("S08"):
            par_ev = defaultdict(list)
            for mat, e, k, vs, _ in self.instances:
                par_ev[(mat["id"], e["id"])].append((k, vs, e))
            for lst in par_ev.values():
                e = lst[0][2]
                ecart = e.get("ecart_min") if e.get("ecart_min") is not None else P["ecart_min_jours"]
                if ecart is None or len(lst) < 2:
                    continue
                lst.sort(key=lambda t: t[0])
                ts = [sum(prep.ord[x // CRENEAUX] * b for x, b in vs.items()) for _, vs, _ in lst]
                for a, b in zip(ts, ts[1:]):
                    g = m.NewIntVar(0, int(ecart), "")
                    m.Add(g >= int(ecart) - (b - a))
                    termes.append(w["S08"] * R * g)
        return sum(termes) if termes else 0

    # ---------------------------------------------------------------- résolution
    def resoudre(self, temps, workers, seed, indices=None):
        if indices:
            for k, var in self.y.items():
                if k in indices["y"]:
                    self.m.AddHint(var, indices["y"][k])
            for k, var in self.v.items():
                if k in indices["v"]:
                    self.m.AddHint(var, indices["v"][k])
        s = cp_model.CpSolver()
        s.parameters.max_time_in_seconds = float(temps)
        s.parameters.num_search_workers = int(workers)
        s.parameters.random_seed = int(seed)
        st = s.Solve(self.m)
        return s, st

    def valeurs(self, s):
        return {"y": {k: int(s.Value(v)) for k, v in self.y.items()},
                "v": {k: int(s.Value(v)) for k, v in self.v.items()}}


_NOMS = {cp_model.OPTIMAL: "OPTIMAL", cp_model.FEASIBLE: "FEASIBLE", cp_model.INFEASIBLE: "INFEASIBLE",
         cp_model.UNKNOWN: "UNKNOWN", cp_model.MODEL_INVALID: "MODEL_INVALID"}


# --------------------------------------------------------------------------------------------
# Lecture de la solution, évaluation indépendante de Z2 et vérification des contraintes dures
# --------------------------------------------------------------------------------------------
def _extraire(prep, sol):
    seances, evals = [], []
    fixes_par_jour = defaultdict(list)
    for f in prep.E.get("fixes") or []:
        fixes_par_jour[(f["matiere"], f["jour"])].append(f)
    for (mid, moid, L, x), val in sol["y"].items():
        if not val:
            continue
        mat = prep.par_id[mid]
        md = next(md for md in mat["modalites"] if md["id"] == moid)
        d, c = divmod(x, CRENEAUX)
        seances.append({
            "sem": mat["sem"], "matiere": mid, "matiere_nom": mat["nom"], "modalite": moid,
            "modalite_nom": md["nom"], "prof": mat.get("prof"), "date": prep.E["jours"][d], "jour": d,
            "creneau": c + 1, "nb_creneaux": L,
            "fixe": any(_fixe_couvre(f, x) and (not f.get("modalite") or str(f["modalite"]) == str(moid))
                        for f in fixes_par_jour.get((mid, d), [])),
        })
    for (mid, eid, k, x), val in sol["v"].items():
        if not val:
            continue
        mat = prep.par_id[mid]
        e = next(e for e in mat["evaluations"] if e["id"] == eid)
        d, c = divmod(x, CRENEAUX)
        evals.append({
            "sem": mat["sem"], "type": e["type"], "evaluation": eid, "instance": k + 1, "matiere": mid,
            "matiere_nom": mat["nom"], "prof": mat.get("prof"), "date": prep.E["jours"][d], "jour": d,
            "creneau": c + 1, "nb_creneaux": e["L"], "bloque_journee": bool(e.get("bloque_journee")),
        })
    seances.sort(key=lambda r: (r["sem"], r["jour"], r["creneau"]))
    evals.sort(key=lambda r: (r["sem"], r["jour"], r["creneau"]))
    return seances, evals


def _sorties_fixes(prep):
    """Séances et évaluations fixes, au même format que _extraire (fixe = True)."""
    seances, evals = [], []
    for g in prep.prefixes:
        mat = prep.par_id.get(g["matiere"])
        if mat is None:
            continue
        d = int(g["jour"])
        base = {"sem": mat["sem"], "matiere": mat["id"], "matiere_nom": mat["nom"], "prof": mat.get("prof"),
                "date": prep.E["jours"][d], "jour": d, "creneau": int(g["creneau"]),
                "nb_creneaux": int(g["nb_creneaux"]), "fixe": True, "programmation_fixe": True}
        if g["nature"] == "seance":
            seances.append(dict(base, modalite=g.get("modalite") or "", modalite_nom=g.get("modalite_nom") or ""))
        else:
            evals.append(dict(base, type=g["nature"], evaluation=f"fixe-{g['nature']}", instance=None,
                              bloque_journee=False))
    return seances, evals


def verifier_final(prep, seances, evals):
    """Planning final (solveur + programmation fixe) : jamais deux activités à la fois dans un semestre,
    jamais un professeur sur deux séances à la fois, toutes les séances fixes présentes."""
    viol = []
    occupe_prof = set(prep.P["types_occupant_prof"])
    sem_occ, prof_occ = {}, {}
    for est_seance, r in [(True, r) for r in seances] + [(False, r) for r in evals]:
        prend_prof = est_seance or r.get("type") in occupe_prof
        for k in range(int(r["nb_creneaux"])):
            x = int(r["jour"]) * CRENEAUX + int(r["creneau"]) - 1 + k
            lab = f"{r['matiere_nom']} ({'fixe' if r.get('fixe') else 'solveur'})"
            if (r["sem"], x) in sem_occ:
                viol.append(f"C04 : {r['sem']} {r['date']} c{x % CRENEAUX + 1} : {sem_occ[(r['sem'], x)]} / {lab}")
            sem_occ[(r["sem"], x)] = lab
            if prend_prof and r.get("prof") is not None:
                if (r["prof"], x) in prof_occ:
                    viol.append(f"C06 : professeur {r['prof']} {r['date']} c{x % CRENEAUX + 1} : "
                                f"{prof_occ[(r['prof'], x)]} / {lab}")
                prof_occ[(r["prof"], x)] = lab
    presents = sum(1 for r in seances + evals if r.get("programmation_fixe"))
    if presents != len(prep.prefixes):
        viol.append(f"Programmation fixe : {len(prep.prefixes) - presents} séance(s) fixe(s) absente(s) du planning.")
    return viol


def evaluer_z2(prep, seances, evals):
    """Recalcule S01..S08 à partir du planning (indépendamment du modèle) ; valeurs brutes non pondérées."""
    P, N = prep.P, prep.N
    occ = {s: [0] * N for s in prep.sems}
    for r in seances + evals:
        x = r["jour"] * CRENEAUX + r["creneau"] - 1
        for k in range(r["nb_creneaux"]):
            occ[r["sem"]][x + k] = 1
    S = {k: 0.0 for k in ("S01", "S02", "S03", "S04", "S05", "S06", "S07", "S08")}
    vol_sem = defaultdict(int)
    vol_jour = defaultdict(int)
    for r in seances:
        vol_sem[(r["matiere"], r["modalite"], prep.semaine[r["jour"]])] += r["nb_creneaux"]
        vol_jour[(r["matiere"], r["modalite"], r["jour"])] += r["nb_creneaux"]
    for mat in prep.matieres:
        lib = prep.lib[mat["sem"]]
        tot = sum(lib)
        lw = defaultdict(int)
        for x in range(N):
            lw[prep.semaine[x // CRENEAUX]] += lib[x]
        for md in mat["modalites"]:
            T = int(md["T"])
            for sw in range(prep.nb_semaines):
                S["S01"] += abs(vol_sem[(mat["id"], md["id"], sw)] - T * lw[sw] / tot) / T if tot else 0
    S["S02"] = sum(max(0, v - int(P["rep_max"])) for v in vol_jour.values())
    for s in prep.sems:
        lib = prep.lib[s]
        for d in range(prep.D):
            u = occ[s][d * CRENEAUX:(d + 1) * CRENEAUX]
            for c in range(1, CRENEAUX - 1):
                if lib[d * CRENEAUX + c] and not u[c] and any(u[:c]) and any(u[c + 1:]):
                    S["S03"] += 1
            S["S04"] += max(0, sum(u) - int(P["j_max"]))
    ct = int(P["creneau_tardif"])
    for r in seances:
        if r["creneau"] <= ct <= r["creneau"] + r["nb_creneaux"] - 1:
            S["S05"] += 1
        pen = prep.pref.get(r["prof"])
        if pen:
            x = r["jour"] * CRENEAUX + r["creneau"] - 1
            S["S06"] += sum(pen[x + k] for k in range(r["nb_creneaux"]))
    par_ev = defaultdict(list)
    for r in evals:
        par_ev[(r["matiere"], r["evaluation"])].append(r)
    for (mid, eid), lst in par_ev.items():
        e = next(e for e in prep.par_id[mid]["evaluations"] if e["id"] == eid)
        ecart = e.get("ecart_min") if e.get("ecart_min") is not None else P["ecart_min_jours"]
        if ecart is None:
            continue
        lst.sort(key=lambda r: r["instance"])
        for a, b in zip(lst, lst[1:]):
            S["S08"] += max(0, int(ecart) - (prep.ord[b["jour"]] - prep.ord[a["jour"]]))
    w = {k: (P["poids"].get(k, 0) if P["actifs"].get(k, 0) else 0) for k in S}
    z2 = sum(w[k] * S[k] for k in S)
    return round(z2, 4), {k: round(v, 4) for k, v in S.items()}


def verifier(prep, seances, evals, mode="normal"):
    """Contrôle a posteriori de toutes les contraintes dures sur le planning produit (sans le modèle).
    Renvoie la liste des violations (vide si le planning est conforme)."""
    P, N = prep.P, prep.N
    viol = []
    occ_sem = {s: defaultdict(list) for s in prep.sems}
    occ_prof = defaultdict(lambda: defaultdict(list))
    occupe_prof = set(P["types_occupant_prof"])
    for r in seances:
        x = r["jour"] * CRENEAUX + r["creneau"] - 1
        L = r["nb_creneaux"]
        if L not in DUREES_AUTORISEES or (L == 2 and r["creneau"] not in (1, 3)) or (L == 4 and r["creneau"] != 1):
            viol.append(f"C03 : {r['matiere_nom']} {r['date']} c{r['creneau']} L={L}")
        for k in range(L):
            if not prep.lib[r["sem"]][x + k]:
                viol.append(f"C02 : {r['matiere_nom']} le {r['date']} sur un créneau bloqué")
            d = prep.dispo.get(r["prof"])
            if d and not d[x + k] and not r.get("fixe"):
                viol.append(f"C07 : {r['matiere_nom']} le {r['date']} c{r['creneau'] + k}, professeur indisponible")
            occ_sem[r["sem"]][x + k].append(r["matiere_nom"])
            occ_prof[r["prof"]][x + k].append(r["matiere_nom"])
    jours_hebdo = {(r["matiere"], prep.semaine[r["jour"]], r["jour"]) for r in seances
                   if not r.get("fixe") and r.get("prof") in prep.hebdo
                   and not (prep.prio.get(r["prof"]) or [0] * prep.N)[r["jour"] * CRENEAUX + r["creneau"] - 1]}
    hebdo = Counter((mid, sw) for mid, sw, _ in jours_hebdo)
    for (mid, sw), n in hebdo.items():
        if n > 1:
            viol.append(f"HEBDO : {prep.par_id[mid]['nom']} placée {n} jours la même semaine (disponibilité hebdomadaire)")
    for r in evals:
        x = r["jour"] * CRENEAUX + r["creneau"] - 1
        mat = prep.par_id[r["matiere"]]
        e = next(e for e in mat["evaluations"] if e["id"] == r["evaluation"])
        fen = e.get("fenetre")
        if fen and not fen[0] <= r["jour"] <= fen[1]:
            viol.append(f"C10 : {r['matiere_nom']} {r['type']} hors fenêtre ({r['date']})")
        for k in range(r["nb_creneaux"]):
            if not prep.lib[r["sem"]][x + k]:
                viol.append(f"C02 : {r['type']} {r['matiere_nom']} le {r['date']} sur un créneau bloqué")
            d = prep.dispo.get(r["prof"])
            if r["type"] == "soutenance" and d and not d[x + k] and not r.get("programmation_fixe"):
                viol.append(f"C07 : soutenance {r['matiere_nom']} le {r['date']}, professeur indisponible")
            occ_sem[r["sem"]][x + k].append(f"{r['type']} {r['matiere_nom']}")
            if r["type"] in occupe_prof:
                occ_prof[r["prof"]][x + k].append(f"{r['type']} {r['matiere_nom']}")
    for s, occ in occ_sem.items():
        for x, lst in occ.items():
            if len(lst) > 1:
                viol.append(f"C04 : {s} {prep.E['jours'][x // CRENEAUX]} c{x % CRENEAUX + 1} : {lst}")
    for p, occ in occ_prof.items():
        for x, lst in occ.items():
            if len(lst) > 1 and p is not None:
                viol.append(f"C06 : professeur {p} {prep.E['jours'][x // CRENEAUX]} c{x % CRENEAUX + 1} : {lst}")
    # C01
    vol = defaultdict(int)
    for r in seances:
        vol[(r["matiere"], r["modalite"])] += r["nb_creneaux"]
    if mode == "normal":
        for mat in prep.matieres:
            for md in mat["modalites"]:
                if vol[(mat["id"], md["id"])] != int(md["T"]):
                    viol.append(f"C01 : {mat['nom']} / {md['nom']} : {vol[(mat['id'], md['id'])]} au lieu de {md['T']}")
    # C08
    for f in prep.E.get("fixes") or []:
        if not any(r["matiere"] == f["matiere"] and (not f.get("modalite") or str(f["modalite"]) == str(r["modalite"]))
                   and _fixe_couvre(f, r["jour"] * CRENEAUX + r["creneau"] - 1) for r in seances):
            viol.append(f"C08 : séance imposée non respectée ({f.get('source', f['matiere'])}, jour {f['jour']})")
    # C09 à C13
    ens = defaultdict(list)
    for r in seances:
        ens[r["matiere"]].append((r["jour"] * CRENEAUX + r["creneau"] - 1, r["nb_creneaux"]))
    tot_planifie = {k: sum(L for _, L in v) for k, v in ens.items()}

    def fait_avant(mid, x):
        return sum(L for s, L in ens.get(mid, []) if s + L <= x)

    for mat in prep.matieres:
        mes = [r for r in evals if r["matiere"] == mat["id"]]
        for e in mat.get("evaluations") or []:
            inst = sorted([r for r in mes if r["evaluation"] == e["id"]], key=lambda r: r["instance"])
            if len(inst) != e["n"]:
                viol.append(f"C09 : {mat['nom']} {e['id']} : {len(inst)} instance(s) au lieu de {e['n']}")
            for r in inst:
                x = r["jour"] * CRENEAUX + r["creneau"] - 1
                tot = tot_planifie.get(mat["id"], 0)
                if e["regle"] == "apres_progress":
                    sig = e["seuil"][r["instance"] - 1] if isinstance(e["seuil"], list) else e["seuil"]
                    if 100 * fait_avant(mat["id"], x) < float(sig) * tot - 1e-9:
                        viol.append(f"C11 : {mat['nom']} {e['type']} n°{r['instance']} : seuil {sig} % non atteint "
                                    f"({fait_avant(mat['id'], x)}/{tot})")
                req = ([mat["id"]] if e["regle"] == "apres_enseignement" or e["type"] == "examen" else []) + \
                      list(e.get("requis") or [])
                for mid in req:
                    if fait_avant(mid, x) < tot_planifie.get(mid, 0):
                        viol.append(f"C10/C13 : {mat['nom']} {e['type']} le {r['date']} avant la fin de l'enseignement {mid}")
                if e.get("bloque_journee"):
                    autres = [y for y in range(r["jour"] * CRENEAUX, (r["jour"] + 1) * CRENEAUX)
                              if not x <= y < x + r["nb_creneaux"] and occ_sem[mat["sem"]].get(y)]
                    if autres:
                        viol.append(f"C10 : {mat['nom']} {e['type']} le {r['date']} bloque la journée mais d'autres activités ont lieu")
        souts = [r for r in mes if r["type"] == "soutenance"]
        exams = [r for r in mes if r["type"] == "examen"]
        for s_ in souts:
            for x_ in exams:
                if s_["jour"] * CRENEAUX + s_["creneau"] - 1 + s_["nb_creneaux"] > x_["jour"] * CRENEAUX + x_["creneau"] - 1:
                    viol.append(f"C12 : {mat['nom']} : soutenance du {s_['date']} après l'examen du {x_['date']}")
    return viol


# --------------------------------------------------------------------------------------------
# Enchaînement des phases (feuille Phases) : 0 -> 1 -> (1D) -> 2
# --------------------------------------------------------------------------------------------
def resoudre(entrees, parametres=None, rapport=None):
    t0 = time.time()
    P = _params(parametres)
    journal = []

    def log(msg):
        journal.append(f"[{time.time() - t0:6.1f}s] {msg}")
        if rapport:
            rapport(journal[-1])

    res = {"statut": "UNKNOWN", "phase": "0", "mode": "normal", "z1": None, "z2": None, "detail_z2": {},
           "controles": [], "ecarts": [], "journal": journal, "seances": [], "evaluations": [],
           "verification": [], "causes": [], "duree_s": None,
           "parametres": {k: v for k, v in P.items()}}

    # ---------------- Phase 0
    prep = _Prep(entrees, P)
    ctl = controles(entrees, P, prep)
    res["controles"] = ctl
    bloq = [c for c in ctl if c["niveau"] == NIV_B]
    log(f"Phase 0 : {len(ctl)} contrôle(s), {len(bloq)} bloquant(s).")
    if bloq:
        res["statut"] = "CONTROLES_BLOQUANTS"
        res["duree_s"] = round(time.time() - t0, 2)
        return res

    W, seed = P["workers"], P["seed"]

    # ---------------- Phase 1 : faisabilité, C01 exacte
    log("Phase 1 : faisabilité (contraintes dures, volumes exacts).")
    mod1 = _Modele(prep, "normal")
    s1, st1 = mod1.resoudre(P["t1"], W, seed)
    log(f"Phase 1 : {_NOMS.get(st1, st1)} en {s1.WallTime():.1f}s.")
    mode, z1_star, indices = "normal", 0, None
    if st1 in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        indices = mod1.valeurs(s1)
        res["phase"] = "1"
    elif st1 == cp_model.MODEL_INVALID:
        res["statut"] = "ERREUR"
        res["causes"] = [mod1.m.Validate()]
        res["duree_s"] = round(time.time() - t0, 2)
        return res
    else:
        # ---------------- Phase 1D : diagnostic, minimiser Z1
        log("Phase 1D : mode diagnostic (e+ / e- libres, minimisation de Z1).")
        modd = _Modele(prep, "diagnostic", objectif="z1")
        sd, std = modd.resoudre(P["t1"], W, seed)
        log(f"Phase 1D : {_NOMS.get(std, std)}, Z1 = {sd.ObjectiveValue() / 100 if std in (cp_model.OPTIMAL, cp_model.FEASIBLE) else '-'}.")
        if std not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            res["statut"] = "INFEASIBLE" if std == cp_model.INFEASIBLE else "UNKNOWN"
            res["phase"] = "1D"
            res["mode"] = "diagnostic"
            if std == cp_model.INFEASIBLE and P["diagnostic_causes"]:
                res["causes"] = _causes(prep, P, log)
            res["duree_s"] = round(time.time() - t0, 2)
            return res
        z1_star = int(round(sd.ObjectiveValue()))
        indices = modd.valeurs(sd)
        res["phase"] = "1D"
        if z1_star > 0:
            mode = "diagnostic"
        else:
            log("Phase 1D : Z1* = 0, les volumes sont respectés (phase 1 non conclusive dans le temps imparti).")

    # ---------------- Phase 2 : optimisation de Z2 sous Z1 ≤ Z1*
    log(f"Phase 2 : minimisation de Z2 (mode {mode}).")
    mod2 = _Modele(prep, mode, objectif="z2", z1_max=z1_star if mode == "diagnostic" else None)
    s2, st2 = mod2.resoudre(P["t2"], W, seed, indices=indices)
    log(f"Phase 2 : {_NOMS.get(st2, st2)} en {s2.WallTime():.1f}s.")
    if st2 in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        sol = mod2.valeurs(s2)
        res["phase"] = "2"
        res["statut"] = "OPTIMAL" if st2 == cp_model.OPTIMAL else "FEASIBLE"
    else:  # aucune amélioration trouvée : on restitue la solution de la phase 1 / 1D
        sol = indices
        res["statut"] = "FEASIBLE"
        log("Phase 2 : pas de solution dans le temps imparti, solution de la phase précédente conservée.")

    seances, evals = _extraire(prep, sol)
    res["seances"], res["evaluations"] = seances, evals
    res["mode"] = mode
    res["z1"] = z1_star / 100
    res["z2"], res["detail_z2"] = evaluer_z2(prep, seances, evals)
    # G3 : écarts explicites
    if mode == "diagnostic":
        vol = defaultdict(int)
        for r in seances:
            vol[(r["matiere"], r["modalite"])] += r["nb_creneaux"]
        for mat in prep.matieres:
            for md in mat["modalites"]:
                planif = vol[(mat["id"], md["id"])]
                if planif != int(md["T"]):
                    res["ecarts"].append({"sem": mat["sem"], "matiere": mat["id"], "matiere_nom": mat["nom"],
                                          "modalite": md["id"], "modalite_nom": md["nom"], "cible": int(md["T"]),
                                          "planifie": planif, "ecart_creneaux": planif - int(md["T"])})
    res["verification"] = verifier(prep, seances, evals, mode)
    # Programmation fixe : ajoutée telle quelle au planning final, puis contrôle global
    fs, fe = _sorties_fixes(prep)
    seances = sorted(seances + fs, key=lambda r: (r["sem"], r["jour"], r["creneau"]))
    evals = sorted(evals + fe, key=lambda r: (r["sem"], r["jour"], r["creneau"]))
    res["seances"], res["evaluations"] = seances, evals
    res["verification"] += verifier_final(prep, seances, evals)
    if res["verification"]:
        log(f"ATTENTION : {len(res['verification'])} violation(s) détectée(s) par la vérification a posteriori.")
    else:
        log("Vérification a posteriori : toutes les contraintes dures actives sont respectées.")
    res["duree_s"] = round(time.time() - t0, 2)
    return res


def _causes(prep, P, log):
    """Phase 1D infaisable : on relâche une famille à la fois pour désigner la cause (rapport seulement)."""
    familles = [("C07", "disponibilités des professeurs (C07)"),
                ("HEBDO", "une seule séance par semaine pour les disponibilités « chaque semaine »"),
                ("C08", "séances imposées (C08)"),
                ("C06", "un professeur à la fois entre semestres (C06)"),
                ("BLOQUE", "évaluations qui bloquent la journée (C10)"),
                ("REGLES", "règles de placement des évaluations (C10 prérequis, C11, C12, C13)"),
                ("EVAL", "toutes les évaluations (C09 à C13)")]
    out = []
    for code, lib in familles:
        mod = _Modele(prep, "diagnostic", relax=frozenset([code]))
        s, st = mod.resoudre(P["t_causes"], P["workers"], P["seed"])
        ok = st in (cp_model.OPTIMAL, cp_model.FEASIBLE)
        log(f"Analyse des causes : sans {lib} -> {_NOMS.get(st, st)}")
        out.append({"famille": code, "libelle": lib,
                    "resultat": "faisable" if ok else ("infaisable" if st == cp_model.INFEASIBLE else "sans conclusion")})
    return out
