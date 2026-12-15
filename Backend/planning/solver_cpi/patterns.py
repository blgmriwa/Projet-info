"""
Patterns de placement CPI extraits des plannings de référence S1.pdf, S2.pdf (1A) et S3.pdf, S4.pdf (2A).

Fichier : Backend/planning/solver_cpi/patterns.py
Aucune dépendance Django ni OR-Tools : c'est une table de données, régénérable avec extraction_pdf.py.

Vocabulaire
-----------
* Une journée = 4 créneaux (index 0..3) : 0-1 le matin, 2-3 l'après-midi. 1 créneau = 0,5 demi-journée (DJ),
  ce qui reproduit exactement les volumes des légendes (ex. S1 : Projet d'Ing. 15 lundis x 4 créneaux = 30 DJ).
* Semaine A / semaine B : les quatre PDF suivent un cycle de 2 semaines de cours. Les semaines sans cours
  (vacances complètes) ne comptent pas : le cycle reprend après elles.
    - Semaine B = semaine de DS (mardi après-midi), semaine A = semaine « Informatique » le mardi matin.
* Un « contenu » de créneau est un code :
    - classe entière : "MA" Maths cours, "PH" Physique cours, "FR", "AN", "INF" Informatique, "PI" Projet d'Ing.,
      "DSM" DS Maths, "DSP" DS Physique, "DSI" DS Informatique, "EXI" Examen Informatique,
      "EXPC" Physique expérimentale (cours, classe entière : uniquement par séance imposée)
    - par groupe "G1/G2" : "TDP/EXP" = G1 en TD de Physique pendant que G2 est en Physique expérimentale.
      Codes de groupe : "TDM" TD Maths, "TDP" TD Physique, "EXP" Physique expérimentale (projet groupe).
    - "LIBRE" : créneau laissé vide PAR LE PATTERN (observé dans les PDF, ex. vendredi matin 1A en semaine B).

Chaque case de la table donne la liste ordonnée des contenus AUTORISÉS (contrainte dure : rien d'autre ne
peut y être placé), avec le nombre d'occurrences observées dans les PDF (sert uniquement à départager les
contenus autorisés, jamais à autoriser un contenu absent de la liste).
"""

CRENEAUX = 4
JOURS = ("Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi")
DUREE_CRENEAU_DJ = 0.5

LIBELLES = {
    "MA": ("Mathématiques", "Cours", "Maths"),
    "PH": ("Physique Théorique", "Cours", "Physique"),
    "FR": ("Français", "Cours", "Français"),
    "AN": ("Anglais", "Cours", "Anglais"),
    "INF": ("Informatique", "Cours - TP", "Informatique"),
    "PI": ("Projet d'Ingénierie", "Cours - TP", "Projet d'Ing."),
    "TDM": ("Mathématiques", "TD groupe", "Maths TD"),
    "TDP": ("Physique Théorique", "TD groupe", "Phys.TD"),
    "EXP": ("Physique Expérimentale", "Projet groupe", "Phys.Ex."),
    "EXPC": ("Physique Expérimentale", "Cours", "Phys.Ex."),
    "DSM": ("Mathématiques", "Examen", "DS Mathématiques"),
    "DSP": ("Physique Théorique", "Examen", "DS Physique"),
    "DSI": ("Informatique", "Examen", "DS Info"),
    "EXI": ("Informatique", "Examen", "Examen Informatique"),
}
CODES_GROUPE = {"TDM", "TDP", "EXP"}
# Contenus qui occupent toujours une demi-journée entière (cellule fusionnée sur 2 colonnes dans les PDF)
# DS Info et Examen Info prennent la place de la séance d'Informatique (mardi matin A) : une demi-journée.
BLOCS_DEMI_JOURNEE = {"PI", "DSM", "DSP", "DSI", "EXI"}
# Contenus « événements d'évaluation » comptés en nombre et non en volume horaire
EVALUATIONS = {"DSM", "DSP", "DSI", "EXI"}

_TUE_A = [[("INF", 21), ("DSI", 3), ("EXI", 3)], [("INF", 24), ("DSI", 3), ("EXI", 3)],
          [("TDP/EXP", 27)], [("TDP/EXP", 27)]]
_TUE_B = [[("TDM/EXP", 23)], [("TDM/EXP", 23)],
          [("DSM", 12), ("DSP", 11), ("LIBRE", 1)], [("DSM", 12), ("DSP", 11), ("LIBRE", 1)]]
_THU_A = [[("MA", 26)], [("MA", 26)], [("EXP/TDP", 25)], [("EXP/TDP", 25)]]
_THU_B = [[("EXP/TDM", 24)], [("EXP/TDM", 24)], [("PH", 15), ("TDM/TDM", 11)], [("PH", 26)]]
_PI_1A = [[("PI", 18)]] * 4   # lundi 1A
_PI_2A = [[("PI", 30)]] * 4   # vendredi 2A

PATTERNS = {
    # Première année (S1/S2)
    "1A": {
        "A": {
            0: _PI_1A,
            1: _TUE_A,
            2: [[("TDP/TDP", 8)], [("MA", 8)], [("FR", 8)], [("AN", 8)]],
            3: _THU_A,
            4: [[("MA", 6), ("PH", 2)], [("PH", 8)], [("FR", 8)], [("AN", 8)]],
        },
        "B": {
            0: _PI_1A,
            1: _TUE_B,
            2: [[("MA", 9)], [("TDP/TDP", 9)], [("FR", 8)], [("AN", 8)]],
            3: _THU_B,
            4: [[("LIBRE", 5), ("PH", 3)], [("MA", 8)], [("FR", 8)], [("AN", 8)]],
        },
    },
    # Deuxième année (S3/S4)
    "2A": {
        "A": {
            0: [[("PH", 17)], [("PH", 17)], [("AN", 18)], [("FR", 18)]],
            1: _TUE_A,
            2: [[("TDP/TDP", 17)], [("MA", 17)], [("AN", 17)], [("FR", 17)]],
            3: _THU_A,
            4: _PI_2A,
        },
        "B": {
            0: [[("MA", 17)], [("MA", 17)], [("AN", 17)], [("FR", 17)]],
            1: _TUE_B,
            2: [[("MA", 17)], [("TDP/TDP", 17)], [("AN", 17)], [("FR", 17)]],
            3: _THU_B,
            4: _PI_2A,
        },
    },
}

# Report du DS quand le mardi de la semaine B est fermé (férié, événement) :
# S1 : DS4 Maths le mercredi après-midi (15/01/2025) ; S4 : DS8 Physique le jeudi matin (18/06/2026).
# Ordre de priorité : mercredi après-midi, puis jeudi matin. Jamais ailleurs.
REPORTS_DS = [(2, (2, 3)), (3, (0, 1))]

# Ordre des DS dans un semestre : toujours Maths en premier, puis alternance Maths / Physique (4 PDF sur 4).
PREMIER_DS = "DSM"

# DS Informatique : séance d'Informatique (mardi matin, créneaux 0-1) d'une semaine A au milieu du semestre.
# Observé à 44 % (S1), 38 % (S3) et 53 % (S4) de la suite des semaines de cours.
FENETRE_DS_INFO = (0.30, 0.60)
# Examen Informatique : mardi matin (créneaux 0-1) de la dernière semaine A du semestre (S1, S3, S4).

# Volumes par défaut (en DJ) : légendes de S1 et S3 ; pour S2 et S4 (sans légende), comptage des PDF.
# Les codes de groupe sont des volumes PAR GROUPE. DSM/DSP/DSI/EXI sont des NOMBRES d'épreuves.
VOLUMES_DEFAUT = {
    "S1": {"PI": 30, "MA": 26, "TDM": 10.5, "PH": 14.5, "TDP": 16.5, "EXP": 15, "EXPC": 1, "INF": 7.5,
           "FR": 16.5, "AN": 16.5, "DSM": 4, "DSP": 4, "DSI": 1, "EXI": 1},
    "S2": {"PI": 32, "MA": 22.5, "TDM": 10, "PH": 13.5, "TDP": 15, "EXP": 15, "INF": 8,
           "FR": 14.5, "AN": 14.5, "DSM": 5, "DSP": 4, "DSI": 0, "EXI": 0},
    "S3": {"PI": 34, "MA": 27, "TDM": 11, "PH": 16, "TDP": 16, "EXP": 17, "INF": 7.5,
           "FR": 16, "AN": 16, "DSM": 4, "DSP": 4, "DSI": 1, "EXI": 1},
    "S4": {"PI": 29, "MA": 27, "TDM": 10, "PH": 15, "TDP": 18, "EXP": 17, "INF": 7.5,
           "FR": 18, "AN": 18, "DSM": 4, "DSP": 4, "DSI": 1, "EXI": 1},
}

ANNEE_DU_SEMESTRE = {"S1": "1A", "S2": "1A", "S3": "2A", "S4": "2A"}
PERIODE_DU_SEMESTRE = {"S1": "automne", "S3": "automne", "S2": "printemps", "S4": "printemps"}


def parties(valeur):
    """'TDP/EXP' -> ('TDP', 'EXP') ; 'MA' -> ('MA', 'MA')."""
    if "/" in valeur:
        g1, g2 = valeur.split("/")
        return g1, g2
    return valeur, valeur


def est_groupe(valeur):
    return "/" in valeur


def domaine(annee, type_semaine, jour, creneau):
    """Contenus autorisés (liste de (code, occurrences)) pour une case du pattern."""
    return PATTERNS[annee][type_semaine][jour][creneau]
