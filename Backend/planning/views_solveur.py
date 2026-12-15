"""
Endpoints du solveur CI — fichier Backend/planning/views_solveur.py (voir urls_solveur.txt).

  POST /api/solveur/runs/                lance le calcul, renvoie l'id (202)
  GET  /api/solveur/runs/                historique des runs de l'utilisateur
  GET  /api/solveur/runs/{id}/           statut, phase, Z1, Z2, contrôles, écarts, causes, journal
  GET  /api/solveur/runs/{id}/seances/   planning calculé (séances + évaluations)
"""
from functools import partial

from django.db import transaction
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .models import RunSolveur, SeancePlanifiee
from .tasks import lancer

SEMESTRES_CI = {"S5", "S6", "S7", "S8"}


class RunSolveurSerializer(serializers.ModelSerializer):
    class Meta:
        model = RunSolveur
        fields = ["id", "statut", "semestres", "phase", "mode", "z1", "z2", "detail_z2", "duree_s", "controles",
                  "ecarts", "causes", "verification", "journal", "erreur", "cree_le", "termine_le"]


class SeancePlanifieeSerializer(serializers.ModelSerializer):
    class Meta:
        model = SeancePlanifiee
        exclude = ["run"]


class SolveurRunViewSet(mixins.CreateModelMixin, mixins.RetrieveModelMixin, mixins.ListModelMixin,
                        viewsets.GenericViewSet):
    permission_classes = [IsAuthenticated]
    serializer_class = RunSolveurSerializer

    def get_queryset(self):
        return RunSolveur.objects.filter(utilisateur=self.request.user)

    def create(self, request, *args, **kwargs):
        payload = request.data.get("payload")
        if not isinstance(payload, dict) or not payload.get("semestres"):
            return Response({"detail": "Le champ « payload.semestres » est obligatoire."},
                            status=status.HTTP_400_BAD_REQUEST)
        noms = {str(s.get("semestre", "")).upper() for s in payload["semestres"]}
        if not noms <= SEMESTRES_CI:      # le CPI (S1-S4) a son propre générateur : jamais ce solveur
            return Response({"detail": f"Solveur réservé au cycle CI (S5 à S8) : {sorted(noms)}."},
                            status=status.HTTP_400_BAD_REQUEST)
        run = RunSolveur.objects.create(
            utilisateur=request.user, payload=payload, parametres=request.data.get("parametres") or {},
            semestres=",".join(sorted(noms)))
        transaction.on_commit(partial(lancer, run.pk))   # le thread ne démarre qu'une fois le run enregistré
        return Response({"id": run.pk, "statut": run.statut}, status=status.HTTP_202_ACCEPTED)

    @action(detail=True, methods=["get"])
    def seances(self, request, pk=None):
        run = self.get_object()
        return Response(SeancePlanifieeSerializer(run.seances.all(), many=True).data)
