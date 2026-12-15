
import json

from django.conf import settings
from django.contrib.auth import authenticate, login, logout, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.http import JsonResponse
from django.utils.crypto import constant_time_compare
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_encode, urlsafe_base64_decode
from django.views.decorators.csrf import ensure_csrf_cookie, csrf_protect
from django.views.decorators.http import require_GET, require_POST

from rest_framework import status, viewsets
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from .models import (
    PlanningValide,
    Semestre,
    Matiere,
    MatiereCatalogue,
    BlocOptionnel,
    MatiereSemestre,
    ModaliteEnseignement,
    GroupeEnseignement,
    Professeur,
    DisponibiliteEnseignant,
    AffectationProfesseur,
    Evaluation,
    Enseignement,
    DisponibiliteProfesseur,
    Planning,
    Seance,
    ContrainteFixe,
    CalendrierPartage,
    VacancePartagee,
    DisponibiliteAffectation,
)

from .serializers import (
    PlanningValideSerializer,
    SemestreSerializer,
    MatiereSerializer,
    MatiereCatalogueSerializer,
    BlocOptionnelSerializer,
    MatiereSemestreSerializer,
    ModaliteEnseignementSerializer,
    GroupeEnseignementSerializer,
    ProfesseurSerializer,
    DisponibiliteEnseignantSerializer,
    AffectationProfesseurSerializer,
    EvaluationSerializer,
    EnseignementSerializer,
    DisponibiliteProfesseurSerializer,
    PlanningSerializer,
    SeanceSerializer,
    ContrainteFixeSerializer,
    CalendrierPartageSerializer,
    VacancePartageeSerializer,
    DisponibiliteAffectationSerializer,
)

User = get_user_model()


# ---------------------------------------------------------------------------
# AUTHENTIFICATION
# ---------------------------------------------------------------------------

def get_data(request):
    try:
        data = json.loads(request.body or b"{}")
        return data if isinstance(data, dict) else None
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError):
        return None


@require_GET
@ensure_csrf_cookie
def csrf_token(request):
    return JsonResponse({"message": "CSRF cookie initialized"})


@require_POST
@csrf_protect
def register(request):
    data = get_data(request)

    if data is None:
        return JsonResponse({"error": "Données invalides."}, status=400)

    # En ligne, il faut un code d'invitation pour créer un compte (variable INVITATION_CODE).
    # Sans code configuré en production, les inscriptions sont fermées.
    if settings.INVITATION_CODE or not settings.DEBUG:
        code = data.get("invitation_code", "")

        if (
            not settings.INVITATION_CODE
            or not isinstance(code, str)
            or not constant_time_compare(code.strip(), settings.INVITATION_CODE)
        ):
            return JsonResponse(
                {"error": "Code d'invitation incorrect."},
                status=403
            )

    first_name = data.get("first_name", "")
    last_name = data.get("last_name", "")
    email = data.get("email", "")
    password = data.get("password", "")

    if not all(
        isinstance(v, str)
        for v in (first_name, last_name, email, password)
    ):
        return JsonResponse(
            {"error": "Format des données invalide."},
            status=400
        )

    first_name = first_name.strip()
    last_name = last_name.strip()
    email = email.strip().lower()

    if not first_name or not last_name or not email or not password:
        return JsonResponse(
            {"error": "Tous les champs sont obligatoires."},
            status=400
        )

    if User.objects.filter(email__iexact=email).exists():
        return JsonResponse(
            {"error": "Cette adresse e-mail est déjà utilisée."},
            status=400
        )

    try:
        validate_password(password)
    except ValidationError as errors:
        return JsonResponse(
            {"error": list(errors.messages)},
            status=400
        )

    user = User.objects.create_user(
        email=email,
        password=password,
        first_name=first_name,
        last_name=last_name,
    )

    login(request, user)

    return JsonResponse({
        "message": "Compte créé avec succès.",
        "user": {
            "id": user.id,
            "email": user.email,
            "first_name": user.first_name,
            "last_name": user.last_name,
        },
    }, status=201)


@require_POST
@csrf_protect
def login_user(request):
    data = get_data(request)

    if data is None:
        return JsonResponse({"error": "Données invalides."}, status=400)

    email = data.get("email", "")
    password = data.get("password", "")

    if not isinstance(email, str) or not isinstance(password, str):
        return JsonResponse(
            {"error": "Format des données invalide."},
            status=400
        )

    user = authenticate(
        request,
        email=email.strip().lower(),
        password=password,
    )

    if user is None:
        return JsonResponse(
            {"error": "Adresse e-mail ou mot de passe incorrect."},
            status=401
        )

    login(request, user)

    return JsonResponse({
        "message": "Connexion réussie.",
        "user": {
            "id": user.id,
            "email": user.email,
            "first_name": user.first_name,
            "last_name": user.last_name,
        },
    })


@require_POST
@csrf_protect
def logout_user(request):
    logout(request)
    return JsonResponse({"message": "Déconnexion réussie."})


@require_GET
def current_user(request):
    if not request.user.is_authenticated:
        return JsonResponse(
            {"error": "Utilisateur non connecté."},
            status=401
        )

    user = request.user

    return JsonResponse({
        "id": user.id,
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
    })


@api_view(["POST"])
@permission_classes([AllowAny])
def password_reset_request(request):
    email = request.data.get("email", "")

    if not isinstance(email, str):
        return Response(
            {"detail": "Format d'adresse e-mail invalide."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    user = User.objects.filter(
        email__iexact=email.strip()
    ).first()

    if user:
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        token = default_token_generator.make_token(user)

        frontend_url = getattr(
            settings,
            "FRONTEND_URL",
            ""
        ).rstrip("/")

        link = f"{frontend_url}/reset-password/{uid}/{token}"

        send_mail(
            "Réinitialisation de votre mot de passe",
            (
                "Cliquez sur ce lien pour choisir un nouveau mot de passe :\n\n"
                f"{link}\n\n"
                "Si vous n'êtes pas à l'origine de cette demande, ignorez ce message."
            ),
            settings.DEFAULT_FROM_EMAIL,
            [user.email],
        )

    return Response({
        "detail": "Si ce compte existe, un email a été envoyé."
    })


@api_view(["POST"])
@permission_classes([AllowAny])
def password_reset_confirm(request):
    uid = request.data.get("uid")
    token = request.data.get("token")
    new_password = request.data.get("new_password")

    if not all(
        isinstance(value, str) and value
        for value in (uid, token, new_password)
    ):
        return Response(
            {"detail": "Informations manquantes ou invalides."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        user_id = force_str(urlsafe_base64_decode(uid))
        user = User.objects.get(pk=user_id)

    except (
        User.DoesNotExist,
        ValueError,
        TypeError,
        OverflowError
    ):
        return Response(
            {"detail": "Lien invalide."},
            status=status.HTTP_400_BAD_REQUEST
        )

    if not default_token_generator.check_token(user, token):
        return Response(
            {"detail": "Lien invalide ou expiré."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        validate_password(new_password, user)

    except ValidationError as exc:
        return Response(
            {"detail": " ".join(exc.messages)},
            status=status.HTTP_400_BAD_REQUEST,
        )

    user.set_password(new_password)
    user.save()

    return Response({
        "detail": "Mot de passe modifié avec succès."
    })


# ---------------------------------------------------------------------------
# API MÉTIER
# ---------------------------------------------------------------------------

class AuthenticatedModelViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated]


class SemestreViewSet(AuthenticatedModelViewSet):
    queryset = Semestre.objects.all().order_by("numero")
    serializer_class = SemestreSerializer


class MatiereViewSet(AuthenticatedModelViewSet):
    queryset = Matiere.objects.all().order_by("nom")
    serializer_class = MatiereSerializer


class BlocOptionnelViewSet(AuthenticatedModelViewSet):
    queryset = BlocOptionnel.objects.select_related(
        "semestre"
    ).all()

    serializer_class = BlocOptionnelSerializer

    def get_queryset(self):
        qs = super().get_queryset()

        semestre = self.request.query_params.get("semestre")

        if semestre:
            qs = qs.filter(semestre_id=semestre)

        return qs


class MatiereSemestreViewSet(AuthenticatedModelViewSet):
    queryset = MatiereSemestre.objects.select_related(
        "matiere",
        "semestre",
        "bloc_optionnel"
    ).prefetch_related(
        "modalites",
        "evaluations"
    ).all()

    serializer_class = MatiereSemestreSerializer

    def get_queryset(self):
        qs = super().get_queryset()

        semestre = self.request.query_params.get("semestre")
        numero = self.request.query_params.get("numero_semestre")
        cycle = self.request.query_params.get("cycle")
        actif = self.request.query_params.get("actif")

        if semestre:
            qs = qs.filter(semestre_id=semestre)

        if numero:
            qs = qs.filter(semestre__numero=numero)

        if cycle:
            qs = qs.filter(semestre__cycle=cycle)

        if actif in ("true", "false"):
            qs = qs.filter(actif=(actif == "true"))

        return qs


class ModaliteEnseignementViewSet(AuthenticatedModelViewSet):
    queryset = ModaliteEnseignement.objects.select_related(
        "matiere_semestre",
        "matiere_semestre__matiere"
    ).prefetch_related(
        "groupes",
        "affectations_professeurs"
    ).all()

    serializer_class = ModaliteEnseignementSerializer

    def get_queryset(self):
        qs = super().get_queryset()

        matiere_semestre = self.request.query_params.get(
            "matiere_semestre"
        )

        if matiere_semestre:
            qs = qs.filter(
                matiere_semestre_id=matiere_semestre
            )

        return qs


class GroupeEnseignementViewSet(AuthenticatedModelViewSet):
    queryset = GroupeEnseignement.objects.select_related(
        "modalite"
    ).all()

    serializer_class = GroupeEnseignementSerializer

    def get_queryset(self):
        qs = super().get_queryset()

        modalite = self.request.query_params.get("modalite")

        if modalite:
            qs = qs.filter(modalite_id=modalite)

        return qs


# ---------------------------------------------------------------------------
# PROFESSEURS
# ---------------------------------------------------------------------------

class ProfesseurViewSet(AuthenticatedModelViewSet):
    queryset = Professeur.objects.prefetch_related("matieres_affectees")
    serializer_class = ProfesseurSerializer

    def get_queryset(self):
        qs = super().get_queryset()

        actif = self.request.query_params.get("actif")

        if actif in ("true", "false"):
            qs = qs.filter(actif=(actif == "true"))

        return qs


class DisponibiliteEnseignantViewSet(AuthenticatedModelViewSet):
    """Disponibilités saisies à l'étape 4 (cycle CI). Filtres : ?professeur=12&semestre=S5"""
    queryset = DisponibiliteEnseignant.objects.select_related("professeur")
    serializer_class = DisponibiliteEnseignantSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        professeur = self.request.query_params.get("professeur")
        semestre = self.request.query_params.get("semestre")
        if professeur:
            qs = qs.filter(professeur_id=professeur)
        if semestre:
            qs = qs.filter(semestre__in=[semestre, ""])
        return qs


# ---------------------------------------------------------------------------
# CATALOGUE DES MATIÈRES
# ---------------------------------------------------------------------------

class MatiereCatalogueViewSet(AuthenticatedModelViewSet):
    queryset = MatiereCatalogue.objects.all()
    serializer_class = MatiereCatalogueSerializer


# ---------------------------------------------------------------------------
# AFFECTATIONS ET ÉVALUATIONS
# ---------------------------------------------------------------------------

class AffectationProfesseurViewSet(AuthenticatedModelViewSet):
    queryset = AffectationProfesseur.objects.select_related(
        "professeur",
        "modalite",
        "groupe"
    ).all()

    serializer_class = AffectationProfesseurSerializer

    def get_queryset(self):
        qs = super().get_queryset()

        modalite = self.request.query_params.get("modalite")
        professeur = self.request.query_params.get("professeur")

        if modalite:
            qs = qs.filter(modalite_id=modalite)

        if professeur:
            qs = qs.filter(professeur_id=professeur)

        return qs


class EvaluationViewSet(AuthenticatedModelViewSet):
    queryset = Evaluation.objects.select_related(
        "matiere_semestre",
        "matiere_semestre__matiere"
    ).all()

    serializer_class = EvaluationSerializer

    def get_queryset(self):
        qs = super().get_queryset()

        matiere_semestre = self.request.query_params.get(
            "matiere_semestre"
        )

        if matiere_semestre:
            qs = qs.filter(
                matiere_semestre_id=matiere_semestre
            )

        return qs


# ---------------------------------------------------------------------------
# ANCIENS ENSEIGNEMENTS ET DISPONIBILITÉS
# ---------------------------------------------------------------------------

class EnseignementViewSet(AuthenticatedModelViewSet):
    queryset = Enseignement.objects.select_related(
        "semestre",
        "matiere"
    ).all()

    serializer_class = EnseignementSerializer

    def get_queryset(self):
        qs = super().get_queryset()

        semestre = self.request.query_params.get("semestre")

        if semestre:
            qs = qs.filter(semestre_id=semestre)

        return qs


class DisponibiliteProfesseurViewSet(AuthenticatedModelViewSet):
    queryset = DisponibiliteProfesseur.objects.select_related(
        "enseignement",
        "enseignement__matiere",
        "enseignement__semestre"
    ).all()

    serializer_class = DisponibiliteProfesseurSerializer

    def get_queryset(self):
        qs = super().get_queryset()

        enseignement = self.request.query_params.get(
            "enseignement"
        )

        if enseignement:
            qs = qs.filter(
                enseignement_id=enseignement
            )

        return qs


# ---------------------------------------------------------------------------
# PLANNINGS
# ---------------------------------------------------------------------------

class PlanningViewSet(AuthenticatedModelViewSet):
    serializer_class = PlanningSerializer

    def get_queryset(self):
        return Planning.objects.filter(
            utilisateur=self.request.user
        ).select_related(
            "semestre"
        ).prefetch_related(
            "seances",
            "contraintes_fixes"
        ).order_by("-date_creation")


class SeanceViewSet(AuthenticatedModelViewSet):
    serializer_class = SeanceSerializer

    def get_queryset(self):
        return Seance.objects.filter(
            planning__utilisateur=self.request.user
        ).select_related(
            "planning",
            "enseignement",
            "enseignement__matiere"
        )

    def perform_create(self, serializer):
        planning = serializer.validated_data["planning"]

        if planning.utilisateur_id != self.request.user.id:
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied(
                "Ce planning ne vous appartient pas."
            )

        serializer.save()

    def perform_update(self, serializer):
        planning = serializer.validated_data.get(
            "planning",
            serializer.instance.planning
        )

        if planning.utilisateur_id != self.request.user.id:
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied(
                "Ce planning ne vous appartient pas."
            )

        serializer.save()


class ContrainteFixeViewSet(AuthenticatedModelViewSet):
    serializer_class = ContrainteFixeSerializer

    def get_queryset(self):
        return ContrainteFixe.objects.filter(
            planning__utilisateur=self.request.user
        ).select_related("planning")

    def perform_create(self, serializer):
        planning = serializer.validated_data["planning"]

        if planning.utilisateur_id != self.request.user.id:
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied(
                "Ce planning ne vous appartient pas."
            )

        serializer.save()

    def perform_update(self, serializer):
        planning = serializer.validated_data.get(
            "planning",
            serializer.instance.planning
        )

        if planning.utilisateur_id != self.request.user.id:
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied(
                "Ce planning ne vous appartient pas."
            )

        serializer.save()


# ---------------------------------------------------------------------------
# CALENDRIERS PARTAGÉS ET VACANCES
# ---------------------------------------------------------------------------

class CalendrierPartageViewSet(AuthenticatedModelViewSet):
    queryset = CalendrierPartage.objects.all().order_by("groupe")
    serializer_class = CalendrierPartageSerializer


class VacancePartageeViewSet(AuthenticatedModelViewSet):
    serializer_class = VacancePartageeSerializer

    def get_queryset(self):
        queryset = VacancePartagee.objects.select_related(
            "calendrier"
        ).all()

        calendrier_id = self.request.query_params.get(
            "calendrier"
        )

        if calendrier_id:
            queryset = queryset.filter(
                calendrier_id=calendrier_id
            )

        return queryset.order_by("date_debut")


# ---------------------------------------------------------------------------
# DISPONIBILITÉS DES AFFECTATIONS
# ---------------------------------------------------------------------------

class DisponibiliteAffectationViewSet(AuthenticatedModelViewSet):
    serializer_class = DisponibiliteAffectationSerializer

    def get_queryset(self):
        return DisponibiliteAffectation.objects.filter(
            planning__utilisateur=self.request.user
        ).select_related(
            "planning",
            "affectation",
            "affectation__professeur",
            "affectation__modalite",
            "affectation__modalite__matiere_semestre",
            "affectation__modalite__matiere_semestre__matiere",
        )

    def perform_create(self, serializer):
        planning = serializer.validated_data["planning"]

        if planning.utilisateur_id != self.request.user.id:
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied(
                "Vous ne pouvez pas ajouter une disponibilité à ce planning."
            )

        serializer.save()

    def perform_update(self, serializer):
        planning = serializer.validated_data.get(
            "planning",
            serializer.instance.planning
        )

        if planning.utilisateur_id != self.request.user.id:
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied(
                "Vous ne pouvez pas modifier une disponibilité de ce planning."
            )

        serializer.save()


class PlanningValideViewSet(AuthenticatedModelViewSet):
    """Plannings validés de l'utilisateur connecté. POST d'un semestre déjà validé : remplace l'ancien."""
    serializer_class = PlanningValideSerializer

    def get_queryset(self):
        return PlanningValide.objects.filter(utilisateur=self.request.user)

    def create(self, request, *args, **kwargs):
        existant = self.get_queryset().filter(cycle=request.data.get("cycle"),
                                              semestre=request.data.get("semestre")).first()
        serializer = self.get_serializer(existant, data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(utilisateur=request.user)
        return Response(serializer.data, status=status.HTTP_200_OK if existant else status.HTTP_201_CREATED)
