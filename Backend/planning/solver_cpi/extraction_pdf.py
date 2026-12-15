"""
Extraction des patterns depuis les plannings PDF de référence — Backend/planning/solver_cpi/extraction_pdf.py

Outil de développement (pas utilisé à l'exécution) : relit S1.pdf..S4.pdf et recalcule la table de
patterns.py. Dépendance : pdfplumber (pip install pdfplumber), uniquement pour cet outil.

    python -m planning.solver_cpi.extraction_pdf S1.pdf S2.pdf S3.pdf S4.pdf

Méthode
  1. Lecture des mots et des traits verticaux du PDF (pdfplumber).
  2. Chaque bloc-mois est repéré par son en-tête (« OCTOBRE 2024 ») et la colonne des numéros de jour.
  3. La zone des créneaux d'un bloc est découpée en 4 colonnes égales ; chaque texte est rattaché à son jour
     (ligne) et aux colonnes couvertes par sa cellule (traits verticaux qui l'encadrent) : une cellule
     fusionnée sur 2 colonnes = une demi-journée.
  4. « G1: … » / « G2: … » empilés dans une même colonne = organisation par groupe.
  5. Chaque semaine reçoit son type : B si le mardi porte un DS (ou TD Maths G1 / Phys.Ex. G2 le matin),
     A si le mardi matin est en Informatique ; à défaut, l'ordre du mercredi matin.
  6. Comptage, par année, type de semaine, jour et créneau, des contenus observés hors événements.
"""
import collections
import datetime
import re
import sys

MOIS = {"JANVIER": 1, "FEVRIER": 2, "FÉVRIER": 2, "MARS": 3, "AVRIL": 4, "MAI": 5, "JUIN": 6, "JUILLET": 7,
        "AOUT": 8, "SEPTEMBRE": 9, "OCTOBRE": 10, "NOVEMBRE": 11, "DECEMBRE": 12, "DÉCEMBRE": 12}
CODES = {"Maths": "MA", "Physique": "PH", "Français": "FR", "Anglais": "AN", "Informatique": "INF",
         "Projet d'Ing.": "PI", "Maths TD": "TDM", "Phys.TD": "TDP", "Phys.Ex.": "EXP", "DS Info": "DSI",
         "Examen Informatique": "EXI"}


def lire_pdf(chemin):
    """Retourne {date ISO: [ {s, e, pos, txt} ]} (s..e = colonnes couvertes, 0..4)."""
    import pdfplumber
    p = pdfplumber.open(chemin).pages[0]
    sc = p.width / 1190.52 if p.width < 700 else 1.0          # S3/S4 sont au format A4 (échelle 1/2)
    ws = p.extract_words(keep_blank_chars=True, x_tolerance=1.5 * sc, y_tolerance=1.5 * sc)
    for w in ws:
        w["text"] = w["text"].strip()
    heads = []
    for w in ws:
        m = re.match(r"^([A-ZÉ]+)\s+(20\d\d)$", w["text"])
        if m and m.group(1) in MOIS:
            heads.append((w, MOIS[m.group(1)], int(m.group(2))))
    htop = min(h[0]["top"] for h in heads)
    ybot = min([w["top"] for w in ws if w["text"].startswith("Mati")] + [p.height])
    digits = [w for w in ws if re.fullmatch(r"\d{1,2}", w["text"]) and htop < w["top"] < ybot]
    letters = [w for w in ws if re.fullmatch(r"[LMJVSD]", w["text"]) and w["top"] < ybot]
    cols = []
    for x in sorted(set(round(d["x0"]) for d in digits if d["text"] == "1")):
        if not cols or x - cols[-1] > 30 * sc:
            cols.append(x)
    vedges = [e for e in p.edges if e["orientation"] == "v" and e["bottom"] - e["top"] > 2 * sc]
    out = {}
    for bi, bx in enumerate(cols):
        bend = cols[bi + 1] - 5 * sc if bi + 1 < len(cols) else p.width
        h = min(heads, key=lambda h: abs((h[0]["x0"] + h[0]["x1"]) / 2 - (bx + bend) / 2))
        mo, yr = h[1], h[2]
        days = sorted([d for d in digits if bx - 6 * sc <= d["x0"] <= bx + 6 * sc], key=lambda d: d["top"])
        lx1 = max(l["x1"] for l in letters if bx < l["x0"] < bx + 40 * sc)
        cand = sorted(set(round(e["x0"], 1) for e in vedges if lx1 < e["x0"] < bend + 3 * sc))
        cl = []
        for c in cand:
            if not cl or c - cl[-1][-1] > 3 * sc:
                cl.append([c])
            else:
                cl[-1].append(c)
        B = [sum(c) / len(c) for c in cl]
        s0, s1 = B[0], B[-1]
        bounds = [s0 + i * (s1 - s0) / 4 for i in range(5)]
        ys = [(d["top"] + d["bottom"]) / 2 for d in days]
        rh = (ys[-1] - ys[0]) / (len(ys) - 1)
        for d, yc in zip(days, ys):
            items = []
            for t in ws:
                xc, tyc = (t["x0"] + t["x1"]) / 2, (t["top"] + t["bottom"]) / 2
                if not (s0 < xc < s1 and yc - rh / 2 < tyc <= yc + rh / 2):
                    continue
                exs = [e["x0"] for e in vedges if e["top"] - 1 <= tyc <= e["bottom"] + 1 and s0 - 3 * sc < e["x0"] < s1 + 3 * sc]
                L = max([x for x in exs if x <= xc] + [s0])
                R = min([x for x in exs if x >= xc] + [s1])
                a = min(range(5), key=lambda i: abs(bounds[i] - L))
                b = min(range(5), key=lambda i: abs(bounds[i] - R))
                pos = "mid" if abs(tyc - yc) < rh * 0.18 else ("top" if tyc < yc else "bot")
                items.append({"s": a, "e": b, "pos": pos, "txt": t["text"]})
            out[datetime.date(yr, mo, int(d["text"])).isoformat()] = items
    return out


def cellules(items):
    """4 codes de créneau pour un jour ('MA', 'TDP/EXP', 'DSM', 'EVT', '·')."""
    S = [{} for _ in range(4)]
    for i in items:
        t = re.sub(r"\s+", " ", i["txt"].replace("Phy.TD", "Phys.TD")).strip()
        for k in range(i["s"], i["e"]):
            m = re.match(r"(G[12]):\s*(.*)", t)
            if m:
                S[k][m.group(1)] = m.group(2)
            else:
                S[k]["all"] = (S[k].get("all", "") + " " + t).strip()
    out = []
    for s in S:
        if "all" in s:
            a = s["all"]
            m = re.match(r"DS\d+ (Math|Phys)", a)
            if m:
                out.append("DSM" if m.group(1) == "Math" else "DSP")
            elif a in CODES:
                out.append("EXPC" if a == "Phys.Ex." else CODES[a])
            else:
                out.append("EVT")
        elif s:
            out.append(CODES.get(s.get("G1"), "?") + "/" + CODES.get(s.get("G2"), "?"))
        else:
            out.append("·")
    return out


def semaines(grille):
    W = collections.OrderedDict()
    for k in sorted(grille):
        dt = datetime.date.fromisoformat(k)
        if dt.weekday() > 4:
            continue
        W.setdefault(dt - datetime.timedelta(days=dt.weekday()), {})[dt.weekday()] = \
            cellules(grille[k]) if grille[k] else None
    return W


def type_semaine(w):
    tue, wed = w.get(1), w.get(2)
    t = v = None
    if tue and "EVT" not in tue:
        if "DSM" in tue or "DSP" in tue or tue[0] == "TDM/EXP":
            t = "B"
        elif tue[0] in ("INF", "DSI", "EXI"):
            t = "A"
    if wed and "EVT" not in wed:
        if wed[0] == "TDP/TDP":
            v = "A"
        elif wed[0] == "MA" and wed[1] == "TDP/TDP":
            v = "B"
    if t and v and t != v:
        return "conflit"          # cas du S2 2023-2024 : mardi et mercredi-vendredi décalés
    return t or v


def apprendre(pdfs_par_annee):
    """{'1A': [S1.pdf, S2.pdf], '2A': [...]} -> (table de fréquences, semaines en conflit)."""
    table, conflits = {}, collections.defaultdict(list)
    for annee, pdfs in pdfs_par_annee.items():
        D = collections.defaultdict(collections.Counter)
        for chemin in pdfs:
            for lundi, w in semaines(lire_pdf(chemin)).items():
                ty = type_semaine(w)
                if ty == "conflit":
                    conflits[chemin].append(lundi.isoformat())
                    continue
                if not ty:
                    continue
                for jour, c in w.items():
                    if c is None or "EVT" in c:
                        continue
                    for cr in range(4):
                        D[(ty, jour, cr)][c[cr]] += 1
        table[annee] = D
    return table, dict(conflits)


if __name__ == "__main__":
    a = sys.argv[1:]
    table, conflits = apprendre({"1A": a[0:2], "2A": a[2:4]})
    for annee, D in table.items():
        print("=====", annee)
        for k in sorted(D):
            print(k, dict(D[k].most_common()))
    print("Semaines où mardi et mercredi n'ont pas le même type :", conflits)
