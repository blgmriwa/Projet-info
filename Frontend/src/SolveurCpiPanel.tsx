import { useState } from "react";
import { creneauEvenement, jourBloque } from "./utils/trameGenerator";

/* ------------------------------------------------------------------ */
/* Frontend/src/SolveurCpiPanel.tsx — panneau du solveur CPI (S1 à S4)  */
/* Indépendant du panneau CI (SolveurPanel.tsx).                        */
/* ------------------------------------------------------------------ */
type ApiJson = <T = any>(endpoint: string, method?: string, data?: unknown) => Promise<T>;
type PlanningState = {
  cycle: string; semester: string; start: string; end: string;
  vacations: { start: string; end: string }[];
  events: { name: string; start: string; end: string; halfDay?: string }[];
};
type FixedTeaching = {
  subjectName: string; kind?: "course" | "evaluation"; evaluationType?: string; mode: string; modality?: string;
  day: string; date?: string; anchor?: string; monthWeek?: number; start: string; end: string; slots?: number[];
};
type Cellule = { type: string; code?: string; libelle: string };
export type ResultatCpi = {
  statut: string; controles: string[]; alertes: string[]; ecarts_calendrier?: string[]; causes: { regle: string; explication: string }[];
  verification: string[]; grilles: Record<string, Record<string, Cellule[]>>;
  semaines: Record<string, Record<string, string>>; annee_meneuse?: Record<string, string>;
  bilan_volumes: Record<string, Record<string, any>>; duree_s?: number;
};

export const nomSemestre = (s: string) => `S${(s.match(/\d+/) || [""])[0]}`;
const JUMEAU: Record<string, string> = { S1: "S3", S3: "S1", S2: "S4", S4: "S2" };
const CLE = (s: string) => `solveurCPI:${nomSemestre(s)}`;

/* Partie « un semestre » de la requête (format de solver_cpi/adapter.py). */
export function buildCpiSemestre(planning: PlanningState, fixedTeachings: FixedTeaching[] = []) {
  return {
    semestre: nomSemestre(planning.semester), debut: planning.start, fin: planning.end,
    vacances: planning.vacations,
    evenements: planning.events.map(e => ({ name: e.name, start: e.start, end: e.end, halfDay: e.halfDay || "both" })),
    // Programmation fixe (cours / évaluations à date et créneaux imposés) : voir solver_cpi/adapter.py
    fixes: fixedTeachings.map(f => ({
      nom: f.subjectName, nature: f.kind === "evaluation" ? "evaluation" : "cours", type_evaluation: f.evaluationType,
      mode: f.mode, date: f.date, day: f.day, anchor: f.anchor, monthWeek: f.monthWeek, start: f.start, end: f.end,
      creneaux: f.slots, modalite: f.modality,   // « TD groupe » -> TD Maths / TD Physique
    })),
    // volumes : par défaut ceux des légendes des PDF (patterns.VOLUMES_DEFAUT) ; les envoyer ici s'ils changent
  };
}

/* 1A et 2A d'une même période (S1+S3 ou S2+S4) sont résolus ensemble pour l'alternance des DS :
   chaque semestre lancé est mémorisé, et son jumeau mémorisé est ajouté à la requête. */
function buildPayload(partie: ReturnType<typeof buildCpiSemestre>, holidays: { date: string; name?: string }[]) {
  localStorage.setItem(CLE(partie.semestre), JSON.stringify(partie));
  const brut = localStorage.getItem(CLE(JUMEAU[partie.semestre] || ""));
  const jumeau = brut ? JSON.parse(brut) : null;
  return {
    payload: {
      semestres: jumeau ? [partie, jumeau] : [partie],
      feries: holidays.map(h => ({ date: h.date, label: h.name || "Férié" })),
    },
    jumeau: jumeau?.semestre as string | undefined,
  };
}

/* Remplit trame.days[].slots (4 créneaux) et cpiSubjects avec la grille du semestre affiché. */
export function appliquerGrilleCpi<T extends { semester: string; days: any[] }>(trame: T, res: ResultatCpi): T {
  const grille = res.grilles?.[nomSemestre(trame.semester)];
  if (!grille) return trame;
  return {
    ...trame, generationMode: "CPI_SOLVEUR",
    days: trame.days.map(d => {
      const ligne = grille[d.date];
      if (!ligne || jourBloque(d)) return d;
      // Demi-journée d'événement : l'événement garde sa moitié, la grille remplit l'autre.
      const slots = ligne.map((c, i) => (creneauEvenement(d, i) ? d.slots?.[i] || d.label : c.type === "ferme" ? "" : c.libelle));
      const evals = ["DSM", "DSP", "DSI", "EXI"];
      const slotTypes = ligne.map((c, i) => (creneauEvenement(d, i) || c.type === "evenement" ? "evenement"
        : evals.includes(c.code || "") ? "evaluation" : "cours"));
      return { ...d, slots, slotTypes, cpiSubjects: [...new Set(slots.filter(Boolean))] };
    }),
  };
}

export function SolveurCpiPanel({ apiJson, planning, holidays, fixedTeachings, onResultat }: {
  apiJson: ApiJson; planning: PlanningState; holidays: { date: string; name?: string }[]; fixedTeachings?: FixedTeaching[];
  onResultat?: (res: ResultatCpi) => void;
}) {
  const [res, setRes] = useState<ResultatCpi | null>(null);
  const [enCours, setEnCours] = useState(false);
  const [erreur, setErreur] = useState("");
  const sem = nomSemestre(planning.semester);
  const jumeauMemorise = !!localStorage.getItem(CLE(JUMEAU[sem] || ""));

  const lancer = async () => {
    setErreur(""); setRes(null); setEnCours(true);
    try {
      const { payload } = buildPayload(buildCpiSemestre(planning, fixedTeachings || []), holidays);
      const r = await apiJson<ResultatCpi>("solveur-cpi/generer", "POST", { payload });
      setRes(r);
      if (r.statut === "OPTIMAL" || r.statut === "FEASIBLE") {
        onResultat?.(r);
        // Planning trouvé : on montre directement l'aperçu (avec le bouton Excel).
        window.setTimeout(() => document.getElementById("apercu-planning")?.scrollIntoView({ behavior: "smooth" }), 150);
      }
    } catch (e) {
      setErreur(e instanceof Error ? e.message : "Génération impossible");
    } finally { setEnCours(false); }
  };

  return (
    <section className="panel">
      <p className="muted">
        {jumeauMemorise
          ? `Résolution conjointe ${sem} + ${JUMEAU[sem]} (alternance des DS entre les deux années).`
          : `${sem} sera résolu seul : lancez aussi ${JUMEAU[sem]} pour appliquer l'alternance des DS entre années.`}
      </p>
      <button className="primary" onClick={lancer} disabled={enCours}>
        {enCours ? "Génération en cours…" : "Générer le planning CPI (patterns de référence)"}
      </button>
      {erreur && <p className="error">{erreur}</p>}
      {res && <p><b>{res.statut === "INFEASIBLE" ? "Planning impossible avec ces contraintes"
        : res.statut === "CONTROLES_BLOQUANTS" ? "Données à corriger" : "Planning généré"}</b>
        {res.duree_s != null && ` · ${res.duree_s} s`}
        {res.annee_meneuse && Object.values(res.annee_meneuse).length > 0 &&
          ` · DS : la ${Object.values(res.annee_meneuse)[0]} précède l'autre année d'une semaine`}</p>}
      {res?.controles?.length ? <ul>{res.controles.map((c, i) => <li key={i}>{c}</li>)}</ul> : null}
      {res?.causes?.length ? <ul>{res.causes.map((c, i) => <li key={i}>{c.explication || c.regle}</li>)}</ul> : null}
      {res && (res.statut === "OPTIMAL" || res.statut === "FEASIBLE") && <p><a href="#apercu-planning">Voir l'aperçu et télécharger l'Excel ↓</a></p>}
      {res?.alertes?.length && !(res.statut === "OPTIMAL" || res.statut === "FEASIBLE") ? <details><summary>{res.alertes.length} alerte(s)</summary>
        <ul>{res.alertes.map((a, i) => <li key={i}>{a}</li>)}</ul></details> : null}
      {res?.ecarts_calendrier?.length && !(res.statut === "OPTIMAL" || res.statut === "FEASIBLE") ? <details className="muted"><summary>Volumes ajustés au calendrier ({res.ecarts_calendrier.length})</summary>
        <p>Jours fériés, vacances et événements réduisent les créneaux disponibles : ces volumes sont acceptés tels quels.</p>
        <ul>{res.ecarts_calendrier.map((a, i) => <li key={i}>{a}</li>)}</ul></details> : null}
      {res?.verification?.length ? <p className="error">Vérification : {res.verification.join(" ; ")}</p> : null}
    </section>
  );
}
