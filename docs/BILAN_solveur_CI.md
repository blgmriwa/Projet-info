# Solveur CI (S5 à S8) : bilan de vérification, corrections et guide d'intégration

Référence : `Modele_CI_solveur_v3.xlsx` (version 3, 11/12/2026). Solveur : Google OR-Tools CP-SAT (testé avec ortools 9.15).
Les règles CPI ne sont pas touchées : le solveur et l'endpoint refusent tout semestre hors S5 à S8.

---

## 1. Résumé

- **Le ZIP n'était pas exécutable.** `__init__.py` importe `from .cpsat import resoudre`, mais `cpsat.py` est absent de l'archive. Le modèle CP-SAT lui-même (variables, contraintes C01 à C13, objectifs Z1 et Z2, phases) n'existait donc pas. Seuls l'adaptateur, les fonctions de position (`commun.py`), la couche Django et le panneau React étaient fournis.
- **J'ai écrit `cpsat.py` en suivant le classeur ligne par ligne.** J'ai gardé ce qui était juste dans le ZIP (`commun.py`, la structure de `adapter.py`, `tasks.py`, `views_solveur.py` et `SolveurPanel.tsx`) et corrigé le reste (section 2).
- **Une vérification indépendante a été ajoutée.** Après chaque résolution, `verifier()` recontrôle C01 à C13 sur le planning produit, sans passer par le modèle. `evaluer_z2()` recalcule S01 à S08. Le résultat est renvoyé dans `verification`, une liste qui doit être vide.
- **Tests.** 11 cas (nominal et cas limites) sont conformes. Un test de bout en bout passe par Django (POST, calcul en thread, enregistrement, lecture des séances). Un cas réaliste (2 semestres × 9 matières, 19 semaines, 382 créneaux de cours et 60 évaluations à placer) donne une solution en 19 s (phase 1), sans aucune violation.

---

## 2. Problèmes trouvés et corrections

| # | Gravité | Problème constaté | Correction |
|---|---|---|---|
| 1 | Critique | `cpsat.py` absent : `import solveur` lève une ImportError. Aucune contrainte, aucun objectif, aucune phase n'est implémenté. | `solver/cpsat.py` écrit : phases 0, 1, 1D et 2, C01 à C13, Z1, Z2 (S01 à S08), garde-fous G1 à G4. |
| 2 | Critique | Noms de paquet incohérents : le dossier s'appelle `solveur/`, mais `tasks.py` importe `.solver` et `exemple_test.py` importe `solver`. | Un seul paquet, `Backend/planning/solver/`. |
| 3 | Majeur | C08 absent : l'adaptateur renvoie toujours `"fixes": []`, donc la programmation fixe est ignorée. | Les séances fixes de l'interface (`day`, `period`, `biweekly`, `monthly`, `dates`) sont développées en dates, puis imposées. K09 est contrôlé. |
| 4 | Majeur | La résolution conjointe n'avait jamais lieu : le panneau React n'envoyait qu'un semestre, donc C06 n'était pas vérifié entre S5 et S7 (ou S6 et S8). | Le panneau mémorise chaque semestre et envoie S5+S7 ou S6+S8 ensemble quand les dates concordent. Le solveur bloque les mélanges (S5+S6) et les semestres CPI (E03, E04). |
| 5 | Majeur | Pas de contrôles de phase 0 (K01 à K11) : l'adaptateur levait une exception à la première erreur, et un événement sans dates provoquait une `KeyError`. | `controles()` produit la liste complète avec le niveau (bloquant, avertissement, info). L'adaptateur range ses propres problèmes dans la même liste au lieu de lever une exception. |
| 6 | Moyen | Disponibilités : une alternance « 1 semaine sur 2 » comptait aussi les semaines antérieures à la date de référence. Les lignes `disponible: false` (format de la base) étaient ignorées. Les préférences (S06) n'étaient pas transmises. | Plus rien n'est compté avant la date de référence. `disponible: false` vaut une indisponibilité. Les préférences sont acceptées dans `professeurs[].preferences`. |
| 7 | Moyen | Les modalités de volume nul n'étaient pas exclues (E05). | Elles sont exclues et signalées par K03. |
| 8 | Moyen | Volume non multiple de L (par exemple Robotique, 31 créneaux en L = 2) : le cas n'était pas traité, donc infaisable sans explication. | K02 : soit un blocage, soit un complément en séances plus courtes (Decisions n°3), selon le paramètre. |
| 9 | Moyen | Django : le thread pouvait démarrer avant l'enregistrement du run, et la connexion à la base n'était jamais fermée dans le thread. La sortie ne contenait ni le nom de la modalité, ni l'évaluation et son numéro d'instance, ni le marqueur de séance fixe. | `transaction.on_commit`, fermeture de la connexion, champs ajoutés à `SeancePlanifiee`, champs `causes` et `verification` ajoutés à `RunSolveur`. |
| 10 | Moyen | L'endpoint acceptait n'importe quel semestre, CPI compris. | Il refuse tout semestre hors S5 à S8 avec une erreur 400 (on ne mélange jamais les règles CPI et CI). |
| 11 | Mineur | Panneau React : les écarts affichaient des identifiants au lieu des noms, il n'y avait ni avertissements ni causes d'infaisabilité, et les séances n'apparaissaient pas dans la trame. | Affichage corrigé et `appliquerSurTrame()` ajouté. |

Ce qui était déjà correct et a été conservé : dans `commun.py`, les positions autorisées (C03 : L = 2 commence en 1 ou 3, L = 4 commence en 1, une séance ne franchit pas la pause), le filtrage par Lib (C02) et par disponibilité (C07), et la règle « seule la soutenance exige la disponibilité du professeur ».

---

## 3. Correspondance classeur et code

Toutes les lignes ci-dessous sont dans `cpsat.py`, sauf mention contraire. Les tests sont ceux de la section 6.

| Élément | Traduction | Vérifié par |
|---|---|---|
| E01, P11 | Jours ouvrés du lundi au vendredi entre début et fin. Les fériés et vacances restent dans la liste avec Lib = 0 (même effet que de les retirer). | adaptateur |
| E02, P12, P03 | 4 créneaux de 1h30 par jour ; index `s = 4d + (c−1)`, qui est aussi l'ordre chronologique `ord(d,c)`. | — |
| E03 | Une exécution = {S5, S7} ou {S6, S8} avec les mêmes dates. Un mélange est bloquant. | cas 7a, 7b |
| E05 | Modalités de volume > 0. | K03 |
| P01, C02 | Lib par semestre (vacances, fériés, événements matin, après-midi ou journée). Aucune variable n'est créée sur un créneau bloqué. | verifier C02 |
| P02, C03 | `debuts_possibles(L)` dans `commun.py`. | verifier C03 |
| P04, C01 | `Σ L·y = T`, avec `T = 2 × volume_dj` (exact en phase 1). | verifier C01 |
| P05 | `w = max(coef × facteur ; w_min)`, utilisé dans Z1. | K04 |
| P06, C07 | Aucune variable de séance (ni de soutenance) sur un créneau où `Disp = 0`. Les examens, quiz et DS ne sont pas filtrés. | cas 2, cas 3 |
| P07, C08 | Pour chaque occurrence : `Σ y ≥ 1` sur les départs compatibles (créneau, demi-journée ou journée). | verifier C08 |
| C04 | `AddAtMostOne` par semestre et par créneau, sur les séances et toutes les évaluations. | verifier C04, cas 10 |
| C05 | Donnée d'entrée : un seul professeur par matière, sinon K05 bloquant. | K05 |
| C06 | `AddAtMostOne` par professeur et par créneau, sur les deux semestres de l'exécution. | cas 9 (aucun chevauchement) |
| C09 | `AddExactlyOne` par instance. Les instances sont ordonnées : `start(k+1) ≥ start(k) + L`. | verifier C09 |
| C10 | Fenêtre : départs filtrés. `bloque_journee` : aucune autre activité du semestre ce jour-là. Prérequis : enseignements requis terminés avant. | cas 8, verifier C10 |
| C11 | Progression cumulée `cum(x)` par matière ; `v(x) ⇒ cum(x) ≥ ⌈σ·T/100⌉`. | verifier C11 |
| C12 | `fin(soutenance) ≤ début(examen)`. | K11, verifier C12 |
| C13 | `v_examen(x) ⇒ cum(x) = cum(N)` : tout l'enseignement de la matière est terminé avant l'examen. | verifier C10/C13 |
| P19 (M) | Remplacé par des contraintes conditionnelles (`OnlyEnforceIf`) : CP-SAT n'a pas besoin du grand M, et le résultat est équivalent et plus robuste. | — |
| Z1 | Mode diagnostic : `Σ L·y + e⁻ − e⁺ = T`, minimisation de `Σ w·(e⁺ + e⁻)`. | cas 1 |
| Z2 | Somme pondérée de S01 à S08, poids de la feuille Contraintes_souples, avec `Z1 ≤ Z1*` (G2). | recalcul indépendant |
| Phases, G1 à G4 | Phase 0, puis 1 ; si la phase 1 est infaisable ou sans conclusion, 1D ; puis 2. Les contraintes dures sont actives dans toutes les phases. Pas de somme `M·Z1 + Z2`. Les écarts sont listés. | cas 1, cas 8 |
| K01 à K11 | `controles()`. Les contrôles bloquants arrêtent le calcul avant le solveur. | cas 2 et 4 à 7 |

Détail des critères souples :

- **S01** `Σ |vol(m,semaine) − T·Lib_sem/ΣLib| / T`. La valeur est comptée en millièmes, arrondis par excès. Le recalcul indépendant donne 17,217 contre 17,266 pour le modèle : l'écart vient de cet arrondi.
- **S02** Par modalité et par jour : `max(0 ; créneaux − rep_max)`.
- **S03** `hc ≥ av + ap + (1 − U) − 2` sur les créneaux 2 et 3 de chaque jour.
- **S04** `max(0 ; ΣU(d) − J_max)`.
- **S05** Séances d'enseignement qui occupent le créneau P14.
- **S06** `pen × occupation` pour les séances du professeur.
- **S07** Non construit (Actif = 0 dans le classeur).
- **S08** `max(0 ; P16 − (t(k+1) − t(k)))` en jours calendaires.

---

## 4. Ambiguïtés restantes et choix retenus (à valider)

Aucune règle pédagogique n'a été changée. Là où le classeur est muet ou ambigu, voici le choix retenu, et le paramètre qui permet d'en changer quand il existe.

1. **Les évaluations ne sont pas encore saisies par l'interface** (classeur, E08 et K07). Tant qu'elles ne le sont pas, C09 à C13 n'ont aucun effet sur les plannings réels : le panneau envoie `evaluations: []` avec `exiger_evaluations: false`. Le solveur est prêt : il suffit de remplir `evaluations` (format en section 7), par exemple à partir du modèle Django `Evaluation`.
2. **C06 et les examens.** Le classeur fait occuper le professeur par toutes les évaluations de sa matière. Votre consigne dit que l'examen n'exige pas sa disponibilité. J'ai appliqué les deux : un examen peut tomber sur une indisponibilité, mais le professeur ne peut pas enseigner ailleurs pendant cet examen. Paramètre : `types_occupant_prof` (par exemple `["soutenance"]` si seule la soutenance le mobilise).
3. **K01** compte toutes les évaluations, et pas seulement la soutenance et l'examen, puisque chacune occupe le semestre (C04). Les événements ne sont pas retranchés une seconde fois : ils sont déjà déduits de Lib.
4. **K02, Decisions n°3.** Un volume non multiple de L est complété par le nombre minimal de séances plus courtes (2, puis 1 créneau). Avec `autoriser_complement: false`, le cas devient bloquant.
5. **C11.** Le seuil σ porte sur le volume total de la matière (P10, « part du volume de la matière »). Un seuil unique s'applique à toutes les instances ; une liste `[30, 60]` donne un seuil par instance. En mode diagnostic, il est calculé sur le volume effectivement placé.
6. **`apres_enseignement`** couvre toutes les modalités de la matière, plus la liste optionnelle `requis` (prérequis de C10).
7. **S01** : j'ai lu « sem » comme la semaine (la formule somme Lib sur `d ∈ sem`), et le calcul se fait par modalité.
8. **S02 et S04 avec des séances d'une journée (L = 4).** Avec `rep_max = 3` et `J_max = 3`, chaque séance de 4 créneaux est toujours pénalisée. Cette pénalité est constante : elle ne change pas les choix du solveur, mais elle gonfle Z2. À trancher : `rep_max = J_max = 4`, ou exclure L = 4 du calcul.
9. **S03** ne compte pas comme trou un créneau bloqué (Lib = 0) : par exemple, un événement le matin ne crée pas de trou. Un créneau 2 vide entre les créneaux 1 et 3 compte comme un trou, conformément à la formule.
10. **S05 et S06** ne portent que sur les séances d'enseignement, comme `u(m,d,c)` dans la formule. **S08** compte en jours calendaires. P16 vaut « à saisir » : S08 reste donc inactif tant qu'aucun `ecart_min` (global ou propre à l'évaluation) n'est fourni.
11. **Séances fixes : l'interface ne saisit pas le créneau.** Sans créneau, la règle est « au moins une séance de la matière ce jour-là ». Les champs optionnels `creneau`, `periode` et `modalite_id` permettent d'être plus précis. Une occurrence récurrente qui tombe sur une période bloquée est ignorée et signalée (info). Une date précise sur une période bloquée, ou sur une indisponibilité du professeur, est bloquante (K09).
12. **P06.** Les disponibilités saisies dans l'interface sont des créneaux disponibles : dès qu'un professeur en a une, il n'est disponible que là. Sans aucune saisie, il est disponible partout (K06).
13. **K07.** La fenêtre de dates n'est obligatoire que pour la règle `periode`. Avec `fenetre_obligatoire: true`, elle l'est pour toutes les évaluations.
14. **Base de données.** `Evaluation.duree_creneaux` a pour aide « créneaux de 3 heures ». Le solveur compte en créneaux de 1h30 (P03). L'aide est à corriger (Base_a_corriger n°3).
15. **Export Excel.** L'export de `PreviewPage` ne lit pas encore `day.slots`. Les séances CI sont affichées dans la trame et enregistrées en base, mais pas encore écrites dans le fichier Excel.

---

## 5. Méthode d'implémentation, étape par étape

1. **Données → `payload`.** Le front, ou une vue Django, envoie les semestres de l'exécution, leurs vacances, événements, séances fixes et matières (modalités et évaluations), les fériés et les professeurs (disponibilités et préférences).
2. **`payload` → `entrees`** (`adapter.construire_entrees`). Cette étape construit les ensembles et les paramètres :
   - E01 : liste des jours ouvrés ;
   - P01 : `lib[sem]`, vecteur 0/1 de taille 4D ;
   - P06 : `dispo_prof[p]` ;
   - S06 : `pref_prof[p]` ;
   - P04 : `T = 2 × DJ` ;
   - P09 : fenêtres converties en index de jour ;
   - P07 : séances fixes développées en (jour, créneau ou demi-journée).
3. **Phase 0** (`controles`). K01 à K11, plus la cohérence E03 et E04, une évaluation sans position possible et la capacité des professeurs. S'il y a un contrôle bloquant, le calcul s'arrête avec la liste des messages.
4. **Variables de décision.**
   - `y[m, mod, L, x]` (booléen) : une séance de durée L commence au créneau x. Elle n'est créée que si x respecte C02, C03 et C07, ce qui élimine les créneaux interdits avant même la résolution.
   - `v[m, e, k, x]` (booléen) : l'instance k de l'évaluation e commence en x. Elle n'est créée que si x est dans la fenêtre et respecte Lib (et la disponibilité pour une soutenance).
   - `cum[m, x]` (entier) : nombre de créneaux de la matière déjà faits avant x.
   - `e⁺`, `e⁻` : écarts de volume, en mode diagnostic seulement.
5. **Contraintes dures.**
   - C01 : égalité de volume.
   - C04 et C06 : `AddAtMostOne` sur les listes de couverture par créneau (semestre, professeur).
   - C08 : somme ≥ 1.
   - C09 : `AddExactlyOne`.
   - C10, C11 et C13 : implications `v ⇒ condition sur cum`.
   - C12 : inégalité entre les dates de début.
6. **Objectifs.** Phase 1 : faisabilité pure. Phase 1D : minimiser Z1. Phase 2 : minimiser Z2, qui est linéarisé (valeurs absolues et `max(0, ·)` par variables auxiliaires), avec `Z1 ≤ Z1*`. La solution précédente sert de point de départ (`AddHint`).
7. **Résolution CP-SAT.** Temps limites P17 et P18, 8 workers, graine fixe. Statuts : OPTIMAL, FEASIBLE (meilleure solution trouvée dans le temps imparti), INFEASIBLE ou UNKNOWN.
8. **Si tout est infaisable.** L'analyse des causes relâche une famille de contraintes à la fois (C07, C08, C06, bloque_journee, règles d'évaluation, toutes les évaluations) et indique laquelle rend le problème faisable. C'est un rapport seulement : aucun planning n'est produit avec une contrainte relâchée.
9. **Sortie.** Lecture des séances et des évaluations, recalcul indépendant de Z2, vérification a posteriori de C01 à C13 et liste des écarts (G3).

---

## 6. Tests effectués

Les tests se lancent depuis `Backend/` avec `python -m planning.solver.exemple_test`. Données : S6 + S8, du 1er février au 12 mars 2027, une semaine de vacances, un férié, un événement d'une demi-journée, un professeur partagé entre S6 et S8, des indisponibilités et des préférences, une séance fixe chaque mardi, des quiz, une soutenance et des examens.

| Cas | Résultat attendu et obtenu |
|---|---|
| 0. Cas nominal | OPTIMAL, aucune violation. Le quiz et l'examen du vendredi (professeur indisponible) sont acceptés ; la soutenance tombe sur un créneau disponible. |
| 1. Professeur disponible seulement le lundi | Phase 1 infaisable, puis 1D. Écarts listés (par exemple Info Cours 0/10), et Z1* respecté en phase 2. |
| 2. Soutenance possible seulement un jour d'indisponibilité | C09 bloquant avant le solveur. |
| 3. Examen imposé un jour d'indisponibilité du professeur | Placé (l'examen n'exige pas la disponibilité). |
| 4. Volume impair, L = 2, complément interdit | K02 bloquant. |
| 5. Séance fixe un jour férié | K09 bloquant. |
| 6. Fenêtre d'examen antérieure à la soutenance | K11 bloquant. |
| 7. S6+S5 ; S3 | E03 et E04 bloquants (un semestre CPI n'est jamais traité). |
| 8. Deux examens `bloque_journee` le même et unique jour | INFEASIBLE. Les causes désignent bloque_journee et les évaluations. |
| 9. Professeur partagé S6/S8 avec 3 jours de disponibilité | OPTIMAL, aucun chevauchement du professeur entre les semestres. |
| 10. Mutations injectées dans une solution | Le vérificateur détecte C04, C06, C08, C10, C12 et C13. |
| Django de bout en bout | POST 202, run OPTIMAL, 37 lignes `SeancePlanifiee` relues par GET ; un semestre S2 est refusé (400). |
| Taille réelle | 2 × 9 matières, 19 semaines : phase 1 en 19 s, phase 2 FEASIBLE à la limite de temps, aucune violation. |

---

## 7. Lancer le solveur et l'intégrer au projet

### Fichiers à copier

| Livré | Destination dans le projet |
|---|---|
| `Backend/planning/solver/` (`__init__.py`, `commun.py`, `cpsat.py`, `adapter.py`, `exemple_test.py`) | `Backend/planning/solver/` |
| `Backend/planning/tasks.py`, `views_solveur.py` | `Backend/planning/` |
| `Backend/planning/models_solveur.py` | Contenu à ajouter à la fin de `Backend/planning/models.py` |
| `Backend/planning/urls_solveur.txt` | Lignes à ajouter dans `planning/urls.py` et `config/settings.py` |
| `Frontend/src/SolveurPanel.tsx` | `Frontend/src/` |
| `Frontend/src/INTEGRATION_App_tsx.txt` | Les 4 modifications à faire dans `App.tsx` |

### Mise en place

```bash
cd Backend
pip install "ortools>=9.10"            # à ajouter aussi dans requirements.txt
python manage.py makemigrations planning && python manage.py migrate
python -m planning.solver.exemple_test  # doit finir par « tous les cas sont conformes »
python manage.py runserver
```

### Appel direct en Python (script, shell Django, tests)

```python
from planning.solver import resoudre
from planning.solver.adapter import construire_entrees
res = resoudre(construire_entrees(payload), {"t1": 120, "t2": 240})
res["statut"], res["seances"], res["evaluations"], res["ecarts"], res["verification"]
```

### API

- `POST /api/solveur/runs/` avec le corps `{"payload": {...}, "parametres": {...}}` renvoie `202 {"id": ..}`.
- `GET /api/solveur/runs/{id}/` renvoie `statut`, `phase`, `mode`, `z1`, `z2`, `detail_z2`, `controles`, `ecarts`, `causes`, `verification` et `journal`.
- `GET /api/solveur/runs/{id}/seances/` renvoie des lignes de la forme `{semestre, nature (seance|quiz|ds|soutenance|examen|autre), matiere_id, matiere_nom, modalite_nom, evaluation_id, instance, professeur_id, date, numero_creneau (1-4), nb_creneaux, fixe}`.

### Paramètres

Toute clé de `PARAMETRES_DEFAUT` (dans `cpsat.py`) peut être surchargée :

- temps limites : `t1`, `t2` ;
- critères souples : `poids`, `actifs` (S01 à S08), `j_max`, `creneau_tardif`, `rep_max`, `ecart_min_jours` ;
- poids des matières : `facteur_poids`, `w_min` ;
- règles de données : `autoriser_complement`, `exiger_evaluations`, `fenetre_obligatoire`, `types_occupant_prof`.

### Format d'une évaluation

Une évaluation se passe dans `matieres[].evaluations` (ce que le modèle `Evaluation` devra alimenter) :

```json
{"id": "145-x", "type": "examen", "nombre": 1, "duree": 2, "regle": "apres_enseignement",
 "seuil": null, "bloque_journee": true, "date_debut": "2027-06-07", "date_fin": "2027-06-18",
 "ecart_min": null, "requis": []}
```

Correspondance avec le modèle `Evaluation` : `type_evaluation` donne `type`, `nombre` reste `nombre`, `duree_creneaux` donne `duree`, `regle_placement` donne `regle`, `seuil_progression` donne `seuil`, `bloque_journee` reste `bloque_journee`, et `date_debut_autorisee` / `date_fin_autorisee` donnent `date_debut` / `date_fin`.

### Résolution conjointe

Saisir et lancer S6, puis saisir S8 avec les mêmes dates et lancer : le panneau envoie alors les deux semestres ensemble. Le panneau indique toujours si la résolution est conjointe ou si le semestre est résolu seul.


> Mise à jour du 14/12/2026 : programmation fixe « Cours / Évaluation » pré-placée (déduite du volume) et disponibilités par union, voir REFONTE_profs_dispos_fixes.md.
