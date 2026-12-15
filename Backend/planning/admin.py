
from django.contrib import admin

from .models import (
    Semestre,
    CalendrierPartage,
    VacancePartagee,
    Matiere,
    BlocOptionnel,
    MatiereSemestre,
    ModaliteEnseignement,
    GroupeEnseignement,
    Professeur,
    AffectationProfesseur,
    Evaluation,
    Enseignement,
    DisponibiliteProfesseur,
    Planning,
    DisponibiliteAffectation,
    Seance,
    ContrainteFixe,
)


@admin.register(CalendrierPartage)
class CalendrierPartageAdmin(admin.ModelAdmin):
    list_display = ("groupe", "date_debut", "date_fin")


@admin.register(VacancePartagee)
class VacancePartageeAdmin(admin.ModelAdmin):
    list_display = ("nom", "calendrier", "date_debut", "date_fin")
    list_filter = ("calendrier",)


@admin.register(Professeur)
class ProfesseurAdmin(admin.ModelAdmin):
    list_display = ("nom", "prenom", "actif")
    list_filter = ("actif",)
    search_fields = ("nom", "prenom")


@admin.register(MatiereSemestre)
class MatiereSemestreAdmin(admin.ModelAdmin):
    list_display = ("matiere", "semestre", "code", "actif")
    list_filter = ("semestre", "actif")
    search_fields = ("matiere__nom", "code")


@admin.register(Planning)
class PlanningAdmin(admin.ModelAdmin):
    list_display = ("id_planning", "semestre", "utilisateur", "statut", "date_creation")
    list_filter = ("statut", "semestre")


@admin.register(DisponibiliteAffectation)
class DisponibiliteAffectationAdmin(admin.ModelAdmin):
    list_display = (
        "planning",
        "affectation",
        "mode",
        "jour",
        "periode",
        "disponible",
    )
    list_filter = ("mode", "periode", "disponible")


admin.site.register([
    Semestre,
    Matiere,
    BlocOptionnel,
    ModaliteEnseignement,
    GroupeEnseignement,
    AffectationProfesseur,
    Evaluation,
    Enseignement,
    DisponibiliteProfesseur,
    Seance,
    ContrainteFixe,
])
