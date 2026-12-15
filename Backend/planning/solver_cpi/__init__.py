"""Solveur CPI (S1-S4) fondé sur les patterns des plannings de référence. Indépendant du solveur CI."""
from .cpsat import PARAMETRES_DEFAUT, controles, resoudre
from .verification import verifier

__all__ = ["resoudre", "controles", "verifier", "PARAMETRES_DEFAUT"]
