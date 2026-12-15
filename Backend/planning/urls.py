
from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views
from . import views_solveur
from .views_solveur_cpi import SolveurCpiView


router = DefaultRouter()


# ---------------------------------------------------------------------------
# RÉFÉRENTIELS PÉDAGOGIQUES
# ---------------------------------------------------------------------------

router.register(
    "semestres",
    views.SemestreViewSet,
    basename="semestre"
)

router.register(
    "matieres",
    views.MatiereViewSet,
    basename="matiere"
)

router.register(
    "catalogue-matieres",
    views.MatiereCatalogueViewSet,
    basename="catalogue-matiere"
)

router.register(
    "blocs-optionnels",
    views.BlocOptionnelViewSet,
    basename="bloc-optionnel"
)

router.register(
    "matieres-semestre",
    views.MatiereSemestreViewSet,
    basename="matiere-semestre"
)

router.register(
    "modalites",
    views.ModaliteEnseignementViewSet,
    basename="modalite"
)

router.register(
    "groupes",
    views.GroupeEnseignementViewSet,
    basename="groupe"
)


# ---------------------------------------------------------------------------
# PROFESSEURS ET AFFECTATIONS
# ---------------------------------------------------------------------------

router.register(
    "professeurs",
    views.ProfesseurViewSet,
    basename="professeur"
)

router.register(
    "disponibilites-enseignants",
    views.DisponibiliteEnseignantViewSet,
    basename="disponibilite-enseignant"
)

router.register(
    "affectations-professeurs",
    views.AffectationProfesseurViewSet,
    basename="affectation-professeur"
)

router.register(
    "evaluations",
    views.EvaluationViewSet,
    basename="evaluation"
)

router.register(
    "enseignements",
    views.EnseignementViewSet,
    basename="enseignement"
)

router.register(
    "disponibilites-professeurs",
    views.DisponibiliteProfesseurViewSet,
    basename="disponibilite-professeur"
)


# ---------------------------------------------------------------------------
# PLANNINGS ET CONTRAINTES
# ---------------------------------------------------------------------------

router.register(
    "plannings",
    views.PlanningViewSet,
    basename="planning"
)

router.register(
    "plannings-valides",
    views.PlanningValideViewSet,
    basename="planning-valide"
)

router.register(
    "seances",
    views.SeanceViewSet,
    basename="seance"
)

router.register(
    "contraintes-fixes",
    views.ContrainteFixeViewSet,
    basename="contrainte-fixe"
)

router.register(
    "disponibilites-affectations",
    views.DisponibiliteAffectationViewSet,
    basename="disponibilite-affectation"
)


# ---------------------------------------------------------------------------
# CALENDRIERS PARTAGÉS
# ---------------------------------------------------------------------------

router.register(
    "calendriers-partages",
    views.CalendrierPartageViewSet,
    basename="calendrier-partage"
)

router.register(
    "vacances-partagees",
    views.VacancePartageeViewSet,
    basename="vacance-partagee"
)


# ---------------------------------------------------------------------------
# SOLVEUR CI (S5-S8) — runs asynchrones
# ---------------------------------------------------------------------------

router.register(
    "solveur/runs",
    views_solveur.SolveurRunViewSet,
    basename="solveur-run"
)


# ---------------------------------------------------------------------------
# URLS
# ---------------------------------------------------------------------------

urlpatterns = [

    # Authentification
    path(
        "csrf/",
        views.csrf_token,
        name="csrf_token"
    ),

    path(
        "register/",
        views.register,
        name="register"
    ),

    path(
        "login/",
        views.login_user,
        name="login"
    ),

    path(
        "logout/",
        views.logout_user,
        name="logout"
    ),

    path(
        "me/",
        views.current_user,
        name="current_user"
    ),

    path(
        "password-reset/",
        views.password_reset_request,
        name="password_reset"
    ),

    path(
        "password-reset-confirm/",
        views.password_reset_confirm,
        name="password_reset_confirm"
    ),

    # Solveur CPI (S1-S4) — calcul synchrone
    path(
        "solveur-cpi/generer/",
        SolveurCpiView.as_view(),
        name="solveur-cpi-generer"
    ),

    # API REST
    path(
        "",
        include(router.urls)
    ),
]
