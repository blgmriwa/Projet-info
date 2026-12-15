# Refonte : matières affectées, disponibilités, enseignements fixes (14/12/2026)

## Lancement (Windows) — une seule étape nouvelle : `migrate`

```bat
cd Backend
pip install -r requirements.txt
python manage.py migrate          :: applique 0009 (aucune donnée supprimée)
python manage.py runserver

cd ..\Frontend
npm install
npm run dev
```

Tests : `python manage.py test planning` (35 tests, dont 14 nouveaux dans `planning/tests_refonte.py`)
et `python -m planning.solver.exemple_test` (cas historiques du solveur CI).

## 1. Professeurs : « Matières affectées »

| Élément | Changement |
|---|---|
| `MatiereCatalogue.professeur` | nouvelle clé étrangère (nullable, `SET_NULL`). Portée par la matière : **une matière = un seul professeur** par construction, un professeur peut avoir plusieurs matières. |
| `Professeur.specialite` | n'est plus utilisé par l'interface, **conservé en base** (aucune perte). La migration 0009 reprend automatiquement chaque spécialité qui porte exactement le nom d'une matière encore libre. |
| API `professeurs/` | champ `matieres_affectees` (liste d'id du catalogue), lu et écrit. Refus 400 si une matière appartient déjà à un autre professeur, ou figure deux fois. Écriture en transaction avec verrouillage des lignes. |
| API `catalogue-matieres/` | expose `professeur` et `professeur_nom` en lecture ; la modification d'une matière conserve son professeur. |
| Suppression | matière supprimée : elle disparaît de la liste du professeur. Professeur supprimé : ses matières redeviennent libres. |
| Interface | liste déroulante à sélection multiple avec recherche ; les matières d'un autre professeur sont grisées ; en modification, les matières déjà affectées sont pré-cochées. |

## 2. Disponibilités (cycle CI uniquement)

Nouveau modèle `DisponibiliteEnseignant` + API `disponibilites-enseignants/?semestre=S5` : les disponibilités sont
désormais **enregistrées en base** par professeur et par semestre, et rechargées à l'ouverture du planning.

Modes : chaque semaine / toutes les 2 semaines / chaque mois (jour + matin, après-midi ou journée complète),
date précise (date + matin, après-midi ou journée complète), **période précise** (date de début + date de fin,
aucune plage horaire : toute la journée, chaque jour ouvré, bornes incluses).

À l'étape 4, choisir la matière affiche son professeur (lecture seule) : plus de sélection manuelle.

### Règle d'interprétation (identique dans l'interface et dans `solver/adapter.py::_dispo_prof`)

1. **Aucune disponibilité saisie** pour un professeur : disponible à tout moment (aucune contrainte).
2. **Au moins une disponibilité** : le professeur n'est disponible que sur l'**union** des créneaux saisis.
   Récurrences, dates précises et périodes s'additionnent ; aucune n'en restreint une autre.
3. Conséquence pour le chevauchement date précise / période : une date précise incluse dans une période est
   redondante (la période donne déjà la journée entière). L'interface la refuse avec un message, au lieu de
   l'enregistrer.
4. « Journée complète » = les 4 créneaux du jour (matin 1-2 + après-midi 3-4), pas une période à part.
5. Seule exception, prioritaire sur tout : une ligne `disponible: false` envoyée par l'API (indisponibilité
   explicite). L'interface n'en crée pas.

Pourquoi l'union plutôt que « la plus précise l'emporte » : toutes les saisies sont des déclarations de
disponibilité. Avec l'union, ajouter une ligne n'enlève jamais un créneau déjà déclaré, ce qui évite les
restrictions cachées et donne un résultat qui ne dépend pas de l'ordre de saisie.

## 3. Programmation fixe : « Type de fixation »

Étape 3, section « Enseignement fixe » : matière → **Cours** (date précise, chaque semaine, toutes les 2 semaines,
un jour par mois ou période) ou **Évaluation** (soutenance, quiz, DS, examen ; à une date précise), plus les
**créneaux** (matin, après-midi, journée complète ou un créneau 1 à 4).

Contrôles à la saisie : date dans le semestre, au moins un jour ouvré libre, et aucun créneau déjà fixé
(pas de doublon ni de chevauchement). Chaque matière affiche « Cours fixés : X DJ sur Y DJ · reste à programmer : Z DJ ».

### Solveur CI (`solver/adapter.py`, `solver/cpsat.py`)

Les entrées avec `nature` (`cours` / `evaluation`) deviennent des **séances pré-placées** (`entrees["prefixes"]`),
contraintes dures :

* cours fixe : ses créneaux sont **déduits du volume** de la matière (le solveur ne place que le reste, jamais
  deux fois le même enseignement) et comptent dans la progression (seuils des évaluations) ;
* évaluation fixe : placée telle quelle ; elle ne retire aucun cours. Si la matière déclare déjà une évaluation du
  même type, l'instance fixée en tient lieu. **Un examen fixe impose que les cours de la matière soient terminés
  avant lui** (règle C13 existante, appliquée aussi aux examens fixés) ;
* les créneaux fixés sont retirés du semestre (rien d'autre en même temps) et du professeur (dans les deux
  semestres résolus ensemble) ;
* contrôles bloquants : deux séances fixes au même créneau, un professeur sur deux séances fixes simultanées,
  une séance fixe hors disponibilités du professeur, une date fixe sur un férié, des vacances ou un événement,
  un cours fixe après l'examen fixe ;
* vérification finale sur le planning complet (solveur + fixes) : jamais deux activités à la fois dans un semestre,
  jamais un professeur sur deux séances, toutes les séances fixes présentes. Elles sont enregistrées avec
  `fixe = True` (`SeancePlanifiee`, évaluations comprises) et affichées « imposée » / « (fixé) ».

Les anciennes entrées sans `nature` gardent leur sens d'origine (C08 : au moins une séance ce jour-là).

### Solveur CPI (`solver_cpi/adapter.py`, `solver_cpi/cpsat.py`) — sans disponibilités

Les patterns des PDF ne changent pas ; seules les cases fixées leur échappent (séances imposées) :

* cours fixe → code de la matière (Maths → MA, Physique → PH, Info → INF, …), compté dans son volume ;
* DS Maths / Physique / Info et Examen Info fixés → leur code ; **comptés dans le nombre prévu**, l'alternance
  Maths → Physique et la règle inter-années ; la semaine d'un DS fixé est forcée en semaine B ;
* autres évaluations ou matières sans code → bloc libellé (« Quiz Français ») qui ferme la case.

La programmation fixe n'est plus obligatoire pour générer un planning CPI : les règles viennent des patterns.

## Fichiers modifiés

Backend : `planning/models.py`, `migrations/0009_professeur_matieres_disponibilites.py`, `serializers.py`,
`views.py`, `urls.py`, `tasks.py`, `solver/adapter.py`, `solver/cpsat.py`, `solver_cpi/adapter.py`,
`solver_cpi/cpsat.py`, `solver_cpi/verification.py`, `tests_refonte.py` (nouveau).
Frontend : `src/App.tsx`, `src/SolveurPanel.tsx`, `src/SolveurCpiPanel.tsx`, `src/index.css`.

## Limites connues

* La programmation fixe, comme les vacances et les événements, reste dans l'état du planning en cours (elle est
  conservée avec chaque calcul du solveur CI, dans `RunSolveur.payload`) : elle n'est pas encore rechargée après
  fermeture du navigateur.
* Un cours fixe est déduit des modalités de la matière dans l'ordre (Cours, puis TD…), faute de choix de modalité
  dans l'interface.

## Mise à jour : distinction Cours / TD (Maths, Physique théorique)

* **Gestion des matières** : nouveau champ « Détail du volume par partie » (ex. `Cours : 26 DJ ; TD groupe : 10,5 DJ`).
  La somme doit égaler le volume de la matière ; chaque partie est alors placée séparément, **dans** le volume de la
  matière (jamais en plus). En CPI, Mathématiques et Physique Théorique ont déjà ce découpage dans le catalogue.
* **Programmation fixe** : pour un cours, un champ « Partie de la matière » (Cours, TD groupe…) apparaît quand la
  matière a plusieurs parties. Le récapitulatif affiche le reste à programmer par partie.
* **Solveur CPI** : Maths cours fixé → MA, TD Maths fixé → TDM pour les deux groupes ; Physique théorique fixée →
  PH, TD Physique → TDP. Chaque fixation compte dans le volume de sa partie (TD Maths 10,5 DJ, Maths 26 DJ en S1…).
  Les grilles affichent « Maths » / « Maths TD » et « Physique » / « Phys.TD ».
* **Solveur CI** : un cours fixé sur la partie TD est déduit du volume TD (et non du cours) ; les séances sont
  libellées « Maths (TD) » / « Maths (Cours) ».

## Mise à jour : matières CPI séparées par année (S1-S2 / S3-S4)

* **Migration 0010** (`python manage.py migrate`) : chaque matière du groupe « S1-S4 » devient
  « <nom> S1-S2 » (même ligne, même id) et une copie « <nom> S3-S4 » est créée avec les mêmes volumes, détail du
  volume, crédits, coefficient, modalités, remarque et professeur. On peut ensuite affecter un professeur différent
  à chaque année dans Gestion des professeurs. Relancer la migration ne crée pas de doublon ; retour arrière possible
  (`python manage.py migrate planning 0009`).
* **Interface** : S1 et S2 affichent les matières « S1-S2 », S3 et S4 les matières « S3-S4 » (sélection, gestion des
  matières, ajout d'une matière). Le catalogue initial du front est lui aussi dédoublé ; tant que la base n'est pas
  migrée, l'ancien groupe S1-S4 reste lu et rien n'est recréé.
* **Solveur CPI** : il reconnaît les matières par leur nom (Mathématiques S3-S4 → MA / TDM…) ; rien d'autre ne change.

## Tests avec pytest

```bat
cd Backend
pip install -r requirements-dev.txt
pytest
```

`pytest.ini` limite la recherche au dossier `planning` : `test_auth.py` et `test_login.py` (racine) sont des scripts
qui appellent un serveur lancé et ne sont pas des tests pytest.
