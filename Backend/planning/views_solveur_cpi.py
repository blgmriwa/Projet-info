"""
Endpoint du solveur CPI — fichier Backend/planning/views_solveur_cpi.py (voir urls_solveur_cpi.txt)

  POST /api/solveur-cpi/generer/     calcul synchrone (< 5 s en pratique) ; renvoie grilles, séances, alertes

Corps : {"payload": {...format de solver_cpi/adapter.py...}, "parametres": {...}}
Le CPI (S1-S4) n'utilise jamais le solveur CI, et inversement : tout semestre hors S1-S4 est refusé.
"""
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .solver_cpi.adapter import construire_entrees
from .solver_cpi.cpsat import SEMESTRES_CPI, resoudre

CODES_HTTP = {}   # le statut du calcul est dans la réponse (OPTIMAL, INFEASIBLE…) : toujours 200


class SolveurCpiView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        payload = request.data.get("payload")
        if not isinstance(payload, dict) or not payload.get("semestres"):
            return Response({"detail": "Le champ « payload.semestres » est obligatoire."},
                            status=status.HTTP_400_BAD_REQUEST)
        noms = {str(s.get("semestre", "")).upper() for s in payload["semestres"]}
        if not noms <= set(SEMESTRES_CPI):
            return Response({"detail": f"Solveur réservé au cycle CPI (S1 à S4) : {sorted(noms)}."},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            entrees = construire_entrees(payload)
            res = resoudre(entrees, request.data.get("parametres") or {})
        except (KeyError, ValueError) as e:
            return Response({"detail": f"Données invalides : {e}"}, status=status.HTTP_400_BAD_REQUEST)
        res["parametres"] = {k: v for k, v in res["parametres"].items()}
        return Response(res, status=CODES_HTTP.get(res["statut"], 200))
