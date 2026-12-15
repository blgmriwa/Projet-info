"""Constantes et fonctions partagées (aucune dépendance Django)."""

CRENEAUX = 4  # P12 : créneaux 1 et 2 le matin, 3 et 4 l'après-midi (1 créneau = 1h30, P03)
DUREES_AUTORISEES = (1, 2, 4)  # P02 / C03 : 1h30, demi-journée (DJ), journée
TYPES_EVALUATION = ("quiz", "ds", "soutenance", "examen", "autre")
REGLES_EVALUATION = ("libre", "apres_progress", "apres_enseignement", "periode")


class ControleError(ValueError):
    """Donnée d'entrée qui rend le modèle non résoluble (message explicite)."""


def debuts_possibles(L, ok):
    """
    Index de départ valides pour une séance de L créneaux.
      C02 : aucun créneau bloqué (ok[s] = 0 interdit)
      C03 : L = 2 -> départ en 1 ou 3 ; L = 4 -> départ en 1 ; L = 1 -> libre
      C07 : ok contient déjà la disponibilité du professeur si elle s'applique
    ok : liste de N entiers 0/1, index = jour * 4 + (créneau - 1)
    """
    if L not in DUREES_AUTORISEES:
        raise ControleError(f"Durée de séance non supportée : {L} créneaux (1, 2 ou 4).")
    res = []
    for d in range(len(ok) // CRENEAUX):
        for c in range(1, CRENEAUX + 1):
            if L == 2 and c not in (1, 3):
                continue
            if L == 4 and c != 1:
                continue
            if c + L - 1 > CRENEAUX:
                continue
            x = d * CRENEAUX + (c - 1)
            if all(ok[x + k] for k in range(L)):
                res.append(x)
    return res


def ok_evaluation(ev, lib_sem, dispo_prof):
    """Créneaux utilisables par une évaluation : Lib, et Disp(p) pour une soutenance SEULEMENT (C07).
    Les examens, quiz et DS ne dépendent pas de la disponibilité du professeur."""
    N = len(lib_sem)
    if ev["type"] == "soutenance" and dispo_prof is not None:
        return [lib_sem[s] * dispo_prof[s] for s in range(N)]
    return list(lib_sem)


def debuts_evaluation(ev, lib_sem, dispo_prof):
    """Départs valides d'une instance d'évaluation, fenêtre [jour_min, jour_max] comprise (C10)."""
    debuts = debuts_possibles(ev["L"], ok_evaluation(ev, lib_sem, dispo_prof))
    fen = ev.get("fenetre")
    if fen:
        jmin, jmax = fen
        debuts = [x for x in debuts if jmin <= x // CRENEAUX <= jmax]
    return debuts
