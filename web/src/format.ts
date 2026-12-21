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

/** Durée courte et précise : « 0,4 s », « 12,3 s », « 4 min 05 s », « 2 h 10 ». */
export function dur(seconds: number | undefined | null): string {
  const s = Number(seconds || 0);
  if (s > 0 && s < 1) return `${Math.max(1, Math.round(s * 1000))} ms`;
  if (s < 60) return `${s.toLocaleString("fr-FR", { maximumFractionDigits: s < 10 ? 1 : 0 })} s`;
  return duration(s);
}

/** « il y a 3 s », « il y a 2 min » (horodatage en secondes). */
export function ago(ts: number | undefined | null): string {
  if (!ts) return "—";
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 2) return "à l'instant";
  if (s < 60) return `il y a ${Math.round(s)} s`;
  if (s < 3600) return `il y a ${Math.round(s / 60)} min`;
  return `il y a ${duration(s)}`;
}

/** Heure HH:MM:SS d'un horodatage en secondes. */
export function clock(ts: number | undefined | null, seconds = true): string {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit", second: seconds ? "2-digit" : undefined });
}

/** Date et heure complètes d'un horodatage en secondes : « 21/12/2026 14:03:12 ». */
export function dateTime(ts: number | undefined | null): string {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  return `${d.toLocaleDateString("fr-FR")} ${d.toLocaleTimeString("fr-FR")}`;
}

export function perSec(n: number | undefined | null): string {
  const v = Number(n || 0);
  return `${v.toLocaleString("fr-FR", { maximumFractionDigits: v < 10 ? 1 : 0 })} fichiers/s`;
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
  starting: { label: "Démarrage", tone: "blue" },
  waiting_source: { label: "Source indisponible", tone: "amber" },
  waiting_s3: { label: "S3 indisponible", tone: "amber" },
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

export const FILE_STATUS: Record<string, { label: string; tone: string }> = {
  done: { label: "copié", tone: "green" },
  skipped: { label: "identique", tone: "gray" },
  failed: { label: "échec", tone: "red" },
  pending: { label: "à copier", tone: "blue" },
  in_progress: { label: "en cours", tone: "blue" },
  excluded: { label: "exclu", tone: "amber" },
  deferred: { label: "reporté", tone: "amber" },
  vanished: { label: "disparu", tone: "gray" },
};

export const LOG_LEVELS: Record<string, { label: string; hint: string }> = {
  errors: { label: "Erreurs seulement", hint: "avertissements et erreurs" },
  normal: { label: "Normal", hint: "étapes, planning, résumé et erreurs" },
  files: { label: "Détaillé : chaque fichier", hint: "en plus, une ligne horodatée par fichier copié, identique ou en échec, avec durée et débit" },
  debug: { label: "Débogage", hint: "en plus, chaque part envoyée, les reprises et les nouveaux essais (volumineux)" },
};

/** Ce que copie un profil, en une ligne : le répertoire, ou s3://bucket/préfixe (adresse). */
export function sourceLabel(src: { type?: string; path?: string; s3?: { endpoint?: string; region?: string; bucket: string; prefix?: string } }): string {
  if (src.type === "s3" && src.s3) {
    const prefix = src.s3.prefix ? src.s3.prefix.replace(/^\/+/, "").replace(/\/?$/, "/") : "";
    return `s3://${src.s3.bucket}/${prefix} (${src.s3.endpoint || `AWS ${src.s3.region || "us-east-1"}`})`;
  }
  return src.path || "";
}
