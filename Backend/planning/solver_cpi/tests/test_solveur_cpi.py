"""
Tests du solveur CPI — Backend/planning/solver_cpi/tests/test_solveur_cpi.py

Lancement (depuis Backend/) :
    python -m unittest planning.solver_cpi.tests.test_solveur_cpi -v
    (ou python manage.py test planning.solver_cpi)

grilles_reference.json contient les grilles lues dans S1..S4.pdf (extraction_pdf.py) : calendrier réel,
jours fermés, séances de la semaine de rentrée, et contenu de chaque case. Les tests régénèrent chaque
semestre sur son calendrier réel et comparent case par case avec le PDF.
"""
import json
import os
import unittest
from datetime import date, timedelta

from .. import patterns as P
from ..adapter import construire_entrees
from ..cpsat import resoudre

ICI = os.path.dirname(__file__)
REF = json.load(open(os.path.join(ICI, "grilles_reference.json"), encoding="utf-8"))


def _lundi(d):
    return d - timedelta(days=d.weekday())


def entree_pdf(sem, avec_imposes=True, **extra):
    r = {k: v for k, v in REF[sem].items() if k != "grille_pdf" and (avec_imposes or k != "imposes")}
    r.update(extra)
    return r


def ressemblance(res, sem):
    tot = eq = 0
    for d, ligne in res["grilles"][sem].items():
        pdf = REF[sem]["grille_pdf"][d]
        for c, cel in enumerate(ligne):
            if cel["type"] == "ferme":
                continue
            tot += 1
            eq += (cel.get("code") or "·") == pdf[c]
    return eq / tot


def ds_du(res, sem):
    return sorted((date.fromisoformat(d), cel["code"]) for d, l in res["grilles"][sem].items()
                  for c, cel in enumerate(l) if cel.get("code") in ("DSM", "DSP") and c % 2 == 0)


class ReproductionDesPDF(unittest.TestCase):
    """Chaque semestre, régénéré sur son calendrier réel, doit ressembler au PDF et respecter le pattern."""

    def _cas(self, sem, seuil, **extra):
        res = resoudre({"semestres": [entree_pdf(sem, **extra)]})
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"), res["causes"])
        self.assertEqual(res["verification"], [])
        taux = ressemblance(res, sem)
        self.assertGreaterEqual(taux, seuil, f"{sem} : {taux:.1%} de cases identiques au PDF")
        return res

    def test_S1(self):
        self._cas("S1", 0.90)

    def test_S3(self):
        self._cas("S3", 0.90)

    def test_S4(self):
        self._cas("S4", 0.90)

    def test_S2_comme_S1_avec_evenements_S4(self):
        # Règle confirmée : S2 = placement des matières de S1 + calendrier/événements de S4 (même période).
        base = entree_pdf("S4", avec_imposes=False)
        res = resoudre({"semestres": [dict(base, semestre="S2")]})
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"))
        self.assertEqual(res["verification"], [])
        # même semaine homogène qu'en S1 : un mardi de DS est suivi d'un mercredi « Maths puis Phys.TD »
        for d, ligne in res["grilles"]["S2"].items():
            dd = date.fromisoformat(d)
            if dd.weekday() == 2 and ligne[0].get("code") and res["semaines"]["S2"].get(_lundi(dd).isoformat()) == "B":
                self.assertEqual(ligne[0]["code"], "MA", d)


class PatternsObligatoires(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base = entree_pdf("S3", avec_imposes=False)
        cls.res = resoudre({"semestres": [dict(base, semestre="S1"), dict(base, semestre="S3")]})

    def test_statut(self):
        self.assertIn(self.res["statut"], ("OPTIMAL", "FEASIBLE"))
        self.assertEqual(self.res["verification"], [])

    def test_projet_ingenierie(self):
        for sem, jour in (("S1", 0), ("S3", 4)):
            for d, ligne in self.res["grilles"][sem].items():
                for cel in ligne:
                    if cel.get("code") == "PI":
                        self.assertEqual(date.fromisoformat(d).weekday(), jour, f"{sem} PI le {d}")

    def test_chaque_case_dans_le_pattern(self):
        for sem in ("S1", "S3"):
            an = P.ANNEE_DU_SEMESTRE[sem]
            types = self.res["semaines"][sem]
            for d, ligne in self.res["grilles"][sem].items():
                dd = date.fromisoformat(d)
                t = types.get(_lundi(dd).isoformat())
                for c, cel in enumerate(ligne):
                    code = cel.get("code")
                    if not code or cel["seances"] and cel["seances"][0]["impose"]:
                        continue
                    autorises = [v for v, _ in P.domaine(an, t, dd.weekday(), c)]
                    report = code in ("DSM", "DSP") and any(dd.weekday() == j and c in cr for j, cr in P.REPORTS_DS)
                    self.assertTrue(code in autorises or report, f"{sem} {d} c{c + 1} {code} semaine {t}")

    def test_alternance_A_B(self):
        for sem in ("S1", "S3"):
            suite = [t for _, t in sorted(self.res["semaines"][sem].items())]
            self.assertTrue(all(a != b for a, b in zip(suite, suite[1:])))

    def test_groupes_equilibres(self):
        for sem in ("S1", "S3"):
            b = self.res["bilan_volumes"][sem]
            for code in ("TDM", "TDP", "EXP"):
                self.assertEqual(b[f"{code}_G1"]["prevu_dj"], b[f"{code}_G2"]["prevu_dj"])
                self.assertLessEqual(b[f"{code}_G1"]["place_dj"], b[f"{code}_G1"]["prevu_dj"])

    def test_volumes_jamais_depasses(self):
        for sem in ("S1", "S3"):
            for cle, v in self.res["bilan_volumes"][sem].items():
                if "prevu_dj" in v:
                    self.assertLessEqual(v["place_dj"], v["prevu_dj"], cle)
                else:
                    self.assertEqual(v["place"], v["prevu"], cle)


class AlternanceDesDS(unittest.TestCase):
    def _verifier_periode(self, res, s1, s2):
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"), res["causes"])
        self.assertEqual(res["verification"], [])
        d1, d2 = ds_du(res, s1), ds_du(res, s2)
        # jamais le même jour
        self.assertFalse({d for d, _ in d1} & {d for d, _ in d2})
        # Maths d'abord, puis alternance Maths / Physique, chaque DS en semaine B
        for ds, sem in ((d1, s1), (d2, s2)):
            seq = [x for _, x in ds]
            self.assertEqual(seq[0], "DSM")
            self.assertTrue(all(a != b for a, b in zip(seq, seq[1:])), seq)
            for d, _ in ds:
                self.assertEqual(res["semaines"][sem][_lundi(d).isoformat()], "B")
        # DS k de la meneuse en semaine w -> DS k de l'autre année la semaine de cours suivante
        per = P.PERIODE_DU_SEMESTRE[s1]
        L, F = (d1, d2) if res["annee_meneuse"][per] == "1A" else (d2, d1)
        semF = s2 if res["annee_meneuse"][per] == "1A" else s1
        actives = sorted(date.fromisoformat(k) for k in res["semaines"][semF])
        for X in ("DSM", "DSP"):
            l = [_lundi(d) for d, x in L if x == X]
            f = [_lundi(d) for d, x in F if x == X]
            for k in range(min(len(l), len(f))):
                self.assertEqual(f[k], next(w for w in actives if w > l[k]), f"{X} n°{k + 1}")

    def test_automne(self):
        base = entree_pdf("S3", avec_imposes=False)
        res = resoudre({"semestres": [dict(base, semestre="S1"), dict(base, semestre="S3")]})
        self._verifier_periode(res, "S1", "S3")

    def test_printemps(self):
        base = entree_pdf("S4", avec_imposes=False)
        res = resoudre({"semestres": [dict(base, semestre="S2"), dict(base, semestre="S4")]})
        self._verifier_periode(res, "S2", "S4")

    def test_sens_inverse_2A_meneuse(self):
        base = entree_pdf("S3", avec_imposes=False)
        res = resoudre({"semestres": [dict(base, semestre="S1"), dict(base, semestre="S3")],
                        "parametres": {"annee_meneuse": "2A"}})
        self.assertEqual(res["annee_meneuse"]["automne"], "2A")
        self._verifier_periode(res, "S1", "S3")


class Impossibilites(unittest.TestCase):
    def test_trop_de_DS(self):
        base = entree_pdf("S3", avec_imposes=False)
        res = resoudre({"semestres": [dict(base, semestre="S3", volumes={"DSM": 12, "DSP": 12})]})
        self.assertEqual(res["statut"], "INFEASIBLE")
        self.assertTrue(any(c["regle"].startswith("nombre_DS") for c in res["causes"]), res["causes"])

    def test_semaine_calendaire_apres_vacances(self):
        # "mardi de la semaine suivante" au sens calendaire : la meneuse ne peut pas avoir de DS
        # juste avant des vacances ; avec 8 DS chacun, le calendrier S3 2025 le permet encore ou non :
        base = entree_pdf("S3", avec_imposes=False)
        res = resoudre({"semestres": [dict(base, semestre="S1"), dict(base, semestre="S3")],
                        "parametres": {"semaine_suivante": "calendaire"}})
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE", "INFEASIBLE"))
        if res["statut"] == "INFEASIBLE":
            self.assertTrue(res["causes"])
        else:
            self.assertEqual(res["verification"], [])

    def test_alternance_impossible(self):
        res = resoudre({"semestres": [entree_pdf("S3", volumes={"DSM": 4, "DSP": 1})]})
        self.assertEqual(res["statut"], "CONTROLES_BLOQUANTS")

    def test_semestre_CI_refuse(self):
        res = resoudre({"semestres": [dict(entree_pdf("S3"), semestre="S5")]})
        self.assertEqual(res["statut"], "CONTROLES_BLOQUANTS")

    def test_volumes_stricts(self):
        res = resoudre({"semestres": [entree_pdf("S3", avec_imposes=False, volumes={"MA": 60})],
                        "parametres": {"volumes_stricts": True}})
        self.assertEqual(res["statut"], "INFEASIBLE")
        self.assertTrue(any("capacite_S3_MA" == c["regle"] for c in res["causes"]), res["causes"])


class Adaptateur(unittest.TestCase):
    def test_S2_reprend_les_evenements_de_S4(self):
        ev = [{"name": "Semaine de la science", "start": "2026-04-02", "end": "2026-04-03"}]
        e = construire_entrees({"semestres": [
            {"semestre": "S2", "debut": "2026-02-02", "fin": "2026-06-26"},
            {"semestre": "S4", "debut": "2026-02-02", "fin": "2026-06-26", "evenements": ev}]})
        self.assertIn("2026-04-02", e["semestres"][0]["fermes"])


    def test_payload_interface(self):
        payload = {
            "semestres": [{"semestre": "S1", "debut": "2025-09-15", "fin": "2026-01-30",
                           "vacances": [{"start": "2025-11-03", "end": "2025-11-07"}],
                           "evenements": [{"name": "Prépa Sem Sc", "start": "2025-10-03", "end": "2025-10-03",
                                           "halfDay": "afternoon"}],
                           "matieres": [{"nom": "Mathématiques", "modalites": [
                               {"nom": "Cours", "volume_dj": 26}, {"nom": "TD groupe", "volume_dj": "10,5"},
                               {"nom": "Examen", "volume_dj": 4}]},
                               {"nom": "Informatique", "modalites": [{"nom": "Examen", "volume_dj": 1.5}]}]}],
            "feries": ["2025-11-06"],
        }
        e = construire_entrees(payload)
        s = e["semestres"][0]
        self.assertEqual(s["volumes"]["MA"], 26)
        self.assertEqual(s["volumes"]["TDM"], 10.5)
        self.assertEqual(s["volumes"]["DSM"], 4)
        self.assertEqual((s["volumes"]["DSI"], s["volumes"]["EXI"]), (1, 1))
        self.assertEqual(set(s["fermes"]["2025-10-03"]), {"2", "3"})
        self.assertIn("2025-11-06", s["fermes"])
        res = resoudre(e)
        self.assertIn(res["statut"], ("OPTIMAL", "FEASIBLE"))
        self.assertEqual(res["verification"], [])


@unittest.skipUnless(os.environ.get("CPI_PDF_DIR"), "définir CPI_PDF_DIR (dossier contenant S1.pdf..S4.pdf)")
class ExtractionPDF(unittest.TestCase):
    def test_table_patterns_a_jour(self):
        from ..extraction_pdf import apprendre
        d = os.environ["CPI_PDF_DIR"]
        table, conflits = apprendre({"1A": [f"{d}/S1.pdf", f"{d}/S2.pdf"], "2A": [f"{d}/S3.pdf", f"{d}/S4.pdf"]})
        # chaque contenu vu au moins 2 fois dans les PDF est autorisé par patterns.py
        for an, D in table.items():
            for (t, j, c), cnt in D.items():
                autorises = {v for v, _ in P.domaine(an, t, j, c)} | {"LIBRE"}
                for v, n in cnt.items():
                    v = "LIBRE" if v == "·" else v
                    if n >= 2 and v not in ("DSM", "DSP"):
                        self.assertIn(v, autorises, (an, t, j, c))


if __name__ == "__main__":
    unittest.main()
