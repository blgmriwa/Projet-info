"""
Adaptateur (sans Django) : transforme les données envoyées par l'interface React (ou lues en base)
en dictionnaire `entrees` du solveur (voir cpsat.py).

Une requête = UN calendrier d'exécution (E03) : {S5, S7} ou {S6, S8}, avec les mêmes dates.

Format reçu (« payload ») :
{
  "semestres": [{
      "semestre": "S6", "debut": "2027-02-01", "fin": "2027-06-18",
      "vacances":   [{"start": "...", "end": "..."}],
      "evenements": [{"name": "Forum", "start": "...", "end": "...", "halfDay": "morning|afternoon|both"}],
      "fixes": [{"subjectId": 145, "mode": "day|period|biweekly|monthly|dates", "day": "Lundi",
                 "anchor": "2027-02-01", "monthWeek": 1, "start": "...", "end": "...", "date": "...",
                 "creneau": 1..4 (optionnel), "periode": "morning|afternoon" (optionnel),
                 "modalite_id": "145-0" (optionnel)}],
      "matieres": [{
          "id": 145, "nom": "Mathématiques", "coefficient": 3,
          "professeur_id": 12,
          "modalites":   [{"id": "145-cours", "nom": "Cours", "volume_dj": 14.5, "L": 2}],
          "evaluations": [{"id": "145-q", "type": "quiz|ds|soutenance|examen|autre", "nombre": 3, "duree": 1,
                           "regle": "libre|apres_progress|apres_enseignement|periode", "seuil": 30,
                           "bloque_journee": false, "date_debut": null, "date_fin": null,
                           "ecart_min": null, "requis": [146]}]
      }]
  }],
  "feries": ["2027-03-20"],
  "professeurs": [{"id": 12,
                   "disponibilites": [{"mode": "weekly|biweekly|monthly|dates|hebdomadaire",
                                       "weekday": "Lundi", "period": "morning|afternoon|matin|apres_midi",
                                       "anchor": "...", "monthWeek": 1, "date": "...",
                                       "date_debut": "...", "date_fin": "...", "disponible": true}],
                   "preferences": [ même format : créneaux que le professeur préfère éviter (S06) ]}]
}

Programmation fixe (nouveau format, champ « nature ») : chaque entrée de "fixes" peut porter
  "nature": "cours" | "evaluation", "type_evaluation": "soutenance|quiz|ds|examen" (si évaluation),
  "mode": "date|day|biweekly|monthly|period", "date": "...", "creneaux": [1, 2, 3, 4].
Ces séances sont PRÉ-PLACÉES (entrees["prefixes"]) : le solveur les garde telles quelles, les retire du
volume restant à programmer (cours) et bloque leurs créneaux (semestre et professeur). Les entrées sans
« nature » gardent l'ancien sens C08 (« au moins une séance ce jour-là »).

Disponibilités (P06), modes acceptés : weekly / biweekly / monthly (jour + period), dates (date + period),
periode (date_debut + date_fin, toujours la journée complète). period : morning | afternoon | both
(both = journée complète = les 4 créneaux). Règle de combinaison : voir _dispo_prof().

P06 (règle d'absence) : une ligne `disponible: true` (valeur par défaut, c'est ce que saisit l'interface)
décrit un créneau DISPONIBLE ; dès qu'un professeur en a au moins une, il n'est disponible que là.
Une ligne `disponible: false` décrit une INDISPONIBILITÉ. Un professeur sans aucune ligne est
disponible partout (K06, avertissement).
"""
from __future__ import annotations

import unicodedata
from datetime import date, timedelta

from .commun import CRENEAUX

JOURS_SEMAINE = {"lundi": 0, "mardi": 1, "mercredi": 2, "jeudi": 3, "vendredi": 4}
PERIODES = {"morning": (0, 1), "matin": (0, 1), "afternoon": (2, 3), "apres_midi": (2, 3),
            "both": (0, 1, 2, 3), "journee": (0, 1, 2, 3), None: (0, 1, 2, 3), "": (0, 1, 2, 3)}


def _d(s):
    return date.fromisoformat(str(s)[:10])


def _sans_accent(s):
    return "".join(c for c in unicodedata.normalize("NFD", str(s or "").lower()) if unicodedata.category(c) != "Mn")


def _plage(debut, fin):
    d = debut
    while d <= fin:
        yield d
        d += timedelta(days=1)


def _lundi(d):
    return d - timedelta(days=d.weekday())


def _regle_couvre(a, jour, creneau):
    """La ligne (disponibilité, préférence ou séance fixe) couvre-t-elle (jour, créneau) ?"""
    per = a.get("period", a.get("plage", a.get("periode")))
    if _sans_accent(a.get("mode")) in ("periode", "period"):
        per = "both"                                            # période précise : toute la journée
    if creneau not in PERIODES.get(per, (0, 1, 2, 3)):
        return False
    return _regle_jour(a, jour)


def _regle_jour(a, jour):
    mode = _sans_accent(a.get("mode"))
    wd = JOURS_SEMAINE.get(_sans_accent(a.get("weekday", a.get("jour", a.get("day", "")))))
    if mode == "dates":
        if a.get("date"):
            return _d(a["date"]) == jour
        if a.get("date_debut") and a.get("date_fin"):
            return _d(a["date_debut"]) <= jour <= _d(a["date_fin"])
        return False
    if mode == "date":                                          # séance fixe à une date précise
        return bool(a.get("date")) and _d(a["date"]) == jour
    if mode in ("period", "periode"):                           # « du ... au ... » (fixe ou disponibilité)
        deb, fin = a.get("date_debut") or a.get("start"), a.get("date_fin") or a.get("end")
        return bool(deb and fin) and _d(deb) <= jour <= _d(fin)
    if wd != jour.weekday():
        return False
    if mode in ("weekly", "hebdomadaire", "day"):
        return True
    if mode == "biweekly" and a.get("anchor"):
        anc = _lundi(_d(a["anchor"]))
        # la date de référence est la PREMIÈRE semaine concernée : rien avant
        return _lundi(jour) >= anc and ((_lundi(jour) - anc).days // 7) % 2 == 0
    if mode == "monthly":
        return (jour.day - 1) // 7 + 1 == int(a.get("monthWeek") or 1)
    return False


def _dispo_prof(lignes, jours):
    """Règle de combinaison des disponibilités d'UN professeur (P06), sans ambiguïté :
      1. aucune ligne                  -> disponible partout (la fonction n'est pas appelée) ;
      2. lignes « disponible »         -> UNION : un créneau est ouvert dès qu'une ligne le couvre,
         qu'elle soit récurrente (jour), ponctuelle (date) ou une période. Une date précise incluse dans
         une période ne restreint donc jamais la période, elle est simplement redondante ;
      3. lignes « disponible: false »  -> indisponibilité explicite (API uniquement) : prioritaire sur tout.
    """
    oui = [a for a in lignes if a.get("disponible", True)]
    non = [a for a in lignes if not a.get("disponible", True)]
    return [int((not oui or any(_regle_couvre(a, d, k) for a in oui)) and not any(_regle_couvre(a, d, k) for a in non))
            for d in jours for k in range(CRENEAUX)]


TYPES_FIXES = {"soutenance": "soutenance", "quiz": "quiz", "ds": "ds", "examen": "examen", "exam": "examen"}


def _creneaux_fixe(f):
    """Créneaux (0..3) d'une programmation fixe : liste explicite, sinon plage, sinon journée complète."""
    if f.get("creneaux"):
        return sorted({int(c) - 1 for c in f["creneaux"] if 1 <= int(c) <= CRENEAUX})
    return list(PERIODES.get(f.get("periode", f.get("period", f.get("plage"))), (0, 1, 2, 3)))


def _blocs(creneaux):
    """[0, 1, 3] -> [(0, 2), (3, 1)] : créneaux consécutifs regroupés (départ, longueur)."""
    blocs = []
    for k in sorted(creneaux):
        if blocs and blocs[-1][0] + blocs[-1][1] == k:
            blocs[-1] = (blocs[-1][0], blocs[-1][1] + 1)
        else:
            blocs.append((k, 1))
    return blocs


def construire_entrees(payload):
    """Renvoie le dictionnaire `entrees` du solveur. Les problèmes de données sont rangés dans
    entrees["controles"] (niveau bloquant / avertissement) au lieu de lever une exception."""
    ctl = []

    def c(id_, niveau, msg, **kw):
        ctl.append({"id": id_, "niveau": niveau, "message": msg, **kw})

    sems = payload.get("semestres") or []
    if not sems:
        c("E04", "bloquant", "Aucun semestre dans la requête.")
        return {"jours": [], "lib": {}, "dispo_prof": {}, "pref_prof": {}, "fixes": [], "matieres": [],
                "meta": {"feries_nb": 0}, "controles": ctl}
    debut, fin = _d(sems[0]["debut"]), _d(sems[0]["fin"])
    for s in sems[1:]:
        if (_d(s["debut"]), _d(s["fin"])) != (debut, fin):
            c("E03", "bloquant", "Les semestres d'une même exécution doivent avoir les mêmes dates (E03).")
    noms = [str(s["semestre"]).upper().replace("SEMESTRE", "").strip() for s in sems]
    noms = [n if n.startswith("S") else f"S{n}" for n in noms]
    if len(set(noms)) != len(noms):
        c("E03", "bloquant", f"Semestre présent deux fois dans la requête : {noms}.")

    jours = [d for d in _plage(debut, fin) if d.weekday() < 5]       # P11 : lundi à vendredi
    index = {d: i for i, d in enumerate(jours)}
    N = len(jours) * CRENEAUX
    feries = {_d(f.get("date") if isinstance(f, dict) else f) for f in payload.get("feries", [])}

    # ---- P01 : Lib(d, c) par semestre (vacances, fériés, événements)
    lib = {}
    feries_cours = {}        # semestre -> fériés hors vacances : un cours fixé ce jour-là est réputé fait
    for s, nom in zip(sems, noms):
        L = [1] * N
        bloques = []
        en_vacances = {d for v in s.get("vacances", []) if v.get("start") and v.get("end")
                       for d in _plage(_d(v["start"]), _d(v["end"]))}
        feries_cours[nom] = {d for d in feries if d not in en_vacances}
        for v in s.get("vacances", []):
            if not v.get("start") or not v.get("end"):
                c("P01", "bloquant", f"{nom} : période de vacances sans dates.")
                continue
            bloques.append((_d(v["start"]), _d(v["end"]), (0, 1, 2, 3)))
        for e in s.get("evenements", []):
            if not e.get("start") or not e.get("end"):                           # K08
                c("K08", "bloquant", f"{nom} : événement « {e.get('name', '?')} » sans date de début ou de fin.")
                continue
            if _d(e["end"]) < _d(e["start"]):
                c("K08", "bloquant", f"{nom} : événement « {e.get('name', '?')} » : fin avant début.")
                continue
            bloques.append((_d(e["start"]), _d(e["end"]), PERIODES.get(e.get("halfDay", "both"), (0, 1, 2, 3))))
        for d in feries:
            bloques.append((d, d, (0, 1, 2, 3)))
        for a, b, creneaux in bloques:
            for d in _plage(max(a, debut), min(b, fin)):
                if d in index:
                    for k in creneaux:
                        L[index[d] * CRENEAUX + k] = 0
        lib[nom] = L

    # ---- P06 : disponibilités ; S06 : préférences
    dispo_prof, pref_prof = {}, {}
    prio_prof, succ_prof = {}, {}
    hebdo_prof = []          # professeurs ayant une disponibilité « chaque semaine » : une séance par semaine
    for p in payload.get("professeurs", []):
        pid = str(p["id"])
        lignes = p.get("disponibilites") or []
        if lignes:
            dispo_prof[pid] = _dispo_prof(lignes, jours)
            oui = [a for a in lignes if a.get("disponible", True)]
            if any(_sans_accent(a.get("mode")) in ("weekly", "hebdomadaire", "day") for a in oui):
                hebdo_prof.append(pid)
            # Disponibilités ponctuelles (période, date précise, chaque mois) : créneaux à remplir en priorité.
            prio = [a for a in oui if _sans_accent(a.get("mode")) in ("dates", "date", "period", "periode", "monthly")]
            if prio:
                prio_prof[pid] = [int(any(_regle_couvre(a, d, k) for a in prio)) for d in jours for k in range(CRENEAUX)]
            # Préférence « séances successives » : jours couverts et demi-journée choisie.
            succ = [a for a in oui if a.get("successif") or a.get("successive")]
            if succ:
                lst = []
                for i, d in enumerate(jours):
                    cr = sorted({k for a in succ
                                 for k in PERIODES.get(a.get("successif_plage") or a.get("successivePart") or "both",
                                                       (0, 1, 2, 3))
                                 if _regle_couvre(a, d, k)})
                    if cr:
                        lst.append([i, cr])
                if lst:
                    succ_prof[pid] = lst
        prefs = p.get("preferences") or []
        if prefs:
            pref_prof[pid] = [int(any(_regle_couvre(a, d, k) for a in prefs)) for d in jours for k in range(CRENEAUX)]
        # Préférence matin / après-midi d'une disponibilité : sur les jours qu'elle couvre, l'autre
        # demi-journée est pénalisée (S06, préférence souple).
        pref_lignes = [a for a in lignes if a.get("disponible", True)
                       and (a.get("preference_plage") or a.get("preferencePlage")) in ("morning", "afternoon")]
        if pref_lignes:
            pen = pref_prof.get(pid) or [0] * N
            for i, d in enumerate(jours):
                for a in pref_lignes:
                    if not _regle_jour(a, d):
                        continue
                    evite = (2, 3) if (a.get("preference_plage") or a.get("preferencePlage")) == "morning" else (0, 1)
                    for k in evite:
                        pen[i * CRENEAUX + k] = 1
            pref_prof[pid] = pen

    def jour_index(d, apres):
        """Premier jour ouvré >= d (apres=True) ou dernier jour ouvré <= d (apres=False)."""
        cand = [i for j, i in index.items() if (j >= d if apres else j <= d)]
        return (min if apres else max)(cand) if cand else (len(jours) if apres else -1)

    # ---- Matières, modalités, évaluations
    matieres, fixes, prefixes = [], [], []
    for s, nom in zip(sems, noms):
        for mt in s.get("matieres", []):
            mid = f"{nom}:{mt['id']}"
            prof = mt.get("professeur_id")
            profs = mt.get("professeurs_ids") or ([prof] if prof is not None else [])
            modalites = []
            for md in mt.get("modalites", []):
                T2 = float(md.get("volume_dj") or 0) * 2                          # P04 : T = 2 × DJ
                if abs(T2 - round(T2)) > 1e-9:
                    c("K02", "bloquant", f"{mt['nom']} / {md['nom']} : volume {md['volume_dj']} DJ n'est pas un multiple "
                                         "de 0,5 DJ (un créneau).", matiere=mid)
                modalites.append({"id": str(md["id"]), "nom": md["nom"], "L": int(md.get("L") or 2), "T": int(round(T2))})
            evaluations = []
            for e in mt.get("evaluations", []):
                fen = None
                if e.get("date_debut") or e.get("date_fin"):
                    fen = [jour_index(_d(e["date_debut"]), True) if e.get("date_debut") else 0,
                           jour_index(_d(e["date_fin"]), False) if e.get("date_fin") else len(jours) - 1]
                seuil = e.get("seuil")
                if isinstance(seuil, str) and seuil.strip():
                    seuil = float(seuil.replace(",", "."))
                evaluations.append({
                    "id": str(e["id"]), "type": str(e.get("type", "")).lower(), "n": int(e.get("nombre") or 1),
                    "L": int(e.get("duree") or 0), "regle": e.get("regle") or "libre", "seuil": seuil,
                    "bloque_journee": bool(e.get("bloque_journee")), "fenetre": fen,
                    "ecart_min": e.get("ecart_min"),
                    "requis": [f"{nom}:{r}" for r in e.get("requis") or []]})
            matieres.append({
                "id": mid, "nom": mt["nom"], "sem": nom, "coef": float(mt.get("coefficient") or 0),
                "prof": str(prof) if prof is not None else None,
                "profs": [str(x) for x in profs],
                "modalites": modalites, "evaluations": evaluations})

        # ---- P07 / C08 : séances imposées (programmation fixe) développées en dates
        for f in s.get("fixes", []):
            mid = f"{nom}:{f.get('subjectId', f.get('matiere_id'))}"
            src = f.get("nom") or f.get("subjectName") or mid
            nature = _sans_accent(f.get("nature") or f.get("kind"))
            if nature in ("cours", "evaluation"):
                _prefixer(f, nature, mid, src, nom, jours, index, lib, prefixes, c, feries_cours.get(nom, set()))
                continue
            per = f.get("periode", f.get("period"))
            hit = 0
            for d in jours:
                if not _regle_jour(f, d):
                    continue
                i = index[d]
                slots = [k for k in PERIODES.get(per, (0, 1, 2, 3))
                         if not f.get("creneau") or k == int(f["creneau"]) - 1]
                if not any(lib[nom][i * CRENEAUX + k] for k in slots):
                    # Occurrence d'une règle récurrente tombant sur une période bloquée : ignorée (signalée).
                    if _sans_accent(f.get("mode")) == "dates":
                        c("K09", "bloquant", f"{src} : séance imposée le {d} sur une période bloquée.", matiere=mid)
                    else:
                        c("K09", "info", f"{src} : occurrence du {d} ignorée (période bloquée).", matiere=mid)
                    continue
                fixes.append({"matiere": mid, "modalite": f.get("modalite_id"), "jour": i,
                              "creneau": int(f["creneau"]) if f.get("creneau") else None,
                              "periode": per if per in ("morning", "afternoon", "matin", "apres_midi") else None,
                              "source": src})
                hit += 1
            if not hit:
                c("K09", "avertissement", f"{src} : la programmation fixe ne produit aucune séance dans la période.",
                  matiere=mid)

    return {
        "jours": [d.isoformat() for d in jours],
        "lib": lib,
        "dispo_prof": dispo_prof,
        "pref_prof": pref_prof,
        "prio_prof": prio_prof,
        "succ_prof": succ_prof,
        "hebdo_prof": hebdo_prof,
        "fixes": fixes,
        "prefixes": prefixes,
        "meta": {"feries_nb": len(feries), "debut": debut.isoformat(), "fin": fin.isoformat()},
        "matieres": matieres,
        "controles": ctl,
    }


def _prefixer(f, nature, mid, src, nom, jours, index, lib, prefixes, c, feries=frozenset()):
    """Programmation fixe « Cours » ou « Évaluation » -> séances pré-placées (contraintes dures).
    Une occurrence récurrente qui tombe sur une période bloquée (vacances, événement) est ignorée
    et signalée ; une date précise sur une période bloquée est bloquante.
    Règle EMINES : un cours récurrent (ou une période) qui tombe un jour férié est réputé enseigné ;
    ses créneaux sont décomptés du volume sans être placés (« credit_ferie »)."""
    type_eval = None
    if nature == "evaluation":
        type_eval = TYPES_FIXES.get(_sans_accent(f.get("type_evaluation") or f.get("evaluationType")))
        if type_eval is None:
            c("K09", "bloquant", f"{src} : type d'évaluation fixe « {f.get('type_evaluation')} » inconnu "
                                 "(soutenance, quiz, DS, examen).", matiere=mid)
            return
    creneaux = _creneaux_fixe(f)
    if not creneaux:
        c("K09", "bloquant", f"{src} : programmation fixe sans créneau.", matiere=mid)
        return
    ponctuel = _sans_accent(f.get("mode")) in ("date", "dates")
    hit = 0
    for d in jours:
        if not _regle_jour(f, d):
            continue
        i = index[d]
        bloques = [k for k in creneaux if not lib[nom][i * CRENEAUX + k]]
        if bloques and nature == "cours" and not ponctuel and d in feries:
            for k0, n in _blocs(creneaux):
                prefixes.append({"matiere": mid, "sem": nom, "nature": "seance", "jour": i, "creneau": k0 + 1,
                                 "nb_creneaux": n, "modalite": f.get("modalite_id"), "source": src,
                                 "credit_ferie": True})
            c("K09", "info", f"{src} : le {d} est férié ; les {len(creneaux) * 0.5:g} DJ prévues ce jour-là "
                             "sont comptées comme enseignées.", matiere=mid)
            hit += 1
            continue
        if bloques:
            msg = f"{src} : le {d} tombe sur une période bloquée (vacances, férié ou événement)"
            if ponctuel:
                c("K09", "bloquant", msg + ".", matiere=mid)
            else:
                c("K09", "info", msg + " : occurrence ignorée.", matiere=mid)
            continue
        for k0, n in _blocs(creneaux):
            prefixes.append({"matiere": mid, "sem": nom, "nature": "seance" if nature == "cours" else type_eval,
                             "jour": i, "creneau": k0 + 1, "nb_creneaux": n,
                             "modalite": f.get("modalite_id"), "source": src})
        hit += 1
    if not hit:
        c("K09", "avertissement", f"{src} : la programmation fixe ne produit aucune séance dans la période.",
          matiere=mid)
