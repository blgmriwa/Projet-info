"""
Exécution du solveur en arrière-plan — fichier Backend/planning/tasks.py

Trois modes (settings.SOLVEUR_MODE) :
  "thread" : développement, aucun service à installer (le calcul tourne dans un thread du serveur)
  "direct" : Vercel, où un thread est interrompu dès que la réponse est envoyée (le calcul se fait dans la requête)
  "celery" : production, nécessite Celery + Redis
"""
import threading
import traceback

from django.conf import settings
from django.db import close_old_connections, connection, transaction
from django.utils import timezone

from .models import RunSolveur, SeancePlanifiee
from .solver import resoudre
from .solver.adapter import construire_entrees

try:
    from celery import shared_task
except ImportError:  # Celery non installé (mode thread)
    def shared_task(f):
        return f


# Mode "direct" : la requête passe par le relais /api de Vercel, limité à 120 s. Pire cas : t1 + t1 + t2 = 110 s.
DUREES_MAX_DIRECT = {"t1": 25, "t2": 60, "t_causes": 5}


def _parametres(run):
    parametres = dict(run.parametres or {})
    if getattr(settings, "SOLVEUR_MODE", "thread") == "direct":
        for nom, maximum in DUREES_MAX_DIRECT.items():
            parametres[nom] = min(float(parametres.get(nom) or maximum), maximum)
    return parametres or None


def executer_run(run_id):
    close_old_connections()
    run = RunSolveur.objects.get(pk=run_id)
    run.statut = RunSolveur.Statut.EN_COURS
    run.save(update_fields=["statut"])
    try:
        entrees = construire_entrees(run.payload)
        run.entrees = entrees                      # entrées exactes conservées avec le run
        run.semestres = ",".join(sorted(entrees["lib"]))
        run.save(update_fields=["entrees", "semestres"])

        res = resoudre(entrees, _parametres(run))

        with transaction.atomic():
            run.seances.all().delete()
            lignes = [SeancePlanifiee(
                run=run, semestre=s["sem"], nature="seance", matiere_id=s["matiere"], matiere_nom=s["matiere_nom"],
                modalite_id=s["modalite"], modalite_nom=s["modalite_nom"], professeur_id=s["prof"] or "",
                date=s["date"], numero_creneau=s["creneau"], nb_creneaux=s["nb_creneaux"], fixe=s["fixe"])
                for s in res["seances"]]
            lignes += [SeancePlanifiee(
                run=run, semestre=e["sem"], nature=e["type"], matiere_id=e["matiere"], matiere_nom=e["matiere_nom"],
                evaluation_id=e["evaluation"], instance=e["instance"], professeur_id=e["prof"] or "",
                date=e["date"], numero_creneau=e["creneau"], nb_creneaux=e["nb_creneaux"],
                fixe=bool(e.get("fixe")))
                for e in res["evaluations"]]
            SeancePlanifiee.objects.bulk_create(lignes)

        run.statut = res["statut"]
        run.phase, run.mode = str(res["phase"]), res["mode"]
        run.z1, run.z2, run.detail_z2 = res["z1"], res["z2"], res["detail_z2"]
        run.controles, run.ecarts, run.causes = res["controles"], res["ecarts"], res["causes"]
        run.verification, run.journal = res["verification"], res["journal"][-300:]
        run.duree_s = res.get("duree_s")
        if res["statut"] == "ERREUR":
            run.erreur = "; ".join(map(str, res["causes"]))
    except Exception:                              # bug ou ressource : on garde la trace
        run.statut, run.erreur = RunSolveur.Statut.ERREUR, traceback.format_exc()
    run.termine_le = timezone.now()
    run.save()
    connection.close()                             # le thread ne doit pas garder de connexion ouverte


@shared_task
def resoudre_run(run_id):
    executer_run(run_id)


def lancer(run_id):
    """À appeler APRÈS la validation de la transaction qui a créé le run (voir views_solveur)."""
    if getattr(settings, "SOLVEUR_MODE", "thread") == "celery":
        resoudre_run.delay(run_id)
    elif getattr(settings, "SOLVEUR_MODE", "thread") == "direct":
        executer_run(run_id)
    else:
        threading.Thread(target=executer_run, args=(run_id,), daemon=True).start()
