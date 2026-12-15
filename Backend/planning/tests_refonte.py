"""
Tests de la refonte « matières affectées / disponibilités / programmation fixe ».

Lancement (depuis Backend/) :
    python manage.py test planning.tests_refonte -v 2

Test 1  : affectation des matières (API + base de données)
Test 2  : aucune disponibilité saisie = disponible partout (solveur CI)
Test 3  : disponibilité « journée complète » = matin + après-midi
Test 4  : disponibilité « période précise » = toute la journée, sans plage horaire ; combinaison (union)
Test 5  : cours fixes conservés, retirés du volume restant, aucun doublon
Test 6  : évaluations fixes (DS, quiz, soutenance, examen) conservées à leur date, non déplacées
Test 7  : un professeur n'est jamais sur deux séances à la fois (séance fixe + solveur, S5+S7)
Test 8  : programmation fixe CPI (patterns conservés, cases fixées imposées)
"""
from collections import Counter

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from .models import DisponibiliteEnseignant, MatiereCatalogue, Professeur
from .solver.adapter import construire_entrees
from .solver.commun import CRENEAUX
from .solver.cpsat import resoudre
from .solver_cpi.adapter import construire_entrees as entrees_cpi
from .solver_cpi.cpsat import resoudre as resoudre_cpi

PAR = {"t1": 20, "t2": 5, "workers": 4, "t_causes": 5}


# --------------------------------------------------------------------------------------------------
# Test 1 : affectation des matières
# --------------------------------------------------------------------------------------------------
class AffectationMatieres(TestCase):
    def setUp(self):
        self.client = APIClient()
        user = get_user_model().objects.create_user(email="test@example.com", password="x")
        self.client.force_authenticate(user)
        self.m = [MatiereCatalogue.objects.create(nom=n, groupe="S5") for n in ("Maths", "Info", "Physique")]

    def prof(self, nom, matieres, pk=None):
        data = {"nom": nom, "prenom": "P", "matieres_affectees": [m.pk for m in matieres]}
        if pk:
            return self.client.patch(f"/api/professeurs/{pk}/", data, format="json")
        return self.client.post("/api/professeurs/", data, format="json")

    def test_plusieurs_matieres_un_seul_professeur(self):
        r = self.prof("A", self.m[:2])
        self.assertEqual(r.status_code, 201, r.content)
        a = r.json()["id"]
        self.assertEqual(sorted(r.json()["matieres_affectees"]), sorted(m.pk for m in self.m[:2]))
        # une matière déjà prise est refusée pour un autre professeur
        r = self.prof("B", [self.m[1]])
        self.assertEqual(r.status_code, 400)
        self.assertIn("déjà affectée", str(r.json()))
        self.assertFalse(Professeur.objects.filter(nom="B").exists())
        # la même sélection est acceptée pour le professeur qui la possède (modification)
        r = self.prof("A", self.m[:2], pk=a)
        self.assertEqual(r.status_code, 200, r.content)
        # le catalogue donne le professeur de chaque matière (affichage automatique à l'étape 4)
        cat = {x["id"]: x for x in self.client.get("/api/catalogue-matieres/").json()}
        self.assertEqual(cat[self.m[0].pk]["professeur"], a)
        self.assertEqual(cat[self.m[2].pk]["professeur"], None)
        # retirer une matière la libère pour un autre professeur
        self.assertEqual(self.prof("A", [self.m[0]], pk=a).status_code, 200)
        self.assertEqual(self.prof("B", [self.m[1], self.m[2]]).status_code, 201)
        # la modification d'une matière conserve son professeur
        r = self.client.patch(f"/api/catalogue-matieres/{self.m[0].pk}/", {"nom": "Maths 2", "professeur": None},
                              format="json")
        self.assertEqual(r.json()["professeur"], a)
        # suppression : matière supprimée -> plus dans la liste ; professeur supprimé -> matières libérées
        self.client.delete(f"/api/catalogue-matieres/{self.m[0].pk}/")
        self.assertEqual(self.client.get(f"/api/professeurs/{a}/").json()["matieres_affectees"], [])
        b = Professeur.objects.get(nom="B")
        self.client.delete(f"/api/professeurs/{b.pk}/")
        self.assertFalse(MatiereCatalogue.objects.filter(professeur__isnull=False).exists())

    def test_doublon_dans_la_selection(self):
        r = self.client.post("/api/professeurs/", {"nom": "C", "matieres_affectees": [self.m[0].pk, self.m[0].pk]},
                             format="json")
        self.assertEqual(r.status_code, 400)

    def test_disponibilites_api(self):
        p = Professeur.objects.create(nom="D")
        url = "/api/disponibilites-enseignants/"
        r = self.client.post(url, {"professeur": p.pk, "semestre": "S5", "mode": "periode", "plage": "morning",
                                   "date_debut": "2027-01-10", "date_fin": "2027-01-25"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["plage"], "both")            # période = journée complète, toujours
        r = self.client.post(url, {"professeur": p.pk, "semestre": "S5", "mode": "periode",
                                   "date_debut": "2027-01-10", "date_fin": "2027-01-25"}, format="json")
        self.assertEqual(r.status_code, 400)                    # doublon
        r = self.client.post(url, {"professeur": p.pk, "mode": "periode",
                                   "date_debut": "2027-01-25", "date_fin": "2027-01-10"}, format="json")
        self.assertEqual(r.status_code, 400)                    # fin avant début
        r = self.client.post(url, {"professeur": p.pk, "semestre": "S5", "mode": "weekly", "jour": "Lundi",
                                   "plage": "both"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(len(self.client.get(url, {"professeur": p.pk, "semestre": "S5"}).json()), 2)
        self.assertEqual(DisponibiliteEnseignant.objects.count(), 2)


# --------------------------------------------------------------------------------------------------
# Outils solveur CI
# --------------------------------------------------------------------------------------------------
def semestre(nom="S5", debut="2027-02-01", fin="2027-02-12", matieres=(), fixes=()):
    return {"semestre": nom, "debut": debut, "fin": fin, "vacances": [], "evenements": [],
            "fixes": list(fixes), "matieres": list(matieres)}


def matiere(id_, prof, dj, evaluations=()):
    return {"id": id_, "nom": f"M{id_}", "coefficient": 1, "professeur_id": prof,
            "modalites": [{"id": f"{id_}-0", "nom": "Cours", "volume_dj": dj, "L": 2}],
            "evaluations": list(evaluations)}


def lancer(sems, profs, feries=("2030-01-01",)):
    payload = {"semestres": sems, "feries": list(feries), "professeurs": profs}
    E = construire_entrees(payload)
    return E, resoudre(E, PAR)


def creneaux(seances, matiere_id=None):
    """{(date, créneau)} occupés."""
    out = Counter()
    for s in seances:
        if matiere_id and s["matiere"] != matiere_id:
            continue
        for k in range(s["nb_creneaux"]):
            out[(s["date"], s["creneau"] + k)] += 1
    return out


class DisponibilitesCI(SimpleTestCase):
    def test2_aucune_disponibilite_disponible_partout(self):
        # 2 semaines = 10 jours x 4 créneaux = 40 ; volume 20 DJ = 40 créneaux : tous les créneaux sont utilisés
        E, res = lancer([semestre(matieres=[matiere(1, 7, 20)])], [{"id": 7, "disponibilites": []}])
        self.assertNotIn("7", E["dispo_prof"])                   # aucune ligne -> aucune restriction
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"), res["controles"])
        self.assertEqual(res["verification"], [])
        self.assertEqual(len(creneaux(res["seances"])), 40)
        # le professeur n'apparaît même pas dans la liste : même résultat
        E, res = lancer([semestre(matieres=[matiere(1, 7, 20)])], [])
        self.assertEqual(len(creneaux(res["seances"])), 40)

    def test3_journee_complete(self):
        dispo = [{"mode": "weekly", "weekday": "Lundi", "period": "both"}]
        E, res = lancer([semestre(matieres=[matiere(1, 7, 4)])], [{"id": 7, "disponibilites": dispo}])
        d = E["dispo_prof"]["7"]
        self.assertEqual(d[:4], [1, 1, 1, 1])                    # lundi 1er : matin et après-midi
        self.assertEqual(d[4:8], [0, 0, 0, 0])                   # mardi : non disponible
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"))
        occ = creneaux(res["seances"])
        self.assertEqual(sorted(occ), [(j, c) for j in ("2027-02-01", "2027-02-08") for c in (1, 2, 3, 4)])

    def test4_periode_precise(self):
        dispo = [{"mode": "periode", "date_debut": "2027-02-03", "date_fin": "2027-02-04"},
                 # date précise (matin) incluse dans la période : redondante, ne restreint pas (union)
                 {"mode": "dates", "date": "2027-02-03", "period": "morning"}]
        E, res = lancer([semestre(matieres=[matiere(1, 7, 4)])], [{"id": 7, "disponibilites": dispo}])
        d = E["dispo_prof"]["7"]
        jours = E["jours"]
        ouverts = sorted({jours[x // CRENEAUX] for x, v in enumerate(d) if v})
        self.assertEqual(ouverts, ["2027-02-03", "2027-02-04"])
        self.assertEqual(sum(d), 8)                              # toute la journée, les deux jours
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"))
        self.assertEqual(len(creneaux(res["seances"])), 8)
        # une période sans plage horaire : aucune plage n'est lue même si l'interface en envoyait une
        E, _ = lancer([semestre(matieres=[matiere(1, 7, 1)])],
                      [{"id": 7, "disponibilites": [{"mode": "periode", "period": "morning",
                                                     "date_debut": "2027-02-03", "date_fin": "2027-02-03"}]}])
        self.assertEqual(sum(E["dispo_prof"]["7"]), 4)


class ProgrammationFixeCI(SimpleTestCase):
    def test5_cours_fixes(self):
        fixes = [
            {"subjectId": 1, "nature": "cours", "mode": "date", "date": "2027-02-02", "creneaux": [1, 2]},
            {"subjectId": 1, "nature": "cours", "mode": "date", "date": "2027-02-09", "creneaux": [1, 2]},
            {"subjectId": 1, "nature": "cours", "mode": "day", "day": "Jeudi", "creneaux": [3, 4]},
            {"subjectId": 1, "nature": "cours", "mode": "period", "start": "2027-02-11", "end": "2027-02-12",
             "creneaux": [1]},
        ]
        # volume 8 DJ = 16 créneaux ; fixés : 2 + 2 + 2x2 + 2x1 = 10. Règle EMINES : une matière fixée
        # n'est placée qu'aux dates indiquées, le solveur n'ajoute rien ailleurs.
        E, res = lancer([semestre(matieres=[matiere(1, 7, 8)], fixes=fixes)], [])
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"), res["controles"])
        self.assertEqual(res["verification"], [])
        occ = creneaux(res["seances"])
        self.assertTrue(all(n == 1 for n in occ.values()))       # aucun créneau programmé deux fois
        self.assertEqual(sum(occ.values()), 10)                  # seulement les créneaux fixés
        fixes_obtenus = {(s["date"], s["creneau"], s["nb_creneaux"]) for s in res["seances"] if s["fixe"]}
        self.assertEqual(fixes_obtenus, {("2027-02-02", 1, 2), ("2027-02-09", 1, 2), ("2027-02-04", 3, 2),
                                         ("2027-02-11", 3, 2), ("2027-02-11", 1, 1), ("2027-02-12", 1, 1)})
        self.assertEqual(sum(s["nb_creneaux"] for s in res["seances"] if not s["fixe"]), 0)

    def test5b_matiere_entierement_fixee(self):
        fixes = [{"subjectId": 1, "nature": "cours", "mode": "period", "start": "2027-02-01",
                  "end": "2027-02-02", "creneaux": [1, 2, 3, 4]}]
        E, res = lancer([semestre(matieres=[matiere(1, 7, 4)], fixes=fixes)], [])
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"), res["controles"])
        self.assertTrue(all(s["fixe"] for s in res["seances"]))
        self.assertEqual(sum(s["nb_creneaux"] for s in res["seances"]), 8)

    def test5c_sans_professeur(self):
        """Sans professeur : accepté si tout est fixé ou si le volume est nul, bloquant s'il reste à placer."""
        fixe = lambda i, fin: {"subjectId": i, "nature": "cours", "mode": "period", "start": "2027-02-01",
                               "end": fin, "creneaux": [1, 2, 3, 4]}
        # blocs fixés aux mêmes dates en S5 et S7 + une matière sans volume : pas de faux conflit de professeur
        E, res = lancer([semestre("S5", matieres=[matiere(1, None, 4), matiere(2, None, 0), matiere(3, 7, 2)],
                                  fixes=[fixe(1, "2027-02-02")]),
                         semestre("S7", matieres=[matiere(4, None, 4)], fixes=[fixe(4, "2027-02-02")])], [])
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"), res["controles"])
        self.assertEqual(res["verification"], [])
        # matière fixée (même sur un seul jour) : rien d'autre à placer, le professeur n'est pas exigé
        E, res = lancer([semestre(matieres=[matiere(1, None, 4)], fixes=[fixe(1, "2027-02-01")])], [])
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"), res["controles"])
        # matière non fixée avec du volume : le professeur est obligatoire
        E, res = lancer([semestre(matieres=[matiere(1, None, 4)])], [])
        self.assertEqual(res["statut"], "CONTROLES_BLOQUANTS")

    def test6_evaluations_fixes(self):
        ev = lambda t, d, c: {"subjectId": 1, "nature": "evaluation", "type_evaluation": t, "mode": "date",
                              "date": d, "creneaux": c}
        fixes = [ev("ds", "2027-02-03", [1, 2]), ev("quiz", "2027-02-05", [4]),
                 ev("soutenance", "2027-02-10", [3, 4]), ev("examen", "2027-02-12", [1, 2])]
        # l'examen déclaré de la matière est celui qui est fixé : le solveur n'en ajoute pas un second
        evals = [{"id": "x", "type": "examen", "nombre": 1, "duree": 2, "regle": "libre"}]
        E, res = lancer([semestre(matieres=[matiere(1, 7, 6, evals)], fixes=fixes)], [])
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"), res["controles"])
        self.assertEqual(res["verification"], [])
        obtenus = {(e["type"], e["date"], e["creneau"]) for e in res["evaluations"]}
        self.assertEqual(obtenus, {("ds", "2027-02-03", 1), ("quiz", "2027-02-05", 4),
                                   ("soutenance", "2027-02-10", 3), ("examen", "2027-02-12", 1)})
        self.assertTrue(all(e["fixe"] for e in res["evaluations"]))
        # les cours de la matière restent à programmer (une évaluation ne supprime pas les cours)
        self.assertEqual(sum(s["nb_creneaux"] for s in res["seances"]), 12)
        # aucun cours sur un créneau d'évaluation ; tous les cours avant l'examen fixe (C13)
        occ_ev = creneaux(res["evaluations"])
        self.assertFalse(set(occ_ev) & set(creneaux(res["seances"])))
        self.assertTrue(all(s["date"] < "2027-02-12" for s in res["seances"]))

    def test6b_date_fixe_sur_ferie_bloquante(self):
        fixes = [{"subjectId": 1, "nature": "evaluation", "type_evaluation": "ds", "mode": "date",
                  "date": "2027-02-03", "creneaux": [1, 2]}]
        E, res = lancer([semestre(matieres=[matiere(1, 7, 2)], fixes=fixes)], [], feries=("2027-02-03",))
        self.assertEqual(res["statut"], "CONTROLES_BLOQUANTS")

    def test7_professeur_jamais_deux_seances(self):
        # prof 7 : M1 en S5 (fixée lundi matin) et M2 en S7 ; volumes qui saturent ses créneaux
        fixes = [{"subjectId": 1, "nature": "cours", "mode": "day", "day": "Lundi", "creneaux": [1, 2]}]
        s5 = semestre("S5", matieres=[matiere(1, 7, 4)], fixes=fixes)
        s7 = semestre("S7", matieres=[matiere(2, 7, 16)])
        E, res = lancer([s5, s7], [])
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"), res["controles"])
        self.assertEqual(res["verification"], [])
        par_prof = Counter()
        for s in res["seances"]:
            for k in range(s["nb_creneaux"]):
                par_prof[(s["date"], s["creneau"] + k)] += 1
        self.assertTrue(all(n == 1 for n in par_prof.values()))
        # deux séances fixes simultanées pour le même professeur : refusé avant le calcul
        f2 = [{"subjectId": 2, "nature": "cours", "mode": "date", "date": "2027-02-01", "creneaux": [1]}]
        E, res = lancer([s5, semestre("S7", matieres=[matiere(2, 7, 2)], fixes=f2)], [])
        self.assertEqual(res["statut"], "CONTROLES_BLOQUANTS")
        self.assertTrue(any(c["id"] == "C06" for c in res["controles"]))

    def test7b_fixe_et_indisponibilite(self):
        fixes = [{"subjectId": 1, "nature": "cours", "mode": "date", "date": "2027-02-02", "creneaux": [1, 2]}]
        dispo = [{"mode": "weekly", "weekday": "Lundi", "period": "both"}]
        E, res = lancer([semestre(matieres=[matiere(1, 7, 2)], fixes=fixes)], [{"id": 7, "disponibilites": dispo}])
        # La date fixée prime sur la disponibilité du professeur : séance placée, simple information.
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"))
        self.assertTrue(any(s["date"] == "2027-02-02" and s.get("fixe") for s in res["seances"]))
        self.assertFalse([c for c in res["controles"] if c.get("niveau") == "bloquant"])

    def test7c_evaluation_fixe_prof_indisponible(self):
        fixes = [{"subjectId": 1, "nature": "evaluation", "type_evaluation": "ds", "mode": "date",
                  "date": "2027-02-02", "creneaux": [1, 2]}]
        dispo = [{"mode": "weekly", "weekday": "Lundi", "period": "both"}]
        E, res = lancer([semestre(matieres=[matiere(1, 7, 2)], fixes=fixes)], [{"id": 7, "disponibilites": dispo}])
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"))
        self.assertEqual(res["verification"], [])

    def test_ancien_format_inchange(self):
        # entrées sans « nature » : ancien sens C08 (au moins une séance ce jour-là), toujours accepté
        fixes = [{"subjectId": 1, "mode": "day", "day": "Mardi", "creneau": 1}]
        E, res = lancer([semestre(matieres=[matiere(1, 7, 2)], fixes=fixes)], [])
        self.assertEqual(E["prefixes"], [])
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"))


# --------------------------------------------------------------------------------------------------
# Test 8 : programmation fixe dans le CPI (sans disponibilités, patterns conservés)
# --------------------------------------------------------------------------------------------------
class ProgrammationFixeCPI(SimpleTestCase):
    def test_cours_et_ds_fixes(self):
        fixes = [{"nom": "Mathématiques", "nature": "cours", "mode": "date", "date": "2024-10-16", "creneaux": [1, 2]},
                 {"nom": "Mathématiques", "nature": "evaluation", "type_evaluation": "ds", "mode": "date",
                  "date": "2024-10-10", "creneaux": [3, 4]},
                 {"nom": "Français", "nature": "evaluation", "type_evaluation": "quiz", "mode": "date",
                  "date": "2024-10-18", "creneaux": [1]}]
        payload = {"semestres": [{"semestre": "S1", "debut": "2024-09-16", "fin": "2025-01-31",
                                  "vacances": [], "evenements": [], "fixes": fixes}]}
        E = entrees_cpi(payload)
        imp = E["semestres"][0]["imposes"]
        self.assertEqual(imp["2024-10-16"], {"0": "MA", "1": "MA"})
        self.assertEqual(imp["2024-10-10"], {"2": "DSM", "3": "DSM"})
        self.assertEqual(imp["2024-10-18"], {"0": "EVT:Quiz Français"})
        res = resoudre_cpi(E)
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"), res["controles"])
        g = res["grilles"]["S1"]
        self.assertEqual([c.get("code") for c in g["2024-10-16"][:2]], ["MA", "MA"])
        self.assertEqual(g["2024-10-10"][2]["libelle"], "DS Mathématiques")
        self.assertEqual(g["2024-10-18"][0]["libelle"], "Quiz Français")
        # 4 DS de Maths prévus au total : 1 fixé (4e semaine, premier DS du S1) + 3 placés par le solveur
        self.assertEqual(res["bilan_volumes"]["S1"]["DSM"]["place"], 4)
        self.assertEqual(res["verification"], [])
        ds_maths = sorted(d for d, l in g.items() for c, cel in enumerate(l)
                          if cel.get("code") == "DSM" and c % 2 == 0)
        self.assertIn("2024-10-10", ds_maths)


class DistinctionCoursTD(SimpleTestCase):
    """Maths cours / TD Maths et Physique théorique / TD Physique sont distingués (CPI et CI)."""

    def test_cpi_td_fixe(self):
        fixes = [{"nom": "Mathématiques", "nature": "cours", "modalite": "TD groupe", "mode": "date",
                  "date": "2024-10-16", "creneaux": [1, 2]},
                 {"nom": "Physique Théorique", "nature": "cours", "modalite": "Cours", "mode": "date",
                  "date": "2024-10-18", "creneaux": [3, 4]},
                 {"nom": "Physique Théorique", "nature": "cours", "modalite": "TD groupe", "mode": "date",
                  "date": "2024-10-18", "creneaux": [1, 2]}]
        payload = {"semestres": [{"semestre": "S1", "debut": "2024-09-16", "fin": "2025-01-31",
                                  "vacances": [], "evenements": [], "fixes": fixes}]}
        E = entrees_cpi(payload)
        imp = E["semestres"][0]["imposes"]
        self.assertEqual(imp["2024-10-16"], {"0": "TDM/TDM", "1": "TDM/TDM"})
        self.assertEqual(imp["2024-10-18"], {"0": "TDP/TDP", "1": "TDP/TDP", "2": "PH", "3": "PH"})
        res = resoudre_cpi(E)
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"), res["controles"])
        g = res["grilles"]["S1"]
        self.assertEqual(g["2024-10-16"][0]["libelle"], "G1: Maths TD / G2: Maths TD")
        self.assertEqual(g["2024-10-18"][2]["libelle"], "Physique")
        # le TD fixé compte dans le volume TD Maths, pas dans le cours de Maths
        self.assertLessEqual(res["bilan_volumes"]["S1"]["TDM_G1"]["place_dj"], 10.5)
        self.assertLessEqual(res["bilan_volumes"]["S1"]["MA"]["place_dj"], 26)

    def test_cpi_matieres_td_separees(self):
        """« Maths TD » et « Physique TD » sont des matières à part : reconnues par leur nom."""
        from planning.solver_cpi.adapter import code_modalite
        for nom, partie, code in (("Maths Cours S1-S2", "Cours", "MA"), ("Maths TD S1-S2", "Cours", "TDM"),
                                  ("Physique Théorique S3-S4", "Cours", "PH"), ("Physique TD S3-S4", "Cours", "TDP"),
                                  ("Maths Cours S1-S2", "Examen", "DSM"), ("Physique Expérimentale S1-S2", "Cours", "EXPC")):
            self.assertEqual(code_modalite(nom, partie), code, nom)

    def test_ci_td_dans_le_volume_de_maths(self):
        # Maths 6 DJ = Cours 4 DJ + TD 2 DJ ; le TD est fixé (1 DJ) : seul le cours reste à programmer
        mat = {"id": 1, "nom": "Maths", "coefficient": 1, "professeur_id": 7, "evaluations": [],
               "modalites": [{"id": "1-0", "nom": "Cours", "volume_dj": 4, "L": 2},
                             {"id": "1-1", "nom": "TD", "volume_dj": 2, "L": 2}]}
        fixes = [{"subjectId": 1, "nature": "cours", "mode": "date", "date": "2027-02-02", "creneaux": [1, 2],
                  "modalite_id": "1-1"}]
        E, res = lancer([semestre(matieres=[mat], fixes=fixes)], [])
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"), res["controles"])
        self.assertEqual(res["verification"], [])
        vol = Counter()
        for r in res["seances"]:
            vol[r["modalite_nom"]] += r["nb_creneaux"]
        self.assertEqual(vol, {"Cours": 8, "TD": 2})            # le TD n'est pas reprogrammé ailleurs
        fixe = [r for r in res["seances"] if r["fixe"]]
        self.assertEqual([(r["date"], r["modalite_nom"]) for r in fixe], [("2027-02-02", "TD")])


class MatieresCpiParAnnee(TestCase):
    """Les matières CPI « S1-S4 » sont séparées en « nom S1-S2 » et « nom S3-S4 » (migration 0010)."""

    def test_migration_separe_et_preserve(self):
        from importlib import import_module
        from django.apps import apps
        mig = import_module("planning.migrations.0010_matieres_cpi_par_annee")
        prof = Professeur.objects.create(nom="Alaoui")
        m = MatiereCatalogue.objects.create(nom="Mathématiques", groupe="S1-S4", code="M113", volume=36.5,
                                            volume_details="Cours : 26 DJ ; TD groupe : 10,5 DJ", professeur=prof)
        MatiereCatalogue.objects.create(nom="Mécanique", groupe="S5", volume=10)
        mig.separer(apps, None)
        mig.separer(apps, None)                                  # relancer ne duplique rien
        m.refresh_from_db()
        self.assertEqual((m.nom, m.groupe, m.professeur_id), ("Mathématiques S1-S2", "S1-S2", prof.pk))
        copie = MatiereCatalogue.objects.get(groupe="S3-S4")
        self.assertEqual(copie.nom, "Mathématiques S3-S4")
        self.assertEqual((copie.volume, copie.volume_details, copie.code, copie.professeur_id),
                         (m.volume, m.volume_details, m.code, prof.pk))
        self.assertEqual(MatiereCatalogue.objects.count(), 3)    # S5 inchangée
        # un professeur différent par année est maintenant possible
        autre = Professeur.objects.create(nom="Bennani")
        copie.professeur = autre
        copie.save()
        self.assertEqual(list(prof.matieres_affectees.values_list("nom", flat=True)), ["Mathématiques S1-S2"])
        mig.regrouper(apps, None)
        m.refresh_from_db()
        self.assertEqual((m.nom, m.groupe), ("Mathématiques", "S1-S4"))
        self.assertFalse(MatiereCatalogue.objects.filter(groupe="S3-S4").exists())

    def test_solveur_cpi_reconnait_les_noms_par_annee(self):
        fixes = [{"nom": "Mathématiques S3-S4", "nature": "cours", "modalite": "TD groupe", "mode": "date",
                  "date": "2024-10-16", "creneaux": [1, 2]},
                 {"nom": "Physique Théorique S3-S4", "nature": "evaluation", "type_evaluation": "ds",
                  "mode": "date", "date": "2024-10-17", "creneaux": [3, 4]}]
        E = entrees_cpi({"semestres": [{"semestre": "S3", "debut": "2024-09-16", "fin": "2025-01-31",
                                        "fixes": fixes}]})
        imp = E["semestres"][0]["imposes"]
        self.assertEqual(imp["2024-10-16"]["0"], "TDM/TDM")
        self.assertEqual(imp["2024-10-17"]["2"], "DSP")


class PlanningsValides(TestCase):
    """Un planning validé est conservé en base et rouvert après reconnexion ; revalider remplace."""

    def test_enregistrement_et_remplacement(self):
        from planning.models import User
        u = User.objects.create_user("a@x.ma", "pw-Test-123")
        autre = User.objects.create_user("b@x.ma", "pw-Test-123")
        self.client.force_login(u)
        corps = {"cycle": "CPI", "semestre": "Semestre 1", "debut": "2026-09-07", "fin": "2027-01-31",
                 "contenu": {"trame": {"days": [{"date": "2026-09-07", "slots": ["Maths", "", "", ""]}]}}}
        r = self.client.post("/api/plannings-valides/", corps, content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content)
        corps["contenu"]["trame"]["days"][0]["slots"][1] = "Maths"
        r = self.client.post("/api/plannings-valides/", corps, content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.client.logout()
        self.client.force_login(u)
        liste = self.client.get("/api/plannings-valides/").json()
        liste = liste.get("results", liste) if isinstance(liste, dict) else liste
        self.assertEqual(len(liste), 1)
        self.assertEqual(liste[0]["contenu"]["trame"]["days"][0]["slots"][:2], ["Maths", "Maths"])
        self.client.force_login(autre)
        liste = self.client.get("/api/plannings-valides/").json()
        self.assertEqual(len(liste.get("results", liste) if isinstance(liste, dict) else liste), 0)


# --------------------------------------------------------------------------------------------------
# Règle EMINES : la demi-journée d'une matière qui tombe un jour férié est réputée enseignée
# --------------------------------------------------------------------------------------------------
class FerieReputeEnseigne(SimpleTestCase):
    def test_ci_cours_fixe_sur_ferie(self):
        # 4 matins fixés du 1er au 4 février 2027 (4 DJ = tout le volume), le 2 février est férié
        fixes = [{"subjectId": 1, "nature": "cours", "mode": "period", "start": "2027-02-01",
                  "end": "2027-02-04", "creneaux": [1, 2]}]
        E, res = lancer([semestre(matieres=[matiere(1, 7, 4)], fixes=fixes)], [], feries=("2027-02-02",))
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"))
        dates = sorted({s["date"] for s in res["seances"]})
        self.assertEqual(dates, ["2027-02-01", "2027-02-03", "2027-02-04"])   # rien replacé ailleurs
        self.assertNotIn("2027-02-02", dates)
        self.assertEqual(res["verification"], [])

    def test_cpi_case_feriee_creditee(self):
        from planning.solver_cpi.adapter import construire_entrees as entrees_cpi
        from planning.solver_cpi.cpsat import resoudre as resoudre_cpi
        payload = {"semestres": [{"semestre": "S1", "debut": "2026-09-07", "fin": "2027-01-31",
                                  "vacances": [{"start": "2026-10-31", "end": "2026-11-08"},
                                               {"start": "2026-12-19", "end": "2027-01-03"}],
                                  "evenements": [], "fixes": []}],
                   "feries": [{"date": d, "label": "Férié"} for d in ("2026-11-18", "2027-01-11", "2027-01-14")]}
        res = resoudre_cpi(entrees_cpi(payload), {"temps_max_s": 20})
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"))
        self.assertEqual(res["verification"], [])
        bilan = res["bilan_volumes"]["S1"]
        self.assertGreater(sum(v.get("ferie_dj", 0) for v in bilan.values()), 0)
        self.assertEqual(bilan["PI"]["ferie_dj"], 2.0)          # lundi 11/01 férié : Projet d'Ing. réputé fait
        self.assertEqual(bilan["PI"]["place_dj"], bilan["PI"]["prevu_dj"])


class DisponibilitesPrioritairesEtSuccessives(SimpleTestCase):
    def test_periode_prioritaire(self):
        # 2 DJ à placer ; le professeur est disponible chaque lundi ET sur la période du 10 au 11 février :
        # la période (disponibilité ponctuelle) est remplie en priorité.
        dispo = [{"mode": "weekly", "weekday": "Lundi", "period": "both"},
                 {"mode": "periode", "date_debut": "2027-02-10", "date_fin": "2027-02-11"}]
        E, res = lancer([semestre(matieres=[matiere(1, 7, 2)])], [{"id": 7, "disponibilites": dispo}])
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"))
        self.assertTrue(all(s["date"] in ("2027-02-10", "2027-02-11") for s in res["seances"]), res["seances"])

    def test_successif_matin(self):
        # Période du mercredi 3 au vendredi 12 février, préférence « successif » le matin :
        # 2 DJ -> deux matins consécutifs (une disponibilité hebdomadaire n'autorise qu'un jour par semaine)
        dispo = [{"mode": "periode", "date_debut": "2027-02-03", "date_fin": "2027-02-12",
                  "successif": True, "successif_plage": "morning"}]
        E, res = lancer([semestre(matieres=[matiere(1, 7, 2)])], [{"id": 7, "disponibilites": dispo}])
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"))
        self.assertTrue(all(s["creneau"] in (1, 2) for s in res["seances"]), res["seances"])
        jours = sorted({s["date"] for s in res["seances"]})
        self.assertEqual(len(jours), 2)
        from datetime import date as _date
        self.assertEqual((_date.fromisoformat(jours[1]) - _date.fromisoformat(jours[0])).days, 1)


class PreferenceMatinApresMidi(SimpleTestCase):
    def test_preference_apres_midi(self):
        # disponible toute la journée les mardis, préférence : l'après-midi
        dispo = [{"mode": "weekly", "weekday": "Mardi", "period": "both", "preference_plage": "afternoon"}]
        E, res = lancer([semestre(matieres=[matiere(1, 7, 2)])], [{"id": 7, "disponibilites": dispo}])
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"))
        self.assertTrue(res["seances"])
        self.assertTrue(all(s["creneau"] >= 3 for s in res["seances"]), res["seances"])


class UneSeanceParSemaine(SimpleTestCase):
    def test_disponibilite_hebdomadaire(self):
        # Lundi et mardi chaque semaine, 2 DJ sur 2 semaines : un seul jour par semaine (pas lundi + mardi)
        dispo = [{"mode": "weekly", "weekday": w, "period": "both"} for w in ("Lundi", "Mardi")]
        E, res = lancer([semestre(matieres=[matiere(1, 7, 2)])], [{"id": 7, "disponibilites": dispo}])
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"))
        self.assertEqual(res["verification"], [])
        from datetime import date as _date
        jours = {s["date"] for s in res["seances"]}
        semaines = [_date.fromisoformat(d).isocalendar()[1] for d in jours]
        self.assertEqual(len(semaines), len(set(semaines)), res["seances"])
