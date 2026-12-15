"""
Adaptateur CPI (sans Django) — fichier Backend/planning/solver_cpi/adapter.py

Transforme la requête de l'interface en `entrees` du solveur (voir cpsat.py). Ne sert qu'aux semestres S1-S4.

Format reçu (« payload ») :
{
  "semestres": [{
      "semestre": "S1", "debut": "2025-09-15", "fin": "2026-01-30",
      "vacances":   [{"start": "2025-11-03", "end": "2025-11-07", "label": "Vacances"}],
      "evenements": [{"name": "Prépa Sem Sc", "start": "2025-10-03", "end": "2025-10-03",
                      "halfDay": "morning|afternoon|both", "creneaux": [3, 4]}],      # creneaux : optionnel (1..4)
      "seances_imposees": [{"date": "2025-09-11", "creneaux": [3, 4], "code": "EXPC"}],
      "fixes": [{"nom": "Mathématiques", "nature": "cours|evaluation", "type_evaluation": "ds|quiz|soutenance|examen",
                 "mode": "date|day|biweekly|monthly|period", "date": "...", "day": "Lundi", "anchor": "...",
                 "modalite": "Cours|TD groupe|..." (cours : partie de la matière, défaut Cours),
                 "monthWeek": 1, "start": "...", "end": "...", "creneaux": [1, 2, 3, 4]}],   # programmation fixe
      "volumes": {"MA": 26, "TDM": 10.5, "DSM": 4, ...},                         # optionnel (DJ / nombre)
      "matieres": [{"nom": "Mathématiques", "modalites": [{"nom": "Cours", "volume_dj": 26},
                                                          {"nom": "TD groupe", "volume_dj": 10.5},
                                                          {"nom": "Examen", "volume_dj": 4}]}],  # optionnel
      "decalage_mer_ven": false
  }],
  "feries": ["2025-11-06", {"date": "2025-11-18", "label": "Fête de l'Indépendance"}],
  "parametres": {"annee_meneuse": "auto", "semaine_suivante": "ouvree", "volumes_stricts": false}
}
Les volumes absents reprennent patterns.VOLUMES_DEFAUT (légendes des PDF).
"""
from __future__ import annotations

import unicodedata
from datetime import date, timedelta


PERIODES = {"morning": (0, 1), "matin": (0, 1), "afternoon": (2, 3), "apres_midi": (2, 3),
            "both": (0, 1, 2, 3), None: (0, 1, 2, 3), "": (0, 1, 2, 3)}


def _d(s):
    return date.fromisoformat(str(s)[:10])


def _sa(s):
    return "".join(c for c in unicodedata.normalize("NFD", str(s or "").lower()) if unicodedata.category(c) != "Mn")


def _jours(debut, fin):
    d = _d(debut)
    fin = _d(fin or debut)
    while d <= fin:
        yield d
        d += timedelta(days=1)


def code_modalite(nom_matiere, nom_modalite):
    """Correspondance catalogue -> code du pattern (None si la modalité n'est pas planifiée par le CPI)."""
    m, mo = _sa(nom_matiere), _sa(nom_modalite)
    examen = "examen" in mo or mo.startswith("ds")
    # matière TD distincte du cours (« Maths TD S1-S2 », « Physique TD S3-S4 »)
    td = "td" in mo or "td" in m.split()
    if "exp" in m and "phys" in m:
        return "EXPC" if mo.startswith("cours") else "EXP"
    if "phys" in m:
        return "DSP" if examen else ("TDP" if td else "PH")
    if "math" in m:
        return "DSM" if examen else ("TDM" if td else "MA")
    if "info" in m:
        return "EXAMEN_INFO" if examen else "INF"
    if "projet" in m:
        return None if "soutenance" in mo else "PI"
    if "franc" in m:
        return None if examen else "FR"
    if "angl" in m:
        return None if examen else "AN"
    return None


def volumes_depuis_matieres(matieres):
    vol = {}
    for mat in matieres or []:
        for mod in mat.get("modalites", []):
            code = code_modalite(mat.get("nom"), mod.get("nom"))
            dj = mod.get("volume_dj")
            if code is None or dj in (None, "", "-"):
                continue
            dj = float(str(dj).replace(",", "."))
            if code in ("DSM", "DSP"):
                vol[code] = int(round(dj))                   # 1 DS = 1 demi-journée
            elif code == "EXAMEN_INFO":
                # 1,5 DJ = DS Info (0,5 DJ) + Examen final (1 DJ), comme en S1/S3/S4
                vol["DSI"] = 1 if dj in (0.5, 1.5) else 0
                vol["EXI"] = 1 if dj >= 1 else 0
            else:
                vol[code] = dj
    return vol


def construire_entrees(payload):
    feries = {}
    for f in payload.get("feries", []) or []:
        if isinstance(f, dict):
            feries[_d(f["date"])] = f.get("label") or "Férié"
        else:
            feries[_d(f)] = "Férié"
    # Même période (S1/S3, S2/S4) : un semestre sans vacances ni événements reprend ceux de l'autre année
    # (règle confirmée : S2 prend les événements de S4).
    jumeaux = {"S1": "S3", "S3": "S1", "S2": "S4", "S4": "S2"}
    par_nom = {str(s["semestre"]).upper(): s for s in payload.get("semestres", [])}
    for nom, s in par_nom.items():
        j = par_nom.get(jumeaux.get(nom))
        if j and not s.get("vacances") and not s.get("evenements"):
            s["vacances"], s["evenements"] = j.get("vacances") or [], j.get("evenements") or []
    semestres = []
    for s in payload.get("semestres", []):
        fermes = {}

        def fermer(d, creneaux, lib):
            fermes.setdefault(d.isoformat(), {}).update({str(c): lib for c in creneaux})

        for d, lib in feries.items():
            if _d(s["debut"]) <= d <= _d(s["fin"]):
                fermer(d, range(4), lib)
        for v in s.get("vacances", []) or []:
            for d in _jours(v.get("start"), v.get("end")):
                fermer(d, range(4), v.get("label") or "Vacances")
        for e in s.get("evenements", []) or []:
            cren = [int(c) - 1 for c in e["creneaux"]] if e.get("creneaux") else PERIODES.get(e.get("halfDay"), (0, 1, 2, 3))
            for d in _jours(e.get("start") or e.get("date"), e.get("end")):
                fermer(d, cren, e.get("name") or "Événement")
        imposes = {}
        for si in s.get("seances_imposees", []) or []:
            for c in si.get("creneaux", [1, 2, 3, 4]):
                imposes.setdefault(_d(si["date"]).isoformat(), {})[str(int(c) - 1)] = si["code"]
        # Fériés hors vacances : la demi-journée prévue par le pattern ce jour-là est réputée enseignée.
        en_vacances = {d for v in s.get("vacances", []) or [] for d in _jours(v.get("start"), v.get("end"))}
        feries_sem = sorted(d.isoformat() for d in feries
                            if _d(s["debut"]) <= d <= _d(s["fin"]) and d not in en_vacances and d.weekday() < 5)
        volumes = volumes_depuis_matieres(s.get("matieres"))
        volumes.update(s.get("volumes") or {})
        alertes = []
        _programmation_fixe(s, fermes, imposes, volumes, alertes)
        semestres.append({"semestre": str(s["semestre"]).upper(), "debut": s["debut"], "fin": s["fin"],
                          "fermes": fermes, "imposes": imposes, "volumes": volumes, "alertes": alertes,
                          "feries": feries_sem,
                          "decalage_mer_ven": bool(s.get("decalage_mer_ven", False))})
    return {"semestres": semestres, "parametres": payload.get("parametres") or {}}


# --------------------------------------------------------------------------------------------------
# Programmation fixe (étape 3) -> séances imposées du pattern CPI
# --------------------------------------------------------------------------------------------------
CODES_GROUPE_TD = {"TDM", "TDP", "EXP"}
JOURS = {"lundi": 0, "mardi": 1, "mercredi": 2, "jeudi": 3, "vendredi": 4}
LIBELLES_EVAL = {"ds": "DS", "quiz": "Quiz", "soutenance": "Soutenance", "examen": "Examen"}


def _dates_fixe(f, debut, fin):
    """Dates ouvrées couvertes par une programmation fixe (mêmes modes que l'interface)."""
    mode = _sa(f.get("mode"))
    wd = JOURS.get(_sa(f.get("day") or f.get("weekday")))
    res = []
    for d in _jours(debut, fin):
        if d.weekday() > 4:
            continue
        if mode in ("date", "dates"):
            ok = bool(f.get("date")) and _d(f["date"]) == d
        elif mode in ("period", "periode"):
            ok = bool(f.get("start") and f.get("end")) and _d(f["start"]) <= d <= _d(f["end"])
        elif wd != d.weekday():
            ok = False
        elif mode == "biweekly":
            anc = f.get("anchor")
            ok = bool(anc) and d >= _d(anc) and ((d - _d(anc)).days // 7) % 2 == 0
        elif mode == "monthly":
            ok = (d.day - 1) // 7 + 1 == int(f.get("monthWeek") or 1)
        else:                                                    # "day" : chaque semaine
            ok = True
        if ok:
            res.append(d)
    return res


def _code_evaluation(nom, type_eval):
    """DS Maths / Physique / Info et Examen Info existent dans les patterns ; le reste est un bloc libellé."""
    code = code_modalite(nom, "Examen")
    if type_eval == "ds" and code in ("DSM", "DSP"):
        return code
    if code == "EXAMEN_INFO":
        return {"ds": "DSI", "examen": "EXI"}.get(type_eval)
    return None


def _programmation_fixe(s, fermes, imposes, volumes, alertes):
    """Cours fixe : la case reçoit le code de la matière (compté dans son volume : le solveur ne programme que
    le reste). Évaluation fixe : DS / Examen Info avec leur code (le nombre à placer par le solveur diminue
    d'autant), autres évaluations en bloc libellé. Les cases fermées (vacances, fériés, événements) sont
    ignorées et signalées. Les patterns des PDF ne sont pas modifiés : seules les cases fixées leur échappent."""
    nom_sem = str(s["semestre"]).upper()
    for f in s.get("fixes", []) or []:
        nom = f.get("nom") or f.get("subjectName") or "Matière"
        nature = _sa(f.get("nature") or "cours")
        creneaux = sorted({int(c) - 1 for c in (f.get("creneaux") or [1, 2, 3, 4]) if 1 <= int(c) <= 4})
        if nature == "evaluation":
            t = _sa(f.get("type_evaluation"))
            code = _code_evaluation(nom, t)
            libelle = f"{LIBELLES_EVAL.get(t, 'Évaluation')} {nom}"
        else:
            # partie choisie (« Cours », « TD groupe »…) : Maths -> MA ou TDM, Physique Théorique -> PH ou TDP
            partie = f.get("modalite") or "Cours"
            code = code_modalite(nom, partie)
            if code in CODES_GROUPE_TD:
                code = f"{code}/{code}"                 # TD fixé : les deux groupes en TD sur ce créneau
            libelle = nom if _sa(partie).startswith("cours") else f"{nom} {partie}"
        for d in _dates_fixe(f, s["debut"], s["fin"]):
            k = d.isoformat()
            libres = [c for c in creneaux if str(c) not in fermes.get(k, {})]
            if len(libres) < len(creneaux):
                alertes.append(f"{nom_sem} : {libelle} fixé le {k} sur une case fermée (vacances, férié ou "
                               "événement) : créneau(x) ignoré(s).")
            if not libres:
                continue
            deja = [c for c in libres if str(c) in imposes.get(k, {})]
            if deja:
                alertes.append(f"{nom_sem} : {libelle} le {k} remplace une autre séance imposée.")
            for c in libres:
                imposes.setdefault(k, {})[str(c)] = code or f"EVT:{libelle}"
