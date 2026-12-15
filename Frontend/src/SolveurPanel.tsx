import { useEffect, useRef, useState } from "react";
import { creneauEvenement } from "./utils/trameGenerator";

/* ------------------------------------------------------------------ */
/* Frontend/src/SolveurPanel.tsx — panneau du solveur CI (S5 à S8)      */
/* Types minimaux (copiés de App.tsx pour que le fichier soit autonome) */
/* ------------------------------------------------------------------ */
type ApiJson = <T = any>(endpoint: string, method?: string, data?: unknown) => Promise<T>;
type Availability = { mode: string; weekday?: string; period?: string; anchor?: string; monthWeek?: number; date?: string; start?: string; end?: string };
/** Disponibilités d'un professeur ; aucune ligne = disponible à tout moment (règle P06 de l'adaptateur). */
type ProfessorRecord = { id: number; availabilities: Availability[] };
type Subject = { id: number; name: string; volume: number; coefficient: number; volumeDetails?: string; professorId?: number | null };
type FixedTeaching = {
  subjectId: number; subjectName: string; kind?: "course" | "evaluation"; evaluationType?: string; mode: string;
  modality?: string; modalityId?: string;
  day: string; date?: string; anchor?: string; monthWeek?: number; start: string; end: string; slots?: number[];
};
type PlanningState = {
  cycle: string; semester: string; start: string; end: string;
  vacations: { start: string; end: string }[];
  events: { name: string; start: string; end: string; halfDay: string }[];
  fixedTeachings?: FixedTeaching[];
};
export type SeanceSolveur = {
  semestre: string; nature: string; matiere_id: string; matiere_nom: string; modalite_nom?: string;
  date: string; numero_creneau: number; nb_creneaux: number; fixe?: boolean;
};

/* "Semestre 6" | "S6" | "6" -> "S6" */
export const nomSemestre = (s: string) => `S${(s.match(/\d+/) || [""])[0]}`;
const semestreJumeau = (s: string) => ({ S5: "S7", S7: "S5", S6: "S8", S8: "S6" } as Record<string, string>)[nomSemestre(s)];
const CLE = (s: string) => `solveurCI:${nomSemestre(s)}`;

/* Découpe « Cours : 14,5 DJ ; TD groupe : 16,5 DJ » en modalités (repli : une seule modalité). */
export function modalitesDe(subject: { id: number; volume: number; volumeDetails?: string }) {
  const found = [...(subject.volumeDetails || "").matchAll(/([^;:]+?)\s*:\s*([\d.,]+)\s*DJ/gi)];
  const mods = found.map((m, i) => ({
    id: `${subject.id}-${i}`, nom: m[1].trim(), volume_dj: parseFloat(m[2].replace(",", ".")), L: 2,
  }));
  const somme = mods.reduce((s, m) => s + m.volume_dj, 0);
  if (mods.length && Math.abs(somme - subject.volume) < 0.01) return mods;
  return [{ id: `${subject.id}-0`, nom: "Enseignement", volume_dj: subject.volume, L: 2 }];
}

/* Partie « un semestre » de la requête (voir solver/adapter.py). */
export function buildSolverSemestre(args: {
  planning: PlanningState; subjects: Subject[]; professors: ProfessorRecord[]; holidays: { date: string }[];
}) {
  const { planning, subjects, professors, holidays } = args;
  // Le professeur de chaque matière vient de la gestion des professeurs (une matière = un professeur).
  const profParMatiere = (s: Subject) => {
    const id = s.professorId ?? null;
    return { professeur_id: id, professeurs_ids: id === null ? [] : [id] };   // aucun : K05 bloquant
  };
  const profIds = [...new Set(subjects.map(s => s.professorId).filter((id): id is number => id !== null && id !== undefined))];
  return {
    semestre: {
      semestre: nomSemestre(planning.semester), debut: planning.start, fin: planning.end,
      vacances: planning.vacations, evenements: planning.events,
      // Programmation fixe : cours / évaluations pré-placés (contraintes dures, voir solver/adapter.py)
      fixes: (planning.fixedTeachings || []).map(f => f.kind ? {
        subjectId: f.subjectId, subjectName: f.subjectName, nature: f.kind === "evaluation" ? "evaluation" : "cours",
        type_evaluation: f.evaluationType, mode: f.mode, date: f.date, day: f.day, anchor: f.anchor,
        monthWeek: f.monthWeek, start: f.start, end: f.end, creneaux: f.slots,
        modalite_id: f.kind === "course" ? f.modalityId : undefined,   // partie (Cours, TD…) déduite en premier
      } : { ...f }),
      matieres: subjects.map(s => ({
        id: s.id, nom: s.name, coefficient: s.coefficient, ...profParMatiere(s),
        modalites: modalitesDe(s),
        evaluations: [],     // à renseigner quand l'interface saisira les évaluations (P09, K07)
      })),
    },
    feries: holidays.map(h => h.date),
    // Tous les professeurs des matières, même sans disponibilité saisie (= disponibles partout).
    professeurs: profIds.map(id => ({
      id, disponibilites: professors.filter(p => p.id === id).flatMap(p => p.availabilities),
    })),
  };
}

/* E03 : on mémorise chaque semestre saisi ; la requête réunit S5+S7 ou S6+S8 si le jumeau est mémorisé
   avec les mêmes dates. Sans jumeau, le semestre est résolu seul (signalé dans le panneau). */
export function memoriserSemestre(partie: ReturnType<typeof buildSolverSemestre>) {
  localStorage.setItem(CLE(partie.semestre.semestre), JSON.stringify(partie));
}

export function buildSolverPayload(partie: ReturnType<typeof buildSolverSemestre>) {
  const jumeauBrut = localStorage.getItem(CLE(semestreJumeau(partie.semestre.semestre) || ""));
  const jumeau = jumeauBrut ? JSON.parse(jumeauBrut) as ReturnType<typeof buildSolverSemestre> : null;
  const memesDates = !!jumeau && jumeau.semestre.debut === partie.semestre.debut && jumeau.semestre.fin === partie.semestre.fin;
  const parties = memesDates && jumeau ? [partie, jumeau] : [partie];
  const profs = new Map<number, Availability[]>();
  parties.forEach(p => p.professeurs.forEach(pr => profs.set(pr.id, [...(profs.get(pr.id) || []), ...pr.disponibilites])));
  return {
    payload: {
      semestres: parties.map(p => p.semestre),
      feries: [...new Set(parties.flatMap(p => p.feries))],
      professeurs: [...profs].map(([id, disponibilites]) => ({ id, disponibilites })),
    },
    jumeau: memesDates ? jumeau!.semestre.semestre : null,
    jumeauIgnore: !!jumeau && !memesDates,
  };
}

const LIBELLES_EVAL: Record<string, string> = { examen: "Exam", ds: "DS", quiz: "Quizz", soutenance: "Sout.", autre: "Exam" };

/* Remplit trame.days[].slots (4 créneaux) avec les séances d'un semestre, pour l'aperçu et l'export. */
export function appliquerSurTrame<T extends { semester: string; days: any[] }>(trame: T, seances: SeanceSolveur[]): T {
  const sem = nomSemestre(trame.semester);
  const parJour = new Map<string, string[]>();
  const typesParJour = new Map<string, string[]>();
  seances.filter(s => s.semestre === sem).forEach(s => {
    const slots = parJour.get(s.date) || ["", "", "", ""];
    const types = typesParJour.get(s.date) || ["", "", "", ""];
    const type = s.nature !== "seance" ? "evaluation" : s.fixe ? "fixe" : "cours";
    // Comme dans les plannings EMINES : le titre seul pour un cours, « Exam / DS / Quiz / Soutenance + titre »
    // pour une évaluation.
    const libelle = s.nature === "seance" ? s.matiere_nom : `${LIBELLES_EVAL[s.nature] || "Exam"} ${s.matiere_nom}`;
    for (let k = 0; k < s.nb_creneaux; k++) { slots[s.numero_creneau - 1 + k] = libelle; types[s.numero_creneau - 1 + k] = type; }
    parJour.set(s.date, slots);
    typesParJour.set(s.date, types);
  });
  return { ...trame, generationMode: "CI_SOLVEUR", days: trame.days.map(d => parJour.has(d.date)
    ? { ...d, slots: parJour.get(d.date)!.map((v, i) => (creneauEvenement(d, i) ? d.slots?.[i] || d.label : v)),
        slotTypes: typesParJour.get(d.date)!.map((t, i) => (creneauEvenement(d, i) ? "evenement" : t)) }
    : d) };
}

/* ------------------------------------------------------------------ */
/* Panneau : lancer, suivre, afficher                                  */
/* ------------------------------------------------------------------ */
const TERMINES = ["OPTIMAL", "FEASIBLE", "INFEASIBLE", "UNKNOWN", "CONTROLES_BLOQUANTS", "ERREUR"];
const LIBELLES: Record<string, string> = {
  EN_ATTENTE: "En attente…", EN_COURS: "Calcul en cours…", OPTIMAL: "Planning optimal trouvé",
  FEASIBLE: "Planning trouvé (meilleure solution dans le temps imparti)", INFEASIBLE: "Aucune solution possible",
  UNKNOWN: "Pas de conclusion dans le temps imparti", CONTROLES_BLOQUANTS: "Données à corriger avant le calcul",
  ERREUR: "Erreur du solveur",
};

export function SolveurPanel({ apiJson, partie, parametres, onResultat }: {
  apiJson: ApiJson;
  partie: ReturnType<typeof buildSolverSemestre>;
  parametres?: Record<string, unknown>;
  onResultat?: (seances: SeanceSolveur[]) => void;
}) {
  const [runId, setRunId] = useState<number | null>(null);
  const [run, setRun] = useState<any>(null);
  const [seances, setSeances] = useState<SeanceSolveur[]>([]);
  const [erreur, setErreur] = useState("");
  const minuteur = useRef<number | undefined>(undefined);
  const { payload, jumeau, jumeauIgnore } = buildSolverPayload(partie);
  // Le dernier calcul est mémorisé : en revenant sur l'aperçu (ou après une nouvelle trame), il est
  // rechargé et réappliqué tant que les données saisies n'ont pas changé.
  const cleCalcul = `solveurCI:dernierCalcul:${partie.semestre.semestre}`;
  const signature = JSON.stringify(payload);
  const [restaure, setRestaure] = useState(false);

  useEffect(() => {
    try {
      const memo = JSON.parse(localStorage.getItem(cleCalcul) || "null");
      if (memo?.runId && memo.signature === signature) { setRestaure(true); setRunId(memo.runId); }
    } catch { /* mémoire illisible : ignorée */ }
  }, []);

  const lancer = async () => {
    setErreur(""); setRun(null); setSeances([]);
    memoriserSemestre(partie);
    try {
      const r = await apiJson<{ id: number }>("solveur/runs", "POST", {
        payload,
        parametres: { exiger_evaluations: false, ...(parametres || {}) },   // retirer quand les évaluations sont saisies
      });
      setRestaure(false);
      setRunId(r.id);
      localStorage.setItem(cleCalcul, JSON.stringify({ runId: r.id, signature }));
    } catch (e) { setErreur(e instanceof Error ? e.message : "Lancement impossible"); }
  };

  useEffect(() => {
    if (!runId) return;
    const tick = async () => {
      try {
        const r = await apiJson<any>(`solveur/runs/${runId}`);
        setRun(r);
        if (TERMINES.includes(r.statut)) {
          if (r.statut === "OPTIMAL" || r.statut === "FEASIBLE") {
            const s = await apiJson<SeanceSolveur[]>(`solveur/runs/${runId}/seances`);
            setSeances(s);
            onResultat?.(s);
            // Planning trouvé : on montre directement l'aperçu (avec le bouton Excel).
            window.setTimeout(() => document.getElementById("apercu-planning")?.scrollIntoView({ behavior: "smooth" }), 150);
          }
          return;                                   // fin : on arrête d'interroger
        }
      } catch (e) { setErreur(e instanceof Error ? e.message : "Suivi impossible"); return; }
      minuteur.current = window.setTimeout(tick, 2000);
    };
    tick();
    return () => window.clearTimeout(minuteur.current);
  }, [runId]);

  const enCours = !!runId && (!run || !TERMINES.includes(run.statut));
  const bloquants = (run?.controles || []).filter((c: any) => c.niveau === "bloquant");
  const trouve = run?.statut === "OPTIMAL" || run?.statut === "FEASIBLE";
  // Les avertissements ne sont affichés que si aucun planning n'a été trouvé (aide au diagnostic).
  const avertissements = trouve ? [] : (run?.controles || []).filter((c: any) => c.niveau === "avertissement");

  return (
    <section className="panel">
      <p className="muted">
        {jumeau ? `Résolution conjointe ${partie.semestre.semestre} + ${jumeau} (professeurs partagés).`
          : `Résolution de ${partie.semestre.semestre} seul : saisissez et lancez aussi ${semestreJumeau(partie.semestre.semestre)} pour une résolution conjointe.`}
        {jumeauIgnore && " Le semestre jumeau mémorisé a d'autres dates : il est ignoré."}
      </p>
      <button className="primary" onClick={lancer} disabled={enCours}>
        {enCours ? "Optimisation en cours…" : "Générer le planning optimisé"}
      </button>
      {erreur && <p className="error">{erreur}</p>}
      {restaure && run && <p className="muted">Résultat du dernier calcul (données inchangées depuis) : il reste affiché dans l'aperçu.</p>}
      {run && <p><b>{LIBELLES[run.statut] || run.statut}</b>{run.duree_s != null && ` · ${run.duree_s} s`}
        {trouve && <> · <a href="#apercu-planning">voir l'aperçu et télécharger l'Excel ↓</a></>}</p>}
      {run?.mode === "diagnostic" && run.ecarts?.length > 0 && (
        <div>
          <p><b>Volumes non respectés</b> : le planning ci-dessous est incomplet.</p>
          <ul>{run.ecarts.map((e: any, i: number) =>
            <li key={i}>{e.matiere_nom} / {e.modalite_nom} : {e.planifie} créneau(x) placés sur {e.cible}</li>)}</ul>
        </div>
      )}
      {run?.statut === "INFEASIBLE" && run.causes?.length > 0 && (
        <ul>{run.causes.filter((c: any) => c.resultat === "faisable").map((c: any, i: number) =>
          <li key={i}>Le problème devient faisable sans : {c.libelle}</li>)}</ul>
      )}
      {run?.statut === "CONTROLES_BLOQUANTS" && (
        <ul>{bloquants.map((c: any, i: number) => <li key={i}>{c.id} : {c.message}</li>)}</ul>
      )}
      {avertissements.length > 0 && (
        <details><summary>{avertissements.length} avertissement(s)</summary>
          <ul>{avertissements.map((c: any, i: number) => <li key={i}>{c.id} : {c.message}</li>)}</ul>
        </details>
      )}
      {run?.verification?.length > 0 && <p className="error">Vérification : {run.verification.join(" ; ")}</p>}
      {run?.statut === "ERREUR" && <pre>{run.erreur}</pre>}
      {seances.length > 0 && !trouve && (
        <table>
          <thead><tr><th>Date</th><th>Créneau</th><th>Semestre</th><th>Matière</th><th>Type</th></tr></thead>
          <tbody>{seances.map((s, i) => (
            <tr key={i}><td>{s.date}</td><td>{s.numero_creneau}{s.nb_creneaux > 1 ? `–${s.numero_creneau + s.nb_creneaux - 1}` : ""}</td>
              <td>{s.semestre}</td><td>{s.matiere_nom}</td>
              <td>{s.nature}{s.fixe ? " · imposée" : ""}</td></tr>))}</tbody>
        </table>
      )}
    </section>
  );
}
