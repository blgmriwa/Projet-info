"""
Matières CPI par année : chaque matière du groupe « S1-S4 » est séparée en
« <nom> S1-S2 » (1re année) et « <nom> S3-S4 » (2e année), pour pouvoir affecter
un professeur différent à chaque année.

Données préservées : la ligne existante devient la version S1-S2 (même id : les
affectations et références existantes restent valides) ; la version S3-S4 est une
copie complète (volumes, détail du volume, crédits, coefficient, modalités,
remarque, professeur). Les professeurs se modifient ensuite par année.
"""
from django.db import migrations

ANCIENS_GROUPES = ("S1-S4", "Classes préparatoires (S1 à S4)")
CHAMPS = ("code", "volume", "volume_examen", "volume_details", "credits", "coefficient",
          "modalite", "remarque", "actif", "professeur_id")


def _base(nom):
    nom = str(nom).strip()
    for suffixe in (" S1-S4", " S1-S2", " S3-S4"):
        if nom.endswith(suffixe):
            return nom[: -len(suffixe)].strip()
    return nom


def separer(apps, schema_editor):
    Matiere = apps.get_model("planning", "MatiereCatalogue")
    for m in Matiere.objects.filter(groupe__in=ANCIENS_GROUPES).order_by("id"):
        base = _base(m.nom)
        if not Matiere.objects.filter(groupe="S3-S4", nom=f"{base} S3-S4").exists():
            Matiere.objects.create(nom=f"{base} S3-S4", groupe="S3-S4",
                                   **{c: getattr(m, c) for c in CHAMPS})
        m.nom, m.groupe = f"{base} S1-S2", "S1-S2"
        m.save(update_fields=["nom", "groupe"])


def regrouper(apps, schema_editor):
    """Retour arrière : la version S1-S2 redevient la matière S1-S4, la copie S3-S4 est supprimée."""
    Matiere = apps.get_model("planning", "MatiereCatalogue")
    for m in Matiere.objects.filter(groupe="S1-S2"):
        base = _base(m.nom)
        Matiere.objects.filter(groupe="S3-S4", nom=f"{base} S3-S4").delete()
        m.nom, m.groupe = base, "S1-S4"
        m.save(update_fields=["nom", "groupe"])


class Migration(migrations.Migration):

    dependencies = [
        ("planning", "0009_professeur_matieres_disponibilites"),
    ]

    operations = [
        migrations.RunPython(separer, regrouper),
    ]
