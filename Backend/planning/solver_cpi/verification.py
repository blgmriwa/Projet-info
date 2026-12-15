"""
Vérification a posteriori d'un planning CPI — fichier Backend/planning/solver_cpi/verification.py

Contrôle indépendant du modèle CP-SAT : on relit les grilles produites et on vérifie chaque règle du pattern.
Retourne la liste des violations (vide = planning conforme). Utilisé par resoudre() et par les tests.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from . import patterns as P


def _lundi(d):
    return d - timedelta(days=d.weekday())


def _type_effectif(sem_data, types, d):
    t = types.get(_lundi(d).isoformat())
    if t is None:
        return None
    if sem_data.get("decalage_mer_ven") and d.weekday() >= 2:
        return "A" if t == "B" else "B"
    return t


def verifier(entrees, res, par=None):
    par = par or {}
    viol = []
    donnees = {str(s["semestre"]).upper(): s for s in entrees["semestres"]}
    ds_par_sem = {}
    from .cpsat import premiere_semaine_ds
    calendriers = {nom: (date.fromisoformat(str(donnees[nom]["debut"])[:10]),
                         sorted(date.fromisoformat(x) for x in res["semaines"][nom]))
                   for nom in res["grilles"]}
    for nom, grille in res["grilles"].items():
        sd = donnees[nom]
        annee = P.ANNEE_DU_SEMESTRE[nom]
        types = res["semaines"][nom]
        bilan = res["bilan_volumes"][nom]
        # 1. alternance stricte A/B des semaines de cours
        suite = [types[k] for k in sorted(types)]
        for a, b in zip(suite, suite[1:]):
            if a == b:
                viol.append(f"{nom} : deux semaines {a} consécutives.")
                break
        ds = []
        for dstr, ligne in sorted(grille.items()):
            d = date.fromisoformat(dstr)
            t = _type_effectif(sd, types, d)
            for c, cel in enumerate(ligne):
                if cel["type"] in ("ferme", "evenement") or any(s.get("impose") for s in cel.get("seances", [])):
                    if cel.get("code") in ("DSM", "DSP") and c % 2 == 0:
                        ds.append((d, cel["code"]))         # DS fixé : compte dans la séquence
                    continue
                code = cel.get("code")
                if code is None:
                    # 2. case vide : seulement si LIBRE est prévu ou si la matière prévue est terminée
                    if t is None:
                        continue
                    dom = [v for v, _ in P.domaine(annee, t, d.weekday(), c)]
                    if "LIBRE" in dom:
                        continue
                    ok = False
                    for v in dom:
                        for g, cg in enumerate(P.parties(v)):
                            cle = cg if cg not in P.CODES_GROUPE else f"{cg}_G{g + 1}"
                            if cg in P.EVALUATIONS or (cle in bilan and bilan[cle]["place_dj"] >= bilan[cle]["prevu_dj"]):
                                ok = True
                    p = ligne[c ^ 1]
                    partenaire_bloc = any(v in P.BLOCS_DEMI_JOURNEE for v in dom) and (
                        p["type"] in ("ferme", "evenement") or any(x.get("impose") for x in p.get("seances", [])))
                    if not ok and not partenaire_bloc:
                        viol.append(f"{nom} {dstr} créneau {c + 1} : vide alors que le volume n'est pas atteint.")
                    continue
                # 3. contenu autorisé par le pattern
                dom = [v for v, _ in P.domaine(annee, t, d.weekday(), c)] if t else []
                report = (code in ("DSM", "DSP") and types.get(_lundi(d).isoformat()) == "B"
                          and any(d.weekday() == j and c in cr for j, cr in P.REPORTS_DS))
                if code not in dom and not report:
                    viol.append(f"{nom} {dstr} créneau {c + 1} : « {code} » hors pattern ({annee}, semaine {t}).")
                # 4. blocs demi-journée
                if code in P.BLOCS_DEMI_JOURNEE and ligne[c ^ 1].get("code") != code:
                    viol.append(f"{nom} {dstr} : {code} n'occupe pas toute la demi-journée.")
                if code in ("DSM", "DSP") and c % 2 == 0:
                    ds.append((d, code))
        # 5. DS : nombre et alternance Maths -> Physique
        attendu = []
        nM, nP = int(sd.get("volumes", {}).get("DSM", P.VOLUMES_DEFAUT[nom]["DSM"])), \
            int(sd.get("volumes", {}).get("DSP", P.VOLUMES_DEFAUT[nom]["DSP"]))
        for k in range(max(nM, nP)):
            if k < nM:
                attendu.append("DSM")
            if k < nP:
                attendu.append("DSP")
        if [x for _, x in sorted(ds)] != attendu:
            viol.append(f"{nom} : séquence des DS {[x for _, x in sorted(ds)]} au lieu de {attendu}.")
        semaines = [_lundi(d) for d, _ in ds]
        if len(set(semaines)) != len(semaines):
            viol.append(f"{nom} : deux DS la même semaine.")
        for d, _ in ds:
            if types.get(_lundi(d).isoformat()) != "B":
                viol.append(f"{nom} {d} : DS hors semaine B.")
        # 6. volumes jamais dépassés
        for cle, b in bilan.items():
            if "prevu_dj" in b and b["place_dj"] > b["prevu_dj"]:
                viol.append(f"{nom} : {cle} dépasse le volume ({b['place_dj']} > {b['prevu_dj']} DJ).")
        ds_par_sem[nom] = sorted(ds)
        # 6 bis. premier DS : DS de Maths dans la k-ième semaine de cours, aucun DS avant
        w0 = premiere_semaine_ds(nom, calendriers, par if "premier_ds" in par else {"premier_ds": {"S1": 4, "S3": 3}})
        if w0 and ds:
            d0, x0 = sorted(ds)[0]
            if _lundi(d0) != w0 or x0 != "DSM":
                viol.append(f"{nom} : premier DS {x0} le {d0} au lieu d'un DS de Maths la semaine du {w0}.")

    # 7. règle inter-années : jamais le même jour, DS k de l'autre année la semaine de cours suivante
    for s1, s2 in (("S1", "S3"), ("S2", "S4")):
        if s1 not in ds_par_sem or s2 not in ds_par_sem:
            continue
        jours1 = {d for d, _ in ds_par_sem[s1]}
        for d, _ in ds_par_sem[s2]:
            if d in jours1:
                viol.append(f"{s1}/{s2} : DS des deux années le même jour ({d}).")
        per = P.PERIODE_DU_SEMESTRE[s1]
        meneuse = res.get("annee_meneuse", {}).get(per)
        L, F = (s1, s2) if meneuse == "1A" else (s2, s1)
        actives_F = sorted(date.fromisoformat(k) for k in res["semaines"][F])
        for X in ("DSM", "DSP"):
            dl = [_lundi(d) for d, x in ds_par_sem[L] if x == X]
            df = [_lundi(d) for d, x in ds_par_sem[F] if x == X]
            for k in range(min(len(dl), len(df))):
                suivante = next((w for w in actives_F if w > dl[k]), None)
                if par.get("semaine_suivante") == "calendaire":
                    suivante = dl[k] + timedelta(days=7)
                if df[k] != suivante:
                    viol.append(f"{L}->{F} : {X} n°{k + 1} du suiveur le {df[k]} au lieu de la semaine du {suivante}.")
    return viol
