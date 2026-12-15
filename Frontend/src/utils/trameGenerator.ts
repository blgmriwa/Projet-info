
export type TrameDay = {
  date: string;
  dayNumber: number;
  weekday: string;
  weekdayLetter: string;
  month: number;
  year: number;
  type: "normal" | "weekend" | "vacation" | "event" | "holiday";
  label: string;
  halfDay?: "morning" | "afternoon" | "both";
  slots: string[];
};

export type Trame = {
  cycle: string;
  semester: string;
  start: string;
  end: string;
  templateSheet: string;
  fixedTeachings: any[];
  days: TrameDay[];
};

const WEEKDAYS = [
  "dimanche",
  "lundi",
  "mardi",
  "mercredi",
  "jeudi",
  "vendredi",
  "samedi",
];

const WEEKDAY_LETTERS = ["D", "L", "M", "M", "J", "V", "S"];

function parseDate(value: string): Date {
  const [year, month, day] = value.split("-").map(Number);
  return new Date(year, month - 1, day, 12, 0, 0);
}

function formatDate(date: Date): string {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");

  return `${year}-${month}-${day}`;
}

function getTemplateSheet(semester: string): string {
  const match = semester.match(/(\d+)/);
  const number = match ? Number(match[1]) : 0;

  if (number === 2 || number === 4 || number === 6 || number === 8) {
    return `S${number}`;
  }

  return "Sem Impair";
}

export function generateTrame(planning: any): Trame {
  if (!planning.start || !planning.end) {
    throw new Error("Veuillez définir la période du semestre.");
  }

  const start = parseDate(planning.start);
  const end = parseDate(planning.end);

  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) {
    throw new Error("Les dates du planning sont invalides.");
  }

  if (start > end) {
    throw new Error("La date de début doit précéder la date de fin.");
  }

  const holidays: { date: string; name: string }[] = planning.holidays ?? [];
  const days: TrameDay[] = [];
  const current = new Date(start);

  while (current <= end) {
    const date = formatDate(current);

    const vacation = planning.vacations?.find(
      (item: any) => date >= item.start && date <= item.end
    );

    // Plusieurs événements peuvent partager une journée (un le matin, un l'après-midi).
    const dayEvents = (planning.events ?? []).filter(
      (item: any) => date >= item.start && date <= item.end
    );
    const morningEvent = dayEvents.find((item: any) => (item.halfDay || "both") !== "afternoon");
    const afternoonEvent = dayEvents.find((item: any) => (item.halfDay || "both") !== "morning");
    const event = morningEvent || afternoonEvent;
    let eventHalf: TrameDay["halfDay"] = undefined;
    if (morningEvent && afternoonEvent) eventHalf = "both";
    else if (morningEvent) eventHalf = "morning";
    else if (afternoonEvent) eventHalf = "afternoon";
    const holiday = holidays.find((item) => item.date === date);

    const weekend =
      current.getDay() === 0 || current.getDay() === 6;

    let type: TrameDay["type"] = "normal";
    let label = "";

    if (vacation) {
      type = "vacation";
      label = "Vacances";
    } else if (holiday) {
      type = "holiday";
      label = holiday.name;
    } else if (event) {
      type = "event";
      label = eventHalf === "both" && morningEvent !== afternoonEvent
        ? `${morningEvent.name} / ${afternoonEvent.name}`
        : event.name;
    } else if (weekend) {
      type = "weekend";
    }

    days.push({
      date,
      dayNumber: current.getDate(),
      weekday: WEEKDAYS[current.getDay()],
      weekdayLetter: WEEKDAY_LETTERS[current.getDay()],
      month: current.getMonth() + 1,
      year: current.getFullYear(),
      type,
      label,
      halfDay: type === "event" ? eventHalf : undefined,
      // Les créneaux occupés par un événement d'une demi-journée portent son nom ;
      // l'autre demi-journée reste libre pour un autre événement ou une matière.
      slots: type === "event"
        ? [morningEvent?.name ?? "", morningEvent?.name ?? "", afternoonEvent?.name ?? "", afternoonEvent?.name ?? ""]
        : ["", "", "", ""],
    });

    current.setDate(current.getDate() + 1);
  }

  return {
    cycle: planning.cycle,
    semester: planning.semester,
    start: planning.start,
    end: planning.end,
    templateSheet: getTemplateSheet(planning.semester),
    fixedTeachings: planning.fixedTeachings ?? [],
    days,
  };
}

/** Vrai si le créneau (0 à 3) d'un jour est occupé par un événement. */
export function creneauEvenement(day: { type?: string; halfDay?: string }, index: number): boolean {
  if (day.type !== "event") return false;
  const half = day.halfDay || "both";
  return half === "both" || (half === "morning" ? index < 2 : index >= 2);
}

/** Jour entièrement bloqué (vacances, férié, événement sur la journée entière). */
export function jourBloque(day: { type?: string; halfDay?: string }): boolean {
  return day.type === "vacation" || day.type === "holiday" || (day.type === "event" && (day.halfDay || "both") === "both");
}
