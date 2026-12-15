
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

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
    DisponibiliteEnseignant,
)
from django.db import transaction


class ValidationModeleMixin:
    """Applique aussi les validations définies dans clean() des modèles."""

    def validate(self, attrs):
        attrs = super().validate(attrs)
        model_class = self.Meta.model

        if self.instance is not None:
            instance = self.instance
            for field, value in attrs.items():
                setattr(instance, field, value)
        else:
            instance = model_class(**attrs)

        try:
            instance.full_clean()
        except DjangoValidationError as exc:
            if hasattr(exc, "message_dict"):
                raise serializers.ValidationError(exc.message_dict)
            raise serializers.ValidationError(exc.messages)

        return attrs


class SemestreSerializer(ValidationModeleMixin, serializers.ModelSerializer):
    class Meta:
        model = Semestre
        fields = "__all__"


class MatiereSerializer(serializers.ModelSerializer):
    class Meta:
        model = Matiere
        fields = "__all__"


class BlocOptionnelSerializer(ValidationModeleMixin, serializers.ModelSerializer):
    class Meta:
        model = BlocOptionnel
        fields = "__all__"


class MatiereSemestreSerializer(ValidationModeleMixin, serializers.ModelSerializer):
    nom_matiere = serializers.CharField(
        source="matiere.nom",
        read_only=True
    )
    numero_semestre = serializers.IntegerField(
        source="semestre.numero",
        read_only=True
    )
    cycle_semestre = serializers.CharField(
        source="semestre.cycle",
        read_only=True
    )
    code_bloc = serializers.CharField(
        source="bloc_optionnel.code",
        read_only=True
    )

    class Meta:
        model = MatiereSemestre
        fields = "__all__"


class ModaliteEnseignementSerializer(ValidationModeleMixin, serializers.ModelSerializer):
    class Meta:
        model = ModaliteEnseignement
        fields = "__all__"


class GroupeEnseignementSerializer(ValidationModeleMixin, serializers.ModelSerializer):
    class Meta:
        model = GroupeEnseignement
        fields = "__all__"


class ProfesseurSerializer(ValidationModeleMixin, serializers.ModelSerializer):
    """« Matières affectées » : liste d'identifiants du catalogue (MatiereCatalogue).
    Une matière déjà affectée à un AUTRE professeur est refusée (contrôle métier, en plus de
    la clé étrangère unique portée par la matière)."""

    matieres_affectees = serializers.PrimaryKeyRelatedField(
        many=True,
        required=False,
        queryset=MatiereCatalogue.objects.all(),
    )

    class Meta:
        model = Professeur
        fields = "__all__"

    def validate(self, attrs):
        matieres = attrs.pop("matieres_affectees", None)
        attrs = super().validate(attrs)
        if matieres is not None:
            ids = [m.pk for m in matieres]
            if len(ids) != len(set(ids)):
                raise serializers.ValidationError({"matieres_affectees": "Une matière est sélectionnée deux fois."})
            prises = [m for m in matieres
                      if m.professeur_id is not None
                      and (self.instance is None or m.professeur_id != self.instance.pk)]
            if prises:
                detail = ", ".join(f"« {m.nom} » ({m.professeur})" for m in prises)
                raise serializers.ValidationError({
                    "matieres_affectees": f"Matière(s) déjà affectée(s) à un autre professeur : {detail}."
                })
            attrs["matieres_affectees"] = matieres
        return attrs

    def _affecter(self, professeur, matieres):
        if matieres is None:
            return
        ids = [m.pk for m in matieres]
        # verrouillage des lignes concernées : deux enregistrements simultanés ne peuvent pas
        # prendre la même matière
        libres = MatiereCatalogue.objects.select_for_update().filter(pk__in=ids)
        if libres.exclude(professeur__isnull=True).exclude(professeur=professeur).exists():
            raise serializers.ValidationError({
                "matieres_affectees": "Une matière vient d'être affectée à un autre professeur."
            })
        MatiereCatalogue.objects.filter(professeur=professeur).exclude(pk__in=ids).update(professeur=None)
        libres.update(professeur=professeur)

    @transaction.atomic
    def create(self, validated_data):
        matieres = validated_data.pop("matieres_affectees", None)
        professeur = super().create(validated_data)
        self._affecter(professeur, matieres)
        return professeur

    @transaction.atomic
    def update(self, instance, validated_data):
        matieres = validated_data.pop("matieres_affectees", None)
        professeur = super().update(instance, validated_data)
        self._affecter(professeur, matieres)
        return professeur


class MatiereCatalogueSerializer(serializers.ModelSerializer):
    # Le professeur se choisit depuis la gestion des professeurs (« Matières affectées ») :
    # il est seulement exposé ici, et conservé lorsque la matière est modifiée.
    professeur = serializers.PrimaryKeyRelatedField(read_only=True)
    professeur_nom = serializers.SerializerMethodField()

    class Meta:
        model = MatiereCatalogue
        fields = "__all__"

    def get_professeur_nom(self, obj):
        return str(obj.professeur) if obj.professeur_id else ""


class DisponibiliteEnseignantSerializer(ValidationModeleMixin, serializers.ModelSerializer):
    class Meta:
        model = DisponibiliteEnseignant
        fields = "__all__"
        read_only_fields = ["cree_le"]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        mode = attrs.get("mode", getattr(self.instance, "mode", None))
        if mode == DisponibiliteEnseignant.Mode.PERIODE:
            attrs["plage"] = DisponibiliteEnseignant.Plage.JOURNEE
        # Doublon exact : refusé (les champs vides ne sont pas comparables par une contrainte SQL).
        cles = ["professeur", "semestre", "mode", "jour", "plage", "date", "date_debut", "date_fin",
                "ancre", "occurrence_mois"]
        filtre = {k: attrs.get(k, getattr(self.instance, k, None)) for k in cles}
        filtre = {k: ("" if v is None and k in ("semestre", "jour") else v) for k, v in filtre.items()}
        qs = DisponibiliteEnseignant.objects.filter(**filtre)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("Cette disponibilité est déjà enregistrée.")
        return attrs


class AffectationProfesseurSerializer(ValidationModeleMixin, serializers.ModelSerializer):
    nom_professeur = serializers.CharField(
        source="professeur.nom",
        read_only=True
    )
    prenom_professeur = serializers.CharField(
        source="professeur.prenom",
        read_only=True
    )
    nom_modalite = serializers.CharField(
        source="modalite.nom",
        read_only=True
    )
    nom_groupe = serializers.CharField(
        source="groupe.nom",
        read_only=True
    )

    class Meta:
        model = AffectationProfesseur
        fields = "__all__"


class EvaluationSerializer(ValidationModeleMixin, serializers.ModelSerializer):
    nom_matiere = serializers.CharField(
        source="matiere_semestre.matiere.nom",
        read_only=True
    )

    class Meta:
        model = Evaluation
        fields = "__all__"


class EnseignementSerializer(ValidationModeleMixin, serializers.ModelSerializer):
    nom_matiere = serializers.CharField(
        source="matiere.nom",
        read_only=True
    )
    numero_semestre = serializers.IntegerField(
        source="semestre.numero",
        read_only=True
    )

    class Meta:
        model = Enseignement
        fields = "__all__"


class DisponibiliteProfesseurSerializer(ValidationModeleMixin, serializers.ModelSerializer):
    class Meta:
        model = DisponibiliteProfesseur
        fields = "__all__"


class PlanningSerializer(serializers.ModelSerializer):
    utilisateur = serializers.PrimaryKeyRelatedField(read_only=True)
    semestre_numero = serializers.IntegerField(
        source="semestre.numero",
        read_only=True
    )
    semestre_cycle = serializers.CharField(
        source="semestre.cycle",
        read_only=True
    )

    class Meta:
        model = Planning
        fields = "__all__"
        read_only_fields = (
            "id_planning",
            "utilisateur",
            "date_creation",
            "configuration_snapshot",
        )

    def create(self, validated_data):
        request = self.context.get("request")

        if request is None or not request.user.is_authenticated:
            raise serializers.ValidationError({
                "utilisateur": (
                    "Vous devez être connecté pour créer un planning."
                )
            })

        planning = Planning.objects.create(
            utilisateur=request.user,
            **validated_data
        )

        planning.figer_configuration()
        return planning


class SeanceSerializer(ValidationModeleMixin, serializers.ModelSerializer):
    class Meta:
        model = Seance
        fields = "__all__"


class ContrainteFixeSerializer(ValidationModeleMixin, serializers.ModelSerializer):
    class Meta:
        model = ContrainteFixe
        fields = "__all__"


class CalendrierPartageSerializer(ValidationModeleMixin, serializers.ModelSerializer):
    class Meta:
        model = CalendrierPartage
        fields = "__all__"


class VacancePartageeSerializer(ValidationModeleMixin, serializers.ModelSerializer):
    class Meta:
        model = VacancePartagee
        fields = "__all__"


class DisponibiliteAffectationSerializer(ValidationModeleMixin, serializers.ModelSerializer):
    nom_professeur = serializers.CharField(
        source="affectation.professeur.nom",
        read_only=True
    )
    prenom_professeur = serializers.CharField(
        source="affectation.professeur.prenom",
        read_only=True
    )
    nom_matiere = serializers.CharField(
        source="affectation.modalite.matiere_semestre.matiere.nom",
        read_only=True
    )
    nom_modalite = serializers.CharField(
        source="affectation.modalite.nom",
        read_only=True
    )

    class Meta:
        model = DisponibiliteAffectation
        fields = "__all__"


class PlanningValideSerializer(serializers.ModelSerializer):
    class Meta:
        model = PlanningValide
        fields = ["id", "cycle", "semestre", "debut", "fin", "contenu", "valide_le"]
        read_only_fields = ["valide_le"]
