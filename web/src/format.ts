// Mise en forme française des tailles, débits, dates et statuts.

const units = ["o", "Kio", "Mio", "Gio", "Tio", "Pio"];

export function size(n: number | undefined | null): string {
  let v = Number(n || 0);
  let i = 0;
  while (Math.abs(v) >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return i === 0 ? `${Math.round(v)} o` : `${v.toLocaleString("fr-FR", { maximumFractionDigits: v < 10 ? 2 : 1 })} ${units[i]}`;
}

export function speed(bps: number | undefined | null): string {
  return `${size(Math.max(0, bps || 0))}/s`;
}

export function limit(rate: number | null | undefined): string {
  if (rate === null || rate === undefined) return "illimité";
  if (rate === 0) return "pause";
  return speed(rate);
}

export function int(n: number | undefined | null): string {
  return Number(n || 0).toLocaleString("fr-FR");
}

export function pct(done: number | undefined, total: number | undefined): number {
  if (!total) return done ? 100 : 0;
  return Math.min(100, (100 * (done || 0)) / total);
}

export function when(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return "—";
  const now = new Date();
  const time = d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
  if (d.toDateString() === now.toDateString()) return `aujourd'hui ${time}`;
  return `${d.toLocaleDateString("fr-FR", { weekday: "short", day: "2-digit", month: "2-digit" })} ${time}`;
}

export function duration(seconds: number | undefined): string {
  const s = Math.max(0, Math.round(seconds || 0));
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  if (d) return `${d} j ${h} h`;
  if (h) return `${h} h ${String(m).padStart(2, "0")}`;
  return `${m} min ${String(s % 60).padStart(2, "0")} s`;
}

export const STATUS: Record<string, { label: string; tone: string }> = {
  running: { label: "En cours", tone: "blue" },
  scanning: { label: "Scan de la source", tone: "blue" },
  throttled: { label: "Bridée", tone: "amber" },
  scheduled_pause: { label: "Pause planifiée", tone: "gray" },
  paused: { label: "En pause", tone: "gray" },
  completed: { label: "Terminée", tone: "green" },
  failed: { label: "Échecs", tone: "red" },
  interrupted: { label: "Interrompue", tone: "amber" },
  error: { label: "Erreur", tone: "red" },
  never_run: { label: "Jamais lancée", tone: "gray" },
};
