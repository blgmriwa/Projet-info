
from decimal import Decimal

from django.db import models
from django.core.exceptions import ValidationError
from django.db.models import Q, F
from django.utils import timezone
from django.contrib.auth.models import AbstractUser, BaseUserManager


class UserManager(BaseUserManager):
    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError("Une adresse e-mail est obligatoire")
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)
        return self.create_user(email, password, **extra_fields)


class User(AbstractUser):
    username = None
    email = models.EmailField(unique=True)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []
    objects = UserManager()

    def __str__(self):
        return self.email


class Jour(models.TextChoices):
    LUNDI = "lundi", "Lundi"
    MARDI = "mardi", "Mardi"
    MERCREDI = "mercredi", "Mercredi"
    JEUDI = "jeudi", "Jeudi"
    VENDREDI = "vendredi", "Vendredi"


class Periode(models.TextChoices):
    MATIN = "matin", "Matin"
    APRES_MIDI = "apres_midi", "Après-midi"


class CalendrierPartage(models.Model):
    class GroupeSemestres(models.TextChoices):
        IMPAIRS = "impairs", "Semestres impairs (S1, S3, S5, S7)"
        PAIRS = "pairs", "Semestres pairs (S2, S4, S6, S8)"

    groupe = models.CharField(
        max_length=10,
        choices=GroupeSemestres.choices,
        unique=True
    )
    date_debut = models.DateField()
    date_fin = models.DateField()

    def clean(self):
        if self.date_fin < self.date_debut:
            raise ValidationError({
                "date_fin": "La date de fin doit être postérieure à la date de début."
            })

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

        numeros = (
            [1, 3, 5, 7]
            if self.groupe == self.GroupeSemestres.IMPAIRS
            else [2, 4, 6, 8]
        )

        Semestre.objects.filter(numero__in=numeros).update(
            date_debut=self.date_debut,
            date_fin=self.date_fin
        )

    def __str__(self):
        return f"Calendrier {self.get_groupe_display()}"


class VacancePartagee(models.Model):
    calendrier = models.ForeignKey(
        CalendrierPartage,
        on_delete=models.CASCADE,
        related_name="vacances"
    )
    nom = models.CharField(max_length=150)
    date_debut = models.DateField()
    date_fin = models.DateField()

    class Meta:
        ordering = ["date_debut"]

    def clean(self):
        if self.date_fin < self.date_debut:
            raise ValidationError({
                "date_fin": "La date de fin doit suivre la date de début."
            })

        if self.calendrier_id:
            if (
                self.date_debut < self.calendrier.date_debut
                or self.date_fin > self.calendrier.date_fin
            ):
                raise ValidationError(
                    "Les vacances doivent être comprises dans les dates du calendrier."
                )

    def __str__(self):
        return f"{self.nom} ({self.date_debut} - {self.date_fin})"


class Semestre(models.Model):
    id_semestre = models.BigAutoField(primary_key=True)
    numero = models.PositiveSmallIntegerField(
        choices=[(i, f"S{i}") for i in range(1, 9)]
    )
    cycle = models.CharField(
        max_length=3,
        choices=[("CPI", "CPI"), ("CI", "CI")]
    )
    date_debut = models.DateField()
    date_fin = models.DateField()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(numero__range=(1, 8)),
                name="semestre_numero_valide"
            ),
            models.CheckConstraint(
                condition=Q(date_fin__gte=F("date_debut")),
                name="semestre_dates_valides"
            ),
        ]

    def __str__(self):
        return f"{self.cycle} - S{self.numero} ({self.date_debut})"


class Matiere(models.Model):
    """Catalogue général : une matière n'est créée qu'une seule fois."""
    id_matiere = models.BigAutoField(primary_key=True)
    nom = models.CharField(max_length=150, unique=True)

    def __str__(self):
        return self.nom


class BlocOptionnel(models.Model):
    """Bloc au choix proposé dans un semestre."""
    semestre = models.ForeignKey(
        Semestre,
        on_delete=models.CASCADE,
        related_name="blocs_optionnels"
    )
    code = models.CharField(max_length=20)
    nom = models.CharField(max_length=180)
    credits = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    coefficient = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    nombre_a_choisir = models.PositiveSmallIntegerField(default=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["semestre", "code"],
                name="bloc_optionnel_semestre_code_unique"
            )
        ]

    def __str__(self):
        return f"{self.code} - {self.nom} ({self.semestre})"


class MatiereSemestre(models.Model):
    """
    Configuration d'une matière pour un semestre.
    Les valeurs sont préremplies depuis les cartouches puis modifiables.
    """
    class TypeActivite(models.TextChoices):
        ENSEIGNEMENT = "enseignement", "Enseignement"
        STAGE = "stage", "Stage"

    matiere = models.ForeignKey(
        Matiere,
        on_delete=models.PROTECT,
        related_name="configurations_semestre"
    )
    semestre = models.ForeignKey(
        Semestre,
        on_delete=models.CASCADE,
        related_name="matieres_configurees"
    )
    code = models.CharField(max_length=30, blank=True)
    type_activite = models.CharField(
        max_length=15,
        choices=TypeActivite.choices,
        default=TypeActivite.ENSEIGNEMENT
    )
    credits = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    coefficient = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    volume_dj = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        default=0,
        help_text="Volume global en demi-journées de 3 heures."
    )
    duree_stage_mois = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True
    )
    bloc_optionnel = models.ForeignKey(
        BlocOptionnel,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="matieres"
    )
    actif = models.BooleanField(default=True)
    ordre_affichage = models.PositiveSmallIntegerField(default=0)
    remarque = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["matiere", "semestre"],
                name="matiere_semestre_unique"
            ),
            models.CheckConstraint(
                condition=Q(volume_dj__gte=0),
                name="matiere_semestre_volume_dj_positif"
            ),
            models.CheckConstraint(
                condition=Q(credits__gte=0),
                name="matiere_semestre_credits_positifs"
            ),
            models.CheckConstraint(
                condition=Q(coefficient__gte=0),
                name="matiere_semestre_coef_positif"
            ),
        ]
        ordering = ["ordre_affichage", "matiere__nom"]

    def clean(self):
        if (
            self.bloc_optionnel_id
            and self.bloc_optionnel.semestre_id != self.semestre_id
        ):
            raise ValidationError({
                "bloc_optionnel": (
                    "Le bloc optionnel doit appartenir au même semestre."
                )
            })

        if (
            self.type_activite == self.TypeActivite.STAGE
            and not self.duree_stage_mois
        ):
            raise ValidationError({
                "duree_stage_mois": "La durée du stage doit être renseignée en mois."
            })

    def __str__(self):
        return f"{self.matiere} - {self.semestre}"


class ModaliteEnseignement(models.Model):
    """Décomposition du volume d'une matière : cours, TD, TP, projet, etc."""

    class TypePublic(models.TextChoices):
        CLASSE = "classe", "Classe entière"
        GROUPES = "groupes", "Groupes"

    matiere_semestre = models.ForeignKey(
        MatiereSemestre,
        on_delete=models.CASCADE,
        related_name="modalites"
    )
    nom = models.CharField(max_length=80)
    type_public = models.CharField(
        max_length=10,
        choices=TypePublic.choices,
        default=TypePublic.CLASSE
    )
    volume_dj = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    nombre_creneaux_consecutifs = models.PositiveSmallIntegerField(
        default=2,
        help_text="1 = un créneau de 3 h ; 2 = deux créneaux consécutifs de 3 h."
    )
    obligatoire = models.BooleanField(default=True)
    ordre_affichage = models.PositiveSmallIntegerField(default=0)
    remarque = models.TextField(blank=True)

    class Meta:
        ordering = ["ordre_affichage", "id"]

    def clean(self):
        if self.nombre_creneaux_consecutifs not in (1, 2):
            raise ValidationError({
                "nombre_creneaux_consecutifs": (
                    "Une séance peut occuper un ou deux créneaux de 3 heures."
                )
            })

        if self.volume_dj < 0:
            raise ValidationError({
                "volume_dj": "Le volume ne peut pas être négatif."
            })

    def __str__(self):
        return f"{self.matiere_semestre} - {self.nom}"


class GroupeEnseignement(models.Model):
    modalite = models.ForeignKey(
        ModaliteEnseignement,
        on_delete=models.CASCADE,
        related_name="groupes"
    )
    nom = models.CharField(max_length=80)
    remarque = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["modalite", "nom"],
                name="groupe_modalite_nom_unique"
            )
        ]

    def __str__(self):
        return f"{self.nom} - {self.modalite}"


class Professeur(models.Model):
    nom = models.CharField(max_length=100)
    prenom = models.CharField(max_length=100, blank=True)
    email = models.EmailField(blank=True)
    telephone = models.CharField(max_length=30, blank=True)
    # Obsolète : remplacé par « Matières affectées » (MatiereCatalogue.professeur).
    # Conservé en base pour ne perdre aucune donnée saisie avant la migration 0009.
    specialite = models.CharField(max_length=180, blank=True)
    departement = models.CharField(max_length=180, blank=True)
    actif = models.BooleanField(default=True)
    remarque = models.TextField(blank=True)

    class Meta:
        ordering = ["nom", "prenom"]

    def __str__(self):
        return f"{self.prenom} {self.nom}".strip()


class AffectationProfesseur(models.Model):
    """Affecte un professeur réel à une modalité et, si nécessaire, à un groupe."""

    professeur = models.ForeignKey(
        Professeur,
        on_delete=models.PROTECT,
        related_name="affectations"
    )
    modalite = models.ForeignKey(
        ModaliteEnseignement,
        on_delete=models.CASCADE,
        related_name="affectations_professeurs"
    )
    groupe = models.ForeignKey(
        GroupeEnseignement,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="affectations_professeurs"
    )
    representant = models.BooleanField(default=False)
    remarque = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["professeur", "modalite", "groupe"],
                name="affectation_prof_modalite_groupe_unique"
            )
        ]

    def clean(self):
        if self.groupe_id and self.groupe.modalite_id != self.modalite_id:
            raise ValidationError({
                "groupe": (
                    "Le groupe doit appartenir à la modalité sélectionnée."
                )
            })

    def __str__(self):
        suffixe = f" - {self.groupe}" if self.groupe_id else ""
        return f"{self.professeur} - {self.modalite}{suffixe}"


class Evaluation(models.Model):
    class TypeEvaluation(models.TextChoices):
        DS = "ds", "DS"
        QUIZ = "quiz", "Quiz"
        EXAMEN = "examen", "Examen"
        SOUTENANCE = "soutenance", "Soutenance"
        AUTRE = "autre", "Autre"

    class ReglePlacement(models.TextChoices):
        LIBRE = "libre", "Placement libre"
        APRES_PROGRESS = "apres_progress", "Après un seuil de progression"
        APRES_ENSEIGNEMENT = "apres_enseignement", "Après les enseignements requis"
        PERIODE = "periode", "Dans une période définie"

    matiere_semestre = models.ForeignKey(
        MatiereSemestre,
        on_delete=models.CASCADE,
        related_name="evaluations"
    )
    type_evaluation = models.CharField(
        max_length=15,
        choices=TypeEvaluation.choices
    )
    nombre = models.PositiveSmallIntegerField(default=1)
    duree_creneaux = models.PositiveSmallIntegerField(
        default=1,
        help_text="Durée en créneaux de 3 heures."
    )
    regle_placement = models.CharField(
        max_length=20,
        choices=ReglePlacement.choices,
        default=ReglePlacement.LIBRE
    )
    seuil_progression = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Pourcentage du volume enseigné avant l'évaluation."
    )
    bloque_journee = models.BooleanField(
        default=False,
        help_text="À activer si l'évaluation bloque toute la journée."
    )
    date_debut_autorisee = models.DateField(null=True, blank=True)
    date_fin_autorisee = models.DateField(null=True, blank=True)
    remarque = models.TextField(blank=True)

    class Meta:
        ordering = ["type_evaluation", "id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(nombre__gte=1),
                name="evaluation_nombre_positif"
            ),
            models.CheckConstraint(
                condition=Q(duree_creneaux__gte=1),
                name="evaluation_duree_positive"
            ),
            models.CheckConstraint(
                condition=(
                    Q(seuil_progression__isnull=True)
                    | Q(seuil_progression__range=(0, 100))
                ),
                name="evaluation_seuil_valide"
            ),
        ]

    def clean(self):
        if (
            self.regle_placement == self.ReglePlacement.APRES_PROGRESS
            and self.seuil_progression is None
        ):
            raise ValidationError({
                "seuil_progression": "Indiquez le seuil de progression requis."
            })

        if self.date_debut_autorisee and self.date_fin_autorisee:
            if self.date_fin_autorisee < self.date_debut_autorisee:
                raise ValidationError({
                    "date_fin_autorisee": (
                        "La date de fin doit suivre la date de début."
                    )
                })

    def __str__(self):
        return f"{self.get_type_evaluation_display()} - {self.matiere_semestre}"


class Enseignement(models.Model):
    """
    Ancienne structure conservée pour ne pas casser immédiatement les vues,
    serializers et appels API déjà présents dans le projet.
    Les nouvelles affectations utilisent AffectationProfesseur.
    """

    id_enseignement = models.BigAutoField(primary_key=True)
    semestre = models.ForeignKey(
        Semestre,
        on_delete=models.CASCADE,
        related_name="enseignements"
    )
    matiere = models.ForeignKey(
        Matiere,
        on_delete=models.PROTECT,
        related_name="enseignements"
    )
    nom_professeur = models.CharField(max_length=150)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["semestre", "matiere", "nom_professeur"],
                name="enseignement_unique"
            )
        ]

    def __str__(self):
        return f"{self.matiere} - {self.semestre} - {self.nom_professeur}"


class DisponibiliteProfesseur(models.Model):
    id_disponibilite = models.BigAutoField(primary_key=True)
    enseignement = models.ForeignKey(
        Enseignement,
        on_delete=models.CASCADE,
        related_name="disponibilites"
    )
    mode = models.CharField(
        max_length=15,
        choices=[
            ("hebdomadaire", "Hebdomadaire"),
            ("dates", "Dates précises")
        ]
    )
    jour = models.CharField(
        max_length=10,
        choices=Jour.choices,
        null=True,
        blank=True
    )
    periode = models.CharField(max_length=12, choices=Periode.choices)
    disponible = models.BooleanField(default=True)
    date_debut = models.DateField(null=True, blank=True)
    date_fin = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(
                        mode="hebdomadaire",
                        jour__isnull=False,
                        jour__in=Jour.values,
                        date_debut__isnull=True,
                        date_fin__isnull=True
                    )
                    | Q(
                        mode="dates",
                        jour__isnull=True,
                        date_debut__isnull=False,
                        date_fin__isnull=False,
                        date_fin__gte=F("date_debut")
                    )
                ),
                name="disponibilite_mode_valide"
            ),
            models.UniqueConstraint(
                fields=["enseignement", "jour", "periode"],
                condition=Q(mode="hebdomadaire"),
                name="disponibilite_hebdo_unique"
            ),
            models.UniqueConstraint(
                fields=["enseignement", "date_debut", "date_fin", "periode"],
                condition=Q(mode="dates"),
                name="disponibilite_dates_unique"
            ),
        ]

    def __str__(self):
        return (
            f"{self.enseignement} - "
            f"{self.jour or self.date_debut} - {self.periode}"
        )


class Planning(models.Model):
    id_planning = models.BigAutoField(primary_key=True)
    semestre = models.ForeignKey(
        Semestre,
        on_delete=models.CASCADE,
        related_name="plannings"
    )
    utilisateur = models.ForeignKey(
        "planning.User",
        on_delete=models.CASCADE,
        related_name="plannings"
    )
    date_creation = models.DateTimeField(auto_now_add=True)
    statut = models.CharField(
        max_length=10,
        choices=[
            ("brouillon", "Brouillon"),
            ("genere", "Généré"),
            ("valide", "Validé")
        ],
        default="brouillon"
    )
    configuration_snapshot = models.JSONField(default=dict, blank=True)

    def figer_configuration(self):
        """À appeler lors de la création du planning, après sélection des blocs."""
        matieres = []

        for configuration in self.semestre.matieres_configurees.filter(
            actif=True
        ).select_related(
            "matiere",
            "bloc_optionnel"
        ).prefetch_related(
            "modalites__groupes",
            "modalites__affectations_professeurs__professeur",
            "modalites__affectations_professeurs__groupe",
            "evaluations"
        ):
            matieres.append({
                "matiere_id": configuration.matiere_id,
                "nom": configuration.matiere.nom,
                "code": configuration.code,
                "type_activite": configuration.type_activite,
                "credits": str(configuration.credits),
                "coefficient": str(configuration.coefficient),
                "volume_dj": str(configuration.volume_dj),
                "duree_stage_mois": (
                    str(configuration.duree_stage_mois)
                    if configuration.duree_stage_mois is not None
                    else None
                ),
                "bloc_optionnel": (
                    configuration.bloc_optionnel.code
                    if configuration.bloc_optionnel_id
                    else None
                ),
                "modalites": [{
                    "id": modalite.id,
                    "nom": modalite.nom,
                    "type_public": modalite.type_public,
                    "volume_dj": str(modalite.volume_dj),
                    "nombre_creneaux_consecutifs": (
                        modalite.nombre_creneaux_consecutifs
                    ),
                    "groupes": [
                        g.nom for g in modalite.groupes.all()
                    ],
                    "professeurs": [{
                        "id": a.professeur_id,
                        "nom": a.professeur.nom,
                        "prenom": a.professeur.prenom,
                        "representant": a.representant,
                        "groupe": (
                            a.groupe.nom if a.groupe_id else None
                        ),
                    } for a in modalite.affectations_professeurs.all()],
                } for modalite in configuration.modalites.all()],
                "evaluations": [{
                    "type": e.type_evaluation,
                    "nombre": e.nombre,
                    "duree_creneaux": e.duree_creneaux,
                    "regle_placement": e.regle_placement,
                    "seuil_progression": (
                        str(e.seuil_progression)
                        if e.seuil_progression is not None
                        else None
                    ),
                    "bloque_journee": e.bloque_journee,
                } for e in configuration.evaluations.all()],
            })

        self.configuration_snapshot = {
            "semestre_id": self.semestre_id,
            "cycle": self.semestre.cycle,
            "numero": self.semestre.numero,
            "date_debut": self.semestre.date_debut.isoformat(),
            "date_fin": self.semestre.date_fin.isoformat(),
            "date_copie": timezone.now().isoformat(),
            "matieres": matieres,
        }

        self.save(update_fields=["configuration_snapshot"])
        return self.configuration_snapshot

    def __str__(self):
        return f"Planning {self.pk} - {self.semestre}"


class DisponibiliteAffectation(models.Model):
    """
    Disponibilité d'un professeur pour une affectation précise,
    dans un planning donné.
    """

    class Mode(models.TextChoices):
        HEBDOMADAIRE = "hebdomadaire", "Hebdomadaire"
        DATES = "dates", "Dates précises"

    planning = models.ForeignKey(
        Planning,
        on_delete=models.CASCADE,
        related_name="disponibilites_affectations"
    )

    affectation = models.ForeignKey(
        AffectationProfesseur,
        on_delete=models.CASCADE,
        related_name="disponibilites_plannings"
    )

    mode = models.CharField(max_length=15, choices=Mode.choices)

    jour = models.CharField(
        max_length=10,
        choices=Jour.choices,
        null=True,
        blank=True
    )

    periode = models.CharField(max_length=12, choices=Periode.choices)
    disponible = models.BooleanField(default=True)

    date_debut = models.DateField(null=True, blank=True)
    date_fin = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(
                        mode="hebdomadaire",
                        jour__isnull=False,
                        date_debut__isnull=True,
                        date_fin__isnull=True
                    )
                    | Q(
                        mode="dates",
                        jour__isnull=True,
                        date_debut__isnull=False,
                        date_fin__isnull=False,
                        date_fin__gte=F("date_debut")
                    )
                ),
                name="dispo_affectation_mode_valide"
            ),
            models.UniqueConstraint(
                fields=["planning", "affectation", "jour", "periode"],
                condition=Q(mode="hebdomadaire"),
                name="dispo_affectation_hebdo_unique"
            ),
            models.UniqueConstraint(
                fields=[
                    "planning",
                    "affectation",
                    "date_debut",
                    "date_fin",
                    "periode"
                ],
                condition=Q(mode="dates"),
                name="dispo_affectation_dates_unique"
            ),
        ]

    def clean(self):
        if self.planning_id and self.affectation_id:
            semestre_affectation = (
                self.affectation.modalite.matiere_semestre.semestre_id
            )

            if self.planning.semestre_id != semestre_affectation:
                raise ValidationError({
                    "affectation": (
                        "L'affectation doit appartenir au semestre du planning."
                    )
                })

        if self.mode == self.Mode.DATES and self.date_debut and self.date_fin:
            if self.date_debut < self.planning.semestre.date_debut:
                raise ValidationError({
                    "date_debut": "La date doit appartenir au semestre."
                })

            if self.date_fin > self.planning.semestre.date_fin:
                raise ValidationError({
                    "date_fin": "La date doit appartenir au semestre."
                })

    def __str__(self):
        return (
            f"{self.affectation} - "
            f"{self.jour or self.date_debut} - {self.periode}"
        )


class Seance(models.Model):
    id_seance = models.BigAutoField(primary_key=True)
    planning = models.ForeignKey(
        Planning,
        on_delete=models.CASCADE,
        related_name="seances"
    )
    enseignement = models.ForeignKey(
        Enseignement,
        on_delete=models.PROTECT,
        related_name="seances"
    )
    date = models.DateField()
    periode = models.CharField(max_length=12, choices=Periode.choices)

    # 1 et 2 = matin ; 3 et 4 = après-midi.
    # Nullable pour préserver les anciennes séances et l'ancien fonctionnement API.
    numero_creneau = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        choices=[
            (1, "Créneau 1"),
            (2, "Créneau 2"),
            (3, "Créneau 3"),
            (4, "Créneau 4")
        ]
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["planning", "date", "numero_creneau"],
                condition=Q(numero_creneau__isnull=False),
                name="seance_creneau_quart_journee_unique"
            ),
            models.CheckConstraint(
                condition=(
                    Q(numero_creneau__isnull=True)
                    | Q(numero_creneau__range=(1, 4))
                ),
                name="seance_numero_creneau_valide"
            ),
        ]

    def clean(self):
        if self.planning_id and self.enseignement_id:
            if self.planning.semestre_id != self.enseignement.semestre_id:
                raise ValidationError({
                    "enseignement": (
                        "Le semestre doit correspondre au planning."
                    )
                })

        if self.planning_id and self.date:
            semestre = self.planning.semestre
            if not semestre.date_debut <= self.date <= semestre.date_fin:
                raise ValidationError({
                    "date": "La date doit appartenir au semestre."
                })

        if self.numero_creneau is not None:
            periode_attendue = (
                Periode.MATIN
                if self.numero_creneau in (1, 2)
                else Periode.APRES_MIDI
            )

            if self.periode != periode_attendue:
                raise ValidationError({
                    "periode": (
                        "La période doit correspondre au numéro du créneau."
                    )
                })

    def __str__(self):
        return f"{self.date} - {self.periode} - {self.enseignement}"


class ContrainteFixe(models.Model):
    id_contrainte = models.BigAutoField(primary_key=True)
    planning = models.ForeignKey(
        Planning,
        on_delete=models.CASCADE,
        related_name="contraintes_fixes"
    )
    type = models.CharField(
        max_length=15,
        choices=[
            ("vacances", "Vacances"),
            ("evenement", "Événement"),
            ("enseignement", "Enseignement")
        ]
    )
    nom = models.CharField(max_length=150)
    date_debut = models.DateField()
    date_fin = models.DateField()
    jour = models.CharField(
        max_length=10,
        choices=Jour.choices,
        null=True,
        blank=True
    )
    periode = models.CharField(
        max_length=12,
        choices=Periode.choices,
        null=True,
        blank=True
    )
    numero_creneau = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        choices=[
            (1, "Créneau 1"),
            (2, "Créneau 2"),
            (3, "Créneau 3"),
            (4, "Créneau 4")
        ]
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(date_fin__gte=F("date_debut")),
                name="contrainte_dates_valides"
            ),
            models.CheckConstraint(
                condition=(
                    Q(numero_creneau__isnull=True)
                    | Q(numero_creneau__range=(1, 4))
                ),
                name="contrainte_numero_creneau_valide"
            ),
        ]

    def __str__(self):
        return self.nom


class MatiereCatalogue(models.Model):
    """
    Ligne du catalogue pédagogique éditable depuis l'interface React.

    Ce modèle conserve les informations d'affichage du catalogue :
    DJ détaillées, modalités, crédits, coefficient et groupe de semestre.
    """

    code = models.CharField(max_length=30, blank=True)
    nom = models.CharField(max_length=180)
    volume = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    volume_examen = models.DecimalField(
    max_digits=7,
    decimal_places=2,
    default=0
    )
    volume_details = models.CharField(
        max_length=180,
        blank=True,
        default="-"
    )
    credits = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    coefficient = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    modalite = models.CharField(max_length=240, blank=True)
    groupe = models.CharField(max_length=100)
    remarque = models.TextField(blank=True)
    actif = models.BooleanField(default=True)
    # « Matières affectées » : un professeur peut avoir plusieurs matières,
    # une matière n'a qu'un seul professeur (la clé étrangère est portée par la matière).
    professeur = models.ForeignKey(
        "Professeur",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="matieres_affectees",
    )

    class Meta:
        ordering = ["groupe", "code", "nom"]
        constraints = [
            models.CheckConstraint(
                condition=Q(volume__gte=0),
                name="matiere_catalogue_volume_positif"
            ),
            models.CheckConstraint(
                condition=Q(credits__gte=0),
                name="matiere_catalogue_credits_positifs"
            ),
            models.CheckConstraint(
                condition=Q(coefficient__gte=0),
                name="matiere_catalogue_coefficient_positif"
            ),
        ]

    def __str__(self):
        return f"{self.code} - {self.nom}".strip(" -")


# ---------------------------------------------------------------------------
# SOLVEUR CI (journal des runs et séances calculées)
# ---------------------------------------------------------------------------


class RunSolveur(models.Model):
    """Journal d'une exécution du solveur CI (traçabilité : Base_a_corriger n°12)."""

    class Statut(models.TextChoices):
        EN_ATTENTE = "EN_ATTENTE", "En attente"
        EN_COURS = "EN_COURS", "En cours"
        OPTIMAL = "OPTIMAL", "Optimal"
        FEASIBLE = "FEASIBLE", "Solution trouvée (limite de temps)"
        INFEASIBLE = "INFEASIBLE", "Infaisable"
        UNKNOWN = "UNKNOWN", "Sans conclusion"
        CONTROLES_BLOQUANTS = "CONTROLES_BLOQUANTS", "Contrôles bloquants"
        ERREUR = "ERREUR", "Erreur"

    utilisateur = models.ForeignKey("planning.User", on_delete=models.CASCADE, related_name="runs_solveur")
    statut = models.CharField(max_length=25, choices=Statut.choices, default=Statut.EN_ATTENTE)
    semestres = models.CharField(max_length=20, blank=True)     # "S6,S8"
    phase = models.CharField(max_length=5, blank=True)          # 0, 1, 1D, 2
    mode = models.CharField(max_length=12, blank=True)          # normal / diagnostic
    z1 = models.FloatField(null=True, blank=True)
    z2 = models.FloatField(null=True, blank=True)
    detail_z2 = models.JSONField(default=dict, blank=True)
    duree_s = models.FloatField(null=True, blank=True)
    payload = models.JSONField(default=dict)                    # données reçues de l'interface
    parametres = models.JSONField(default=dict, blank=True)     # poids, temps limites...
    entrees = models.JSONField(default=dict, blank=True)        # entrées exactes du solveur (reproductibilité)
    controles = models.JSONField(default=list, blank=True)
    ecarts = models.JSONField(default=list, blank=True)
    causes = models.JSONField(default=list, blank=True)         # analyse d'infaisabilité
    verification = models.JSONField(default=list, blank=True)   # violations détectées a posteriori (doit être vide)
    journal = models.JSONField(default=list, blank=True)
    erreur = models.TextField(blank=True)
    cree_le = models.DateTimeField(auto_now_add=True)
    termine_le = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-cree_le"]


class SeancePlanifiee(models.Model):
    """Séance ou évaluation placée par le solveur (sortie)."""

    run = models.ForeignKey(RunSolveur, on_delete=models.CASCADE, related_name="seances")
    semestre = models.CharField(max_length=4)                   # S5, S6...
    nature = models.CharField(max_length=12)                    # seance, quiz, ds, soutenance, examen, autre
    matiere_id = models.CharField(max_length=40)
    matiere_nom = models.CharField(max_length=180)
    modalite_id = models.CharField(max_length=40, blank=True)
    modalite_nom = models.CharField(max_length=80, blank=True)
    evaluation_id = models.CharField(max_length=40, blank=True)
    instance = models.PositiveSmallIntegerField(null=True, blank=True)
    professeur_id = models.CharField(max_length=40, blank=True)
    date = models.DateField()
    numero_creneau = models.PositiveSmallIntegerField()         # 1 à 4
    nb_creneaux = models.PositiveSmallIntegerField(default=1)   # 1 créneau = 1h30
    fixe = models.BooleanField(default=False)                   # séance imposée (C08)

    class Meta:
        ordering = ["date", "numero_creneau", "semestre"]


# ---------------------------------------------------------------------------
# DISPONIBILITÉS DES PROFESSEURS (saisie de l'étape 4, utilisée par le solveur CI)
# ---------------------------------------------------------------------------


class DisponibiliteEnseignant(models.Model):
    """
    Créneau où le professeur est DISPONIBLE (cycle CI uniquement).

    Règles d'interprétation (appliquées à l'identique par l'interface et par solver/adapter.py) :
      * aucune ligne pour un professeur  -> disponible à tout moment ;
      * au moins une ligne               -> disponible uniquement sur l'UNION des lignes ;
      * « journee » = matin + après-midi (tous les créneaux du jour) ;
      * mode « periode » : toute la journée, chaque jour ouvré de date_debut à date_fin incluses.
    """

    class Mode(models.TextChoices):
        HEBDOMADAIRE = "weekly", "Chaque semaine"
        QUINZAINE = "biweekly", "Toutes les 2 semaines"
        MENSUEL = "monthly", "Chaque mois"
        DATE = "dates", "Date précise"
        PERIODE = "periode", "Période précise"

    class Plage(models.TextChoices):
        MATIN = "morning", "Matin"
        APRES_MIDI = "afternoon", "Après-midi"
        JOURNEE = "both", "Journée complète"

    professeur = models.ForeignKey(
        Professeur,
        on_delete=models.CASCADE,
        related_name="disponibilites_enseignant",
    )
    semestre = models.CharField(max_length=4, blank=True, help_text="S5 à S8 (vide = tous).")
    mode = models.CharField(max_length=10, choices=Mode.choices)
    jour = models.CharField(max_length=10, blank=True)          # Lundi..Vendredi (modes récurrents)
    plage = models.CharField(max_length=10, choices=Plage.choices, default=Plage.JOURNEE)
    date = models.DateField(null=True, blank=True)              # mode « dates »
    date_debut = models.DateField(null=True, blank=True)        # mode « periode »
    date_fin = models.DateField(null=True, blank=True)
    ancre = models.DateField(null=True, blank=True)             # mode « biweekly »
    occurrence_mois = models.PositiveSmallIntegerField(null=True, blank=True)  # mode « monthly »
    # Préférence (souple) : regrouper les séances successivement sur les jours de cette disponibilité,
    # dans la demi-journée choisie (matin, après-midi ou journée complète).
    successif = models.BooleanField(default=False)
    successif_plage = models.CharField(max_length=10, choices=Plage.choices, default=Plage.JOURNEE)
    # Préférence (souple) : séances plutôt le matin ou plutôt l'après-midi sur les jours de cette disponibilité
    # (vide = aucune préférence).
    preference_plage = models.CharField(max_length=10, blank=True, default="",
                                        choices=[("morning", "Matin"), ("afternoon", "Après-midi")])
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["professeur", "semestre", "mode", "date", "date_debut", "jour"]

    def clean(self):
        jours = {"Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi"}
        if self.mode in (self.Mode.HEBDOMADAIRE, self.Mode.QUINZAINE, self.Mode.MENSUEL):
            if self.jour not in jours:
                raise ValidationError({"jour": "Choisissez un jour du lundi au vendredi."})
            if self.mode == self.Mode.QUINZAINE and not self.ancre:
                raise ValidationError({"ancre": "La date de référence est obligatoire."})
            if self.mode == self.Mode.MENSUEL and self.occurrence_mois not in (1, 2, 3, 4):
                raise ValidationError({"occurrence_mois": "Occurrence attendue : 1 à 4."})
        elif self.mode == self.Mode.DATE:
            if not self.date:
                raise ValidationError({"date": "La date est obligatoire."})
        elif self.mode == self.Mode.PERIODE:
            if not self.date_debut or not self.date_fin:
                raise ValidationError("La période exige une date de début et une date de fin.")
            if self.date_fin < self.date_debut:
                raise ValidationError({"date_fin": "La date de fin doit suivre la date de début."})
            # Une période couvre toujours la journée complète : aucune plage horaire à saisir.
            self.plage = self.Plage.JOURNEE

    def __str__(self):
        return f"{self.professeur} - {self.get_mode_display()}"


class PlanningValide(models.Model):
    """Planning validé à l'étape « Génération et aperçu » : conservé tel qu'affiché (saisie + grille remplie),
    pour être rouvert après déconnexion. Un seul planning validé par utilisateur, cycle et semestre :
    une nouvelle validation remplace la précédente."""

    utilisateur = models.ForeignKey("planning.User", on_delete=models.CASCADE, related_name="plannings_valides")
    cycle = models.CharField(max_length=10)
    semestre = models.CharField(max_length=40)
    debut = models.DateField()
    fin = models.DateField()
    contenu = models.JSONField(default=dict)        # {"planning": ..., "trame": ..., "matieres": [...]}
    valide_le = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-valide_le"]
        constraints = [
            models.UniqueConstraint(fields=["utilisateur", "cycle", "semestre"], name="planning_valide_unique"),
        ]

    def __str__(self):
        return f"{self.cycle} {self.semestre} ({self.debut} → {self.fin})"
