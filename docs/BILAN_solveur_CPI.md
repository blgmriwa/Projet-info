# Solveur CPI (S1-S4) fondé sur les plannings de référence

Livraison : `Backend/planning/solver_cpi/` (cœur), `Backend/planning/views_solveur_cpi.py` + `urls_solveur_cpi.txt`
(endpoint), `Frontend/src/SolveurCpiPanel.tsx` + `INTEGRATION_App_tsx_CPI.txt` (interface).
Le solveur CI (`solver/`, `/api/solveur/runs/`) n'est pas touché ; chaque endpoint refuse les semestres de l'autre cycle.

## 1. Installation
1. Copier `Backend/planning/solver_cpi/` et `views_solveur_cpi.py` dans `Backend/planning/`.
2. Ajouter la route (voir `urls_solveur_cpi.txt`) et `ortools>=9.10` dans `requirements.txt`.
3. Front : suivre `Frontend/src/INTEGRATION_App_tsx_CPI.txt`.
4. Tests : depuis `Backend/`, `python -m unittest planning.solver_cpi.tests.test_solveur_cpi -v` (21 tests, ~8 s, tous verts).
   Avec `CPI_PDF_DIR=<dossier contenant S1.pdf..S4.pdf>`, le test d'extraction relit aussi les PDF (`pip install pdfplumber`).
Aucune migration : l'endpoint est synchrone et renvoie le planning (enregistrement en base : voir points ouverts).

## 2. Méthode, étape par étape
**Extraction des patterns** (`extraction_pdf.py`). Les PDF sont lus automatiquement (pdfplumber) : en-têtes de mois,
lignes des jours, 4 colonnes de créneaux, traits verticaux pour savoir si une cellule couvre 1 ou 2 colonnes,
« G1: / G2: » empilés = organisation par groupe. Contrôle : les volumes recomptés dans les grilles redonnent
exactement les légendes (S1 : Maths 26 DJ, Phys TD 16,5, PI 30…) avec **1 créneau = 0,5 DJ**.
Le constat central : les quatre PDF suivent un **cycle de deux semaines A/B** :
- semaine **B** = semaine de DS (mardi après-midi) ; semaine **A** = Informatique le mardi matin ;
- A et B alternent strictement sur les semaines de cours (les semaines de vacances ne comptent pas) ;
- les DS alternent Maths, Physique, Maths… en commençant toujours par Maths.
La table obtenue est figée dans `patterns.py` (régénérable).

**Variables de décision** (`cpsat.py`)
- `B[sem, semaine]` : la semaine est B (sinon A) ; contrainte `B[w] + B[w suivante] = 1`.
- `x[sem, jour, créneau, contenu]` : seulement pour les contenus autorisés par le pattern de cette case.
- `u[..., groupe]` : la moitié G1 ou G2 d'un créneau de groupe est utilisée.
- `vide[sem, jour, créneau]`, `sat[sem, matière, groupe]` (volume atteint), `meneuse` (1A ou 2A en tête pour les DS).

**Contraintes dures** (voir §4) puis **résolution** CP-SAT (8 threads, 30 s max ; en pratique < 2 s).
L'objectif ne fait que départager des plannings tous conformes : couvrir les volumes, vider les cases en fin de semestre,
préférer le contenu le plus fréquent dans les PDF, DS reporté seulement si nécessaire.
Une **vérification indépendante** (`verification.py`) relit chaque grille produite et liste toute violation.

## 3. Règles de placement retenues (contraintes obligatoires)
Créneaux : 1-2 = matin, 3-4 = après-midi. « G1 X / G2 Y » = G1 fait X pendant que G2 fait Y.

| Jour | 1A semaine A | 1A semaine B | 2A semaine A | 2A semaine B |
|---|---|---|---|---|
| Lundi | Projet d'Ing. journée | Projet d'Ing. journée | Physique, Physique, Anglais, Français | Maths, Maths, Anglais, Français |
| Mardi matin | Informatique ×2 (DS Info 1 créneau / Examen Info 2 créneaux) | G1 TD Maths / G2 Phys.Ex. ×2 | idem 1A A | idem 1A B |
| Mardi après-midi | G1 Phys.TD / G2 Phys.Ex. ×2 | **DS Maths ou DS Physique** (ou rien) | idem 1A A | idem 1A B |
| Mercredi | Phys.TD (G1 et G2), Maths, Français, Anglais | Maths, Phys.TD (G1 et G2), Français, Anglais | Phys.TD, Maths, Anglais, Français | Maths, Phys.TD, Anglais, Français |
| Jeudi | Maths, Maths, G1 Phys.Ex. / G2 Phys.TD ×2 | G1 Phys.Ex. / G2 TD Maths ×2, Physique **ou** TD Maths (G1 et G2), Physique | idem 1A A | idem 1A B |
| Vendredi | Maths **ou** Physique, Physique, Français, Anglais | rien **ou** Physique, Maths, Français, Anglais | Projet d'Ing. journée | Projet d'Ing. journée |

Règles complémentaires :
- Report du DS quand le mardi B est fermé : mercredi après-midi (vu en S1), sinon jeudi matin (vu en S4). Jamais ailleurs.
- DS Info : mardi créneau 1 d'une semaine A entre 30 % et 60 % du semestre (vu à 44 %, 38 %, 53 %).
- Examen Info : mardi matin de la dernière semaine A (S1, S3, S4).
- PI, DS et Examen Info occupent toujours une demi-journée entière.
- Une case ne peut rester vide que si le pattern prévoit « rien » ou si la matière prévue a atteint son volume.
- Volumes par défaut = légendes de S1/S3 ; S2/S4 n'ont pas de légende : volumes recomptés dans les PDF (`VOLUMES_DEFAUT`).

**DS entre années** : jamais le même jour ; le DS n° k (Maths ou Physique) de l'année « meneuse » en semaine w impose le
DS n° k correspondant de l'autre année la semaine de cours suivante. La meneuse est choisie par le solveur ou imposée
(`annee_meneuse` = `1A` / `2A`). Conséquence : les semaines B d'une année sont les semaines A de l'autre.

## 4. Traduction dans OR-Tools
| Règle | Formulation |
|---|---|
| Pattern de chaque case | variables créées seulement pour les contenus autorisés ; `AddAtMostOne` + `vide` ; `x ⇒ B` ou `x ⇒ ¬B` selon le type de semaine |
| Alternance A/B | `B[w] + B[w'] == 1` sur semaines de cours consécutives |
| Demi-journée (PI, DS, Examen Info) | `x[c0] == x[c1]` |
| Groupes G1/G2 | contenus couplés `TDP/EXP`, demi-créneaux `u_g ≤ x`, volume compté par groupe |
| Volumes | `Σ ≤ volume` (jamais dépassé) ; `sat ⇒ Σ ≥ volume` ; `vide ⇒ sat` de la matière prévue |
| Nombre de DS | `Σ début DS Maths == nM` (idem Physique) |
| Alternance Maths/Physique | cumuls : `CP[w] ≤ CM[w] ≤ CP[w] + 1` pour toute semaine |
| DS inter-années | `min(C_suiveuse[w], K) == min(C_meneuse[w − 7 j], K)`, activé par `meneuse` / `¬meneuse` |
| Jamais le même jour | `Σ DS des deux années ce jour ≤ 1` |
| Impossibilité | chaque famille de règles est liée à une hypothèse ; si INFEASIBLE, `SufficientAssumptionsForInfeasibility` donne les règles en conflit, et l'on ajoute les capacités insuffisantes (« X DJ demandées, au plus Y possibles ») |

## 5. Ambiguïtés relevées (à confirmer)
1. **S2 (décidé le 13/12)** : l'ancien S2 (2023-2024) décalait le mercredi-vendredi d'une semaine par rapport au mardi.
   Décision : S2 suit **S1 pour le placement des matières** et **S4 pour les événements** (même période).
   Dans une génération conjointe S2+S4, un S2 sans vacances ni événements reprend ceux de S4 (`adapter.py`).
   `decalage_mer_ven` reste à `false` (option conservée uniquement pour relire l'ancien PDF).
2. Vendredi matin 1A et jeudi après-midi en semaine B : plusieurs contenus observés selon les semaines (Maths ou Physique ;
   Physique ou TD Maths). Gardés comme choix fermés, décidés par les volumes, pas comme liberté.
3. **Écart entre DS (décidé le 13/12)** : compté en semaines de cours ; les semaines de vacances ne comptent pas.
   C'est le réglage par défaut (`semaine_suivante: "ouvree"`), comme le cycle A/B. « calendaire » n'est gardé que pour essai.
4. La règle inter-années ne peut pas être vérifiée sur les PDF : les 1A et 2A fournis sont d'années universitaires différentes.
5. Semaines de rentrée et cas isolés (Phys.Ex. en cours, « Prépa Sem Sc », 1 TD Maths en 2A semaine A…) : non généralisés ;
   à saisir comme événements (case fermée) ou `seances_imposees`, qui comptent dans les volumes.
6. S2 contient 5 DS de Maths pour 4 de Physique : autorisé (Maths = Physique ou +1).

## 6. Résultats des tests
Régénération de chaque semestre sur son calendrier réel, comparaison case par case avec le PDF :
S1 **93 %**, S3 **95 %**, S4 **93 %**, S2 **75 %** de l'ancien PDF relu avec sa convention ; S2 est désormais généré comme S1 sur le calendrier de S4 (test dédié). Toutes les grilles sans violation.
Les écarts restants sont les choix fermés du §5.2 et les volumes que les PDF eux-mêmes ne remplissent pas exactement.
Génération conjointe S1+S3 et S2+S4 : DS jamais le même jour, chaque DS de la 2A la semaine de cours après celui de la 1A,
dans les deux sens (1A ou 2A meneuse). Cas impossibles testés : trop de DS, volumes stricts irréalisables, semestre CI refusé.

## 7. Points ouverts
- Les plannings générés ne sont pas encore enregistrés en base (endpoint synchrone) ; l'export Excel doit lire `day.slots`.
- L'interface n'envoie pas encore les volumes saisis : les valeurs par défaut des PDF s'appliquent.


> Mise à jour du 14/12/2026 : cours et évaluations fixés imposés dans les grilles (DS fixés comptés dans l’lternance), voir REFONTE_profs_dispos_fixes.md.
