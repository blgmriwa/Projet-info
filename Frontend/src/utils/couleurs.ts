/**
 * Code couleur des plannings EMINES (repris du planning S7 2025-2026), commun à l'aperçu et à l'export Excel.
 * Valeurs hexadécimales RRGGBB (sans #).
 */
export const COULEURS = {
  weekend: "D9D9D9",          // samedi, dimanche : gris
  vacances: "D9D9D9",         // vacances : gris, texte « Vacances »
  ferie: "FFC000",            // fêtes nationales : orange
  ferieReligieux: "FFFF00",   // Aïd, Mawlid, 1er Moharram : jaune
  evenement: "DDEBF7",        // événements (accueil, soutenances d'option, remise des diplômes…) : bleu clair
  rattrapage: "F8CBAD",       // rattrapages : saumon
  fixe: "DDEBF7",             // enseignements fixés / blocs (Bloc 1A, Évaluation des coûts…) : bleu clair
  cours: "FFFFFF",            // cours : fond blanc
  evaluation: "92D050",       // DS, examens, quiz, soutenances : vert
  texte: "000000",            // tout le texte en noir (langues comprises)
  entete: "FFFFFF",           // en-tête de mois : fond blanc, texte noir gras
} as const;

export type TypeCellule = "cours" | "evaluation" | "fixe" | "evenement";

const EVALUATION = /^(DS|Exam|Examen|Quizz?|Sout\.?|Soutenance|Évaluation finale)\b/i;
const LANGUE = /\b(LV ?1|LV ?2|Anglais|Français|Espagnol|Allemand|Chinois|Langue)/i;
const RELIGIEUX = /(A[iï]d|Eid|Mawlid|Mouloud|Moharram|H[ée]gire|Achoura|Fitr|Adha)/i;

/** Type d'une cellule de créneau : celui mémorisé par le solveur, sinon déduit du libellé. */
export function typeCellule(libelle: string, type?: string): TypeCellule {
  if (type === "evaluation" || type === "fixe" || type === "evenement" || type === "cours") return type;
  return EVALUATION.test(libelle.trim()) ? "evaluation" : "cours";
}

export const estLangue = (libelle: string) => LANGUE.test(libelle);

export function couleurFerie(nom: string) {
  return RELIGIEUX.test(nom) ? COULEURS.ferieReligieux : COULEURS.ferie;
}

export function couleurEvenement(nom: string) {
  return /rattrapage/i.test(nom) ? COULEURS.rattrapage : COULEURS.evenement;
}

/** Fond d'une cellule de créneau selon son type. */
export function fondCellule(type: TypeCellule, libelle = "") {
  if (type === "evaluation") return COULEURS.evaluation;
  if (type === "fixe") return COULEURS.fixe;
  if (type === "evenement") return couleurEvenement(libelle);
  return COULEURS.cours;
}

/** Couleur du texte : noir pour toutes les matières (langues comprises). */
export const texteCellule = (_libelle: string) => COULEURS.texte;

/** Libellé affiché : titre de la matière seul. Nettoie aussi les plannings calculés ou validés avant
 *  cette règle (« Informatique (Enseignement) », « … (fixé) », « EXAMEN Maths »). */
export function nettoyerLibelle(libelle: string): string {
  return (libelle || "")
    .replace(/\s*\((Enseignement|fixé|fixée|Cours)\)/gi, "")
    .replace(/^EXAMEN\s+/, "Exam ")
    .replace(/^QUIZ\s+/, "Quizz ")
    .replace(/^SOUTENANCE\s+/, "Sout. ")
    .replace(/^AUTRE\s+/, "Exam ")
    .trim();
}
