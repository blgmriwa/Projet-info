"""
Tests autonomes du solveur CI (sans Django), avec des données fictives au format de l'interface.
Depuis Backend/ :   python -m planning.solver.exemple_test
Chaque cas vérifie le statut attendu ; la vérification a posteriori (C01 à C13) doit être vide.
"""
from .adapter import construire_entrees
from .cpsat import resoudre

PAR = {"t1": 15, "t2": 10, "workers": 8, "t_causes": 5}
ATTENDU = {"0 cas nominal": "OPTIMAL|FEASIBLE", "1 surcharge prof": "OPTIMAL|FEASIBLE", "2 soutenance impossible": "CONTROLES_BLOQUANTS",
           "3 examen sans dispo prof": "OPTIMAL|FEASIBLE", "4 K02 sans complément": "CONTROLES_BLOQUANTS",
           "5 fixe sur férié": "CONTROLES_BLOQUANTS", "6 soutenance après examen": "CONTROLES_BLOQUANTS",
           "7a S6+S5": "CONTROLES_BLOQUANTS", "7b S3": "CONTROLES_BLOQUANTS",
           "8 deux examens bloquant le même jour": "INFEASIBLE", "9 prof partagé serré": "OPTIMAL|FEASIBLE"}
ECHECS = []


def payload():
    return {
      "semestres": [
        {"semestre": "S6", "debut": "2027-02-01", "fin": "2027-03-12",
         "vacances": [{"start": "2027-02-22", "end": "2027-02-26"}],
         "evenements": [{"name": "Forum", "start": "2027-03-03", "end": "2027-03-03", "halfDay": "morning"}],
         "fixes": [{"subjectId": 1, "mode": "day", "day": "Mardi", "creneau": 1, "subjectName": "Maths mardi"}],
         "matieres": [
           {"id": 1, "nom": "Maths", "coefficient": 3, "professeur_id": 1,
            "modalites": [{"id": "1c", "nom": "Cours", "volume_dj": 6, "L": 2}, {"id": "1t", "nom": "TD", "volume_dj": 3.5, "L": 2}],
            "evaluations": [
              {"id": "1q", "type": "quiz", "nombre": 2, "duree": 1, "regle": "apres_progress", "seuil": 30, "ecart_min": 7},
              {"id": "1s", "type": "soutenance", "nombre": 1, "duree": 2, "regle": "apres_progress", "seuil": 80},
              {"id": "1x", "type": "examen", "nombre": 1, "duree": 2, "regle": "apres_enseignement", "bloque_journee": True}]},
           {"id": 2, "nom": "Physique", "coefficient": 0, "professeur_id": 2,
            "modalites": [{"id": "2c", "nom": "Cours", "volume_dj": 4, "L": 2}, {"id": "2p", "nom": "TP", "volume_dj": 4, "L": 4}],
            "evaluations": [{"id": "2x", "type": "examen", "nombre": 1, "duree": 2, "regle": "periode",
                             "date_debut": "2027-03-08", "date_fin": "2027-03-12"}]},
         ]},
        {"semestre": "S8", "debut": "2027-02-01", "fin": "2027-03-12",
         "vacances": [{"start": "2027-02-22", "end": "2027-02-26"}], "evenements": [],
         "matieres": [
           {"id": 3, "nom": "Info", "coefficient": 2, "professeur_id": 1,
            "modalites": [{"id": "3c", "nom": "Cours", "volume_dj": 5, "L": 2}, {"id": "3t", "nom": "TP", "volume_dj": 2.5, "L": 1}],
            "evaluations": [{"id": "3x", "type": "examen", "nombre": 1, "duree": 2, "regle": "apres_enseignement"}]},
           {"id": 4, "nom": "Gestion", "coefficient": 1, "professeur_id": 3,
            "modalites": [{"id": "4c", "nom": "Cours", "volume_dj": 4.5, "L": 2}],
            "evaluations": []},
         ]}],
      "feries": ["2027-03-01"],
      "professeurs": [
        {"id": 1, "disponibilites": [{"mode": "weekly", "weekday": w, "period": p} for w in ["Lundi","Mardi","Mercredi","Jeudi"] for p in ["morning","afternoon"]],
         "preferences": [{"mode": "weekly", "weekday": "Jeudi", "period": "afternoon"}]},
        {"id": 2, "disponibilites": [{"mode": "weekly", "weekday": "Vendredi", "period": "morning", "disponible": False}]},
      ]}


def run(nom, pl, par=None, montrer=()):
    r = resoudre(construire_entrees(pl), {**PAR, **(par or {})})
    ok = r["statut"] in ATTENDU[nom].split("|") and not r["verification"]
    print(f"\n[{'OK' if ok else 'ÉCHEC'}] {nom} -> {r['statut']} phase={r['phase']} mode={r['mode']} z1={r['z1']} z2={r['z2']}")
    if not ok:
        ECHECS.append(nom)
    for c in r["controles"]:
        if c["niveau"] == "bloquant":
            print("   BLOQUANT", c["id"], c["message"])
    for e in r["ecarts"]:
        print("   ÉCART", e["matiere_nom"], e["modalite_nom"], e["planifie"], "/", e["cible"])
    for c in r["causes"]:
        print("   CAUSE", c["libelle"], "->", c["resultat"])
    for v in r["verification"]:
        print("   VIOLATION", v)
    for t in montrer:
        for e in r["evaluations"]:
            if e["type"] == t:
                print("  ", e["matiere_nom"], t, e["date"], "créneau", e["creneau"])
    return r


if __name__ == "__main__":
    run("0 cas nominal", payload(), montrer=("quiz", "soutenance", "examen"))
    # 1. Professeur 1 seulement le lundi : volumes impossibles -> phase 1D, écarts listés
    p = payload(); p["professeurs"][0]["disponibilites"] = [{"mode": "weekly", "weekday": "Lundi", "period": x} for x in ("morning", "afternoon")]
    p["semestres"][0]["fixes"] = []
    for m in p["semestres"][0]["matieres"][0]["evaluations"]:
        if m["type"] == "soutenance": m["regle"] = "libre"
    run("1 surcharge prof", p)

    # 2. Soutenance seulement le vendredi alors que le prof est indisponible le vendredi -> C09 bloquant
    p = payload(); ev = p["semestres"][0]["matieres"][0]["evaluations"][1]
    ev["date_debut"] = ev["date_fin"] = "2027-03-05"
    run("2 soutenance impossible", p)

    # 3. Examen le vendredi (prof indisponible) : autorisé car l'examen n'exige pas la disponibilité
    p = payload(); ev = p["semestres"][1]["matieres"][0]["evaluations"][0]
    ev["date_debut"] = ev["date_fin"] = "2027-03-12"
    run("3 examen sans dispo prof", p, montrer=("examen",))

    # 4. Volume impair L=2 et complément interdit -> K02 bloquant
    run("4 K02 sans complément", payload(), {"autoriser_complement": False})

    # 5. Séance imposée sur un jour férié -> K09 bloquant
    p = payload(); p["semestres"][0]["fixes"] = [{"subjectId": 1, "mode": "dates", "date": "2027-03-01", "subjectName": "Maths férié"}]
    run("5 fixe sur férié", p)

    # 6. Examen dans une fenêtre antérieure à la soutenance -> K11
    p = payload(); ev = p["semestres"][0]["matieres"][0]["evaluations"]
    ev[1]["date_debut"] = "2027-03-08"; ev[2]["date_fin"] = "2027-02-12"
    run("6 soutenance après examen", p)

    # 7. Semestres de calendriers différents / semestre CPI
    p = payload(); p["semestres"][1]["semestre"] = "S5"; run("7a S6+S5", p)
    p = payload(); p["semestres"][1]["semestre"] = "S3"; run("7b S3", p)

    # 8. Infaisable hors volumes : deux examens « bloque_journee » de S6 le même et unique jour -> causes
    p = payload(); e1 = p["semestres"][0]["matieres"][0]["evaluations"][2]; e2 = p["semestres"][0]["matieres"][1]["evaluations"][0]
    for e in (e1, e2): e["date_debut"] = e["date_fin"] = "2027-03-12"; e["bloque_journee"] = True
    run("8 deux examens bloquant le même jour", p)

    # 9. Conflit inter-semestres : prof 1 commun S6/S8, dispo 2 jours, volumes serrés mais faisables
    p = payload(); p["professeurs"][0]["disponibilites"] = [{"mode": "weekly", "weekday": w, "period": x} for w in ("Lundi", "Mardi", "Mercredi") for x in ("morning", "afternoon")]
    r = run("9 prof partagé serré", p)
    occ = {}
    for s in r["seances"] + r["evaluations"]:
        if s["prof"] == "1":
            for k in range(s["nb_creneaux"]):
                key = (s["date"], s["creneau"] + k); occ.setdefault(key, []).append((s["sem"], s["matiere_nom"]))
    print("   chevauchements prof 1 :", [v for v in occ.values() if len(v) > 1])

    print("\nRésultat :", "tous les cas sont conformes" if not ECHECS else f"échecs : {ECHECS}")
