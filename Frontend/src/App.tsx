import { useEffect, useMemo, useRef, useState, type ReactNode, type FormEvent } from "react";
import { API_URL, authPost } from "./api";
import ExcelJS from "exceljs";
import { generateTrame, creneauEvenement, jourBloque } from "./utils/trameGenerator";
import { COULEURS, couleurEvenement, couleurFerie, fondCellule, nettoyerLibelle, texteCellule, typeCellule, type TypeCellule } from "./utils/couleurs";
import { SolveurPanel, buildSolverSemestre, appliquerSurTrame, modalitesDe } from "./SolveurPanel";
import { SolveurCpiPanel, appliquerGrilleCpi } from "./SolveurCpiPanel";
type AuthUser = {
  id: number;
  email: string;
  first_name: string;
  last_name: string;
};


type Screen = "login" | "register" | "dashboard" | "subjectManager" | "professorManager" | "calendar" | "import" | "fixed" | "professors" | "preview" | "forgot";
type AvailabilityMode = "weekly" | "biweekly" | "monthly" | "dates" | "period";
type DayPart = "morning" | "afternoon" | "both";
const dayPartLabels: Record<DayPart, string> = { morning: "Matin", afternoon: "Après-midi", both: "Journée complète" };
/** Créneau où le professeur est DISPONIBLE. « period » (période précise) = toute la journée, sans plage. */
type ProfessorAvailability = {
  id: number; serverId?: number; mode: AvailabilityMode; anchor?: string; monthWeek?: number;
  weekday?: string; period?: DayPart; date?: string; start?: string; end?: string;
  /** Préférence : regrouper les séances successivement, dans la demi-journée choisie. */
  successif?: boolean; successif_plage?: DayPart;
  /** Préférence : séances plutôt le matin ou plutôt l'après-midi (vide = indifférent). */
  preference_plage?: "" | "morning" | "afternoon";
};
/** Disponibilités d'UN professeur pour le semestre en cours (aucune ligne = disponible à tout moment). */
type ProfessorRecord = { id: number; name: string; availabilities: ProfessorAvailability[] };

type ChatMessage = { from: "assistant" | "user"; text: string };

type HalfDay = "morning" | "afternoon" | "both";
const halfDayLabels: Record<HalfDay, string> = { morning: "1ère demi-journée", afternoon: "2ème demi-journée", both: "Les deux demi-journées" };
type FixedEvent = { id: number; name: string; start: string; end: string; halfDay: HalfDay };
type FixedEvaluationType = "soutenance" | "quiz" | "ds" | "examen";
const fixedEvaluationLabels: Record<FixedEvaluationType, string> = { soutenance: "Soutenance", quiz: "Quiz", ds: "DS", examen: "Examen" };
/** Programmation fixe : contrainte dure. « course » = séances de cours déjà programmées (retirées du volume
 *  restant), « evaluation » = évaluation à date fixe (n'enlève aucun cours). slots = créneaux 1 à 4. */
type FixedTeaching = {
  id: number;
  subjectId: number;
  subjectName: string;
  kind?: "course" | "evaluation";
  evaluationType?: FixedEvaluationType;
  /** Partie de la matière pour un cours fixe (« Cours », « TD groupe »…), lue dans le détail du volume. */
  modality?: string;
  modalityId?: string;
  mode: "date" | "day" | "period" | "biweekly" | "monthly";
  date?: string;
  anchor?: string;
  monthWeek?: number;
  day: string;
  start: string;
  end: string;
  slots?: number[];
};
const slotChoices: { value: string; label: string; slots: number[] }[] = [
  { value: "morning", label: "Matin (créneaux 1 et 2)", slots: [1, 2] },
  { value: "afternoon", label: "Après-midi (créneaux 3 et 4)", slots: [3, 4] },
  { value: "both", label: "Journée complète (créneaux 1 à 4)", slots: [1, 2, 3, 4] },
  { value: "c1", label: "Créneau 1", slots: [1] },
  { value: "c2", label: "Créneau 2", slots: [2] },
  { value: "c3", label: "Créneau 3", slots: [3] },
  { value: "c4", label: "Créneau 4", slots: [4] },
];
const slotsLabel = (slots?: number[]) => {
  const key = (slots && slots.length ? slots : [1, 2, 3, 4]).join(",");
  return slotChoices.find(choice => choice.slots.join(",") === key)?.label.replace(/ \(.*\)$/, "") ?? `Créneaux ${key}`;
};
const fixedTeachingLabel = (t: FixedTeaching) =>
  t.kind === "evaluation" ? `${fixedEvaluationLabels[t.evaluationType || "ds"]} ${t.subjectName}`
    : t.modality ? `${t.subjectName} — ${t.modality}` : t.subjectName;
/** Parties d'une matière (Cours, TD groupe…) d'après « Détail du volume » ; une seule partie si non renseigné. */
const subjectParts = (s: Subject) => modalitesDe(s).map(m => ({ id: m.id, name: m.nom, volume: m.volume_dj }));

/**
 * Dates couvertes par une programmation fixe (lundi à vendredi, hors vacances, fériés et événements
 * qui bloquent les créneaux concernés). Même règle que solver/adapter.py, utilisée par l'aperçu,
 * l'export Excel et le calcul du volume restant à programmer.
 */
function fixedTeachingOccurrences(
  teaching: FixedTeaching,
  planning: { start: string; end: string; vacations: { start: string; end: string }[]; events: FixedEvent[] },
  holidays: { date: string }[] = [],
) {
  const weekdayIndex: Record<string, number> = { dimanche: 0, lundi: 1, mardi: 2, mercredi: 3, jeudi: 4, vendredi: 5, samedi: 6 };
  const slots = teaching.slots && teaching.slots.length ? teaching.slots : [1, 2, 3, 4];
  const holidaySet = new Set(holidays.map(h => h.date));
  const result: { date: string; slots: number[] }[] = [];
  if (!planning.start || !planning.end) return result;
  for (let cursor = new Date(`${planning.start}T12:00:00`); dateKey(cursor) <= planning.end; cursor.setDate(cursor.getDate() + 1)) {
    const key = dateKey(cursor);
    const weekday = cursor.getDay();
    if (weekday === 0 || weekday === 6) continue;
    let matches = false;
    if (teaching.mode === "date") matches = teaching.date === key;
    else if (teaching.mode === "period") matches = !!teaching.start && !!teaching.end && key >= teaching.start && key <= teaching.end;
    else if (weekdayIndex[String(teaching.day || "").toLocaleLowerCase("fr-FR")] === weekday) {
      if (teaching.mode === "biweekly") {
        if (teaching.anchor && key >= teaching.anchor) {
          const weeks = Math.round((cursor.getTime() - new Date(`${teaching.anchor}T12:00:00`).getTime()) / 604800000);
          matches = weeks % 2 === 0;
        }
      } else if (teaching.mode === "monthly") {
        matches = Math.floor((cursor.getDate() - 1) / 7) + 1 === (teaching.monthWeek || 1);
      } else matches = true;
    }
    if (!matches) continue;
    if (holidaySet.has(key) || planning.vacations.some(v => v.start && v.end && key >= v.start && key <= v.end)) continue;
    const blocked = planning.events.some(e => e.start && e.end && key >= e.start && key <= e.end && slots.some(slot =>
      e.halfDay === "both" || (e.halfDay === "morning" ? slot <= 2 : slot >= 3)));
    if (blocked) continue;
    result.push({ date: key, slots });
  }
  return result;
}

/** Règle EMINES : un cours fixé récurrent (ou une période) qui tombe un jour férié est réputé enseigné.
 *  Renvoie ces occurrences (comptées dans le volume, mais aucune séance n'est placée). */
function holidayCredits(teaching: FixedTeaching, planning: PlanningState, holidays: { date: string }[]) {
  if (teaching.kind !== "course" || teaching.mode === "date") return [];
  const holidaySet = new Set(holidays.map(h => h.date));
  return fixedTeachingOccurrences(teaching, planning, []).filter(o => holidaySet.has(o.date));
}

/** Volume (DJ) que le solveur doit encore placer. Règle EMINES : un enseignement fixé à l'étape 3 se
 *  comporte comme un événement fixe ; il n'est placé qu'aux dates indiquées, quel que soit son volume.
 *  Si seule une partie (Cours, TD…) est fixée, les autres parties restent à programmer. */
const remainingToPlace = (subject: Subject, planning: PlanningState, _holidays: { date: string }[] = []) => {
  const courses = planning.fixedTeachings.filter(t => t.subjectId === subject.id && t.kind === "course");
  if (!courses.length) return subject.volume || 0;
  const parts = subjectParts(subject);
  if (parts.length <= 1 || courses.some(t => !t.modalityId)) return 0;
  const fixedParts = new Set(courses.map(t => t.modalityId));
  return parts.filter(part => !fixedParts.has(part.id)).reduce((sum, part) => sum + part.volume, 0);
};

type PlanningState = {
  cycle: "CPI" | "CI" | "";
  semester: string;
  start: string;
  end: string;
  vacations: { start: string; end: string }[];
  events: FixedEvent[];
  fixedTeachings: FixedTeaching[];
};

const initialPlanning: PlanningState = {
  cycle: "",
  semester: "",
  start: "",
  end: "",
  vacations: [],
  events: [],
  fixedTeachings: [],
};

type EvaluationType = "DS" | "Examen" | "Soutenance" | "Quiz";

type Subject = {
  id: number;
  name: string;
  /** Professeur responsable (« Matières affectées ») : un seul par matière. */
  professorId?: number | null;
  volume: number;
  examVolume?: number;
  coefficient: number;
  modality: string;
  group: string;
  code?: string;
  volumeDetails?: string;
  credits?: number;
  evaluation?: string;
  taughtInGroups?: boolean;
  groupsSimultaneous?: boolean;
  notes?: string;
  persisted?: boolean;
};

type Teacher = {
  id: number;
  firstName: string;
  lastName: string;
  /** Matières affectées (identifiants du catalogue). */
  subjectIds: number[];
  /** Matières enseignées déclarées (texte libre, lecture seule). */
  taughtSubjects?: string;
  persisted?: boolean;
};

// Catalogue initial : les matières CPI sont séparées par année (S1-S2 et S3-S4), voir cpiParAnnee().
// Le sport est exclu. Les blocs électifs restent regroupés comme demandé.


/** Groupe de catalogue d'un semestre CPI : S1-S2 (1re année) ou S3-S4 (2e année). */
const cpiYearGroup = (semesterNumber: number) => (semesterNumber <= 2 ? "S1-S2" : "S3-S4");
const LEGACY_CPI_GROUPS = ["S1-S4", "Classes préparatoires (S1 à S4)"];

/** Duplique les matières CPI de base en « nom S1-S2 » et « nom S3-S4 » (ids 1xx et 3xx). */
function cpiParAnnee(base: Subject[]): Subject[] {
  return (["S1-S2", "S3-S4"] as const).flatMap((group, k) =>
    base.map(subject => ({ ...subject, id: subject.id + 200 * k, name: `${subject.name} ${group}`, group })));
}

const initialSubjects: Subject[] = [
  ...cpiParAnnee([
  {
    id: 101, code: "M111", name: "Physique Théorique",
    volume: 14.5, examVolume: 4, credits: 5, coefficient: 5,
    modality: "Cours", group: "CPI",
  },
  {
    id: 109, code: "M111", name: "Physique TD",
    volume: 16.5, examVolume: 0, credits: 0, coefficient: 0,
    modality: "TD", group: "CPI",
  },
  {
    id: 102, code: "M112", name: "Physique Expérimentale",
    volume: 16, examVolume: 0, credits: 4, coefficient: 4,
    modality: "Projet groupe / Cours",
    volumeDetails: "Projet groupe : 15 DJ ; Cours : 1 DJ",
    group: "CPI",
  },
  {
    id: 103, code: "M113", name: "Maths Cours",
    volume: 26, examVolume: 4, credits: 7, coefficient: 7,
    modality: "Cours", group: "CPI",
  },
  {
    id: 110, code: "M113", name: "Maths TD",
    volume: 10.5, examVolume: 0, credits: 0, coefficient: 0,
    modality: "TD", group: "CPI",
  },
  {
    id: 104, code: "M114", name: "Informatique",
    volume: 7.5, examVolume: 1.5, credits: 2, coefficient: 2,
    modality: "Cours-TP",
    group: "CPI",
  },
  {
    id: 105, code: "M115", name: "Projet d'Ingénierie",
    volume: 30, examVolume: 0, credits: 6, coefficient: 6,
    modality: "Cours-TP / Soutenance",
    group: "CPI",
  },
  {
    id: 106, code: "M116", name: "Français",
    volume: 16.5, examVolume: 0, credits: 3, coefficient: 3,
    modality: "Cours / Examen",
    group: "CPI",
  },
  {
    id: 107, code: "M116", name: "Anglais",
    volume: 16.5, examVolume: 0, credits: 3, coefficient: 3,
    modality: "Cours / Examen",
    group: "CPI",
  },
  {
    id: 108, code: "M117", name: "Développement Personnel",
    volume: 0, examVolume: 0, credits: 1, coefficient: 1,
    modality: "Sport / Développement",
    group: "CPI",
  },

  ]),

  // ==================== S5 ====================
  {
    id: 501, code: "M51", name: "Mécanique",
    volume: 10, examVolume: 1, credits: 3, coefficient: 4,
    modality: "Cours / Examen", group: "S5",
  },
  {
    id: 502, code: "M51", name: "Stage Géologie",
    volume: 12, examVolume: 0, credits: 2, coefficient: 2,
    modality: "Analyse terrain", group: "S5",
  },
  {
    id: 503, code: "M52", name: "Maths I - Calcul Intégral Cours",
    volume: 10, examVolume: 4, credits: 3, coefficient: 4,
    modality: "Cours", group: "S5",
  },
  {
    id: 513, code: "M52", name: "Maths I - Calcul Intégral TD",
    volume: 2, examVolume: 0, credits: 0, coefficient: 0,
    modality: "TD", group: "S5",
  },
  {
    id: 504, code: "M52", name: "Biomedical Engineering",
    volume: 10, examVolume: 3, credits: 2, coefficient: 3,
    modality: "Cours / Examens et soutenance", group: "S5",
  },
  {
    id: 505, code: "M53", name: "Informatique",
    volume: 8, examVolume: 1, credits: 2, coefficient: 2,
    modality: "Cours / Examen", group: "S5",
  },
  {
    id: 506, code: "M53", name: "Projet Informatique",
    volume: 12, examVolume: 4, credits: 3, coefficient: 3,
    modality: "Projet / Soutenance", group: "S5",
  },
  {
    id: 507, code: "M54", name: "AE",
    volume: 10, examVolume: 4, credits: 4, coefficient: 0,
    modality: "Conférences et Projet / Soutenances", group: "S5",
  },
  {
    id: 508, code: "M55", name: "Module IMI 1",
    volume: 34, examVolume: 0, credits: 5, coefficient: 0,
    modality: "Cours, conférences, visites, mini-projets", group: "S5",
  },
  {
    id: 509, code: "M56", name: "LV1 Anglais",
    volume: 10, examVolume: 2, credits: 1.5, coefficient: 2,
    modality: "Cours / Test et Examen", group: "S5",
  },
  {
    id: 510, code: "M56", name: "LV2 Mandarin/Espagnol",
    volume: 10, examVolume: 1, credits: 1.5, coefficient: 1,
    modality: "Cours / Examen", group: "S5",
  },
  {
    id: 511, code: "M57", name: "Méthodes de travail",
    volume: 0, examVolume: 0, credits: 3, coefficient: 0,
    modality: "Méthodes de travail", group: "S5",
  },
  {
    id: 512, code: "M57", name: "Sport",
    volume: 0, examVolume: 0, credits: 0, coefficient: 1,
    modality: "Sport", group: "S5",
  },

  // ==================== S6 ====================
  {
    id: 601, code: "M61", name: "Chimie Industrielle",
    volume: 10, examVolume: 1, credits: 3, coefficient: 3,
    modality: "Cours-TD / Examen", group: "S6",
  },
  {
    id: 602, code: "M61", name: "Thermodynamique Industrielle",
    volume: 10, examVolume: 1, credits: 3, coefficient: 3,
    modality: "Cours-TD / Examen", group: "S6",
  },
  {
    id: 603, code: "M62", name: "Maths II Calcul Différentiel",
    volume: 10, examVolume: 1, credits: 3, coefficient: 3,
    modality: "Cours-TD / Examen", group: "S6",
  },
  {
    id: 604, code: "M62", name: "R.O. I Optimisation",
    volume: 10, examVolume: 2, credits: 3, coefficient: 3,
    modality: "Cours / Examens", group: "S6",
  },
  {
    id: 605, code: "M63", name: "Principes d'Économie Cours",
    volume: 6, examVolume: 1, credits: 3, coefficient: 1,
    modality: "Cours", group: "S6",
  },
  {
    id: 614, code: "M63", name: "Principes d'Économie TD",
    volume: 6, examVolume: 0, credits: 0, coefficient: 0,
    modality: "TD", group: "S6",
  },
  {
    id: 606, code: "M63", name: "Controverses / Épistémologie",
    volume: 19, examVolume: 0, credits: 5, coefficient: 5,
    modality: "Projet / Cours / Forum",
    volumeDetails: "Projet : 11 DJ ; Cours : 6 DJ ; Forum : 2 DJ",
    group: "S6",
  },
  {
    id: 607, code: "M64", name: "AE",
    volume: 19, examVolume: 0, credits: 2, coefficient: 3,
    modality: "Projet / Soutenance et Forum",
    volumeDetails: "Projet : 13 DJ ; Soutenance et Forum : 6 DJ",
    group: "S6",
  },
  {
    id: 608, code: "M64", name: "Entrepreneuriat",
    volume: 4, examVolume: 0, credits: 1, coefficient: 2,
    modality: "Ateliers", group: "S6",
  },
  {
    id: 609, code: "M55", name: "Module IMI (suite)",
    volume: 14, examVolume: 0, credits: 3, coefficient: 9,
    modality: "Préparation / Restitution",
    volumeDetails: "Préparation : 12 DJ ; Restitution : 2 DJ",
    group: "S6",
  },
  {
    id: 610, code: "M56", name: "LV1 Anglais",
    volume: 8, examVolume: 2, credits: 2, coefficient: 2,
    modality: "Cours / Test et Examen", group: "S6",
  },
  {
    id: 611, code: "M56", name: "LV2 Mandarin/Espagnol",
    volume: 9, examVolume: 1, credits: 1, coefficient: 1,
    modality: "Cours / Examen", group: "S6",
  },
  {
    id: 612, code: "M56", name: "Sport",
    volume: 0, examVolume: 0, credits: 1, coefficient: 1,
    modality: "Sport", group: "S6",
  },
  {
    id: 613, code: "M65", name: "Stage Ouvrier",
    volume: 0, examVolume: 0, credits: 1, coefficient: 0,
    modality: "Stage : 1 mois", group: "S6",
  },

  // ==================== S7 ====================
  {
    id: 701, code: "M71", name: "Probabilités Cours",
    volume: 10, examVolume: 2, credits: 3, coefficient: 3,
    modality: "Cours", group: "S7",
  },
  {
    id: 716, code: "M71", name: "Probabilités TD",
    volume: 2, examVolume: 0, credits: 0, coefficient: 0,
    modality: "TD", group: "S7",
  },
  {
    id: 702, code: "M71", name: "R.O. II Analytics Edge",
    volume: 10, examVolume: 1, credits: 2, coefficient: 3,
    modality: "Cours / Examen", group: "S7",
  },
  {
    id: 704, code: "M72", name: "Évaluation économique de projets",
    volume: 6, examVolume: 1, credits: 2, coefficient: 2,
    modality: "Cours-TD / Examen", group: "S7",
  },
  {
    id: 705, code: "M73", name: "Robotique 1",
    volume: 15.5, examVolume: 2, credits: 5, coefficient: 0,
    modality: "Soutenances", group: "S7",
  },
  {
    id: 706, code: "M74", name: "Évaluation des coûts",
    volume: 12, examVolume: 1, credits: 3, coefficient: 3,
    modality: "Cours-TD / Examen", group: "S7",
  },
  {
    id: 707, code: "M74", name: "Problèmes économiques Cours",
    volume: 6, examVolume: 1, credits: 1, coefficient: 1,
    modality: "Cours", group: "S7",
  },
  {
    id: 717, code: "M74", name: "Problèmes économiques TD",
    volume: 6, examVolume: 0, credits: 0, coefficient: 0,
    modality: "TD", group: "S7",
  },
  {
    id: 708, code: "M75", name: "Bloc électif 1A",
    volume: 10, examVolume: 1, credits: 2.5, coefficient: 3,
    modality: "Modélisation Physique / Conduite de projets / Cryptographie / Méthodes numériques pour la mécanique des structures",
    group: "S7",
  },
  {
    id: 709, code: "M75", name: "Bloc électif 2A",
    volume: 12, examVolume: 1, credits: 2.5, coefficient: 0,
    modality: "AE Suite / Renforcement Français",
    group: "S7",
  },
  {
    id: 710, code: "M75", name: "Bloc électif 3A",
    volume: 10, examVolume: 1, credits: 2.5, coefficient: 3,
    modality: "Cosmologie / Martingales / Mathématiques en langage LEAN / Sûreté de fonctionnement / Informatique Quantique / Comprendre la Ville Africaine",
    group: "S7",
  },
  {
    id: 711, code: "M76", name: "LV1 Anglais",
    volume: 10, examVolume: 2, credits: 1.5, coefficient: 2,
    modality: "Cours / Test et Examen", group: "S7",
  },
  {
    id: 712, code: "M76", name: "LV2 Mandarin/Espagnol",
    volume: 10, examVolume: 1, credits: 1.5, coefficient: 1,
    modality: "Cours / Examen", group: "S7",
  },
  {
    id: 713, code: "M77", name: "Arts et Culture Scientifique",
    volume: 0, examVolume: 0, credits: 3, coefficient: 0,
    modality: "Arts et Culture Scientifique", group: "S7",
  },
  {
    id: 714, code: "M77", name: "Sport",
    volume: 0, examVolume: 0, credits: 0, coefficient: 1,
    modality: "Sport", group: "S7",
  },
  {
    id: 715, code: "M81", name: "VBA",
    volume: 8, examVolume: 2, credits: 2, coefficient: 2,
    modality: "Cours-TD / Examen", group: "S7",
  },

  // ==================== S8 ====================
  {
    id: 816, code: "M72", name: "SPL",
    volume: 8, examVolume: 1, credits: 3, coefficient: 3,
    modality: "Cours / Conférences / Visites / Examen", group: "S8",
  },
  {
    id: 801, code: "M81", name: "Automatique",
    volume: 12, examVolume: 1, credits: 3, coefficient: 3,
    modality: "Cours-TD / Examen", group: "S8",
  },
  {
    id: 803, code: "M82", name: "Statistiques",
    volume: 20, examVolume: 0, credits: 4, coefficient: 4,
    modality: "Cours-TD / Projet et Soutenance",
    volumeDetails: "Cours-TD : 8 DJ ; Projet et Soutenance : 12 DJ",
    group: "S8",
  },
  {
    id: 804, code: "M83", name: "Shadowing",
    volume: 12, examVolume: 0, credits: 1, coefficient: 1,
    modality: "Immersion / Restitution",
    volumeDetails: "Immersion : 10 DJ ; Restitution : 2 DJ",
    group: "S8",
  },
  {
    id: 806, code: "M83", name: "Ressources minérales pour transition énergétique",
    volume: 6, examVolume: 1, credits: 1, coefficient: 1,
    modality: "Cours-TD / Examen", group: "S8",
  },
  {
    id: 807, code: "M72-M73", name: "Robotique 2",
    volume: 14, examVolume: 0, credits: 3, coefficient: 8,
    modality: "Projet / Soutenances",
    volumeDetails: "Projet : 12 DJ ; Soutenances : 2 DJ",
    group: "S8",
  },
  {
    id: 808, code: "M85", name: "Bloc électif 1B",
    volume: 10, examVolume: 1, credits: 3, coefficient: 3,
    modality: "Nanotechnologies / EnR / Réseaux socionumériques",
    group: "S8",
  },
  {
    id: 809, code: "M85", name: "Bloc électif 2B",
    volume: 10, examVolume: 1, credits: 3, coefficient: 6,
    modality: "AE Suite / Soutenance", group: "S8",
  },
  {
    id: 810, code: "M85", name: "Bloc électif 3B",
    volume: 10, examVolume: 1, credits: 3, coefficient: 3,
    modality: "Sécurité Informatique / Management Hospitalier / Cosmologie / Architecture",
    group: "S8",
  },
  {
    id: 811, code: "M86", name: "LV1 Anglais & Oral Research",
    volume: 8, examVolume: 5, credits: 2, coefficient: 2,
    modality: "Cours / Test et Examen", group: "S8",
  },
  {
    id: 812, code: "M86", name: "LV2 Mandarin/Espagnol",
    volume: 10, examVolume: 1, credits: 1, coefficient: 1,
    modality: "Cours / Examen", group: "S8",
  },
  {
    id: 813, code: "M86", name: "Sport",
    volume: 0, examVolume: 0, credits: 1, coefficient: 1,
    modality: "Sport", group: "S8",
  },
  {
    id: 814, code: "M85", name: "Stage Recherche",
    volume: 0, examVolume: 0, credits: 9, coefficient: 0,
    modality: "Stage : 1 mois", group: "S8",
  },
];



// Volumes exprimés en demi-journées.
// Les quatre semestres CPI partagent le même catalogue.


function isCpiSemester(semester: string) {
  const match = semester.match(/\d+/);
  const number = match ? Number(match[0]) : 0;
  return number >= 1 && number <= 4;
}

function subjectsForSemester(
  semester: string,
  catalog: Subject[]
) {
  const n = Number(semester.replace("Semestre ", "").replace("S", ""));

  if (n < 1 || n > 8) return [];

  return catalog.filter((subject) => {
    if (n <= 4) {
      // Matières CPI de l'année concernée ; l'ancien groupe S1-S4 reste lu tant que la migration 0010 n'est pas faite.
      return subject.group === cpiYearGroup(n) || LEGACY_CPI_GROUPS.includes(subject.group);
    }

    return (
      subject.group === `S${n}` ||
      subject.group.endsWith(`— S${n}`)
    );
  });
}

const weekdays = ["Dimanche", "Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi"];
const weekdayOf = (date: string) => weekdays[new Date(`${date}T12:00:00`).getDay()];
const monthWeekLabel = (n: number) => n === 1 ? "1er" : `${n}e`;

const navItems: { id: Screen; label: string; short: string }[] = [
  { id: "calendar", label: "Dates et calendrier", short: "01" },
  { id: "import", label: "Sélection des matières", short: "02" },
  { id: "fixed", label: "Programmation fixe", short: "03" },
  { id: "professors", label: "Disponibilité des profs", short: "04" },
  { id: "preview", label: "Génération et aperçu", short: "05" },
];

/**
 * Solveur déterministe du CPI.
 * Il construit le calendrier à partir des règles fixes, sans étape de
 * disponibilité des professeurs (réservée au cycle ingénieur).
 */
function solveCpiPlanning(
  planning: PlanningState,
  holidays: { date: string; name: string }[]
) {
  const calendar = generateTrame({ ...planning, holidays });
  const labelsByDate = new Map<string, string[]>();
  for (const teaching of planning.fixedTeachings || []) {
    for (const occurrence of fixedTeachingOccurrences(teaching, planning, holidays)) {
      labelsByDate.set(occurrence.date, [...(labelsByDate.get(occurrence.date) || []), fixedTeachingLabel(teaching)]);
    }
  }

  const days = (calendar.days || []).map((day: any) => {
    // Les vacances, jours fériés et événements restent prioritaires.
    if (["vacation", "holiday", "event"].includes(day.type)) {
      return { ...day, cpiSubjects: [] as string[] };
    }
    return { ...day, cpiSubjects: [...new Set(labelsByDate.get(day.date) || [])] };
  });

  return { ...calendar, days, generationMode: "CPI_RULES" };
}

function Icon({ children, size = 18 }: { children: ReactNode; size?: number }) {
  return <span className="icon" style={{ width: size, height: size }}>{children}</span>;
}

function ArrowIcon() {
  return <Icon><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"><path d="m9 18 6-6-6-6" /></svg></Icon>;
}

function LockIcon() {
  return <Icon size={13}><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><rect x="5" y="10" width="14" height="10" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/></svg></Icon>;
}

async function apiJson<T = any>(endpoint: string, method = "GET", data?: unknown): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const unsafe = !["GET", "HEAD", "OPTIONS", "TRACE"].includes(method.toUpperCase());
  if (unsafe) {
    let token = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/)?.[1];
    if (!token) {
      await fetch(`${API_URL}/csrf/`, { credentials: "include" });
      token = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/)?.[1];
    }
    if (token) headers["X-CSRFToken"] = decodeURIComponent(token);
  }
  const [path, query] = endpoint.split("?");
  const response = await fetch(`${API_URL}/${path.replace(/^\/+|\/+$/g, "")}/${query ? `?${query}` : ""}`, {
    method, credentials: "include", headers,
    body: data === undefined ? undefined : JSON.stringify(data),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    // Erreurs de validation DRF : {"champ": ["message"]} ou ["message"]
    const flat = (v: any): string => Array.isArray(v) ? v.map(flat).join(" ") : (v && typeof v === "object" ? Object.values(v).map(flat).join(" ") : String(v ?? ""));
    throw new Error(result.error || result.detail || result.message || flat(result).trim() || `Erreur API (${response.status})`);
  }
  return result as T;
}

function unwrapList<T>(value: any): T[] {
  if (Array.isArray(value)) return value;
  if (Array.isArray(value?.results)) return value.results;
  return [];
}

function mapApiSubject(raw: any): Subject {
  const group = String(raw.groupe ?? raw.group ?? "S1");
  const remark = String(raw.remarque ?? raw.notes ?? "");

  const evaluation =
    remark.match(/Évaluation\s*:\s*([^|]+)/i)?.[1]?.trim() ||
    String(raw.evaluation ?? "");

  const taughtInGroups =
    /Enseignement en sous-groupes/i.test(remark) ||
    Boolean(raw.enseignements_groupes ?? raw.taughtInGroups ?? false);

  const notes = remark
    .replace(/Évaluation\s*:\s*[^|]+\s*\|?/i, "")
    .replace(/Enseignement en (?:sous-groupes|classe entière)\s*\|?/gi, "")
    .replace(/Groupes (?:non )?simultanés\s*\|?/gi, "")
    .replace(/^\s*\|\s*|\s*\|\s*$/g, "")
    .trim();

  return {
    id: Number(raw.id),
    name: String(raw.nom ?? raw.name ?? "Matière"),
    code: String(raw.code ?? ""),
    volume: Number(raw.volume ?? 0),
    examVolume: Number(raw.volume_examen ?? raw.exam_volume ?? 0),
    volumeDetails: String(raw.volume_details ?? ""),
    credits: Number(raw.credits ?? 0),
    coefficient: Number(raw.coefficient ?? 0),
    modality: String(raw.modalite ?? raw.modality ?? "Cours"),
    group,
    evaluation,
    taughtInGroups,
    groupsSimultaneous: /Groupes simultanés/i.test(remark),
    notes,
    professorId: raw.professeur === null || raw.professeur === undefined ? null : Number(raw.professeur),
    persisted: true,
  };
}

function mapApiTeacher(raw: any): Teacher {
  return {
    id: Number(raw.id),
    firstName: String(raw.prenom ?? raw.first_name ?? ""),
    lastName: String(raw.nom ?? raw.last_name ?? ""),
    subjectIds: Array.isArray(raw.matieres_affectees) ? raw.matieres_affectees.map(Number) : [],
    taughtSubjects: String(raw.specialite ?? ""),
    persisted: true,
  };
}

const teacherName = (t?: Teacher) => (t ? `${t.firstName} ${t.lastName}`.trim() : "");
/** Libellé d'une matière du catalogue (le nom seul est ambigu : « Informatique » existe en S1-S4 et en S5). */
const subjectLabel = (s: Subject) => `${s.name}${s.group && !s.name.endsWith(s.group) ? ` · ${s.group}` : ""}`;

/* Disponibilités : correspondance interface <-> API (/api/disponibilites-enseignants/) */
const apiModes: Record<AvailabilityMode, string> = { weekly: "weekly", biweekly: "biweekly", monthly: "monthly", dates: "dates", period: "periode" };
function availabilityToApi(a: ProfessorAvailability, professorId: number, semester: string) {
  return {
    professeur: professorId, semestre: semester, mode: apiModes[a.mode], jour: a.weekday || "",
    plage: a.mode === "period" ? "both" : (a.period || "both"), date: a.mode === "dates" ? a.date : null,
    date_debut: a.mode === "period" ? a.start : null, date_fin: a.mode === "period" ? a.end : null,
    ancre: a.mode === "biweekly" ? a.anchor : null, occurrence_mois: a.mode === "monthly" ? (a.monthWeek || 1) : null,
    successif: !!a.successif, successif_plage: a.successif_plage || "both",
    preference_plage: a.preference_plage || "",
  };
}
function availabilityFromApi(raw: any): ProfessorAvailability {
  const mode = (Object.entries(apiModes).find(([, v]) => v === raw.mode)?.[0] || "weekly") as AvailabilityMode;
  return {
    id: Number(raw.id), serverId: Number(raw.id), mode, weekday: raw.jour || undefined,
    period: (raw.plage || "both") as DayPart, date: raw.date || undefined, start: raw.date_debut || undefined,
    end: raw.date_fin || undefined, anchor: raw.ancre || undefined, monthWeek: raw.occurrence_mois || undefined,
    successif: !!raw.successif, successif_plage: (raw.successif_plage || "both") as DayPart,
    preference_plage: (raw.preference_plage || "") as "" | "morning" | "afternoon",
  };
}
const sameAvailability = (a: ProfessorAvailability, b: ProfessorAvailability) =>
  a.mode === b.mode && (a.weekday || "") === (b.weekday || "") && (a.mode === "period" || (a.period || "both") === (b.period || "both")) &&
  (a.date || "") === (b.date || "") && (a.start || "") === (b.start || "") && (a.end || "") === (b.end || "") &&
  (a.anchor || "") === (b.anchor || "") && (a.monthWeek || 0) === (b.monthWeek || 0);
function availabilityLabel(a: ProfessorAvailability) {
  const base = availabilityBaseLabel(a);
  const prio = ["period", "dates", "monthly"].includes(a.mode) ? " · prioritaire" : "";
  const succ = a.successif ? ` · préférence : séances successives (${dayPartLabels[a.successif_plage || "both"].toLowerCase()})` : "";
  const pref = a.preference_plage ? ` · préférence : séances ${a.preference_plage === "morning" ? "le matin" : "l'après-midi"}` : "";
  return base + prio + pref + succ;
}
function availabilityBaseLabel(a: ProfessorAvailability) {
  const part = dayPartLabels[a.period || "both"].toLowerCase();
  if (a.mode === "period") return `Du ${a.start} au ${a.end} · toute la journée`;
  if (a.mode === "dates") return `Le ${a.date} · ${part}`;
  if (a.mode === "biweekly") return `${a.weekday} toutes les 2 semaines (à partir du ${a.anchor}) · ${part}`;
  if (a.mode === "monthly") return `${monthWeekLabel(a.monthWeek ?? 1)} ${a.weekday} du mois · ${part}`;
  return `Chaque ${a.weekday} · ${part}`;
}

function App() {
  const [screen, setScreen] = useState<Screen>("login");
  const [planning, setPlanning] = useState(initialPlanning);
  const [validated, setValidated] = useState(false);
  const [catalog, setCatalog] = useState<Subject[]>(initialSubjects);
  const [teacherDirectory, setTeacherDirectory] = useState<Teacher[]>([]);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [catalogMessage, setCatalogMessage] = useState("");
  const [selectedSubjectIds, setSelectedSubjectIds] = useState<number[]>([]);
  const [professors, setProfessors] = useState<ProfessorRecord[]>([]);
  const [user, setUser] = useState<AuthUser | null>(null);
  const [authLoading, setAuthLoading] = useState(true);

  


useEffect(() => {
  if (!user) return;

  let active = true;

  const normalize = (value: string) =>
    value
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase()
      .trim()
      .replace(/\s+/g, " ");

  const groupKey = (group: string) => {
    const value = normalize(group);

    if (
      value.includes("s1-s4") ||
      value.includes("s1 a s4") ||
      value.includes("preparatoires") ||
      value === "cpi"
    ) {
      return "CPI";
    }

    return value;
  };

  const subjectKey = (subject: any) =>
    [
      groupKey(String(subject.group ?? subject.groupe ?? "")),
      normalize(String(subject.code ?? "")),
      normalize(String(subject.name ?? subject.nom ?? "")),
      normalize(String(subject.modality ?? subject.modalite ?? "")),
    ].join("|");

  async function synchronizeCatalog() {
    setCatalogLoading(true);
    setCatalogMessage("");

    try {
      const [subjectsResponse, teachersResponse] = await Promise.all([
        apiJson<any>("catalogue-matieres"),
        apiJson<any>("professeurs"),
      ]);

      const existingSubjects = unwrapList<any>(subjectsResponse);
      const teachersFromApi = unwrapList<any>(teachersResponse).map(mapApiTeacher);

      const existingKeys = new Set(existingSubjects.map(subjectKey));
      const synchronizedSubjects = existingSubjects.map(mapApiSubject);

      let addedCount = 0;

      // Base pas encore migrée (matières CPI « S1-S4") : ne rien recréer, la migration 0010 s'en charge.
      const legacyCpi = existingSubjects.some(item => LEGACY_CPI_GROUPS.includes(String(item.groupe ?? "")));

      // La base est la référence : le catalogue initial ne sert qu'à remplir une base vide. Sinon une
      // matière renommée, déplacée ou supprimée serait recréée à chaque chargement.
      for (const subject of existingSubjects.length ? [] : initialSubjects) {
        const key = subjectKey(subject);

        if (existingKeys.has(key)) continue;
        if (legacyCpi && (subject.group === "S1-S2" || subject.group === "S3-S4")) continue;

        const payload = {
          code: subject.code || "",
          nom: subject.name,
          volume: subject.volume,
          volume_examen: subject.examVolume ?? 0,
          volume_details: subject.volumeDetails || "",
          credits: subject.credits ?? 0,
          coefficient: subject.coefficient ?? 0,
          modalite: subject.modality,
          groupe: subject.group,
          remarque: subject.notes || "",
          actif: true,
        };

        const created = await apiJson<any>(
          "catalogue-matieres",
          "POST",
          payload
        );

        synchronizedSubjects.push(mapApiSubject(created));
        existingKeys.add(key);
        addedCount++;
      }

      if (!active) return;

      setCatalog(synchronizedSubjects);
      setTeacherDirectory(teachersFromApi);

      setCatalogMessage(
        addedCount > 0
          ? `${addedCount} matière(s) manquante(s) enregistrée(s) dans Django.`
          : "Toutes les matières du catalogue sont déjà enregistrées dans Django."
      );
    } catch (error) {
      if (!active) return;

      setCatalogMessage(
        `Synchronisation impossible : ${
          error instanceof Error ? error.message : "Erreur inconnue"
        }`
      );
    } finally {
      if (active) setCatalogLoading(false);
    }
  }

  synchronizeCatalog();

  return () => {
    active = false;
  };
}, [user]);




  // Disponibilités enregistrées du semestre CI (étape 4) : rechargées à chaque changement de semestre,
  // pour que le solveur les reçoive même si l'étape 4 n'est pas rouverte.
  useEffect(() => {
    if (!user || planning.cycle !== "CI" || !planning.semester) return;
    let active = true;
    const code = `S${(planning.semester.match(/\d+/) || [""])[0]}`;
    apiJson<any>(`disponibilites-enseignants?semestre=${code}`)
      .then(raw => {
        if (!active) return;
        const byProf = new Map<number, ProfessorAvailability[]>();
        unwrapList<any>(raw).forEach(row => byProf.set(Number(row.professeur), [...(byProf.get(Number(row.professeur)) || []), availabilityFromApi(row)]));
        setProfessors(teacherDirectory.filter(t => byProf.has(t.id)).map(t => ({ id: t.id, name: teacherName(t), availabilities: byProf.get(t.id) || [] })));
      })
      .catch(() => undefined);
    return () => { active = false; };
  }, [user, planning.cycle, planning.semester, teacherDirectory]);

  const availableSubjects = subjectsForSemester(planning.semester, catalog);
  const subjectList = availableSubjects.filter(s => selectedSubjectIds.includes(s.id));
  const updatePlanning = (next: PlanningState) => {
    if (next.semester !== planning.semester) {
      setSelectedSubjectIds(subjectsForSemester(next.semester, catalog).map(s => s.id));
      setProfessors([]);
      setValidated(false);
      next = { ...next, fixedTeachings: [] };
    }
    setPlanning(next);
  };
  const updateSelectedSubjects = (ids: number[]) => {
    setSelectedSubjectIds(ids);
    setPlanning(p => ({ ...p, fixedTeachings: p.fixedTeachings.filter(t => ids.includes(t.subjectId)) }));
    setValidated(false);
  };
  const addSubject = (name: string, modality: string) => {
    const id = Math.max(0, ...catalog.map(s => s.id)) + 1;
    setCatalog(c => [...c,{id,name,modality,volume: 0,examVolume: 0,coefficient: 0,group: planning.semester,},]);
    setSelectedSubjectIds(ids => [...ids, id]);
  };

  const [publicHolidays, setPublicHolidays] = useState<{ date: string; name: string }[]>([]);

  // Récupération automatique des jours fériés nationaux marocains.
  // Les fêtes religieuses peuvent être annoncées ou ajustées selon l'observation lunaire.
  useEffect(() => {
    if (!planning.start || !planning.end) {
      setPublicHolidays([]);
      return;
    }

    let cancelled = false;
    const years = Array.from(new Set([
      Number(planning.start.slice(0, 4)),
      Number(planning.end.slice(0, 4)),
    ]));

    const fixedMoroccanHolidays = years.flatMap(year => [
      { date: `${year}-01-01`, name: "Nouvel an" },
      { date: `${year}-01-11`, name: "Manifeste de l'indépendance" },
      { date: `${year}-01-14`, name: "Nouvel an amazigh" },
      { date: `${year}-05-01`, name: "Fête du Travail" },
      { date: `${year}-07-30`, name: "Fête du Trône" },
      { date: `${year}-08-14`, name: "Récupération de Oued Eddahab" },
      { date: `${year}-08-20`, name: "Révolution du Roi et du Peuple" },
      { date: `${year}-08-21`, name: "Fête de la Jeunesse" },
      { date: `${year}-11-06`, name: "Marche Verte" },
      { date: `${year}-10-31`, name: "Fête de l'Unité" },
      { date: `${year}-11-18`, name: "Fête de l'Indépendance" },
    ]);
    // Le service en ligne renvoie des noms anglais : ils sont traduits en français.
    const nomsFrancais: Record<string, string> = {
      "New Year's Day": "Nouvel an", "Proclamation of Independence": "Manifeste de l'indépendance",
      "Amazigh New Year": "Nouvel an amazigh", "Labour Day": "Fête du Travail", "Labor Day": "Fête du Travail",
      "Enthronement": "Fête du Trône", "Feast of the Throne": "Fête du Trône",
      "Zikra Oued Ed-Dahab": "Récupération de Oued Eddahab", "Oued Ed-Dahab Day": "Récupération de Oued Eddahab",
      "Revolution of the King and the People": "Révolution du Roi et du Peuple", "Youth Day": "Fête de la Jeunesse",
      "Unity Day": "Fête de l'Unité", "Green March": "Marche Verte", "Independence Day": "Fête de l'Indépendance",
      "Eid al-Fitr": "Aïd al-Fitr", "Eid al-Adha": "Aïd al-Adha", "Islamic New Year": "Nouvel an de l'Hégire (1er Moharram)",
      "Muharram": "Nouvel an de l'Hégire (1er Moharram)", "Prophet's Birthday": "Aïd al-Mawlid (Naissance du Prophète)",
      "Mawlid": "Aïd al-Mawlid (Naissance du Prophète)",
    };
    const enFrancais = (nom: string) => nomsFrancais[nom]
      || Object.entries(nomsFrancais).find(([en]) => nom.toLowerCase().includes(en.toLowerCase()))?.[1]
      || nom;

    // Les dates nationales fixes sont disponibles immédiatement, même hors ligne.
    setPublicHolidays(fixedMoroccanHolidays);

    async function loadHolidays() {
      try {
        const responses = await Promise.all(years.map(async year => {
          const response = await fetch(`https://nagerholidays.com/api/v4/Holidays/MA/${year}`);
          if (!response.ok) throw new Error("Calendrier des jours fériés indisponible");
          return await response.json();
        }));
        const apiHolidays = responses.flat().filter((item: any) =>
          item?.date && (item.nationalHoliday !== false) &&
          (!Array.isArray(item.holidayTypes) || item.holidayTypes.includes("Public"))
        ).map((item: any) => ({
          date: String(item.date),
          name: enFrancais(String(item.name || item.localName || "Jour férié")),
        }));
        // Les noms français de la liste nationale priment sur ceux du service en ligne.
        const combined = new Map<string, { date: string; name: string }>();
        [...apiHolidays, ...fixedMoroccanHolidays].forEach(item => combined.set(item.date, item));
        if (!cancelled) setPublicHolidays([...combined.values()]);
      } catch {
        if (!cancelled) setPublicHolidays(fixedMoroccanHolidays);
      }
    }

    loadHolidays();
    return () => { cancelled = true; };
  }, [planning.start, planning.end]);

  const [trame, setTrame] = useState<any>(null);
  // Plannings validés, enregistrés en base (table planning_planningvalide).
  const [savedPlannings, setSavedPlannings] = useState<SavedPlanning[]>([]);

  const loadSavedPlannings = async () => {
    try {
      setSavedPlannings(unwrapList<SavedPlanning>(await apiJson("plannings-valides")));
    } catch {
      setSavedPlannings([]);
    }
  };

  useEffect(() => {
    if (user) loadSavedPlannings();
    else setSavedPlannings([]);
  }, [user]);

  const validatePlanning = async () => {
    try {
      await apiJson("plannings-valides", "POST", {
        cycle: planning.cycle,
        semestre: planning.semester,
        debut: planning.start,
        fin: planning.end,
        contenu: { planning, trame, selectedSubjectIds, professors },
      });
      await loadSavedPlannings();
      setValidated(true);
      setScreen("dashboard");
    } catch (error) {
      alert(error instanceof Error ? `Le planning n'a pas pu être enregistré : ${error.message}` : "Le planning n'a pas pu être enregistré.");
    }
  };

  const openSavedPlanning = (item: SavedPlanning) => {
    const contenu = item.contenu || {};
    setPlanning({ ...initialPlanning, ...(contenu.planning || {}) });
    setTrame(contenu.trame || null);
    setSelectedSubjectIds(contenu.selectedSubjectIds || []);
    setProfessors(contenu.professors || []);
    setValidated(true);
    setScreen("preview");
  };

  const deleteSavedPlanning = async (item: SavedPlanning) => {
    if (!window.confirm(`Supprimer le planning validé ${item.cycle} · ${item.semestre} ?`)) return;
    try {
      await apiJson(`plannings-valides/${item.id}`, "DELETE");
    } catch (error) {
      // Une suppression réussie renvoie 204 sans contenu : seule une vraie erreur est signalée.
      if (!(error instanceof Error && /JSON/i.test(error.message))) {
        alert(error instanceof Error ? error.message : "Suppression impossible.");
      }
    }
    await loadSavedPlannings();
  };

  // Parcours CI inchangé : génération de la trame après saisie des disponibilités professeurs.
  const handleGenerateTrame = () => {
    try {
      const result = generateTrame({ ...planning, holidays: publicHolidays });
      setTrame(result);
      setScreen("preview");
    } catch (error) {
      alert(error instanceof Error ? error.message : "Erreur de génération");
    }
  };

  // Parcours CPI séparé : solveur déterministe fondé sur les règles fixes.
  const handleGenerateCpiPlanning = () => {
    if (planning.cycle !== "CPI") {
      alert("Cette génération est réservée au cycle préparatoire intégré.");
      return;
    }
    if (!planning.semester || !planning.start || !planning.end || planning.start > planning.end) {
      alert("Vérifiez le semestre et les dates du planning CPI.");
      return;
    }
    if (!subjectList.length) {
      alert("Sélectionnez au moins une matière avant de générer le planning CPI.");
      return;
    }
    if (planning.vacations.some(period => !period.start || !period.end || period.start > period.end)) {
      alert("Vérifiez les dates de début et de fin des vacances.");
      return;
    }
    if (planning.events.some(event => !event.name.trim() || !event.start || !event.end || event.start > event.end)) {
      alert("Vérifiez les dates et le nom des événements.");
      return;
    }

    try {
      // Le CPI n'utilise pas la programmation fixe : seuls vacances et événements comptent.
      const result = solveCpiPlanning({ ...planning, fixedTeachings: [] }, publicHolidays);
      setProfessors([]);
      setTrame(result);
      setScreen("preview");
    } catch (error) {
      alert(error instanceof Error ? error.message : "Erreur lors de la génération du planning CPI.");
    }
  };

    // Lien reçu par e-mail : /reset-password/<uid>/<token>
  const [resetParams, setResetParams] = useState<{ uid: string; token: string } | null>(() => {
    const parts = window.location.pathname.split("/");
    return parts[1] === "reset-password" && parts[2] && parts[3]
      ? { uid: parts[2], token: parts[3] }
      : null;
  });

  // Vérifier automatiquement si une session Django existe.
  useEffect(() => {
    let active = true;

    async function checkSession() {
      try {
        const response = await fetch(`${API_URL}/me/`, {
          method: "GET",
          credentials: "include",
        });

        if (!response.ok) {
          throw new Error("Aucune session active.");
        }

        const currentUser: AuthUser = await response.json();

        if (active) {
          setUser(currentUser);
          setScreen("dashboard");
        }
      } catch {
        if (active) {
          setUser(null);
          setScreen("login");
        }
      } finally {
        if (active) {
          setAuthLoading(false);
        }
      }
    }

    checkSession();

    return () => {
      active = false;
    };
  }, []);

  const handleLogin = async (email: string, password: string) => {
    const result = await authPost("login", { email, password });
    setUser(result.user);
    setScreen("dashboard");
  };

  const handleRegister = async (
    firstName: string,
    lastName: string,
    email: string,
    password: string,
    invitationCode: string
  ) => {
    const result = await authPost("register", {
      first_name: firstName,
      last_name: lastName,
      email,
      password,
      invitation_code: invitationCode,
    });

    setUser(result.user);
    setScreen("dashboard");
  };

  const handleLogout = async () => {
    try {
      await authPost("logout");
      setUser(null);
      setScreen("login");
    } catch (error) {
      alert(error instanceof Error ? error.message : "Erreur lors de la déconnexion.");
    }
  };

    if (resetParams) {
    return (
      <ResetPassword
        uid={resetParams.uid}
        token={resetParams.token}
        onDone={() => {
          window.history.replaceState(null, "", "/");
          setResetParams(null);
          setScreen("login");
        }}
      />
    );
  }  if (authLoading) {
    return (
      <div className="login-page">
        <div className="login-card">
          <p className="eyebrow">Administration EMINES</p>
          <h1>Vérification de la session...</h1>
        </div>
      </div>
    );
  }

    if (screen === "login") {
    return (
      <Login
        onLogin={handleLogin}
        onRegister={() => setScreen("register")}
        onForgot={() => setScreen("forgot")}
      />
    );
  }

  if (screen === "forgot") {
    return <ForgotPassword onBack={() => setScreen("login")} />;
  }

  if (screen === "register") {
    return (
      <Register
        onRegister={handleRegister}
        onLogin={() => setScreen("login")}
      />
    );
  }

  if (!user) {
      return <Login onLogin={handleLogin} onRegister={() => setScreen("register")} onForgot={() => setScreen("forgot")} />;
  }

  if (screen === "dashboard") {
    return (
      <Dashboard
        user={user}
        savedPlannings={savedPlannings}
        onCreate={() => { setPlanning(initialPlanning); setTrame(null); setSelectedSubjectIds([]); setProfessors([]); setValidated(false); setScreen("calendar"); }}
        onOpen={openSavedPlanning}
        onDelete={deleteSavedPlanning}
        onManageSubjects={() => setScreen("subjectManager")}
        onManageProfessors={() => setScreen("professorManager")}
        onLogout={handleLogout}
      />
    );
  }

  return (
    <div className="app-shell">
      <Sidebar
        screen={screen}
        cycle={planning.cycle}
        setScreen={next => {
          if (planning.cycle === "CPI" && next === "professors") return;
          setScreen(navItems.some(item => item.id === next) && next !== "calendar" && !planning.semester ? "calendar" : next);
        }}
        onDashboard={() => setScreen("dashboard")}
        user={user}
      />

      <main className="main-content">
        <Topbar planning={planning} />
        {screen === "subjectManager" && <SubjectManagerPage catalog={catalog} setCatalog={setCatalog} loading={catalogLoading} message={catalogMessage} setMessage={setCatalogMessage} />}
        {screen === "professorManager" && <ProfessorManagerPage teachers={teacherDirectory} setTeachers={setTeacherDirectory} catalog={catalog} setCatalog={setCatalog} />}

        {screen === "calendar" && (
          <CalendarPage
            planning={planning}
            setPlanning={updatePlanning}
            onNext={() => setScreen("import")}
          />
        )}

        {screen === "import" && (
          <SubjectSelectionPage
            subjects={availableSubjects}
            semester={planning.semester}
            onAdd={addSubject}
            selectedIds={selectedSubjectIds}
            setSelectedIds={updateSelectedSubjects}
            onNext={() => setScreen("fixed")}
          />
        )}

        {screen === "fixed" && (
          <FixedProgrammingPage
            planning={planning}
            setPlanning={setPlanning}
            subjects={subjectList}
            holidays={publicHolidays}
            onNext={() => setScreen("professors")}
            onGenerateCpi={handleGenerateCpiPlanning}
          />
        )}

        {screen === "professors" && planning.cycle === "CI" && (
          <ProfessorAvailabilityPage
            planning={planning}
            subjects={subjectList.filter(s => remainingToPlace(s, planning, publicHolidays) > 0)}
            excluded={subjectList.filter(s => remainingToPlace(s, planning, publicHolidays) <= 0)}
            professors={professors}
            setProfessors={setProfessors}
            teacherDirectory={teacherDirectory}
            onNext={handleGenerateTrame}
          />
        )}

        {screen === "preview" && planning.cycle === "CPI" && (
          <SolveurCpiPanel
            apiJson={apiJson}
            planning={planning}
            holidays={publicHolidays}
            fixedTeachings={[]}
            onResultat={res => setTrame((t: any) => (t ? appliquerGrilleCpi(t, res) : t))}
          />
        )}

        {screen === "preview" && planning.cycle === "CI" && (
          <SolveurPanel
            apiJson={apiJson}
            partie={buildSolverSemestre({ planning, subjects: subjectList, professors, holidays: publicHolidays })}
            onResultat={seances => setTrame((t: any) => (t ? appliquerSurTrame(t, seances) : t))}
          />
        )}

        {screen === "preview" && (
          <PreviewPage
            planning={planning}
            trame={trame}
            onValidate={validatePlanning}
          />
        )}
      </main>
    </div>
  );
}

function Login({
  onLogin,
  onRegister,
  onForgot,
}: {
  onLogin: (email: string, password: string) => Promise<void>;
  onRegister: () => void;
  onForgot: () => void;
}) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError("");
    setLoading(true);

    try {
      await onLogin(email, password);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Connexion impossible.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="login-page">
      <div className="login-accent" />

      <div className="login-card">
        <img
          src="/emines-logo.png"
          className="login-logo"
          alt="UM6P EMINES School of Industrial Management"
        />

        <div className="login-rule" />

        <p className="eyebrow">Administration EMINES</p>
        <h1>Planification des cours</h1>


        <form onSubmit={submit}>
          <label>
            Adresse e-mail
            <input
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="nom@exemple.com"
              autoComplete="username"
              required
            />
          </label>

          <label>
            Mot de passe
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Votre mot de passe"
              autoComplete="current-password"
              required
            />
          </label>

          {error && <p className="auth-error">{error}</p>}

          <button className="primary large full" type="submit" disabled={loading}>
            {loading ? "Connexion en cours..." : "Se connecter"}
            {!loading && <ArrowIcon />}
          </button>
        </form>

        <p className="auth-switch">
          Vous n'avez pas encore de compte ?{" "}
          <button type="button" onClick={onRegister}>
            Créer un compte
          </button>
        </p>

        <p className="auth-forgot">
          <button type="button" onClick={onForgot}>
            Mot de passe oublié ?
          </button>
        </p>

        <p className="secure-note">Accès réservé au service scolarité</p>
      </div>

      <div className="login-footer">
        École de Management Industriel · Université Mohammed VI Polytechnique
      </div>
    </div>
  );
}function Register({
  onRegister,
  onLogin,
}: {
  onRegister: (
    firstName: string,
    lastName: string,
    email: string,
    password: string,
    invitationCode: string
  ) => Promise<void>;
  onLogin: () => void;
}) {
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [invitationCode, setInvitationCode] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError("");

    if (password !== confirmPassword) {
      setError("Les deux mots de passe ne correspondent pas.");
      return;
    }

    setLoading(true);

    try {
      await onRegister(firstName, lastName, email, password, invitationCode);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Création du compte impossible.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="login-page">
      <div className="login-accent" />

      <div className="login-card">
        <img
          src="/emines-logo.png"
          className="login-logo"
          alt="UM6P EMINES School of Industrial Management"
        />

        <div className="login-rule" />

        <p className="eyebrow">Administration EMINES</p>
        <h1>Créer un compte</h1>
        <p className="login-subtitle">Accédez à votre espace de planification</p>

        <form onSubmit={submit}>
          <div className="auth-name-grid">
            <label>
              Prénom
              <input
                value={firstName}
                onChange={(e) => setFirstName(e.target.value)}
                autoComplete="given-name"
                required
              />
            </label>

            <label>
              Nom
              <input
                value={lastName}
                onChange={(e) => setLastName(e.target.value)}
                autoComplete="family-name"
                required
              />
            </label>
          </div>

          <label>
            Adresse e-mail
            <input
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="nom@exemple.com"
              autoComplete="email"
              required
            />
          </label>

          <label>
            Mot de passe
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete="new-password"
              required
            />
          </label>

          <label>
            Confirmer le mot de passe
            <input
              type="password"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              autoComplete="new-password"
              required
            />
          </label>

          {import.meta.env.PROD && (
            <label>
              Code d'invitation
              <input
                value={invitationCode}
                onChange={(e) => setInvitationCode(e.target.value)}
                autoComplete="off"
                required
              />
            </label>
          )}

          {error && <p className="auth-error">{error}</p>}

          <button className="primary large full" type="submit" disabled={loading}>
            {loading ? "Création en cours..." : "Créer mon compte"}
            {!loading && <ArrowIcon />}
          </button>
        </form>

        <p className="auth-switch">
          Vous avez déjà un compte ?{" "}
          <button type="button" onClick={onLogin}>
            Se connecter
          </button>
        </p>

        <p className="secure-note">
          Vos informations sont protégées par une authentification sécurisée.
        </p>
      </div>

      <div className="login-footer">
        École de Management Industriel · Université Mohammed VI Polytechnique
      </div>
    </div>
  );
}

function ForgotPassword({ onBack }: { onBack: () => void }) {
  const [email, setEmail] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError("");
    setMessage("");
    setLoading(true);

    try {
      const result = await authPost("password-reset", { email });
      setMessage(result.detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Envoi impossible.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="login-page">
      <div className="login-accent" />

      <div className="login-card">
        <img src="/emines-logo.png" className="login-logo" alt="EMINES" />
        <div className="login-rule" />

        <p className="eyebrow">Administration EMINES</p>
        <h1>Mot de passe oublié</h1>
        <p className="login-subtitle">
          Saisissez votre e-mail pour recevoir un lien de réinitialisation
        </p>

        <form onSubmit={submit}>
          <label>
            Adresse e-mail
            <input
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="nom@exemple.com"
              required
            />
          </label>

          {error && <p className="auth-error">{error}</p>}
          {message && <p className="auth-success">{message}</p>}

          <button className="primary large full" type="submit" disabled={loading}>
            {loading ? "Envoi en cours..." : "Envoyer le lien"}
            {!loading && <ArrowIcon />}
          </button>
        </form>

        <p className="auth-switch">
          <button type="button" onClick={onBack}>
            Retour à la connexion
          </button>
        </p>
      </div>
    </div>
  );
}function ResetPassword({
  uid,
  token,
  onDone,
}: {
  uid: string;
  token: string;
  onDone: () => void;
}) {
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState("");
  const [success, setSuccess] = useState(false);
  const [loading, setLoading] = useState(false);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError("");

    if (password !== confirmPassword) {
      setError("Les deux mots de passe ne correspondent pas.");
      return;
    }

    setLoading(true);

    try {
      await authPost("password-reset-confirm", {
        uid,
        token,
        new_password: password,
      });
      setSuccess(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Modification impossible.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="login-page">
      <div className="login-accent" />

      <div className="login-card">
        <img src="/emines-logo.png" className="login-logo" alt="EMINES" />
        <div className="login-rule" />

        <p className="eyebrow">Administration EMINES</p>
        <h1>Nouveau mot de passe</h1>
        <p className="login-subtitle">Choisissez un nouveau mot de passe</p>

        {success ? (
          <>
            <p className="auth-success">Mot de passe modifié avec succès.</p>
            <button className="primary large full" type="button" onClick={onDone}>
              Aller à la connexion <ArrowIcon />
            </button>
          </>
        ) : (
          <form onSubmit={submit}>
            <label>
              Nouveau mot de passe
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="new-password"
                required
              />
            </label>

            <label>
              Confirmer le mot de passe
              <input
                type="password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                autoComplete="new-password"
                required
              />
            </label>

            {error && <p className="auth-error">{error}</p>}

            <button className="primary large full" type="submit" disabled={loading}>
              {loading ? "Modification..." : "Changer le mot de passe"}
              {!loading && <ArrowIcon />}
            </button>
          </form>
        )}
      </div>
    </div>
  );
}

function getInitials(user: AuthUser) {
  const first = user.first_name.trim().charAt(0);
  const last = user.last_name.trim().charAt(0);
  return `${first}${last}`.toUpperCase();
}

function Sidebar({
  screen,
  setScreen,
  onDashboard,
  user,
  cycle,
}: {
  screen: Screen;
  setScreen: (s: Screen) => void;
  onDashboard: () => void;
  user: AuthUser;
  cycle: PlanningState["cycle"];
}) {
  const visibleNavItems = cycle === "CPI"
    ? navItems.filter(item => item.id !== "professors")
    : navItems;
  const current = visibleNavItems.findIndex((n) => n.id === screen);

  return (
    <aside className="sidebar">
      <button className="brand" onClick={onDashboard}>
        <img src="/emines-logo.png" alt="EMINES" />
      </button>

      <div className="side-heading">Gestionnaire</div>
      <nav>
        <button className={`nav-item ${screen === "subjectManager" ? "active" : ""}`} onClick={() => setScreen("subjectManager")}><span>G</span><b>Gestion des matières</b></button>
        <button className={`nav-item ${screen === "professorManager" ? "active" : ""}`} onClick={() => setScreen("professorManager")}><span>G</span><b>Gestion des professeurs</b></button>
      </nav>
      <div className="side-heading">Nouveau macroplanning</div>
      <nav>
        {visibleNavItems.map((item, index) => (
          <button
            key={item.id}
            className={`nav-item ${screen === item.id ? "active" : ""} ${index < current ? "done" : ""}`}
            onClick={() => setScreen(item.id)}
          >
            <span>{index < current ? "✓" : cycle === "CPI" ? String(index + 1).padStart(2, "0") : item.short}</span>
            <b>{item.label}</b>
          </button>
        ))}
      </nav>

      <div className="side-user">
        <div className="avatar">{getInitials(user)}</div>
        <div>
          <b>{user.first_name} {user.last_name}</b>
          <small>{user.email}</small>
        </div>
      </div>
    </aside>
  );
}

function Topbar({ planning }: { planning: PlanningState }) {
  return <header className="topbar"><div><span>{planning.cycle || "Cycle à définir"}</span><b>{planning.semester || "Semestre à définir"}</b></div><div className="saved"><i /> {planning.semester || "Gestionnaire"}</div></header>;
}

type SavedPlanning = { id: number; cycle: string; semestre: string; debut: string; fin: string; contenu: any; valide_le: string };

function Dashboard({
  user,
  savedPlannings,
  onCreate,
  onOpen,
  onDelete,
  onManageSubjects,
  onManageProfessors,
  onLogout,
}: {
  user: AuthUser;
  savedPlannings: SavedPlanning[];
  onCreate: () => void;
  onOpen: (item: SavedPlanning) => void;
  onDelete: (item: SavedPlanning) => void;
  onManageSubjects: () => void;
  onManageProfessors: () => void;
  onLogout: () => void;
}) {
  return (
    <div className="dashboard-shell">
      <header className="dashboard-header">
        <img src="/emines-logo.png" alt="EMINES" />

        <div className="dashboard-user">
          <div className="avatar">{getInitials(user)}</div>

          <div>
            <b>{user.first_name} {user.last_name}</b>
            <small>{user.email}</small>
          </div>

          <button onClick={onLogout}>Déconnexion</button>
        </div>
      </header>

      <main className="dashboard-main">
        <div className="page-title-row">
          <div>
            <p className="eyebrow">Planification pédagogique</p>
            <h1>Macroplannings</h1>
            <p>Créez, vérifiez et ajustez les plannings semestriels.</p>
          </div>

          <div className="action-row">
            <button className="secondary" onClick={onManageSubjects}>Gestion des matières</button>
            <button className="secondary" onClick={onManageProfessors}>Gestion des professeurs</button>
            <button className="primary" onClick={onCreate}>＋ Créer un nouveau planning</button>
          </div>
        </div>

        {savedPlannings.length ? (
          <section className="planning-list">
            {savedPlannings.map(item => (
              <div className="planning-card-wrap" key={item.id}>
                <button className="planning-card" onClick={() => onOpen(item)}>
                  <div className="file-mark">
                    {item.semestre.replace("Semestre ", "S") || item.cycle}
                  </div>

                  <div>
                    <span className="status success">Validé</span>
                    <h3>{item.cycle} · {item.semestre}</h3>
                    <p>{item.debut} → {item.fin}</p>
                    <small>
                      Validé le {new Date(item.valide_le).toLocaleString("fr-FR")} par {user.first_name} {user.last_name}
                    </small>
                  </div>

                  <ArrowIcon />
                </button>
                <button className="text-button danger planning-delete" type="button" onClick={() => onDelete(item)}>Supprimer</button>
              </div>
            ))}
          </section>
        ) : (
          <section className="empty-state">
            <div className="empty-grid">
              <span /><span /><span /><span />
            </div>

            <h2>Aucun planning créé</h2>
            <p>
              Commencez par renseigner les dates du semestre et les périodes de vacances.
            </p>

            <button className="primary" onClick={onCreate}>
              Créer un nouveau planning
            </button>
          </section>
        )}
      </main>
    </div>
  );
}

function PageHeader({ step, title, subtitle, totalSteps = 5 }: { step: string; title: string; subtitle: string; totalSteps?: number }) {
  return <div className="page-header"><p className="eyebrow">{step === "Gestionnaire" ? "Espace gestionnaire" : `Étape ${step} sur ${totalSteps}`}</p><h1>{title}</h1><p>{subtitle}</p></div>;
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label className="field"><span>{label}</span>{children}</label>;
}

function CalendarPage({
  planning,
  setPlanning,
  onNext,
}: {
  planning: PlanningState;
  setPlanning: (p: PlanningState) => void;
  onNext: () => void;
}) {
  const semesters = Array.from({ length: 8 }, (_, index) => `Semestre ${index + 1}`);
  const canContinue =
    Boolean(planning.semester && planning.cycle && planning.start && planning.end) &&
    planning.start <= planning.end;

  return (
    <div className="page with-chat">
      <div className="page-scroll">
        <PageHeader
          step="1"
          title="Informations du planning"
          subtitle="Choisissez le semestre et la période à planifier. Le cycle est déterminé automatiquement."
          totalSteps={planning.cycle === "CPI" ? 4 : 5}
        />

        <section className="panel identity-panel">
          <div className="section-title">
            <span>01</span>
            <div>
              <h2>Quel semestre souhaitez-vous planifier ?</h2>
              <p>Sélectionnez l'un des huit semestres disponibles.</p>
            </div>
          </div>
          <div className="form-grid semester-fields">
            <Field label="Semestre">
              <select value={planning.semester} onChange={e => {
                const semester = e.target.value;
                setPlanning({ ...planning, semester, cycle: !semester ? "" : semesters.indexOf(semester) < 4 ? "CPI" : "CI" });
              }}>
                <option value="">Sélectionner un semestre</option>
                {semesters.map((semester, i) => <option key={semester} value={semester}>S{i + 1} — {semester}</option>)}
              </select>
            </Field>
            <Field label="Cycle de formation">
              <input readOnly value={planning.cycle === "CPI" ? "Cycle préparatoire intégré" : planning.cycle === "CI" ? "Cycle ingénieur" : ""} placeholder="Déterminé automatiquement" />
            </Field>
          </div>
        </section>

        <section className="panel">
          <div className="section-title">
            <span>02</span>
            <div>
              <h2>Période du planning</h2>
              <p>Définissez les dates de début et de fin.</p>
            </div>
          </div>
          <div className="form-grid">
            <Field label="Date de début">
              <input
                type="date"
                value={planning.start}
                onChange={event => setPlanning({ ...planning, start: event.target.value })}
              />
            </Field>
            <Field label="Date de fin">
              <input
                type="date"
                min={planning.start || undefined}
                value={planning.end}
                onChange={event => setPlanning({ ...planning, end: event.target.value })}
              />
            </Field>
          </div>
          {planning.start && planning.end && planning.start > planning.end && (
            <p className="auth-error">La date de fin doit être postérieure à la date de début.</p>
          )}
        </section>

        <div className="action-row">
          <span />
          <button className="primary" disabled={!canContinue} onClick={onNext}>
            Continuer vers les matières <ArrowIcon />
          </button>
        </div>
      </div>
      <ChatPanel
        title="Assistant calendrier"
        initial="Indiquez le semestre et les dates à planifier. Je peux vous aider à vérifier les informations."
      />
    </div>
  );
}

const monthNames = ["JANVIER", "FÉVRIER", "MARS", "AVRIL", "MAI", "JUIN", "JUILLET", "AOÛT", "SEPTEMBRE", "OCTOBRE", "NOVEMBRE", "DÉCEMBRE"];
const dayNames = ["D", "L", "M", "M", "J", "V", "S"];

function monthsInPeriod(start: string, end: string) {
  const from = new Date(`${start}T12:00:00`);
  const to = new Date(`${end}T12:00:00`);
  const months: { year: number; month: number; days: Date[] }[] = [];
  const cursor = new Date(from.getFullYear(), from.getMonth(), 1, 12);
  while (cursor <= to) {
    const year = cursor.getFullYear();
    const month = cursor.getMonth();
    const last = new Date(year, month + 1, 0).getDate();
    const days = Array.from({ length: last }, (_, i) => new Date(year, month, i + 1, 12));
    months.push({ year, month, days });
    cursor.setMonth(cursor.getMonth() + 1);
  }
  return months;
}

function dateKey(date: Date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

function specialDay(date: Date, planning: PlanningState) {
  const key = dateKey(date);
  if (planning.vacations.some(v => key >= v.start && key <= v.end)) return { className: "vacation", label: "Vacances" };
  if (date.getMonth() === 4 && date.getDate() === 1) return { className: "holiday", label: "Fête du Travail" };
  if (date.getMonth() === 2 && date.getDate() === 20) return { className: "religious", label: "Eid El Fitr" };
  if (date.getMonth() === 4 && date.getDate() === 27) return { className: "religious", label: "Eid Al Adha" };
  if (date.getDay() === 0 || date.getDay() === 6) return { className: "weekend", label: "" };
  return { className: "", label: "" };
}

function activityFor(date: Date, slot: number) {
  const weekday = date.getDay();
  if (weekday === 2 && slot >= 2 && Math.floor(date.getDate() / 7) % 2 === 0) return date.getDate() % 4 ? "DS Physique" : "DS Mathématiques";
  const plans = [
    ["", "", "", ""],
    ["Maths", "Maths", "Anglais", "Français"],
    ["Phys. Exp.", "Maths TD", "Physique TD", "Maths TD"],
    ["Maths", "Physique TD", "Anglais", "Français"],
    ["Physique", "Physique", "Anglais", "Français"],
    ["Projet d’Ing.", "Projet d’Ing.", "Projet d’Ing.", "Projet d’Ing."],
    ["", "", "", ""],
  ];
  return plans[weekday][slot];
}

function PeriodGrid({ planning, filled = false, interactive = false }: { planning: PlanningState; filled?: boolean; interactive?: boolean }) {
  const [locked, setLocked] = useState<string[]>([]);
  const months = monthsInPeriod(planning.start, planning.end);
  const toggle = (id: string) => interactive && setLocked(current => current.includes(id) ? current.filter(item => item !== id) : [...current, id]);
  return <div className="period-grid" style={{ gridTemplateColumns: `repeat(${months.length}, minmax(230px, 1fr))` }}>
    {months.map(({ year, month, days }) => <div className="month-column" key={`${year}-${month}`}>
      <div className="month-title">{monthNames[month]} {year}</div>
      {days.map(date => {
        const id = dateKey(date);
        const special = specialDay(date, planning);
        return <div className={`month-day ${special.className}`} key={id}>
          <span className="day-number">{date.getDate()}</span><span className="day-letter">{dayNames[date.getDay()]}</span>
          <div className="day-content">
            {special.label ? <b className="special-label">{special.label}</b> : filled && !special.className ? [0, 1, 2, 3].map(slot => { const activity = activityFor(date, slot); return <button className={activity.startsWith("DS ") ? "exam-slot" : ""} key={slot} onClick={() => toggle(`${id}-${slot}`)}><span>{activity}</span>{locked.includes(`${id}-${slot}`) && <LockIcon />}</button>; }) : null}
          </div>
        </div>;
      })}
    </div>)}
  </div>;
}
function SubjectManagerPage({
  catalog,
  setCatalog,
  loading,
  message,
  setMessage,
}: {
  catalog: Subject[];
  setCatalog: (items: Subject[]) => void;
  loading: boolean;
  message: string;
  setMessage: (value: string) => void;
}) {
  const [semester, setSemester] = useState("S1");
  const [saving, setSaving] = useState(false);
  const [filter, setFilter] = useState("");

  const semesterNumber = Number(semester.slice(1));
  const isCPI = semesterNumber >= 1 && semesterNumber <= 4;

  const rows = catalog.filter((subject) => {
    const group = subject.group;

    const matchesSemester =
      isCPI
        ? group === cpiYearGroup(semesterNumber) || LEGACY_CPI_GROUPS.includes(group)
        : group === semester ||
          group.endsWith(`— ${semester}`) ||
          group === `S${semesterNumber}`;

    return (
      matchesSemester &&
      subject.name.toLocaleLowerCase("fr").includes(
        filter.toLocaleLowerCase("fr")
      )
    );
  });

  const update = (id: number, patch: Partial<Subject>) => {
    setCatalog(
      catalog.map((item) =>
        item.id === id ? { ...item, ...patch } : item
      )
    );
  };

  const save = async () => {
    setSaving(true);
    setMessage("");

    try {
      const saved: { originalId: number; subject: Subject }[] = [];

      for (const subject of rows) {
        const payload = {
          code: subject.code || `MAT-${semester}-${subject.id}`,
          nom: subject.name,
          volume: subject.volume,
          volume_examen: subject.examVolume ?? 0,
          volume_details: subject.volumeDetails || "",
          credits: subject.credits ?? 0,
          coefficient: subject.coefficient ?? 0,
          modalite: subject.modality,
          groupe: subject.group,
          remarque: [
            subject.evaluation
              ? `Évaluation : ${subject.evaluation}`
              : "",
            subject.taughtInGroups
              ? "Enseignement en sous-groupes"
              : "Enseignement en classe entière",
            subject.groupsSimultaneous
              ? "Groupes simultanés"
              : "Groupes non simultanés",
            subject.notes || "",
          ]
            .filter(Boolean)
            .join(" | "),
          actif: true,
        };

        const result = subject.persisted
          ? await apiJson<any>(
              `catalogue-matieres/${subject.id}`,
              "PATCH",
              payload
            )
          : await apiJson<any>(
              "catalogue-matieres",
              "POST",
              payload
            );

        const returned = mapApiSubject(result);

        saved.push({
          originalId: subject.id,
          subject: {
            ...subject,
            id: returned.id || subject.id,
            persisted: true,
          },
        });
      }

      setCatalog(
        catalog.map(
          (item) =>
            saved.find((entry) => entry.originalId === item.id)?.subject ||
            item
        )
      );

      setMessage(
        `${saved.length} matière(s) enregistrée(s) dans la base de données.`
      );
    } catch (error) {
      setMessage(
        `Enregistrement impossible : ${
          error instanceof Error ? error.message : "erreur inconnue"
        }`
      );
    } finally {
      setSaving(false);
    }
  };

  const add = () => {
    const name = window.prompt("Nom de la nouvelle matière :");

    if (!name?.trim()) return;

    const nextId = Math.max(0, ...catalog.map((s) => s.id)) + 1;

    setCatalog([
      ...catalog,
      {
        id: nextId,
        name: name.trim(),
        volume: 0,
        examVolume: 0,
        coefficient: 0,
        modality: "Cours",
        group: isCPI
          ? cpiYearGroup(semesterNumber)
          : `Cycle Ingénieur — ${semester}`,
        evaluation: "",
        taughtInGroups: false,
        groupsSimultaneous: false,
        notes: "",
        persisted: false,
      },
    ]);
  };

  return (
    <div className="page simple-page">
      <div className="page-scroll">
        <PageHeader
          step="Gestionnaire"
          title="Gestion des matières"
          subtitle="Consultez et modifiez les informations des matières de chaque semestre."
        />

        <section className="panel">
          <div className="form-grid">
            <Field label="Semestre">
              <select
                value={semester}
                onChange={(e) => setSemester(e.target.value)}
              >
                {Array.from({ length: 8 }, (_, i) => (
                  <option key={i + 1} value={`S${i + 1}`}>
                    Semestre {i + 1}
                  </option>
                ))}
              </select>
            </Field>

            <Field label="Rechercher une matière">
              <input
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
                placeholder="Nom de la matière"
              />
            </Field>
          </div>

          <p className="muted">
            {rows.length} matière(s) affichée(s).
          </p>

          {rows.map((subject) => (
            <div
              className="panel subject-manager-card"
              key={subject.id}
              style={{ marginTop: 16 }}
            >
              <div className="panel-heading">
                <div>
                  <h2>{subject.name}</h2>
                  <p>
                    {subject.persisted
                      ? "Enregistrée dans la base de données"
                      : "Matière à enregistrer"}
                  </p>
                </div>
              </div>

              <div className="form-grid">
                <Field label="Nom de la matière">
                  <input
                    value={subject.name}
                    onChange={(e) =>
                      update(subject.id, { name: e.target.value })
                    }
                  />
                </Field>

                <Field label="Code">
                  <input
                    value={subject.code || ""}
                    onChange={(e) =>
                      update(subject.id, { code: e.target.value })
                    }
                    placeholder="Code matière"
                  />
                </Field>

                <Field label="Type d'enseignement">
                  <select
                    value={subject.modality}
                    onChange={(e) =>
                      update(subject.id, {
                        modality: e.target.value,
                      })
                    }
                  >
                    {["Cours", "TD", "TP", "Stage"].map((type) => (
                      <option key={type} value={type}>
                        {type}
                      </option>
                    ))}
                  </select>
                </Field>

                <Field label="Volume d'enseignement (demi-journées)">
                  <input
                    type="number"
                    min="0"
                    step="0.5"
                    value={subject.volume}
                    onChange={(e) =>
                      update(subject.id, {
                        volume: Number(e.target.value),
                      })
                    }
                  />
                </Field>

                <Field label="Détail du volume par partie (ex. Cours : 8 DJ ; TD : 4 DJ)">
                  <input
                    value={subject.volumeDetails && subject.volumeDetails !== "-" ? subject.volumeDetails : ""}
                    onChange={(e) => update(subject.id, { volumeDetails: e.target.value })}
                    placeholder="Vide = une seule partie"
                  />
                  {(() => {
                    const parts = [...(subject.volumeDetails || "").matchAll(/([^;:]+?)\s*:\s*([\d.,]+)\s*DJ/gi)];
                    const total = parts.reduce((sum, m) => sum + parseFloat(m[2].replace(",", ".")), 0);
                    if (!parts.length) return null;
                    return Math.abs(total - subject.volume) < 0.01
                      ? <small className="muted">{parts.length} partie(s) placée(s) séparément, dans le volume de la matière.</small>
                      : <small className="auth-error">La somme des parties ({total} DJ) doit égaler le volume ({subject.volume} DJ) : sinon la matière reste en une seule partie.</small>;
                  })()}
                </Field>

                <Field label="Volume d'examen (demi-journées)">
                  <input
                    type="number"
                    min="0"
                    step="0.5"
                    value={subject.examVolume}
                    onChange={(e) =>
                      update(subject.id, {
                        examVolume: Number(e.target.value),
                      })
                    }
                  />
                </Field>

                
                <Field label="Crédits">
                  <input
                    type="number"
                    min="0"
                    step="0.5"
                    value={subject.credits ?? 0}
                    onChange={(e) => update(subject.id, { credits: Number(e.target.value) })}
                  />
                </Field>

                <Field label="Coefficient">
                  <input
                    type="number"
                    min="0"
                    step="0.5"
                    value={subject.coefficient}
                    onChange={(e) => update(subject.id, { coefficient: Number(e.target.value) })}
                  />
                </Field>

                <div className="field">
                  <span>Modalités d'évaluation</span>
                  <div className="form-grid">
                    {["DS", "Exam", "Quiz", "Soutenance"].map(option => {
                      const selected = (subject.evaluation || "")
                        .split(",")
                        .map(value => value.trim())
                        .filter(Boolean);

                      return (
                        <label key={option} className="subject-check-row">
                          <input
                            type="checkbox"
                            checked={selected.includes(option)}
                            onChange={e => {
                              const updated = e.target.checked
                                ? [...selected, option]
                                : selected.filter(value => value !== option);

                              update(subject.id, {
                                evaluation: updated.join(", ")
                              });
                            }}
                          />
                          <span className="subject-check-name">{option}</span>
                        </label>
                      );
                    })}
                  </div>
                </div>
              </div>

              <label
                className="subject-check-row"
                style={{ marginTop: 12 }}
              >
                <input
                  type="checkbox"
                  checked={!!subject.taughtInGroups}
                  onChange={(e) =>
                    update(subject.id, {
                      taughtInGroups: e.target.checked,
                      groupsSimultaneous: e.target.checked
                        ? !!subject.groupsSimultaneous
                        : false,
                    })
                  }
                />
                <span className="subject-check-name">
                  Enseignement organisé en groupes ?
                </span>
              </label>

              {subject.taughtInGroups && (
                <label className="subject-check-row">
                  <input
                    type="checkbox"
                    checked={!!subject.groupsSimultaneous}
                    onChange={(e) =>
                      update(subject.id, {
                        groupsSimultaneous: e.target.checked,
                      })
                    }
                  />
                  <span className="subject-check-name">
                    Les groupes suivent-ils simultanément le cours ?
                  </span>
                </label>
              )}

              <Field label="Remarques / règles particulières">
                <textarea
                  rows={2}
                  value={subject.notes || ""}
                  onChange={(e) =>
                    update(subject.id, { notes: e.target.value })
                  }
                />
              </Field>
            </div>
          ))}

          {!rows.length && (
            <p className="muted">
              Aucune matière trouvée pour ce semestre.
            </p>
          )}

          <div className="action-row">
            <button className="secondary" onClick={add}>
              ＋ Ajouter une matière
            </button>

            <button
              className="primary"
              onClick={save}
              disabled={saving || loading || !rows.length}
            >
              {saving
                ? "Enregistrement…"
                : "Enregistrer dans la base de données"}
            </button>
          </div>

          {message && (
            <p className="muted" role="status">
              {message}
            </p>
          )}

          {loading && (
            <p className="muted">
              Chargement du catalogue…
            </p>
          )}
        </section>
      </div>
    </div>
  );
}

function ProfessorManagerPage({
  teachers,
  setTeachers,
  catalog,
  setCatalog,
}: {
  teachers: Teacher[];
  setTeachers: (items: Teacher[]) => void;
  catalog: Subject[];
  setCatalog: (items: Subject[]) => void;
}) {
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [subjectIds, setSubjectIds] = useState<number[]>([]);
  const [comboOpen, setComboOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState<number | null>(null);
  const [message, setMessage] = useState("");

  // Seules les matières enregistrées en base peuvent être affectées.
  const assignable = catalog.filter(subject => subject.persisted);
  const ownerOf = (subject: Subject) =>
    subject.professorId !== null && subject.professorId !== undefined && subject.professorId !== editing
      ? teachers.find(t => t.id === subject.professorId)
      : undefined;
  const normalized = (value: string) => value.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
  const visible = assignable.filter(subject => normalized(subjectLabel(subject)).includes(normalized(search.trim())));
  const selected = subjectIds.map(id => catalog.find(subject => subject.id === id)).filter(Boolean) as Subject[];

  const reset = () => {
    setFirstName("");
    setLastName("");
    setSubjectIds([]);
    setSearch("");
    setComboOpen(false);
    setEditing(null);
  };

  const toggle = (subject: Subject) => {
    if (ownerOf(subject)) return; // déjà affectée à un autre professeur : non sélectionnable
    setSubjectIds(ids => ids.includes(subject.id) ? ids.filter(id => id !== subject.id) : [...ids, subject.id]);
  };

  // Le catalogue est la source unique : chaque matière porte son professeur.
  const syncCatalog = (professorId: number, ids: number[]) => {
    setCatalog(catalog.map(subject => {
      if (ids.includes(subject.id)) return { ...subject, professorId };
      if (subject.professorId === professorId) return { ...subject, professorId: null };
      return subject;
    }));
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!firstName.trim() || !lastName.trim()) return;
    const conflicts = selected.filter(subject => ownerOf(subject));
    if (conflicts.length) {
      setMessage(`Matière(s) déjà affectée(s) à un autre professeur : ${conflicts.map(s => s.name).join(", ")}.`);
      return;
    }

    setSaving(true);
    setMessage("");
    const payload = {
      prenom: firstName.trim(),
      nom: lastName.trim(),
      actif: true,
      matieres_affectees: [...new Set(subjectIds)],
    };

    try {
      const result = editing !== null
        ? await apiJson<any>(`professeurs/${editing}`, "PATCH", payload)
        : await apiJson<any>("professeurs", "POST", payload);
      const saved = mapApiTeacher(result);
      setTeachers(editing !== null ? teachers.map(t => (t.id === editing ? saved : t)) : [...teachers, saved]);
      syncCatalog(saved.id, saved.subjectIds);
      reset();
      setMessage("Professeur enregistré dans la base de données.");
    } catch (error) {
      setMessage(`Enregistrement impossible : ${error instanceof Error ? error.message : "erreur inconnue"}`);
    } finally {
      setSaving(false);
    }
  };

  const edit = (teacher: Teacher) => {
    setEditing(teacher.id);
    setFirstName(teacher.firstName);
    setLastName(teacher.lastName);
    // matières déjà affectées : affichées et modifiables
    setSubjectIds(catalog.filter(subject => subject.professorId === teacher.id).map(subject => subject.id));
    setComboOpen(false);
  };

  const remove = async (teacher: Teacher) => {
    if (!window.confirm(`Supprimer ${teacher.firstName} ${teacher.lastName} ? Ses matières n'auront plus de professeur.`)) return;
    try {
      await apiJson(`professeurs/${teacher.id}`, "DELETE");
      setTeachers(teachers.filter(item => item.id !== teacher.id));
      syncCatalog(teacher.id, []);
      if (editing === teacher.id) reset();
      setMessage("Professeur supprimé ; ses matières sont de nouveau disponibles.");
    } catch (error) {
      setMessage(`Suppression impossible : ${error instanceof Error ? error.message : "erreur inconnue"}`);
    }
  };

  return (
    <div className="page simple-page">
      <div className="page-scroll">
        <PageHeader
          step="Gestionnaire"
          title="Gestion des professeurs"
          subtitle="Gérez les professeurs et les matières qui leur sont affectées."
        />

        <section className="panel">
          <div className="section-title">
            <span>01</span>
            <div>
              <h2>{editing !== null ? "Modifier un professeur" : "Ajouter un professeur"}</h2>
              <p>Le prénom et le nom sont obligatoires. Une matière n'a qu'un seul professeur.</p>
            </div>
          </div>

          <form onSubmit={submit}>
            <div className="form-grid">
              <Field label="Prénom">
                <input required value={firstName} onChange={e => setFirstName(e.target.value)} />
              </Field>
              <Field label="Nom">
                <input required value={lastName} onChange={e => setLastName(e.target.value)} />
              </Field>
            </div>

            <div className="field">
              <span>Matières affectées</span>
              <div className="subject-combobox">
                <button type="button" className="secondary combobox-toggle" aria-expanded={comboOpen} onClick={() => setComboOpen(open => !open)}>
                  {selected.length ? `${selected.length} matière(s) sélectionnée(s)` : "Sélectionner une ou plusieurs matières"} ▾
                </button>
                {comboOpen && (
                  <div className="combobox-panel" role="listbox" aria-multiselectable="true">
                    <input autoFocus placeholder="Rechercher une matière…" value={search} onChange={e => setSearch(e.target.value)} />
                    <div className="combobox-options">
                      {!visible.length && <p className="muted">Aucune matière enregistrée ne correspond.</p>}
                      {visible.map(subject => {
                        const owner = ownerOf(subject);
                        return (
                          <label key={subject.id} className={`combobox-option${owner ? " disabled" : ""}`} title={owner ? `Affectée à ${teacherName(owner)}` : ""}>
                            <input type="checkbox" disabled={!!owner} checked={subjectIds.includes(subject.id)} onChange={() => toggle(subject)} />
                            <span>{subjectLabel(subject)}</span>
                            {owner && <small>affectée à {teacherName(owner)}</small>}
                          </label>
                        );
                      })}
                    </div>
                  </div>
                )}
                {selected.length > 0 && (
                  <div className="chip-list">
                    {selected.map(subject => (
                      <span className="chip" key={subject.id}>
                        {subjectLabel(subject)}
                        <button type="button" aria-label={`Retirer ${subject.name}`} onClick={() => toggle(subject)}>×</button>
                      </span>
                    ))}
                  </div>
                )}
              </div>
            </div>
            <p className="muted">Les matières déjà affectées à un autre professeur ne sont pas sélectionnables.</p>

            <div className="action-row">
              <button className="secondary" type="button" onClick={reset}>Annuler</button>
              <button className="primary" type="submit" disabled={saving}>
                {saving ? "Enregistrement…" : editing !== null ? "Enregistrer les modifications" : "Ajouter le professeur"}
              </button>
            </div>
          </form>

          {message && <p className="muted" role="status">{message}</p>}
        </section>

        <section className="panel">
          <div className="section-title">
            <span>02</span>
            <div>
              <h2>Professeurs enregistrés</h2>
              <p>{teachers.length} professeur(s)</p>
            </div>
          </div>

          {!teachers.length ? (
            <p className="muted">Aucun professeur enregistré pour le moment.</p>
          ) : (
            teachers.map(teacher => {
              const subjects = catalog.filter(subject => subject.professorId === teacher.id);
              return (
                <div className="fixed-item-row" key={teacher.id}>
                  <div>
                    <b>{teacher.firstName} {teacher.lastName}</b>
                    {teacher.taughtSubjects && <small>Matières enseignées : {teacher.taughtSubjects}</small>}
                    <small>{subjects.length > 0 && "Affectées au planning : "}{subjects.map(subjectLabel).join(" · ") || "Aucune matière affectée"}</small>
                  </div>
                  <div>
                    <button className="text-button" type="button" onClick={() => edit(teacher)}>Modifier</button>
                    <button className="text-button danger" type="button" onClick={() => remove(teacher)}>Supprimer</button>
                  </div>
                </div>
              );
            })
          )}
        </section>
      </div>
    </div>
  );
}
function SubjectSelectionPage({ subjects, semester, selectedIds, setSelectedIds, onAdd, onNext }: {
  subjects: Subject[]; semester: string; selectedIds: number[]; setSelectedIds: (ids: number[]) => void;
  onAdd: (name: string, modality: string) => void; onNext: () => void;
}) {
  const [showAdd, setShowAdd] = useState(false);
  const [name, setName] = useState("");
  const [modality, setModality] = useState("Cours");
  const duplicate = subjects.some(s => s.name.toLocaleLowerCase("fr") === name.trim().toLocaleLowerCase("fr"));
  return <div className="page with-chat"><div className="page-scroll">
    <PageHeader step="2" title="Sélection des matières" subtitle="Décochez les matières que vous ne souhaitez pas intégrer au planning." totalSteps={isCpiSemester(semester) ? 4 : 5} />
    <section className="panel">
      <div className="panel-heading"><div><h2>Matières disponibles — {semester || "Semestre à définir"}</h2><p>{selectedIds.length} matière(s) sélectionnée(s)</p></div>
        <button className="secondary" type="button" onClick={() => setSelectedIds(subjects.map(s => s.id))}>Tout sélectionner</button>
      </div>
      <div className="subject-selection-group"><div className="subject-selection-list">
        {subjects.map(subject => <label className="subject-check-row" key={subject.id}>
          <input type="checkbox" checked={selectedIds.includes(subject.id)} onChange={() => setSelectedIds(selectedIds.includes(subject.id) ? selectedIds.filter(id => id !== subject.id) : [...selectedIds, subject.id])} />
          <span className="subject-check-name">{subject.name}</span><small>{subject.modality}</small>
        </label>)}
      </div></div>
      <button className="secondary spaced-button" type="button" disabled={!semester} onClick={() => setShowAdd(v => !v)}>{showAdd ? "Annuler" : "＋ Ajouter une nouvelle matière"}</button>
      {showAdd && <form className="subject-add-form" onSubmit={e => { e.preventDefault(); if (!semester || !name.trim() || duplicate) return; onAdd(name.trim(), modality); setName(""); setShowAdd(false); }}>
        <div className="form-grid"><Field label="Nom de la matière"><input required value={name} onChange={e => setName(e.target.value)} /></Field>
        <Field label="Modalité"><select value={modality} onChange={e => setModality(e.target.value)}>{["Cours", "TD", "TP", "Cours / TD", "Cours / TP", "Projet", "Langue", "Stage", "Autre"].map(m => <option key={m}>{m}</option>)}</select></Field></div>
        {duplicate && <p className="auth-error">Cette matière existe déjà.</p>}
        <button className="primary" type="submit" disabled={!name.trim() || duplicate}>Ajouter la matière</button>
      </form>}
    </section>
    <div className="action-row"><span/><button className="primary" disabled={!semester || !selectedIds.length} onClick={onNext}>Valider les matières <ArrowIcon/></button></div>
  </div><ChatPanel title="Assistant de sélection" initial="Les matières du semestre choisi sont cochées par défaut. Vous pouvez les décocher ou en ajouter." /></div>;
}

function FixedProgrammingPage({
  planning,
  setPlanning,
  subjects,
  holidays,
  onNext,
  onGenerateCpi,
}: {
  planning: PlanningState;
  setPlanning: (p: PlanningState) => void;
  subjects: Subject[];
  holidays: { date: string; name: string }[];
  onNext: () => void;
  onGenerateCpi: () => void;
}) {
  const [eventName, setEventName] = useState("");
  const [eventHalfDay, setEventHalfDay] = useState<HalfDay>("both");
  const [eventStart, setEventStart] = useState(planning.start);
  const [eventEnd, setEventEnd] = useState(planning.start);
  const [teachingSubjectId, setTeachingSubjectId] = useState(subjects[0] ? String(subjects[0].id) : "");
  const [teachingKind, setTeachingKind] = useState<"course" | "evaluation">("course");
  const [evaluationType, setEvaluationType] = useState<FixedEvaluationType>("ds");
  const [teachingMode, setTeachingMode] = useState<FixedTeaching["mode"]>("date");
  const [teachingDate, setTeachingDate] = useState(planning.start);
  const [teachingDay, setTeachingDay] = useState("Lundi");
  const [teachingAnchor, setTeachingAnchor] = useState("");
  const [teachingMonthWeek, setTeachingMonthWeek] = useState(1);
  const [teachingStart, setTeachingStart] = useState(planning.start);
  const [teachingEnd, setTeachingEnd] = useState(planning.start);
  const [teachingSlots, setTeachingSlots] = useState("morning");
  const [teachingPart, setTeachingPart] = useState("");
  const [teachingError, setTeachingError] = useState("");
  // Modification : l'élément en cours d'édition (null = ajout d'un nouvel élément).
  const [vacationStart, setVacationStart] = useState(planning.start);
  const [vacationEnd, setVacationEnd] = useState(planning.start);
  const [editingVacation, setEditingVacation] = useState<number | null>(null);
  const [editingEventId, setEditingEventId] = useState<number | null>(null);
  const [editingTeachingId, setEditingTeachingId] = useState<number | null>(null);
  const vacationForm = useRef<HTMLDivElement>(null);
  const eventForm = useRef<HTMLDivElement>(null);
  const teachingForm = useRef<HTMLDivElement>(null);
  const showForm = (ref: { current: HTMLDivElement | null }) =>
    window.setTimeout(() => ref.current?.scrollIntoView({ behavior: "smooth", block: "center" }), 0);

  const resetVacationForm = () => { setEditingVacation(null); setVacationStart(planning.start); setVacationEnd(planning.start); };
  const saveVacation = () => {
    if (!vacationStart || !vacationEnd || vacationStart > vacationEnd) return;
    const period = { start: vacationStart, end: vacationEnd };
    const vacations = editingVacation === null
      ? [...planning.vacations, period]
      : planning.vacations.map((vacation, i) => (i === editingVacation ? period : vacation));
    setPlanning({ ...planning, vacations });
    resetVacationForm();
  };
  const editVacation = (index: number) => {
    const vacation = planning.vacations[index];
    setEditingVacation(index);
    setVacationStart(vacation.start);
    setVacationEnd(vacation.end);
    showForm(vacationForm);
  };

  const resetEventForm = () => {
    setEditingEventId(null);
    setEventName("");
    setEventHalfDay("both");
    setEventStart(planning.start);
    setEventEnd(planning.start);
  };
  const addEvent = () => {
    if (!eventName.trim() || !eventStart || !eventEnd || eventStart > eventEnd) return;
    const item = { id: editingEventId ?? Date.now(), name: eventName.trim(), start: eventStart, end: eventEnd, halfDay: eventHalfDay };
    setPlanning({
      ...planning,
      events: editingEventId === null
        ? [...planning.events, item]
        : planning.events.map(event => (event.id === editingEventId ? item : event)),
    });
    resetEventForm();
  };
  const editEvent = (item: FixedEvent) => {
    setEditingEventId(item.id);
    setEventName(item.name);
    setEventStart(item.start);
    setEventEnd(item.end);
    setEventHalfDay(item.halfDay || "both");
    showForm(eventForm);
  };

  const resetTeachingForm = () => { setEditingTeachingId(null); setTeachingError(""); };
  const editTeaching = (item: FixedTeaching) => {
    setEditingTeachingId(item.id);
    setTeachingError("");
    setTeachingSubjectId(String(item.subjectId));
    setTeachingKind(item.kind === "evaluation" ? "evaluation" : "course");
    if (item.evaluationType) setEvaluationType(item.evaluationType);
    setTeachingMode(item.mode);
    if (item.date) setTeachingDate(item.date);
    if (item.day) setTeachingDay(item.day);
    setTeachingAnchor(item.anchor || "");
    setTeachingMonthWeek(item.monthWeek || 1);
    if (item.start) setTeachingStart(item.start);
    if (item.end) setTeachingEnd(item.end);
    setTeachingSlots(slotChoices.find(choice => choice.slots.join() === (item.slots || []).join())?.value || "both");
    setTeachingPart(item.modalityId || "");
    showForm(teachingForm);
  };

  // Une évaluation fixe se pose à une date précise.
  const mode: FixedTeaching["mode"] = teachingKind === "evaluation" ? "date" : teachingMode;
  const inSemester = (d: string) => !!d && d >= planning.start && d <= planning.end;
  const occurrencesOf = (t: FixedTeaching) => fixedTeachingOccurrences(t, planning, holidays);

  const addFixedTeaching = () => {
    setTeachingError("");
    const subject = subjects.find(item => item.id === Number(teachingSubjectId));
    if (!subject) return;
    const parts = subjectParts(subject);
    const part = teachingKind === "course" && parts.length > 1 ? (parts.find(x => x.id === teachingPart) || parts[0]) : undefined;
    if (mode === "date" && !inSemester(teachingDate)) { setTeachingError("Choisissez une date comprise dans le semestre."); return; }
    if (mode === "biweekly" && (!inSemester(teachingAnchor) || weekdayOf(teachingAnchor) !== teachingDay)) {
      setTeachingError("La première date doit être dans le semestre et tomber un " + teachingDay.toLowerCase() + ".");
      return;
    }
    if (mode === "period" && (!teachingStart || !teachingEnd || teachingStart > teachingEnd)) { setTeachingError("Vérifiez les dates de la période."); return; }

    const candidate: FixedTeaching = {
      id: editingTeachingId ?? Date.now(),
      subjectId: subject.id,
      subjectName: subject.name,
      kind: teachingKind,
      evaluationType: teachingKind === "evaluation" ? evaluationType : undefined,
      modality: part?.name,
      modalityId: part?.id,
      mode,
      date: mode === "date" ? teachingDate : undefined,
      day: teachingDay,
      anchor: mode === "biweekly" ? teachingAnchor : undefined,
      monthWeek: mode === "monthly" ? teachingMonthWeek : undefined,
      start: mode === "period" ? teachingStart : "",
      end: mode === "period" ? teachingEnd : "",
      slots: slotChoices.find(choice => choice.value === teachingSlots)?.slots ?? [1, 2, 3, 4],
    };
    const occurrences = occurrencesOf(candidate);
    if (!occurrences.length) {
      setTeachingError("Cette programmation ne tombe sur aucun jour ouvré libre (vacances, férié ou événement).");
      return;
    }
    // Pas de doublon ni de chevauchement : un créneau du semestre ne porte qu'une seule séance fixe.
    const taken = new Map<string, string>();
    for (const other of planning.fixedTeachings) {
      if (other.id === editingTeachingId) continue;      // l'élément modifié ne se gêne pas lui-même
      for (const o of occurrencesOf(other)) for (const slot of o.slots) taken.set(`${o.date}|${slot}`, fixedTeachingLabel(other));
    }
    const clash = occurrences.flatMap(o => o.slots.map(slot => ({ key: `${o.date}|${slot}`, date: o.date, slot }))).find(x => taken.has(x.key));
    if (clash) {
      setTeachingError(`Le ${clash.date}, créneau ${clash.slot}, est déjà fixé (${taken.get(clash.key)}).`);
      return;
    }
    setPlanning({
      ...planning,
      fixedTeachings: editingTeachingId === null
        ? [...planning.fixedTeachings, candidate]
        : planning.fixedTeachings.map(t => (t.id === editingTeachingId ? candidate : t)),
    });
    resetTeachingForm();
  };

  const describe = (item: FixedTeaching) => {
    const when = item.mode === "date" ? `Le ${item.date}`
      : item.mode === "day" ? `Chaque ${item.day}`
      : item.mode === "biweekly" ? `${item.day} toutes les 2 semaines, à partir du ${item.anchor}`
      : item.mode === "monthly" ? `${monthWeekLabel(item.monthWeek ?? 1)} ${item.day} de chaque mois`
      : `Du ${item.start} au ${item.end}`;
    const kind = item.kind === "evaluation" ? `${fixedEvaluationLabels[item.evaluationType || "ds"]} · `
      : item.kind === "course" ? (item.modality ? `${item.modality} · ` : "Cours · ") : "";
    return `${kind}${when} · ${slotsLabel(item.slots)} (${occurrencesOf(item).length} jour(s))`;
  };

  /** Volume de cours couvert par la programmation fixe (1 créneau = 0,5 DJ) et reste à programmer. */
  const coverage = (subject: Subject) => {
    const courses = planning.fixedTeachings.filter(t => t.subjectId === subject.id && t.kind === "course");
    // Les demi-journées tombant un jour férié comptent comme enseignées (règle EMINES).
    const djOf = (list: FixedTeaching[]) => list.reduce((sum, t) => sum + [...occurrencesOf(t), ...holidayCredits(t, planning, holidays)]
      .reduce((n, o) => n + o.slots.length, 0), 0) / 2;
    const fixed = djOf(courses);
    // Détail par partie (Cours / TD…) : les cours fixés sans partie sont comptés sur la première partie.
    const parts = subjectParts(subject);
    const byPart = parts.length > 1 ? parts.map((part, i) => {
      const done = djOf(courses.filter(t => t.modalityId === part.id || (i === 0 && !t.modalityId)));
      return { name: part.name, volume: part.volume, fixed: done, remaining: Math.max(0, part.volume - done) };
    }) : [];
    const days = new Set(courses.flatMap(t => [...occurrencesOf(t), ...holidayCredits(t, planning, holidays)].map(o => o.date))).size;
    // Jours fériés tombant dans les cours fixés : réputés enseignés (comptés, sans séance placée).
    const skippedHolidays = [...new Set(courses.flatMap(t => holidayCredits(t, planning, holidays).map(o => o.date)))]
      .sort()
      .map(d => `${d.slice(8, 10)}/${d.slice(5, 7)} (${holidays.find(h => h.date === d)?.name})`);
    return { fixed, remaining: Math.max(0, (subject.volume || 0) - fixed), excess: fixed > (subject.volume || 0), byPart, days, skippedHolidays };
  };

  return (
    <div className="page simple-page">
      <div className="page-scroll">
        <PageHeader
          step="3"
          title="Programmation fixe"
          subtitle={planning.cycle === "CPI"
            ? "Renseignez les vacances et les événements du cycle préparatoire intégré."
            : "Définissez les périodes et les enseignements qui doivent être placés à des dates fixes."}
          totalSteps={planning.cycle === "CPI" ? 4 : 5}
        />

        {planning.cycle === "CPI" && (
          <div className="cpi-generation-note">
            <b>Génération CPI par règles fixes</b>
            <p>
              Le CPI passe directement à la génération, sans étape de disponibilité des professeurs.
              Les semaines sont construites par le solveur CPI à partir des modèles des plannings de
              référence. Renseignez ici uniquement les vacances et les événements : un événement placé
              sur une demi-journée laisse l'autre demi-journée libre pour une autre activité ou une matière.
            </p>
          </div>
        )}

        <section className="panel">
          <div className="section-title">
            <span>01</span>
            <div>
              <h2>Programmation des vacances</h2>
              <p>Ajoutez toutes les périodes de vacances à respecter.</p>
            </div>
          </div>
          <div className={`form-grid${editingVacation !== null ? " editing-form" : ""}`} ref={vacationForm}>
            <Field label="Date de début">
              <input type="date" value={vacationStart} onChange={event => setVacationStart(event.target.value)} />
            </Field>
            <Field label="Date de fin">
              <input type="date" min={vacationStart} value={vacationEnd} onChange={event => setVacationEnd(event.target.value)} />
            </Field>
          </div>
          <div className="edit-actions">
            <button className="secondary spaced-button" type="button" onClick={saveVacation} disabled={!vacationStart || !vacationEnd || vacationStart > vacationEnd}>
              {editingVacation === null ? "＋ Ajouter une période de vacances" : `Enregistrer les modifications (période ${editingVacation + 1})`}
            </button>
            {editingVacation !== null && <button className="text-button" type="button" onClick={resetVacationForm}>Annuler</button>}
          </div>
          {planning.vacations.map((vacation, index) => (
            <div className={`fixed-item-row${editingVacation === index ? " editing-row" : ""}`} key={index}>
              <div><b>Période {index + 1}</b><small>{vacation.start} → {vacation.end}</small></div>
              <div className="row-actions">
                <button className="text-button" type="button" onClick={() => editVacation(index)}>Modifier</button>
                <button className="text-button danger" type="button" onClick={() => { setPlanning({ ...planning, vacations: planning.vacations.filter((_, i) => i !== index) }); resetVacationForm(); }}>
                  Supprimer
                </button>
              </div>
            </div>
          ))}
        </section>

        <section className="panel">
          <div className="section-title">
            <span>02</span>
            <div>
              <h2>Programmation des événements</h2>
              <p>Ajoutez les événements à prendre en compte dans le calendrier.</p>
            </div>
          </div>
          <div className={`form-grid${editingEventId !== null ? " editing-form" : ""}`} ref={eventForm}>
            <Field label="Nom de l'événement">
              <input value={eventName} onChange={event => setEventName(event.target.value)} placeholder="Ex. Examens, soutenances..." />
            </Field>
            <Field label="Date de début">
              <input type="date" value={eventStart} onChange={event => setEventStart(event.target.value)} />
            </Field>
            <Field label="Date de fin">
              <input type="date" min={eventStart} value={eventEnd} onChange={event => setEventEnd(event.target.value)} />
            </Field>
            <Field label="Occupation de la journée"><select value={eventHalfDay} onChange={e => setEventHalfDay(e.target.value as HalfDay)}>{Object.entries(halfDayLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></Field>
          </div>
          <div className="edit-actions">
            <button className="secondary spaced-button" type="button" onClick={addEvent} disabled={!eventName.trim() || !eventStart || !eventEnd || eventStart > eventEnd}>
              {editingEventId === null ? "＋ Ajouter cet événement" : "Enregistrer les modifications"}
            </button>
            {editingEventId !== null && <button className="text-button" type="button" onClick={resetEventForm}>Annuler</button>}
          </div>
          {planning.events.map(item => (
            <div className={`fixed-item-row${editingEventId === item.id ? " editing-row" : ""}`} key={item.id}>
              <div><b>{item.name}</b><small>{item.start} → {item.end} · {halfDayLabels[item.halfDay]}</small></div>
              <div className="row-actions">
                <button className="text-button" type="button" onClick={() => editEvent(item)}>Modifier</button>
                <button className="text-button danger" type="button" onClick={() => { setPlanning({ ...planning, events: planning.events.filter(event => event.id !== item.id) }); if (editingEventId === item.id) resetEventForm(); }}>Supprimer</button>
              </div>
            </div>
          ))}
        </section>

        {planning.cycle !== "CPI" && <section className="panel">
          <div className="section-title">
            <span>03</span>
            <div>
              <h2>Enseignement fixe</h2>
              <p>Cours ou évaluations dont la date et les créneaux sont imposés au solveur (contraintes strictes).</p>
            </div>
          </div>
          {subjects.length === 0 ? (
            <p className="muted">Aucune matière n'a été sélectionnée à l'étape précédente.</p>
          ) : (
            <div ref={teachingForm} className={editingTeachingId !== null ? "editing-form" : ""}>
              <div className="form-grid">
                <Field label="Matière">
                  <select value={teachingSubjectId} onChange={event => { setTeachingSubjectId(event.target.value); setTeachingPart(""); }}>
                    {subjects.map(subject => <option key={subject.id} value={subject.id}>{subject.name}</option>)}
                  </select>
                </Field>
                <Field label="Type de fixation">
                  <select value={teachingKind} onChange={event => { setTeachingKind(event.target.value as "course" | "evaluation"); setTeachingError(""); }}>
                    <option value="course">Cours</option>
                    <option value="evaluation">Évaluation</option>
                  </select>
                </Field>
                {teachingKind === "evaluation" ? (
                  <Field label="Type d'évaluation">
                    <select value={evaluationType} onChange={event => setEvaluationType(event.target.value as FixedEvaluationType)}>
                      {Object.entries(fixedEvaluationLabels).map(([value, label]) => <option key={value} value={value}>{label === "DS" ? "DS (devoir surveillé)" : label}</option>)}
                    </select>
                  </Field>
                ) : (
                  <Field label="Récurrence">
                    <select value={teachingMode} onChange={event => { setTeachingMode(event.target.value as FixedTeaching["mode"]); setTeachingError(""); }}>
                      <option value="date">Date précise</option>
                      <option value="day">Chaque semaine</option>
                      <option value="biweekly">Un jour toutes les 2 semaines</option>
                      <option value="monthly">Un jour par mois</option>
                      <option value="period">Période (tous les jours ouvrés)</option>
                    </select>
                  </Field>
                )}
                {teachingKind === "course" && (() => {
                  const subject = subjects.find(item => item.id === Number(teachingSubjectId));
                  const parts = subject ? subjectParts(subject) : [];
                  return parts.length > 1 ? (
                    <Field label="Partie de la matière">
                      <select value={teachingPart || parts[0].id} onChange={event => setTeachingPart(event.target.value)}>
                        {parts.map(part => <option key={part.id} value={part.id}>{part.name} ({part.volume} DJ)</option>)}
                      </select>
                    </Field>
                  ) : null;
                })()}
                <Field label="Créneaux">
                  <select value={teachingSlots} onChange={event => setTeachingSlots(event.target.value)}>
                    {slotChoices.map(choice => <option key={choice.value} value={choice.value}>{choice.label}</option>)}
                  </select>
                </Field>
              </div>
              {mode === "date" && (
                <Field label={teachingKind === "evaluation" ? "Date de l'évaluation" : "Date du cours"}>
                  <input type="date" min={planning.start} max={planning.end} value={teachingDate} onChange={e => setTeachingDate(e.target.value)} />
                </Field>
              )}
              {(mode === "day" || mode === "biweekly" || mode === "monthly") && (
                <Field label="Jour fixe">
                  <select value={teachingDay} onChange={event => setTeachingDay(event.target.value)}>
                    {["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi"].map(day => <option key={day}>{day}</option>)}
                  </select>
                </Field>
              )}
              {mode === "period" && (
                <div className="form-grid">
                  <Field label="Date de début">
                    <input type="date" value={teachingStart} onChange={event => setTeachingStart(event.target.value)} />
                  </Field>
                  <Field label="Date de fin">
                    <input type="date" min={teachingStart} value={teachingEnd} onChange={event => setTeachingEnd(event.target.value)} />
                  </Field>
                </div>
              )}
              {mode === "biweekly" && <Field label="Première date (doit correspondre au jour fixe)"><input type="date" min={planning.start} max={planning.end} value={teachingAnchor} onChange={e => setTeachingAnchor(e.target.value)} /></Field>}
              {mode === "monthly" && <Field label="Occurrence du jour dans le mois"><select value={teachingMonthWeek} onChange={e => setTeachingMonthWeek(Number(e.target.value))}>{[1,2,3,4].map(n => <option key={n} value={n}>{monthWeekLabel(n)} {teachingDay} du mois</option>)}</select></Field>}
              <p className="muted">
                {teachingKind === "course"
                  ? "Un enseignement fixé se comporte comme un événement fixe : il est placé exactement aux dates et créneaux indiqués, sans comparaison avec son volume, et le solveur ne le programme plus ailleurs. Une demi-journée qui tombe un jour férié est comptée comme enseignée."
                  : "L'évaluation est placée à cette date et n'est jamais déplacée. Elle ne retire aucun cours de la matière."}
              </p>
              {teachingError && <p className="auth-error">{teachingError}</p>}
              <div className="edit-actions">
                <button className="secondary spaced-button" type="button" onClick={addFixedTeaching}>
                  {editingTeachingId === null ? "＋ Ajouter cette programmation" : "Enregistrer les modifications"}
                </button>
                {editingTeachingId !== null && <button className="text-button" type="button" onClick={resetTeachingForm}>Annuler</button>}
              </div>
            </div>
          )}
          {subjects.filter(subject => planning.fixedTeachings.some(t => t.subjectId === subject.id)).map(subject => {
            const cover = coverage(subject);
            return (
              <div className="fixed-subject-card" key={subject.id}>
                <h3>{subject.name}</h3>
                {cover.fixed > 0 && (
                  <p className="muted">
                    Enseignement fixé : {cover.fixed} DJ sur {cover.days} jour(s), placé uniquement aux dates indiquées
                    (comme un événement fixe) ; le solveur ne le programme pas ailleurs.
                    {remainingToPlace(subject, planning) > 0 ? ` Parties non fixées restant à programmer : ${remainingToPlace(subject, planning)} DJ.` : ""}
                    {cover.skippedHolidays.length ? ` Jours fériés comptés comme enseignés : ${cover.skippedHolidays.join(", ")}.` : ""}
                  </p>
                )}
                {planning.fixedTeachings.filter(t => t.subjectId === subject.id).map(item => <div className={`fixed-period-row${editingTeachingId === item.id ? " editing-row" : ""}`} key={item.id}>
                  <span>{describe(item)}</span>
                  <div className="row-actions">
                    <button className="text-button" type="button" onClick={() => editTeaching(item)}>Modifier</button>
                    <button className="text-button danger" type="button" onClick={() => { setPlanning({ ...planning, fixedTeachings: planning.fixedTeachings.filter(t => t.id !== item.id) }); if (editingTeachingId === item.id) resetTeachingForm(); }}>Supprimer</button>
                  </div>
                </div>)}
              </div>
            );
          })}
        </section>}

        <div className="action-row">
          <span />
          {planning.cycle === "CPI" ? (
            <button
              className="primary"
              onClick={onGenerateCpi}
              disabled={!planning.start || !planning.end || planning.start > planning.end || !subjects.length}
            >
              Générer le planning <ArrowIcon />
            </button>
          ) : (
            <button className="primary" onClick={onNext}>Continuer <ArrowIcon /></button>
          )}
        </div>
      </div>
    </div>
  );
}


function ProfessorAvailabilityPage({ planning, subjects, excluded, professors, setProfessors, teacherDirectory, onNext }: {
  planning: PlanningState; subjects: Subject[];
  /** Matières décochées automatiquement : entièrement fixées à l'étape 3 ou sans volume. */
  excluded: Subject[]; professors: ProfessorRecord[];
  setProfessors: (items: ProfessorRecord[] | ((items: ProfessorRecord[]) => ProfessorRecord[])) => void;
  teacherDirectory: Teacher[]; onNext: () => void;
}) {
  const [subjectId, setSubjectId] = useState(subjects[0] ? String(subjects[0].id) : "");
  const [mode, setMode] = useState<AvailabilityMode>("weekly");
  const [weekly, setWeekly] = useState<Record<string, boolean>>({});
  const [date, setDate] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [anchor, setAnchor] = useState("");
  const [monthWeek, setMonthWeek] = useState(1);
  const [period, setPeriod] = useState<DayPart>("both");
  const [successif, setSuccessif] = useState(false);
  const [successifPlage, setSuccessifPlage] = useState<DayPart>("both");
  const [preferencePlage, setPreferencePlage] = useState<"" | "morning" | "afternoon">("");
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");
  const days = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi"];
  const semesterCode = `S${(planning.semester.match(/\d+/) || [""])[0]}`;
  const subject = subjects.find(s => s.id === Number(subjectId));
  // Le professeur vient de la gestion des professeurs (« Matières affectées ») : aucune saisie ici.
  const teacher = teacherDirectory.find(t => subject && t.id === subject.professorId);
  const modeLabels: Record<AvailabilityMode, string> = { weekly: "Chaque semaine", biweekly: "Chaque 2 semaines", monthly: "Chaque mois", dates: "Date précise", period: "Période précise" };
  const validDate = (d: string) => !!d && d >= planning.start && d <= planning.end;
  const recordOf = (id: number) => professors.find(p => p.id === id);

  /** Une date ou un jour récurrent déjà entièrement couvert par une période saisie est redondant (règle d'union). */
  const coveredByPeriod = (list: ProfessorAvailability[], a: ProfessorAvailability) =>
    a.mode === "dates" && list.find(b => b.mode === "period" && b.start && b.end && a.date && a.date >= b.start && a.date <= b.end);

  const add = async () => {
    setError(""); setInfo("");
    if (!subject) { setError("Choisissez une matière."); return; }
    if (!teacher) { setError("Aucun professeur n'est affecté à cette matière : affectez-la dans Gestion des professeurs."); return; }
    if (mode === "biweekly" && !validDate(anchor)) { setError("Choisissez une date de référence dans le semestre."); return; }
    let additions: ProfessorAvailability[] = [];
    if (mode === "dates") {
      if (!validDate(date)) { setError("Choisissez une date comprise dans le semestre."); return; }
      additions = [{ id: Date.now(), mode, date, period }];
    } else if (mode === "period") {
      if (!validDate(start) || !validDate(end) || start > end) { setError("La période doit être comprise dans le semestre, la fin après le début."); return; }
      additions = [{ id: Date.now(), mode, start, end, period: "both" }];
    } else {
      additions = days.flatMap((weekday, i) => {
        const morning = !!weekly[`${weekday}|morning`], afternoon = !!weekly[`${weekday}|afternoon`];
        const part: DayPart | null = morning && afternoon ? "both" : morning ? "morning" : afternoon ? "afternoon" : null;
        return part ? [{ id: Date.now() + i, mode, weekday, period: part, anchor: mode === "biweekly" ? anchor : undefined, monthWeek: mode === "monthly" ? monthWeek : undefined }] : [];
      });
    }
    if (!additions.length) { setError("Sélectionnez au moins un créneau."); return; }
    if (successif) additions = additions.map(a => ({ ...a, successif: true, successif_plage: successifPlage }));
    if (preferencePlage) additions = additions.map(a => ({ ...a, preference_plage: preferencePlage }));
    const current = recordOf(teacher.id)?.availabilities || [];
    const fresh = additions.filter(a => !current.some(b => sameAvailability(a, b)));
    const redundant = fresh.filter(a => coveredByPeriod(current, a));
    const toSave = fresh.filter(a => !coveredByPeriod(current, a));
    if (!toSave.length) {
      setInfo(redundant.length ? "Cette date est déjà couverte par une période précise (disponible toute la journée) : rien à ajouter." : "Cette disponibilité est déjà enregistrée.");
      return;
    }
    // Enregistrement en base ; en cas d'échec, la disponibilité reste dans l'interface et part au solveur.
    const saved: ProfessorAvailability[] = [];
    let offline = false;
    for (const a of toSave) {
      try {
        const raw = await apiJson<any>("disponibilites-enseignants", "POST", availabilityToApi(a, teacher.id, semesterCode));
        saved.push({ ...a, id: Number(raw.id), serverId: Number(raw.id) });
      } catch {
        offline = true;
        saved.push(a);
      }
    }
    setProfessors(list => {
      const existing = list.find(p => p.id === teacher.id);
      return existing
        ? list.map(p => p.id === teacher.id ? { ...p, availabilities: [...p.availabilities, ...saved] } : p)
        : [...list, { id: teacher.id, name: teacherName(teacher), availabilities: saved }];
    });
    setWeekly({}); setDate("");
    setInfo([offline ? "Enregistrement en base impossible : disponibilité conservée pour ce planning uniquement." : "",
      redundant.length ? `${redundant.length} date(s) déjà couverte(s) par une période n'ont pas été ajoutées.` : ""].filter(Boolean).join(" "));
  };

  const removeAvailability = async (professorId: number, a: ProfessorAvailability) => {
    if (a.serverId) {
      try { await apiJson(`disponibilites-enseignants/${a.serverId}`, "DELETE"); }
      catch (e) { setError(`Suppression impossible : ${e instanceof Error ? e.message : "erreur inconnue"}`); return; }
    }
    setProfessors(list => list.map(p => p.id === professorId ? { ...p, availabilities: p.availabilities.filter(x => x.id !== a.id) } : p));
  };

  const toggleSlot = (weekday: string, slot: DayPart, checked: boolean) => {
    const next = { ...weekly };
    if (slot === "both") { next[`${weekday}|morning`] = checked; next[`${weekday}|afternoon`] = checked; }
    else next[`${weekday}|${slot}`] = checked;
    setWeekly(next);
  };

  // Professeurs concernés par le planning : ceux des matières sélectionnées.
  const involved = teacherDirectory.filter(t => subjects.some(s => s.professorId === t.id));
  const withoutTeacher = subjects.filter(s => !teacherDirectory.some(t => t.id === s.professorId));

  return <div className="page simple-page"><div className="page-scroll">
    <PageHeader step="4" title="Disponibilité des professeurs" subtitle="Choisissez une matière : son professeur est retrouvé automatiquement. Renseignez ses créneaux de disponibilité." />
    <div className="cpi-generation-note">
      <b>Règle de disponibilité</b>
      <p>Un professeur sans aucune disponibilité saisie est disponible à tout moment. Dès qu'une disponibilité est saisie,
        il n'est disponible que sur l'ensemble des créneaux saisis (jours récurrents, dates précises et périodes s'additionnent).
        Les disponibilités ponctuelles (période précise, date précise, chaque mois) sont prioritaires : le solveur les remplit
        d'abord, puis complète sur les autres créneaux disponibles.</p>
    </div>
    <section className="panel">
      <div className="section-title"><span>01</span><div><h2>Matière et professeur</h2><p>Le professeur affecté à la matière s'affiche automatiquement.</p></div></div>
      <div className="form-grid">
        <Field label="Matière sélectionnée"><select value={subjectId} onChange={e => { setSubjectId(e.target.value); setError(""); setInfo(""); }}>{subjects.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
        <Field label="Professeur affecté"><input readOnly value={teacher ? teacherName(teacher) : "Aucun professeur affecté"} /></Field>
      </div>
      {excluded.length > 0 && <p className="muted">Décochées automatiquement, aucune disponibilité à saisir (entièrement fixées à l'étape 3 ou sans volume) : {excluded.map(s => s.name).join(", ")}.</p>}
      {subject && !teacher && <p className="auth-error">Affectez d'abord cette matière à un professeur dans Gestion des professeurs (Matières affectées).</p>}
    </section>
    <section className="panel">
      <div className="section-title"><span>02</span><div><h2>Disponibilité</h2><p>Par jour (matin, après-midi ou journée complète), à une date précise ou sur une période précise.</p></div></div>
      <Field label="Type de disponibilité"><select value={mode} onChange={e => { setMode(e.target.value as AvailabilityMode); setWeekly({}); setError(""); setInfo(""); }}>{Object.entries(modeLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></Field>
      {mode === "biweekly" && <Field label="Date de référence de la première semaine disponible"><input type="date" min={planning.start} max={planning.end} value={anchor} onChange={e => setAnchor(e.target.value)} /></Field>}
      {mode === "monthly" && <Field label="Occurrence des jours choisis dans le mois"><select value={monthWeek} onChange={e => setMonthWeek(Number(e.target.value))}>{[1,2,3,4].map(n => <option key={n} value={n}>{monthWeekLabel(n)} jour correspondant du mois</option>)}</select></Field>}
      {(mode === "weekly" || mode === "biweekly" || mode === "monthly") && <div className="prof-week-grid"><div className="prof-week-head"><span>Période</span>{days.map(d => <b key={d}>{d}</b>)}</div>{(["morning", "afternoon", "both"] as const).map(slot => <div className="prof-week-row" key={slot}><b>{dayPartLabels[slot]}</b>{days.map(day => {
        const checked = slot === "both" ? !!weekly[`${day}|morning`] && !!weekly[`${day}|afternoon`] : !!weekly[`${day}|${slot}`];
        return <label key={day}><input aria-label={`${day} ${dayPartLabels[slot].toLowerCase()}`} type="checkbox" checked={checked} onChange={e => toggleSlot(day, slot, e.target.checked)} /></label>;
      })}</div>)}</div>}
      {mode === "dates" && <div className="form-grid spaced-button"><Field label="Date disponible"><input type="date" min={planning.start} max={planning.end} value={date} onChange={e => setDate(e.target.value)} /></Field><Field label="Créneau"><select value={period} onChange={e => setPeriod(e.target.value as DayPart)}>{(Object.keys(dayPartLabels) as DayPart[]).map(p => <option key={p} value={p}>{dayPartLabels[p]}</option>)}</select></Field></div>}
      {mode === "period" && <>
        <div className="form-grid spaced-button"><Field label="Date de début"><input type="date" min={planning.start} max={planning.end} value={start} onChange={e => setStart(e.target.value)} /></Field><Field label="Date de fin"><input type="date" min={start || planning.start} max={planning.end} value={end} onChange={e => setEnd(e.target.value)} /></Field></div>
        <p className="muted">Le professeur est disponible toute la journée, chaque jour ouvré de la période (dates incluses).</p>
      </>}
      <div className="successif-pref">
        <Field label="Préférence horaire des séances">
          <select value={preferencePlage} onChange={e => setPreferencePlage(e.target.value as "" | "morning" | "afternoon")}>
            <option value="">Indifférent</option>
            <option value="morning">Plutôt le matin</option>
            <option value="afternoon">Plutôt l'après-midi</option>
          </select>
        </Field>
        <label className="checkbox-line"><input type="checkbox" checked={successif} onChange={e => setSuccessif(e.target.checked)} />
          Préférence : programmer les séances successivement sur ces jours</label>
        {successif && <Field label="Demi-journée privilégiée"><select value={successifPlage} onChange={e => setSuccessifPlage(e.target.value as DayPart)}>
          {(Object.keys(dayPartLabels) as DayPart[]).map(p => <option key={p} value={p}>{dayPartLabels[p]}</option>)}</select></Field>}
        <p className="muted">Préférences souples : le solveur les suit autant que possible (par exemple séances l'après-midi,
          ou jeudi puis vendredi le matin), sans sortir des disponibilités saisies.</p>
      </div>
      {error && <p className="auth-error">{error}</p>}
      {info && <p className="muted" role="status">{info}</p>}
      <button className="secondary spaced-button" type="button" disabled={!teacher} onClick={add}>＋ Ajouter cette disponibilité</button>
    </section>
    <section className="panel"><div className="section-title"><span>03</span><div><h2>Professeurs du planning</h2><p>Disponibilités enregistrées pour {semesterCode}, par professeur.</p></div></div>
      {!involved.length ? <p className="muted">Aucune matière sélectionnée n'a de professeur affecté.</p> : involved.map(t => {
        const record = recordOf(t.id);
        const taught = subjects.filter(s => s.professorId === t.id).map(s => s.name).join(" · ");
        return <div className="fixed-item-row" key={t.id}><div><b>{teacherName(t)}</b><small>{taught}</small>
          {!record?.availabilities.length ? <small>Aucune disponibilité saisie : disponible à tout moment.</small> : record.availabilities.map(a => <small key={a.id}>{availabilityLabel(a)} <button className="text-button danger" type="button" onClick={() => removeAvailability(t.id, a)}>Retirer</button></small>)}
        </div></div>;
      })}
      {withoutTeacher.length > 0 && <p className="auth-error">Sans professeur affecté (le solveur les signalera) : {withoutTeacher.map(s => s.name).join(", ")}.</p>}
    </section>
    <div className="action-row"><span/><button className="primary" onClick={onNext}>Continuer <ArrowIcon/></button></div>
  </div></div>;
}
function PreviewPage({
  planning,
  trame,
  onValidate,
}: {
  planning: PlanningState;
  trame: any;
  onValidate: () => void;
}) {
  const [exporting, setExporting] = useState(false);

  const exportExcel = async () => {
    if (!trame?.days?.length) {
      alert("Aucune trame à exporter. Vérifiez les dates du planning.");
      return;
    }

    setExporting(true);

    try {
      // Le classeur est construit directement ici : aucun modèle rempli ou
      // fichier externe n'est nécessaire. Cela évite les problèmes de fusion
      // et de chargement du modèle Excel précédent.
      const workbook = new ExcelJS.Workbook();
      workbook.creator = "Planificateur AI";
      workbook.subject = `${planning.cycle === "CPI" ? "Planning CPI" : "Trame"} ${planning.semester} - ${planning.cycle}`;
      workbook.created = new Date();
      workbook.modified = new Date();

      const worksheet = workbook.addWorksheet(trame.templateSheet || "Trame", {
        views: [{ state: "frozen", ySplit: 1 }],
        pageSetup: {
          paperSize: 9,
          orientation: "landscape",
          fitToPage: true,
          fitToWidth: 1,
          fitToHeight: 0,
          horizontalDpi: 300,
          verticalDpi: 300,
          margins: {
            left: 0.25,
            right: 0.25,
            top: 0.5,
            bottom: 0.5,
            header: 0.2,
            footer: 0.2,
          },
        },
      });

      const monthNames = [
        "JANVIER", "FÉVRIER", "MARS", "AVRIL", "MAI", "JUIN",
        "JUILLET", "AOÛT", "SEPTEMBRE", "OCTOBRE", "NOVEMBRE", "DÉCEMBRE",
      ];
      const weekdayLetters = ["D", "L", "M", "M", "J", "V", "S"];
      const start = new Date(`${trame.start}T12:00:00`);
      const end = new Date(`${trame.end}T12:00:00`);

      if (
        Number.isNaN(start.getTime()) ||
        Number.isNaN(end.getTime()) ||
        start > end
      ) {
        throw new Error("Les dates de début et de fin de la trame sont invalides.");
      }

      const semesterMonths: { year: number; month: number }[] = [];
      const cursor = new Date(start.getFullYear(), start.getMonth(), 1, 12);
      while (cursor <= end) {
        semesterMonths.push({ year: cursor.getFullYear(), month: cursor.getMonth() });
        cursor.setMonth(cursor.getMonth() + 1);
      }

      // Six colonnes par mois : numéro du jour, initiale du jour,
      // puis quatre créneaux indépendants destinés aux futurs cours.
      const dayByDate = new Map<string, any>(
        trame.days.map((day: any) => [day.date, day])
      );
      const thinBorder = {
        top: { style: "thin" as const, color: { argb: "FF9AA7B4" } },
        left: { style: "thin" as const, color: { argb: "FF9AA7B4" } },
        bottom: { style: "thin" as const, color: { argb: "FF9AA7B4" } },
        right: { style: "thin" as const, color: { argb: "FF9AA7B4" } },
      };
      // Planning calculé par un solveur : les matières sont écrites dans leurs créneaux.
      const planningRempli = trame.days.some((day: any) =>
        !jourBloque(day) && (day.slots || []).some((slot: string, i: number) => slot && !creneauEvenement(day, i)));
      // Code couleur EMINES (voir utils/couleurs.ts).
      const fillByType: Record<string, string> = {
        weekend: `FF${COULEURS.weekend}`,
        holiday: `FF${COULEURS.ferie}`,
        vacation: `FF${COULEURS.vacances}`,
        event: `FF${COULEURS.evenement}`,
        fixed: `FF${COULEURS.fixe}`,
      };
      const fondBloc = (type: string, label: string) =>
        type === "holiday" ? `FF${couleurFerie(label)}` : type === "event" ? `FF${couleurEvenement(label)}` : fillByType[type];

      semesterMonths.forEach(({ year, month }, monthIndex) => {
        const firstCol = monthIndex * 6 + 1;
        const lastCol = firstCol + 5;

        // En-tête mensuel fusionné sur les six colonnes.
        worksheet.mergeCells(1, firstCol, 1, lastCol);
        worksheet.getRow(1).height = 28;
        const monthHeader = worksheet.getCell(1, firstCol);
        monthHeader.value = `${monthNames[month]} ${year}`;
        monthHeader.font = {
          name: "Arial",
          size: 12,
          bold: true,
          color: { argb: `FF${COULEURS.texte}` },
        };
        monthHeader.alignment = { horizontal: "center", vertical: "middle" };
        monthHeader.fill = {
          type: "pattern",
          pattern: "solid",
          fgColor: { argb: `FF${COULEURS.entete}` },
        };
        monthHeader.border = {
          top: { style: "medium", color: { argb: "FF000000" } },
          left: { style: "medium", color: { argb: "FF000000" } },
          bottom: { style: "medium", color: { argb: "FF000000" } },
          right: { style: "medium", color: { argb: "FF000000" } },
        };

        worksheet.getColumn(firstCol).width = 4.5;
        worksheet.getColumn(firstCol + 1).width = 4.5;
        for (let col = firstCol + 2; col <= lastCol; col++) {
          worksheet.getColumn(col).width = 15;
        }

        for (let dayNumber = 1; dayNumber <= 31; dayNumber++) {
          const row = dayNumber + 1;
          const current = new Date(year, month, dayNumber, 12);
          const existsInMonth = current.getMonth() === month;
          const dateKey = `${year}-${String(month + 1).padStart(2, "0")}-${String(dayNumber).padStart(2, "0")}`;
          const inSelectedPeriod = existsInMonth && current >= start && current <= end;
          const day = inSelectedPeriod ? dayByDate.get(dateKey) : undefined;

          worksheet.getRow(row).height = planningRempli ? 30 : 22;

          for (let col = firstCol; col <= lastCol; col++) {
            const cell = worksheet.getCell(row, col);
            cell.border = thinBorder;
            cell.font = { name: "Arial", size: 9, color: { argb: "FF000000" } };
            cell.alignment = {
              horizontal: col <= firstCol + 1 ? "center" : "left",
              vertical: "middle",
              wrapText: true,
            };
            cell.fill = {
              type: "pattern",
              pattern: "solid",
              fgColor: { argb: "FFFFFFFF" },
            };
          }

          if (!inSelectedPeriod) continue;

          worksheet.getCell(row, firstCol).value = dayNumber;
          worksheet.getCell(row, firstCol + 1).value = weekdayLetters[current.getDay()];

          // Un événement d'une demi-journée ne colore que sa moitié (bloc fusionné plus bas).
          const fillColor = day && (day.type !== "event" || jourBloque(day)) ? fondBloc(day.type, day.label || "") : undefined;
          if (fillColor) {
            for (let col = firstCol; col <= lastCol; col++) {
              worksheet.getCell(row, col).fill = {
                type: "pattern",
                pattern: "solid",
                fgColor: { argb: fillColor },
              };
            }
          }

        }
      });

      // Construire les zones fusionnées des périodes bloquées.
      // Les fusions restent limitées aux quatre colonnes d'activités :
      // les colonnes numéro et jour restent toujours indépendantes.
      type MergeBlock = {
        startDate: string;
        endDate: string;
        label: string;
        type: "vacation" | "holiday" | "event" | "fixed";
        halfDay?: "morning" | "afternoon" | "both";
      };

      const mergeBlocks: MergeBlock[] = [];

      // Vacances et événements : une seule fusion verticale par période,
      // séparée par mois pour respecter la disposition du calendrier.
      for (const type of ["vacation", "event"] as const) {
        const candidates = trame.days
          .filter((item: any) => item.type === type && item.label)
          .sort((a: any, b: any) => a.date.localeCompare(b.date));

        let group: any[] = [];
        const flushGroup = () => {
          if (!group.length) return;
          mergeBlocks.push({
            startDate: group[0].date,
            endDate: group[group.length - 1].date,
            label: group[0].label,
            type,
            halfDay: type === "event" ? (group[0].halfDay || "both") : "both",
          });
          group = [];
        };

        for (const item of candidates) {
          const previous = group[group.length - 1];
          const sameMonth = previous && item.date.slice(0, 7) === previous.date.slice(0, 7);
          const consecutive = previous &&
            (new Date(`${item.date}T12:00:00`).getTime() -
             new Date(`${previous.date}T12:00:00`).getTime()) === 86400000;
          const sameBlock = previous &&
            item.label === previous.label &&
            (type !== "event" || (item.halfDay || "both") === (previous.halfDay || "both"));

          if (previous && sameMonth && consecutive && sameBlock) {
            group.push(item);
          } else {
            flushGroup();
            group.push(item);
          }
        }
        flushGroup();
      }

      // Chaque jour férié constitue son propre bloc fusionné sur quatre cellules.
      for (const item of trame.days.filter((day: any) => day.type === "holiday" && day.label)) {
        mergeBlocks.push({
          startDate: item.date,
          endDate: item.date,
          label: item.label,
          type: "holiday",
          halfDay: "both",
        });
      }

      // Afficher également les enseignements fixés dans les cellules fusionnées.
      const fixedLabelsByDate = new Map<string, string[]>();
      const protectedDates = new Set(
        trame.days
          .filter((day: any) => ["vacation", "holiday", "event"].includes(day.type))
          .map((day: any) => day.date)
      );

      const addFixedLabel = (date: string, label: string) => {
        if (protectedDates.has(date)) return;
        const labels = fixedLabelsByDate.get(date) || [];
        if (!labels.includes(label)) labels.push(label);
        fixedLabelsByDate.set(date, labels);
      };

      // Quand le planning est rempli, les enseignements fixés figurent déjà dans les créneaux.
      for (const teaching of planningRempli ? [] : planning.fixedTeachings || []) {
        for (const occurrence of fixedTeachingOccurrences(teaching, planning, trame.holidays || [])) {
          addFixedLabel(occurrence.date, fixedTeachingLabel(teaching));
        }
      }

      // Regrouper les jours consécutifs portant le même enseignement fixé.
      const fixedDays = [...fixedLabelsByDate.entries()]
        .map(([date, labels]) => ({ date, label: labels.join("\n") }))
        .sort((a, b) => a.date.localeCompare(b.date));
      let fixedGroup: typeof fixedDays = [];
      const flushFixedGroup = () => {
        if (!fixedGroup.length) return;
        mergeBlocks.push({
          startDate: fixedGroup[0].date,
          endDate: fixedGroup[fixedGroup.length - 1].date,
          label: fixedGroup[0].label,
          type: "fixed",
          halfDay: "both",
        });
        fixedGroup = [];
      };
      for (const item of fixedDays) {
        const previous = fixedGroup[fixedGroup.length - 1];
        const sameMonth = previous && item.date.slice(0, 7) === previous.date.slice(0, 7);
        const consecutive = previous &&
          (new Date(`${item.date}T12:00:00`).getTime() -
           new Date(`${previous.date}T12:00:00`).getTime()) === 86400000;
        if (previous && sameMonth && consecutive && previous.label === item.label) {
          fixedGroup.push(item);
        } else {
          flushFixedGroup();
          fixedGroup.push(item);
        }
      }
      flushFixedGroup();

      // Fusionner les cellules d'activités et écrire chaque libellé une seule fois.
      for (const block of mergeBlocks) {
        const blockStart = new Date(`${block.startDate}T12:00:00`);
        const blockEnd = new Date(`${block.endDate}T12:00:00`);
        const monthKey = block.startDate.slice(0, 7);
        if (block.endDate.slice(0, 7) !== monthKey) continue;

        const monthIndex = semesterMonths.findIndex(
          item => `${item.year}-${String(item.month + 1).padStart(2, "0")}` === monthKey
        );
        if (monthIndex < 0) continue;

        const firstCol = monthIndex * 6 + 1;
        const rowStart = blockStart.getDate() + 1;
        const rowEnd = blockEnd.getDate() + 1;
        let firstActivityCol = firstCol + 2;
        let lastActivityCol = firstCol + 5;

        if (block.type === "event") {
          if (block.halfDay === "morning") lastActivityCol = firstCol + 3;
          if (block.halfDay === "afternoon") firstActivityCol = firstCol + 4;
        }

        const fillColor = fondBloc(block.type, block.label) || `FF${COULEURS.fixe}`;
        for (let row = rowStart; row <= rowEnd; row++) {
          for (let col = firstActivityCol; col <= lastActivityCol; col++) {
            const cell = worksheet.getCell(row, col);
            cell.fill = {
              type: "pattern",
              pattern: "solid",
              fgColor: { argb: fillColor },
            };
            cell.border = thinBorder;
          }
        }

        worksheet.mergeCells(rowStart, firstActivityCol, rowEnd, lastActivityCol);
        const mergedCell = worksheet.getCell(rowStart, firstActivityCol);
        mergedCell.value = block.label;
        mergedCell.font = {
          name: "Arial",
          size: 9,
          bold: block.type === "holiday",
          color: { argb: `FF${texteCellule(block.label)}` },
        };
        mergedCell.alignment = {
          horizontal: "center",
          vertical: "middle",
          wrapText: true,
        };
        mergedCell.fill = {
          type: "pattern",
          pattern: "solid",
          fgColor: { argb: fillColor },
        };
      }

      // Matières placées : une cellule par créneau, fusionnée quand la même
      // matière occupe des créneaux voisins de la même demi-journée.
      if (planningRempli) {
        const groupes = groupesJournees(trame.days);
        for (const day of trame.days) {
          if (jourBloque(day) || day.type === "weekend") continue;
          if (groupes.get(day.date) === 0) continue;            // déjà couvert par la fusion du premier jour
          const monthIndex = semesterMonths.findIndex(item => item.year === day.year && item.month === day.month - 1);
          if (monthIndex < 0) continue;
          const firstCol = monthIndex * 6 + 1;
          const row = day.dayNumber + 1;
          for (const cellule of cellulesFusionnees(day)) {
            if (cellule.evenement || !cellule.libelle) continue;
            const evaluation = cellule.type === "evaluation";
            const colStart = firstCol + 2 + cellule.debut;
            const colEnd = colStart + cellule.taille - 1;
            const rowEnd = row + Math.max(1, groupes.get(day.date) || 1) - 1;   // journées consécutives
            if (colEnd > colStart || rowEnd > row) worksheet.mergeCells(row, colStart, rowEnd, colEnd);
            const cell = worksheet.getCell(row, colStart);
            cell.value = cellule.libelle;
            cell.font = { name: "Arial", size: 8, bold: evaluation, color: { argb: `FF${texteCellule(cellule.libelle)}` } };
            cell.alignment = { horizontal: "center", vertical: "middle", wrapText: true };
            cell.fill = { type: "pattern", pattern: "solid", fgColor: { argb: `FF${fondCellule(cellule.type, cellule.libelle)}` } };
            cell.border = thinBorder;
          }
        }
      }

      worksheet.properties.defaultRowHeight = 22;

      const buffer = await workbook.xlsx.writeBuffer();
      const blob = new Blob([buffer], {
        type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `${planning.cycle === "CPI" ? "Planning_CPI" : "Trame"}_${planning.semester.replace(/\s+/g, "_")}_${planning.cycle}.xlsx`;
      link.style.display = "none";
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1500);
    } catch (error) {
      console.error("Erreur export Excel :", error);
      alert(error instanceof Error ? error.message : "Erreur lors de la création du fichier Excel.");
    } finally {
      setExporting(false);
    }
  };

  return (
    <div className="preview-page" id="apercu-planning">
      <div className="preview-toolbar">
        <div>
          <p className="eyebrow">
            {planning.cycle === "CPI" ? "Étape 4 sur 4 · Génération et aperçu" : "Étape 5 sur 5 · Génération et aperçu"}
          </p>
          <h1>
            {planning.cycle === "CPI"
              ? `Planning CPI généré · ${planning.semester}`
              : `${trame?.generationMode === "CI_SOLVEUR" ? "Planning généré" : "Trame vide"} · ${planning.cycle} · ${planning.semester}`}
          </h1>
        </div>

        <button
          className="secondary"
          onClick={exportExcel}
          disabled={!trame?.days?.length || exporting}
        >
          {exporting ? "Préparation Excel..." : "Télécharger Excel"}
        </button>

        <button className="primary" onClick={onValidate}>
          Valider
        </button>
      </div>

      <section className="trame-preview-panel">
        <div className="trame-preview-heading">
          <div>
            <h2>{planning.cycle === "CPI" ? "PLANNING CPI" : "TRAME DU SEMESTRE"}</h2>
            <p>Du {planning.start} au {planning.end} · {trame?.days?.length ?? 0} jours</p>
          </div>
          <Legend />
        </div>
        {trame?.days?.length ? (
          <TramePreviewGrid trame={trame} planning={planning} />
        ) : (
          <p className="muted">La trame n’a pas encore été générée. Revenez à l’étape précédente.</p>
        )}
      </section>
    </div>
  );
}

/** Regroupe les créneaux voisins identiques d'un jour (affichage et export Excel). */
type CelluleJour = { debut: number; taille: number; libelle: string; evenement: boolean; type: TypeCellule };
function cellulesFusionnees(day: any): CelluleJour[] {
  const cellules: CelluleJour[] = [];
  [0, 1, 2, 3].forEach(i => {
    const libelle = nettoyerLibelle(day.slots?.[i] || "");
    const evenement = creneauEvenement(day, i);
    const type = evenement ? "evenement" : typeCellule(libelle, day.slotTypes?.[i]);
    const precedente = cellules[cellules.length - 1];
    // Même matière sur des créneaux voisins (jusqu'à la journée entière) : une seule cellule.
    if (precedente && libelle && precedente.libelle === libelle && precedente.evenement === evenement
        && (!evenement || Math.floor(precedente.debut / 2) === Math.floor(i / 2))) precedente.taille += 1;
    else cellules.push({ debut: i, taille: 1, libelle, evenement, type });
  });
  return cellules;
}

/** Matière occupant toute la journée (une seule cellule sur les 4 créneaux), sinon "". */
function matiereJournee(day: any): string {
  if (!day || jourBloque(day) || day.type === "weekend") return "";
  const cellules = cellulesFusionnees(day);
  return cellules.length === 1 && cellules[0].taille === 4 && !cellules[0].evenement ? cellules[0].libelle : "";
}

/** Jours consécutifs (calendrier, même mois) où la même matière occupe toute la journée : regroupés pour
 *  n'écrire le nom qu'une fois. Renvoie, par date, le nombre de jours du groupe (premier jour) ou 0 (suite). */
function groupesJournees(days: any[]): Map<string, number> {
  const res = new Map<string, number>();
  const tri = [...days].sort((a, b) => a.date.localeCompare(b.date));
  let debut: any = null, precedent: any = null, n = 0;
  const fermer = () => { if (debut && n > 1) res.set(debut.date, n); };
  for (const day of tri) {
    const m = matiereJournee(day);
    const suite = m && precedent && matiereJournee(precedent) === m && day.date.slice(0, 7) === precedent.date.slice(0, 7)
      && (new Date(`${day.date}T12:00:00`).getTime() - new Date(`${precedent.date}T12:00:00`).getTime()) === 86400000;
    if (suite) { n += 1; res.set(day.date, 0); }
    else { fermer(); debut = m ? day : null; n = m ? 1 : 0; }
    precedent = day;
  }
  fermer();
  return res;
}

/** Couleur de fond d'une ligne de jour dans l'aperçu (code couleur EMINES). */
function fondJour(day: any): string | undefined {
  if (day.type === "weekend") return `#${COULEURS.weekend}`;
  if (day.type === "vacation") return `#${COULEURS.vacances}`;
  if (day.type === "holiday") return `#${couleurFerie(day.label || "")}`;
  if (day.type === "event" && jourBloque(day)) return `#${couleurEvenement(day.label || "")}`;
  return undefined;
}

function TramePreviewGrid({ trame, planning }: { trame: any; planning: PlanningState }) {
  const months = monthsInPeriod(planning.start, planning.end);
  const daysByDate = new Map<string, any>(trame.days.map((day: any) => [day.date, day]));
  const weekdayLetters = ["D", "L", "M", "M", "J", "V", "S"];
  const groupes = groupesJournees(trame.days);

  return (
    <div className="trame-preview-scroll">
      <div className="trame-preview-grid" style={{ gridTemplateColumns: `repeat(${months.length}, minmax(300px, 1fr))` }}>
        {months.map(({ year, month }) => {
          const count = new Date(year, month + 1, 0).getDate();
          return (
            <div className="trame-month-column" key={`${year}-${month}`}>
              <div className="trame-month-title">{monthNames[month]} {year}</div>
              <div className="trame-month-days">
                {Array.from({ length: 31 }, (_, index) => {
                  const dayNumber = index + 1;
                  if (dayNumber > count) return <div className="trame-day-row outside-month" key={dayNumber} />;
                  const date = new Date(year, month, dayNumber, 12);
                  const key = dateKey(date);
                  const day = daysByDate.get(key);
                  if (!day) return <div className="trame-day-row outside-period" key={key}><span /><span /><div className="trame-slots">{[0,1,2,3].map(slot => <i key={slot} />)}</div></div>;
                  return (
                    <div className={`trame-day-row ${day.type === "event" && !jourBloque(day) ? "normal" : day.type || "normal"}`} key={key}
                      style={fondJour(day) ? { background: fondJour(day) } : undefined}>
                      <span className="trame-day-number">{dayNumber}</span>
                      <span className="trame-day-letter">{day.weekdayLetter || weekdayLetters[date.getDay()]}</span>
                      <div className="trame-slots">
                        {day.label && jourBloque(day) && (day.type !== "event" || day.slots?.[0] === day.slots?.[2])
                          ? <b className="trame-day-label">{day.label}</b>
                          : day.slots?.some(Boolean)
                            ? cellulesFusionnees(day).map(c => (
                                <i key={c.debut} className={c.libelle ? `slot-filled slot-${c.type}` : ""}
                                  style={{ gridColumn: `${c.debut + 1} / span ${c.taille}`,
                                    ...(c.libelle ? { background: `#${fondCellule(c.type, c.libelle)}`, color: `#${texteCellule(c.libelle)}` } : {}),
                                    // suite d'un groupe de journées : la cellule recouvre la ligne du jour précédent
                                    ...(groupes.get(day.date) === 0 ? { marginTop: -1, position: "relative" as const } : {}) }}
                                  title={c.libelle}>{groupes.get(day.date) === 0 ? "" : c.libelle}</i>))
                          : day.slots?.length
                            ? [0,1,2,3].map(slot => <i key={slot} title={nettoyerLibelle(day.slots[slot] || "")}>{nettoyerLibelle(day.slots[slot] || "")}</i>)
                            : day.cpiSubjects?.length
                              ? <b className="trame-day-label cpi-subject-label">{day.cpiSubjects.join(" · ")}</b>
                              : [0,1,2,3].map(slot => <i key={slot} />)}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function Legend() {
  const pastille = (couleur: string) => ({ background: `#${couleur}`, border: "1px solid #999" });
  return <div className="legend">
    <span><i style={pastille(COULEURS.weekend)}/>Week-end / Vacances</span>
    <span><i style={pastille(COULEURS.ferie)}/>Jour férié</span>
    <span><i style={pastille(COULEURS.ferieReligieux)}/>Fête religieuse</span>
    <span><i style={pastille(COULEURS.evenement)}/>Événement / enseignement fixé</span>
    <span><i style={pastille(COULEURS.rattrapage)}/>Rattrapages</span>
    <span><i style={pastille(COULEURS.evaluation)}/>DS / Examen</span>
    <span><i style={pastille(COULEURS.cours)}/>Cours</span>
  </div>;
}

function ChatPanel({ title, initial, large, action }: { title: string; initial: string; large?: boolean; action?: ReactNode }) {
  const [messages, setMessages] = useState<ChatMessage[]>([{from:"assistant",text:initial}]);
  const [value, setValue] = useState("");
  const response = useMemo(()=>"C’est bien compris et ajouté aux contraintes du planning. Je vérifierai sa compatibilité lors du prochain calcul.",[]);
  const send = () => { if(!value.trim()) return; setMessages(m=>[...m,{from:"user",text:value},{from:"assistant",text:response}]); setValue(""); };
  return <aside className={`chat-panel ${large?"large":""}`}><div className="chat-header"><div className="ai-mark">AI</div><div><b>{title}</b><span><i/> En ligne</span></div></div><div className="messages">{messages.map((m,i)=><div key={i} className={`message ${m.from}`}><small>{m.from==="assistant"?"Assistant IA":"Vous"}</small><p>{m.text}</p></div>)}</div><div className="chat-composer">{action}<div className="composer-row"><textarea rows={2} value={value} onChange={e=>setValue(e.target.value)} onKeyDown={e=>{if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();send();}}} placeholder="Écrivez votre message…"/><button onClick={send} aria-label="Envoyer">↑</button></div><small>Entrée pour envoyer · Maj + Entrée pour une nouvelle ligne</small></div></aside>;
}

export default App;