"""
Solveur CP-SAT du cycle CPI (S1 à S4) — fichier Backend/planning/solver_cpi/cpsat.py

Principe : le solveur ne choisit PAS librement les jours des matières. Chaque case (jour, créneau) d'une
semaine reçoit un contenu pris dans la liste fermée du pattern extrait des PDF de référence (patterns.py),
selon l'année (1A / 2A) et le type de semaine (A / B). Les seules décisions laissées au solveur sont :
  * le type de la première semaine de cours de chaque semestre (ensuite A et B alternent strictement) ;
  * dans les rares cases où les PDF montrent plusieurs contenus (ex. vendredi matin 1A : Maths ou Physique),
    lequel des contenus autorisés est utilisé ;
  * les semaines B qui portent un DS (nombre exact imposé) et la position du DS Info / de l'Examen Info ;
  * les cases laissées vides, uniquement quand le volume de la matière prévue est déjà atteint.

Toutes les règles sont des contraintes dures. L'objectif ne sert qu'à départager des solutions valides
(couvrir les volumes, vider les cases en fin de semestre plutôt qu'au début, suivre le contenu le plus fréquent).

Entrées (dictionnaire, sans Django — voir adapter.py pour la construction depuis l'interface) :
{
  "semestres": [{
      "semestre": "S1",                       # S1..S4 uniquement
      "debut": "2025-09-15", "fin": "2026-01-30",
      "fermes":  {"2025-11-06": {"0": "Marche Verte", "1": "...", "2": "...", "3": "..."}},
      "imposes": {"2025-09-11": {"2": "EXPC", "3": "EXPC"}},   # code de patterns.LIBELLES ou "G1/G2"
      "volumes": {"MA": 26, "TDM": 10.5, ..., "DSM": 4, "DSP": 4, "DSI": 1, "EXI": 1},
      "decalage_mer_ven": false              # true = convention du S2 2023-2024 (voir BILAN)
  }],
  "parametres": {"annee_meneuse": "auto|1A|2A", "semaine_suivante": "ouvree|calendaire",
                 "volumes_stricts": false, "temps_max_s": 30, "workers": 8}
}
"""
from __future__ import annotations

import time
from collections import defaultdict
from datetime import date, timedelta

from ortools.sat.python import cp_model

from . import patterns as P

PARAMETRES_DEFAUT = {
    "annee_meneuse": "auto",        # année dont les DS précèdent d'une semaine ceux de l'autre
    "semaine_suivante": "ouvree",   # règle confirmée : semaines de cours seulement (vacances non comptées).
                                    # "calendaire" (lundi + 7 jours) n'est gardé que pour essai.
    "volumes_stricts": False,       # True : volume non atteint = planning impossible (au lieu d'une alerte)
    "temps_max_s": 30,
    "workers": 8,
    # Semaine du premier DS, toujours un DS de Maths, comptée en semaines du calendrier depuis la semaine
    # de rentrée (1 = semaine contenant la date de début). Règle EMINES, conforme aux PDF S1 2024 et S3 2025 :
    # aucun DS avant ; S1 -> 4e semaine (fin septembre / début octobre), S3 -> 3e semaine, donc la 2A (S3)
    # précède la 1A (S1) d'une semaine. Si cette semaine n'a pas de cours, la semaine de cours suivante.
    "premier_ds": {"S1": 4, "S3": 3},
}

SEMESTRES_CPI = ("S1", "S2", "S3", "S4")


class ControleError(ValueError):
    """Donnée d'entrée qui rend la génération impossible (message explicite pour l'interface)."""


# --------------------------------------------------------------------------------------------------
# Préparation du calendrier
# --------------------------------------------------------------------------------------------------
def _d(s):
    return s if isinstance(s, date) else date.fromisoformat(str(s)[:10])


def _lundi(d):
    return d - timedelta(days=d.weekday())


def _slots(dj):
    return int(round(float(dj or 0) / P.DUREE_CRENEAU_DJ))


class _Semestre:
    """Calendrier d'un semestre : jours ouvrés, créneaux ouverts, semaines actives."""

    def __init__(self, data):
        self.nom = str(data["semestre"]).upper()
        if self.nom not in SEMESTRES_CPI:
            raise ControleError(f"{self.nom} n'est pas un semestre CPI (S1 à S4) : utiliser le solveur CI.")
        self.annee = P.ANNEE_DU_SEMESTRE[self.nom]
        self.periode = P.PERIODE_DU_SEMESTRE[self.nom]
        self.debut, self.fin = _d(data["debut"]), _d(data["fin"])
        if self.fin < self.debut:
            raise ControleError(f"{self.nom} : la date de fin précède la date de début.")
        self.decalage = bool(data.get("decalage_mer_ven", False))
        vol = dict(P.VOLUMES_DEFAUT[self.nom])
        vol.update({k: v for k, v in (data.get("volumes") or {}).items() if v is not None})
        self.volumes = vol
        self.fermes = {_d(k): {int(c): lib for c, lib in v.items()} for k, v in (data.get("fermes") or {}).items()}
        self.imposes = {_d(k): {int(c): code for c, code in v.items()} for k, v in (data.get("imposes") or {}).items()}
        # Jours fériés (hors vacances) : le contenu prévu par le pattern est réputé enseigné (règle EMINES).
        self.feries = {_d(x) for x in (data.get("feries") or [])}

        self.jours = []                       # dates ouvrées (lundi..vendredi) du semestre
        d = self.debut
        while d <= self.fin:
            if d.weekday() < 5:
                self.jours.append(d)
            d += timedelta(days=1)
        # créneau "libre pour le pattern" = ni fermé ni imposé
        self.ouvert = {(d, c): (c not in self.fermes.get(d, {}) and c not in self.imposes.get(d, {}))
                       for d in self.jours for c in range(P.CRENEAUX)}
        semaines = sorted({_lundi(d) for d in self.jours})
        self.semaines_actives = [w for w in semaines
                                 if any(self.ouvert[(w + timedelta(days=j), c)]
                                        for j in range(5) for c in range(P.CRENEAUX)
                                        if (w + timedelta(days=j)) in self.ouvert_jours())]

    def ouvert_jours(self):
        if not hasattr(self, "_oj"):
            self._oj = set(self.jours)
        return self._oj

    def est_ouvert(self, d, c):
        return self.ouvert.get((d, c), False)


# Le premier DS de S3 précède toujours d'une semaine celui de S1 (règle EMINES).
EN_AVANCE_SUR = {"S3": "S1"}


def premiere_semaine_ds(nom, calendriers, par):
    """Lundi de la semaine du premier DS (toujours Maths) du semestre nom, ou None.

    calendriers : {nom: (date de début, [lundis des semaines de cours])}.
    S1 : k-ième semaine du calendrier depuis sa rentrée (premier_ds["S1"] = 4).
    S3 résolu avec S1 : la semaine qui précède le premier DS de S1, même si les rentrées diffèrent ;
    S3 seul : premier_ds["S3"] = 3e semaine depuis sa rentrée."""
    regle = par.get("premier_ds") or {}
    k = int(regle.get(nom) or 0)
    if not k or nom not in calendriers:
        return None
    debut, actives = calendriers[nom]
    ref = EN_AVANCE_SUR.get(nom)
    if ref in calendriers:
        w_ref = premiere_semaine_ds(ref, calendriers, par)
        if w_ref is not None:
            w = w_ref - timedelta(days=7)
            return w if w in actives else None
    cible = _lundi(debut) + timedelta(days=7 * (k - 1))
    return next((w for w in actives if w >= cible), None)


def semaine_premier_ds(s, par, sems=()):
    cal = {x.nom: (x.debut, x.semaines_actives) for x in (list(sems) or [s])}
    cal[s.nom] = (s.debut, s.semaines_actives)
    return premiere_semaine_ds(s.nom, cal, par)


def controles(entrees):
    """Contrôles bloquants avant modélisation. Retourne (bloquants, avertissements)."""
    bloquants, avert = [], []
    sems = []
    for data in entrees.get("semestres", []):
        try:
            sems.append(_Semestre(data))
        except ControleError as e:
            bloquants.append(str(e))
        except (KeyError, ValueError) as e:
            bloquants.append(f"Semestre mal décrit ({data.get('semestre')}) : {e}")
    if not sems and not bloquants:
        bloquants.append("Aucun semestre CPI à générer.")
    vus = defaultdict(list)
    for s in sems:
        vus[s.periode].append(s)
    for per, lst in vus.items():
        annees = [s.annee for s in lst]
        if len(annees) != len(set(annees)):
            bloquants.append(f"Période {per} : deux semestres de la même année dans le même calcul.")
    for s in sems:
        nM, nP = int(s.volumes.get("DSM", 0)), int(s.volumes.get("DSP", 0))
        if not (nM == nP or nM == nP + 1):
            bloquants.append(f"{s.nom} : {nM} DS de Maths et {nP} DS de Physique. L'alternance observée "
                             f"(Maths d'abord, puis Physique, etc.) exige nb DS Maths = nb DS Physique ou +1.")
        inconnus = {c for v in s.imposes.values() for c in v.values()
                    if not str(c).startswith("EVT:") and any(p not in P.LIBELLES for p in P.parties(c))}
        if inconnus:
            bloquants.append(f"{s.nom} : codes imposés inconnus {sorted(inconnus)}.")
        if not s.semaines_actives:
            bloquants.append(f"{s.nom} : aucune semaine de cours ouverte entre {s.debut} et {s.fin}.")
        for code, dj in s.volumes.items():
            if code not in P.LIBELLES:
                avert.append(f"{s.nom} : volume « {code} » ignoré (code inconnu).")
    return sems, bloquants, avert


# --------------------------------------------------------------------------------------------------
# Modèle
# --------------------------------------------------------------------------------------------------
class _Modele:
    def __init__(self, sems, par):
        self.sems, self.par = sems, par
        self.m = cp_model.CpModel()
        self.assump = {}                 # nom de famille de contraintes -> littéral d'hypothèse
        self.x = {}                      # (sem, d, c, valeur) -> BoolVar (contenu placé)
        self.u = {}                      # (sem, d, c, valeur, g) -> BoolVar (demi-créneau de groupe utilisé)
        self.B = {}                      # (sem, lundi) -> BoolVar (semaine B)
        self.vide = {}                   # (sem, d, c) -> expression 0/1
        self.ds = defaultdict(dict)      # sem -> {(d, X): BoolVar début de DS}
        self.cout = []
        self.alertes = []

    def famille(self, nom):
        if nom not in self.assump:
            self.assump[nom] = self.m.NewBoolVar(f"H_{nom}")
        return self.assump[nom]

    # ---------- types de semaine ----------
    def types_semaine(self, s):
        prev = None
        for w in s.semaines_actives:
            b = self.m.NewBoolVar(f"B_{s.nom}_{w}")
            self.B[(s.nom, w)] = b
            if prev is not None:
                self.m.Add(b + prev == 1)            # alternance stricte A/B sur les semaines de cours
            prev = b

    def type_lit(self, s, d, t):
        """Littéral vrai si le jour d du semestre s suit le pattern de type t ('A' ou 'B')."""
        w = _lundi(d)
        b = self.B.get((s.nom, w))
        if b is None:
            return None
        inverse = s.decalage and d.weekday() >= 2      # convention S2 2023-2024 : mer.-ven. décalés
        estB = (t == "B") != inverse
        return b if estB else b.Not()

    # ---------- cases ----------
    def domaines_jour(self, s, d):
        """Pour chaque créneau : {valeur: ([types où autorisée], occurrences)} (+ reports de DS)."""
        res = [dict() for _ in range(P.CRENEAUX)]
        for t in ("A", "B"):
            for c in range(P.CRENEAUX):
                for v, n in P.domaine(s.annee, t, d.weekday(), c):
                    types, occ = res[c].get(v, ([], 0))
                    res[c][v] = (types + [t], occ + n)
        # report du DS quand le mardi B est fermé
        mardi = _lundi(d) + timedelta(days=1)
        mardi_ferme = (mardi not in s.ouvert_jours()) or not (s.est_ouvert(mardi, 2) and s.est_ouvert(mardi, 3))
        if mardi_ferme:
            for (j, cren) in P.REPORTS_DS:
                if d.weekday() == j:
                    for c in cren:
                        for v in ("DSM", "DSP"):
                            res[c][v] = (["B"], 0)
        return res

    def cases(self, s):
        m = self.m
        lundis = {w: i for i, w in enumerate(s.semaines_actives)}
        nact = len(s.semaines_actives)
        for d in s.jours:
            if _lundi(d) not in lundis:
                continue
            doms = self.domaines_jour(s, d)
            rang = lundis[_lundi(d)]
            for c in range(P.CRENEAUX):
                if not s.est_ouvert(d, c):
                    continue
                vals = []
                for v, (types, occ) in doms[c].items():
                    if v == "LIBRE":
                        continue
                    if v in P.BLOCS_DEMI_JOURNEE:
                        partenaire = c ^ 1
                        if not s.est_ouvert(d, partenaire) or v not in doms[partenaire]:
                            continue
                    xv = m.NewBoolVar(f"x_{s.nom}_{d}_{c}_{v}")
                    self.x[(s.nom, d, c, v)] = xv
                    vals.append(xv)
                    if len(types) == 1:
                        report = v in ("DSM", "DSP") and d.weekday() != 1
                        # un DS reporté suit le type du mardi de sa semaine (semaine B), même en mode décalé
                        lit = self.B[(s.nom, _lundi(d))] if report else self.type_lit(s, d, types[0])
                        m.AddImplication(xv, lit)
                    if P.est_groupe(v):
                        for g in (0, 1):
                            ug = m.NewBoolVar(f"u_{s.nom}_{d}_{c}_{v}_{g}")
                            m.AddImplication(ug, xv)
                            self.u[(s.nom, d, c, v, g)] = ug
                        m.AddBoolOr([self.u[(s.nom, d, c, v, 0)], self.u[(s.nom, d, c, v, 1)]]).OnlyEnforceIf(xv)
                    # préférence : contenu le plus fréquent du pattern (départage seulement)
                    occ_max = max(o for vv, (_, o) in doms[c].items())
                    if occ < occ_max:
                        self.cout.append((2, xv))
                    if v in ("DSM", "DSP") and d.weekday() in (2, 3):
                        # report du DS : seulement si nécessaire, et mercredi plutôt que jeudi
                        self.cout.append((20 if d.weekday() == 2 else 23, xv))
                    if v in ("DSM", "DSP") and rang == 0:
                        self.cout.append((50, xv))         # pas de DS dans la semaine de rentrée
                    if v == "DSI":
                        pos = rang / max(1, nact - 1)       # DS Info : au plus près du milieu observé (45 %)
                        self.cout.append((int(abs(pos - 0.45) * 40), xv))
                m.AddAtMostOne(vals)
                vide = m.NewBoolVar(f"vide_{s.nom}_{d}_{c}")
                m.Add(sum(vals) + vide == 1)
                self.vide[(s.nom, d, c)] = vide
                # vider une case : plutôt en fin de semestre
                self.cout.append((1 + (nact - rang), vide))
            # blocs demi-journée : même contenu sur les deux créneaux
            for v in P.BLOCS_DEMI_JOURNEE:
                for c0 in (0, 2):
                    a, b = self.x.get((s.nom, d, c0, v)), self.x.get((s.nom, d, c0 + 1, v))
                    if a is not None and b is not None:
                        m.Add(a == b)
                    elif a is not None:
                        m.Add(a == 0)
                    elif b is not None:
                        m.Add(b == 0)

    # ---------- volumes ----------
    def volumes(self, s):
        m = self.m
        realise = defaultdict(list)          # (code, g) -> liste de termes (g = 0, 1 ; classe : g = None)
        constant = defaultdict(int)
        for (sn, d, c, v), xv in self.x.items():
            if sn != s.nom:
                continue
            if P.est_groupe(v):
                for g, code in enumerate(P.parties(v)):
                    realise[(code, g)].append(self.u[(sn, d, c, v, g)])
            else:
                realise[(v, None)].append(xv)
        for d, cren in s.imposes.items():
            for c, code in cren.items():
                if str(code).startswith("EVT:"):
                    continue
                if P.est_groupe(code):
                    for g, cg in enumerate(P.parties(code)):
                        constant[(cg, g)] += 1
                else:
                    constant[(code, None)] += 1
        # Règle EMINES : la demi-journée qu'une matière aurait eue un jour férié est réputée enseignée.
        # Pour chaque case d'un férié, le contenu le plus fréquent du pattern (selon le type A/B de la
        # semaine) est crédité à sa matière ; rien n'est placé dans la case, qui reste fermée.
        credits = defaultdict(list)          # (code, g) -> littéraux (vrai si le crédit s'applique)
        for d in sorted(s.feries):
            if d not in s.ouvert_jours() or any(c in s.imposes.get(d, {}) for c in range(P.CRENEAUX)):
                continue
            for t in ("A", "B"):
                lit = self.type_lit(s, d, t)
                if lit is None:
                    continue
                for c in range(P.CRENEAUX):
                    dom = P.domaine(s.annee, t, d.weekday(), c)
                    v = max(dom, key=lambda vo: vo[1])[0]
                    if v == "LIBRE" or v in P.EVALUATIONS:
                        continue
                    if P.est_groupe(v):
                        for g, code in enumerate(P.parties(v)):
                            if code not in P.EVALUATIONS:
                                credits[(code, g)].append(lit)
                    else:
                        credits[(v, None)].append(lit)
        self.credits = getattr(self, "credits", {})
        self.realise = getattr(self, "realise", {})
        sat = {}
        for code in P.LIBELLES:
            if code in P.EVALUATIONS:
                continue
            cible = _slots(s.volumes.get(code, 0))
            for g in ((0, 1) if code in P.CODES_GROUPE else (None,)):
                termes = realise.get((code, g), [])
                if constant.get((code, g), 0) > cible:
                    # une séance imposée prime toujours : le volume est relevé et on le signale
                    self.alertes.append(f"{s.nom} : les séances imposées de {P.LIBELLES[code][2]} "
                                        f"({constant[(code, g)] * 0.5:g} DJ) dépassent le volume prévu "
                                        f"({cible * 0.5:g} DJ) ; volume relevé.")
                    cible = constant[(code, g)]
                cred = credits.get((code, g), [])
                self.credits[(s.nom, code, g)] = cred
                expr = sum(termes) + sum(cred) + constant.get((code, g), 0)
                self.realise[(s.nom, code, g)] = (termes, constant.get((code, g), 0), cible)
                m.Add(expr <= cible)                                     # jamais au-delà du programme
                st = m.NewBoolVar(f"sat_{s.nom}_{code}_{g}")
                m.Add(expr >= cible).OnlyEnforceIf(st)
                sat[(code, g)] = st
                if self.par["volumes_stricts"]:
                    m.Add(expr >= cible).OnlyEnforceIf(self.famille(f"volume_{s.nom}_{code}"))
                self.cout.append((-1000, expr))                          # couvrir le volume
        self.sat = getattr(self, "sat", {})
        self.sat.update({(s.nom,) + k: v for k, v in sat.items()})

        def sat_de(code, g):
            if code in P.EVALUATIONS:
                return None
            return sat[(code, g if code in P.CODES_GROUPE else None)]

        # Une case du pattern ne peut rester vide que si la matière prévue a atteint son volume.
        for (sn, d, c, v), xv in list(self.x.items()):
            if sn != s.nom or not P.est_groupe(v):
                continue
            for g, code in enumerate(P.parties(v)):
                st = sat_de(code, g)
                if st is not None:
                    m.AddBoolOr([self.u[(sn, d, c, v, g)], st]).OnlyEnforceIf(xv)
        for d in s.jours:
            for c in range(P.CRENEAUX):
                vide = self.vide.get((s.nom, d, c))
                if vide is None:
                    continue
                for t in ("A", "B"):
                    dom = [v for v, _ in P.domaine(s.annee, t, d.weekday(), c)]
                    if "LIBRE" in dom:
                        continue
                    dom = [v for v in dom if (s.nom, d, c, v) in self.x]   # contenus réellement plaçables
                    lit = self.type_lit(s, d, t)
                    for v in dom:
                        for g, code in enumerate(P.parties(v)):
                            st = sat_de(code, g)
                            if st is not None:
                                m.AddBoolOr([st]).OnlyEnforceIf([vide, lit])

    # ---------- évaluations ----------
    def evaluations(self, s):
        m = self.m
        lundis = s.semaines_actives
        n = len(lundis)
        rang = {w: i for i, w in enumerate(lundis)}
        # Début de DS : premier créneau du bloc
        debut = defaultdict(list)            # (lundi, X) -> [BoolVar]
        for (sn, d, c, v), xv in self.x.items():
            if sn == s.nom and v in ("DSM", "DSP") and c % 2 == 0:
                debut[(_lundi(d), v)].append(xv)
                self.ds[s.nom][(d, v)] = xv
        # DS fixés par l'utilisateur (programmation fixe) : comptés comme des DS déjà placés
        fixes = defaultdict(int)             # (lundi, X) -> nombre ; X = DSM, DSP (début de bloc), DSI, EXI
        for d, cren in s.imposes.items():
            for c, code in cren.items():
                if code in ("DSM", "DSP", "DSI", "EXI") and c % 2 == 0:
                    fixes[(_lundi(d), code)] += 1
        nfix = lambda X: sum(v for (w, XX), v in fixes.items() if XX == X)
        # un DS fixé impose que sa semaine soit une semaine B (le cycle A/B des PDF est conservé)
        h = self.famille(f"DS_fixe_en_semaine_B_{s.nom}")
        for (w, X), v in list(fixes.items()):
            if v and X in ("DSM", "DSP") and (s.nom, w) in self.B:
                m.Add(self.B[(s.nom, w)] == 1).OnlyEnforceIf(h)
        # au plus un DS par semaine (Maths OU Physique)
        for w in lundis:
            m.Add(sum(debut.get((w, "DSM"), []) + debut.get((w, "DSP"), []))
                  + fixes[(w, "DSM")] + fixes[(w, "DSP")] <= 1)
        nM, nP = int(s.volumes.get("DSM", 0)), int(s.volumes.get("DSP", 0))
        h = self.famille(f"nombre_DS_{s.nom}")
        tous = lambda X: [xv for w in lundis for xv in debut.get((w, X), [])]
        m.Add(sum(tous("DSM")) + nfix("DSM") == max(nM, nfix("DSM"))).OnlyEnforceIf(h)
        m.Add(sum(tous("DSP")) + nfix("DSP") == max(nP, nfix("DSP"))).OnlyEnforceIf(h)
        # alternance Maths -> Physique -> Maths ... (cumuls)
        h = self.famille(f"alternance_DS_{s.nom}")
        cM = cP = 0
        self.cumul = getattr(self, "cumul", {})
        for w in lundis:
            cM = cM + sum(debut.get((w, "DSM"), [])) + fixes[(w, "DSM")]
            cP = cP + sum(debut.get((w, "DSP"), [])) + fixes[(w, "DSP")]
            m.Add(cP <= cM).OnlyEnforceIf(h)
            m.Add(cM <= cP + 1).OnlyEnforceIf(h)
            for X, expr in (("DSM", cM), ("DSP", cP)):
                var = m.NewIntVar(0, 50, f"C_{s.nom}_{X}_{w}")
                m.Add(var == expr)
                self.cumul[(s.nom, X, w)] = var
        # Premier DS (Maths) dans la semaine de cours prévue, aucun DS avant (voir PARAMETRES_DEFAUT)
        w0 = semaine_premier_ds(s, self.par, self.sems)
        if w0 is not None:
            h = self.famille(f"premier_DS_{s.nom}")
            for w in lundis:
                if w < w0:
                    m.Add(sum(debut.get((w, "DSM"), []) + debut.get((w, "DSP"), []))
                          + fixes[(w, "DSM")] + fixes[(w, "DSP")] == 0).OnlyEnforceIf(h)
            m.Add(sum(debut.get((w0, "DSM"), [])) + fixes[(w0, "DSM")] == 1).OnlyEnforceIf(h)
        # DS les plus tôt possible parmi les semaines B (case LIBRE en fin de semestre)
        for w in lundis:
            for X in ("DSM", "DSP"):
                for xv in debut.get((w, X), []):
                    self.cout.append((rang[w], xv))
        # DS Info : à la place de la séance d'Informatique (mardi matin A, demi-journée) au milieu du semestre
        dsi = [(d, xv) for (sn, d, c, v), xv in self.x.items() if sn == s.nom and v == "DSI" and c == 0]
        h = self.famille(f"DS_info_{s.nom}")
        m.Add(sum(xv for _, xv in dsi) == max(0, int(s.volumes.get("DSI", 0)) - nfix("DSI"))).OnlyEnforceIf(h)
        lo, hi = P.FENETRE_DS_INFO
        hf = self.famille(f"DS_info_milieu_{s.nom}")
        for d, xv in dsi:
            r = rang[_lundi(d)] / max(1, n - 1)
            if not (lo <= r <= hi):
                m.AddImplication(hf, xv.Not())
        # Examen Info : dernière semaine A (une des deux dernières semaines de cours)
        exi = [(d, c, xv) for (sn, d, c, v), xv in self.x.items() if sn == s.nom and v == "EXI"]
        h = self.famille(f"examen_info_{s.nom}")
        m.Add(sum(xv for _, c, xv in exi if c == 0) == max(0, int(s.volumes.get("EXI", 0)) - nfix("EXI"))).OnlyEnforceIf(h)
        hf = self.famille(f"examen_info_fin_{s.nom}")
        for d, c, xv in exi:
            if rang[_lundi(d)] < n - 2:
                m.AddImplication(hf, xv.Not())

    # ---------- règle inter-années des DS ----------
    def inter_annees(self, s1, s2):
        """s1 = semestre 1A, s2 = semestre 2A de la même période."""
        m = self.m
        mode = self.par["semaine_suivante"]
        meneuse = self.par["annee_meneuse"]
        lead = m.NewBoolVar(f"meneuse_1A_{s1.periode}")       # vrai : la 1A précède la 2A
        if meneuse == "1A":
            m.Add(lead == 1)
        elif meneuse == "2A":
            m.Add(lead == 0)
        self.meneuse = getattr(self, "meneuse", {})
        self.meneuse[s1.periode] = lead
        h = self.famille(f"decalage_DS_inter_annees_{s1.periode}")

        def cumul(s, X, w):
            """Nombre de DS X de s dans les semaines de cours <= w (0 si aucune)."""
            prec = [v for v in s.semaines_actives if v <= w]
            return self.cumul[(s.nom, X, prec[-1])] if prec else 0

        for L, F, lit in ((s1, s2, lead), (s2, s1, lead.Not())):
            for X in ("DSM", "DSP"):
                K = min(int(L.volumes.get(X, 0)), int(F.volumes.get(X, 0)))
                # DS k du meneur en semaine w_k  =>  DS k du suiveur dans la semaine de cours suivante.
                # Forme cumulée : pour toute semaine w du suiveur,
                #   min(nb DS suiveur jusqu'à w, K) = min(nb DS meneur jusqu'à w - 7 jours, K)
                for w in F.semaines_actives:
                    gauche = m.NewIntVar(0, 50, "")
                    m.AddMinEquality(gauche, [self.cumul[(F.nom, X, w)], K])
                    cl = cumul(L, X, w - timedelta(days=7))
                    clv = m.NewIntVar(0, 50, "")
                    m.Add(clv == cl)
                    droite = m.NewIntVar(0, 50, "")
                    m.AddMinEquality(droite, [clv, K])
                    m.Add(gauche == droite).OnlyEnforceIf([lit, h])
                if mode == "calendaire":
                    # le mardi de la semaine suivante doit exister pour le suiveur (pas de saut de vacances)
                    actives_F = set(F.semaines_actives)
                    for (d, XX), xv in self.ds[L.nom].items():
                        if XX == X and _lundi(d) + timedelta(days=7) not in actives_F:
                            m.AddBoolOr([xv.Not()]).OnlyEnforceIf([lit, h])
        # jamais un DS de Maths/Physique le même jour pour les deux années
        h = self.famille(f"DS_jamais_meme_jour_{s1.periode}")
        par_jour = defaultdict(list)
        for s in (s1, s2):
            for (d, X), xv in self.ds[s.nom].items():
                par_jour[d].append(xv)
        for d, lst in par_jour.items():
            if len(lst) > 1:
                m.Add(sum(lst) <= 1).OnlyEnforceIf(h)


def _construire(sems, par):
    M = _Modele(sems, par)
    for s in sems:
        M.types_semaine(s)
        M.cases(s)
    for s in sems:
        M.volumes(s)
        M.evaluations(s)
    par_periode = defaultdict(dict)
    for s in sems:
        par_periode[s.periode][s.annee] = s
    for per, d in par_periode.items():
        if "1A" in d and "2A" in d:
            M.inter_annees(d["1A"], d["2A"])
    M.m.Minimize(sum(w * e for w, e in M.cout))
    return M


# --------------------------------------------------------------------------------------------------
# Résolution
# --------------------------------------------------------------------------------------------------
def resoudre(entrees, parametres=None):
    t0 = time.time()
    par = dict(PARAMETRES_DEFAUT)
    par.update(entrees.get("parametres") or {})
    par.update(parametres or {})
    sems, bloquants, avert = controles(entrees)
    avert = [a for s in entrees.get("semestres", []) for a in s.get("alertes") or []] + list(avert)
    res = {"statut": None, "controles": bloquants, "alertes": list(avert), "ecarts_calendrier": [],
           "seances": [], "grilles": {},
           "semaines": {}, "bilan_volumes": {}, "causes": [], "verification": [], "parametres": par}
    if bloquants:
        res["statut"] = "CONTROLES_BLOQUANTS"
        return res

    M = _construire(sems, par)
    hyp = list(M.assump.values())
    for lit in hyp:
        M.m.Add(lit == 1)
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = float(par["temps_max_s"])
    solver.parameters.num_search_workers = int(par["workers"])
    st = solver.Solve(M.m)
    res["statut"] = solver.StatusName(st)
    res["duree_s"] = round(time.time() - t0, 2)
    res["alertes"] += sorted(set(M.alertes))
    if st in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        _extraire(M, solver, sems, res)
        from .verification import verifier
        res["verification"] = verifier(entrees, res, par)
    elif st == cp_model.INFEASIBLE:
        res["causes"] = diagnostiquer(sems, par)
    return res


def diagnostiquer(sems, par):
    """Familles de règles en conflit (noyau d'hypothèses CP-SAT) + explication lisible."""
    M = _construire(sems, par)
    noms = {lit.Index(): nom for nom, lit in M.assump.items()}
    M.m.AddAssumptions(list(M.assump.values()))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = float(par["temps_max_s"])
    solver.parameters.num_search_workers = 1
    st = solver.Solve(M.m)
    causes = []
    if st == cp_model.INFEASIBLE:
        noyau = [noms[i] for i in solver.SufficientAssumptionsForInfeasibility() if i in noms]
        causes = _noyau_minimal(sems, par, noyau)
    explic = {
        "nombre_DS": "le nombre de DS demandé ne tient pas dans les semaines B disponibles",
        "alternance_DS": "l'alternance Maths/Physique des DS ne peut pas être respectée",
        "decalage_DS_inter_annees": "le DS correspondant de l'autre année tomberait hors des semaines de cours",
        "DS_jamais_meme_jour": "les deux années auraient un DS le même jour",
        "premier_DS": "le premier DS de Maths ne peut pas tomber dans la semaine prévue (S1 : 4e semaine, "
                      "S3 : la semaine précédente) : vérifier le mardi de cette semaine (férié, événement, vacances)",
        "DS_info": "aucune séance d'Informatique (mardi matin, semaine A) disponible pour le DS Info",
        "DS_info_milieu": "aucune séance d'Informatique ouverte au milieu du semestre pour le DS Info",
        "examen_info": "aucune séance d'Informatique (mardi matin, semaine A) disponible pour l'examen",
        "examen_info_fin": "la dernière séance d'Informatique du semestre (semaine A) n'est pas ouverte",
        "volume": "le calendrier n'offre pas assez de créneaux du pattern pour ce volume",
    }
    out = []
    for c in causes or ["conflit non localisé (augmenter temps_max_s)"]:
        cle = next((k for k in sorted(explic, key=len, reverse=True) if c.startswith(k)), None)
        out.append({"regle": c, "explication": explic.get(cle, "")})
    out += capacites(sems)
    return out


def _noyau_minimal(sems, par, noyau):
    """Réduit le noyau : retire chaque famille dont l'absence laisse le problème impossible.
    Il ne reste que les règles réellement en conflit (affichage lisible)."""
    garde = list(noyau)
    for nom in list(noyau):
        essai = [n for n in garde if n != nom]
        M = _construire(sems, par)
        for n in essai:
            M.m.Add(M.assump[n] == 1)
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = 5.0
        solver.parameters.num_search_workers = 8
        if solver.Solve(M.m) == cp_model.INFEASIBLE:
            garde = essai
    return garde


def capacites(sems):
    """Capacité maximale du pattern par matière (diagnostic) : créneaux où le code est autorisé."""
    out = []
    for s in sems:
        cap = defaultdict(int)
        for d in s.jours:
            for c in range(P.CRENEAUX):
                if not s.est_ouvert(d, c):
                    continue
                vus = set()
                for t in ("A", "B"):
                    for v, _ in P.domaine(s.annee, t, d.weekday(), c):
                        for g, code in enumerate(P.parties(v)):
                            vus.add((code, g if code in P.CODES_GROUPE else None))
                for k in vus:
                    cap[k] += 1
        for (code, g), n in sorted(cap.items(), key=lambda kv: kv[0][0]):
            if code in P.EVALUATIONS or code == "LIBRE":
                continue
            besoin = _slots(s.volumes.get(code, 0))
            if besoin > n:
                out.append({"regle": f"capacite_{s.nom}_{code}", "explication":
                            f"{s.nom} {P.LIBELLES[code][2]}{'' if g is None else f' G{g + 1}'} : "
                            f"{besoin * 0.5:g} DJ demandées, au plus {n * 0.5:g} DJ possibles avec ce pattern"})
    return out


def _extraire(M, solver, sems, res):
    choisi = {}
    for (sn, d, c, v), xv in M.x.items():
        if solver.Value(xv):
            choisi[(sn, d, c)] = v
    for s in sems:
        grille = {}
        types = {}
        for w in s.semaines_actives:
            types[w.isoformat()] = "B" if solver.Value(M.B[(s.nom, w)]) else "A"
        res["semaines"][s.nom] = types
        for d in s.jours:
            ligne = []
            for c in range(P.CRENEAUX):
                lib = s.fermes.get(d, {}).get(c)
                if lib is not None:
                    ligne.append({"type": "ferme", "libelle": lib})
                    continue
                if c in s.imposes.get(d, {}):
                    code = s.imposes[d][c]
                    ligne.append(_cellule(s, d, c, code, (True, True), impose=True))
                    continue
                code, us = choisi.get((s.nom, d, c)), (True, True)
                if code and P.est_groupe(code):
                    us = tuple(bool(solver.Value(M.u[(s.nom, d, c, code, g)])) for g in (0, 1))
                ligne.append(_cellule(s, d, c, code, us) if code else {"type": "vide", "libelle": ""})
            grille[d.isoformat()] = ligne
        res["grilles"][s.nom] = grille
        for dstr, ligne in grille.items():
            for c, cel in enumerate(ligne):
                for sea in cel.get("seances", []):
                    res["seances"].append(dict(sea, semestre=s.nom, annee=s.annee, date=dstr, creneau=c + 1,
                                               jour=P.JOURS[date.fromisoformat(dstr).weekday()]))
        bilan = {}
        for (sn, code, g), (termes, const, cible) in M.realise.items():
            if sn != s.nom or (cible == 0 and not termes and not const):
                continue
            credit = sum(1 for lit in M.credits.get((sn, code, g), []) if solver.BooleanValue(lit))
            fait = sum(solver.Value(t) for t in termes) + const + credit
            cle = code if g is None else f"{code}_G{g + 1}"
            bilan[cle] = {"prevu_dj": cible * 0.5, "place_dj": fait * 0.5, "ferie_dj": credit * 0.5}
            if fait < cible:
                # Le solveur place le maximum possible : l'écart vient du calendrier (fériés, vacances,
                # événements) et est accepté tel quel. Information, pas une alerte.
                res["ecarts_calendrier"].append(
                    f"{s.nom} : {P.LIBELLES[code][2]}{'' if g is None else f' G{g + 1}'} "
                    f"{fait * 0.5:g} DJ sur {cible * 0.5:g} DJ")
        for X in ("DSM", "DSP", "DSI", "EXI"):
            n = sum(1 for (sn, d, c), v in choisi.items()
                    if sn == s.nom and v == X and c % 2 == 0)
            n += sum(1 for d, cren in s.imposes.items() for c, code in cren.items() if code == X and c % 2 == 0)
            bilan[X] = {"prevu": int(s.volumes.get(X, 0)), "place": n}
        res["bilan_volumes"][s.nom] = bilan
    res["annee_meneuse"] = {per: ("1A" if solver.Value(v) else "2A") for per, v in getattr(M, "meneuse", {}).items()}


def _cellule(s, d, c, code, us, impose=False):
    if str(code).startswith("EVT:"):
        return {"type": "evenement", "libelle": code[4:], "seances": []}
    seances = []
    if P.est_groupe(code):
        libs = []
        for g, cg in enumerate(P.parties(code)):
            if not us[g]:
                libs.append(f"G{g + 1}: —")
                continue
            mat, mod, lib = P.LIBELLES[cg]
            libs.append(f"G{g + 1}: {lib}")
            seances.append({"code": cg, "matiere": mat, "modalite": mod, "groupe": f"G{g + 1}",
                            "libelle": lib, "impose": impose})
        return {"type": "groupes", "code": code, "libelle": " / ".join(libs), "seances": seances}
    mat, mod, lib = P.LIBELLES[code]
    return {"type": "classe", "code": code, "libelle": lib,
            "seances": [{"code": code, "matiere": mat, "modalite": mod, "groupe": "Classe", "libelle": lib,
                         "impose": impose}]}
