// Mise en forme des tailles, débits, dates et statuts, dans la langue de l'interface.
//
// Une seule règle pour toutes les tailles et tous les débits (la même que le serveur) : on passe à
// l'unité suivante dès 1000 (« 0,98 Mio » plutôt que « 1000 Kio »), avec trois chiffres significatifs
// au plus (2,93 Kio · 29,3 Kio · 293 Kio). Unités binaires : Kio/Mio en français, KiB/MiB en anglais.

import { lang, LOCALE, plural, t } from "./i18n";

const UNITS = lang === "en" ? ["B", "KiB", "MiB", "GiB", "TiB", "PiB"] : ["o", "Kio", "Mio", "Gio", "Tio", "Pio"];

/** Espace insécable normale entre les milliers : la fine est presque invisible dans la police de l'interface. */
const group = (s: string) => s.replace(/\u202f/g, "\u00a0");

/** Nombre décimal dans la langue : trois chiffres significatifs au plus, zéros inutiles retirés. */
export function num(v: number, digits?: number): string {
  const a = Math.abs(v);
  const max = digits ?? (a < 10 ? 2 : a < 100 ? 1 : 0);
  return group(v.toLocaleString(LOCALE, { maximumFractionDigits: max }));
}

/** Taille en deux morceaux (valeur, unité) : pour les grands chiffres des indicateurs. */
export function sizeParts(n: number | undefined | null): [string, string] {
  let v = Number(n || 0);
  let i = 0;
  while (Math.abs(v) >= 1000 && i < UNITS.length - 1) {
    v /= 1024;
    i++;
  }
  return [i === 0 ? String(Math.round(v)) : num(v), UNITS[i]];
}

export function size(n: number | undefined | null): string {
  const [v, u] = sizeParts(n);
  return `${v}\u00a0${u}`;   // le nombre et son unité restent sur la même ligne
}

export function speedParts(bps: number | undefined | null): [string, string] {
  const [v, u] = sizeParts(Math.max(0, bps || 0));
  return [v, `${u}/s`];
}

export function speed(bps: number | undefined | null): string {
  return `${size(Math.max(0, bps || 0))}/s`;
}

export function limit(rate: number | null | undefined): string {
  if (rate === null || rate === undefined) return t("illimité");
  if (rate === 0) return t("pause");
  return speed(rate);
}

export function int(n: number | undefined | null): string {
  return group(Number(n || 0).toLocaleString(LOCALE));
}

/** « 1 fichier », « 12 fichiers » (nombre mis en forme, mot accordé). */
export function count(n: number | undefined | null, one: string, many: string): string {
  const v = Number(n || 0);
  return `${int(v)} ${plural(v, one, many)}`;
}

export function files(n: number | undefined | null): string {
  return count(n, t("fichier"), t("fichiers"));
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
  const time = d.toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit" });
  if (d.toDateString() === now.toDateString()) return t("aujourd'hui {time}", { time });
  return `${d.toLocaleDateString(LOCALE, { weekday: "short", day: "2-digit", month: "2-digit" })} ${time}`;
}

/** Durée courte et précise : « 0,4 s », « 12,3 s », « 4 min 05 s », « 2 h 10 ». */
export function dur(seconds: number | undefined | null): string {
  const s = Number(seconds || 0);
  if (s > 0 && s < 1) return `${Math.max(1, Math.round(s * 1000))} ms`;
  if (s < 60) return `${s.toLocaleString(LOCALE, { maximumFractionDigits: s < 10 ? 1 : 0 })} s`;
  return duration(s);
}

/** « il y a 3 s », « il y a 2 min » (horodatage en secondes). */
export function ago(ts: number | undefined | null): string {
  if (!ts) return "—";
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 2) return t("à l'instant");
  if (s < 60) return t("il y a {d}", { d: `${Math.round(s)} s` });
  if (s < 3600) return t("il y a {d}", { d: `${Math.round(s / 60)} min` });
  return t("il y a {d}", { d: duration(s) });
}

/** Heure HH:MM:SS d'un horodatage en secondes. */
export function clock(ts: number | undefined | null, seconds = true): string {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit", second: seconds ? "2-digit" : undefined });
}

/** Date et heure complètes d'un horodatage en secondes : « 21/12/2026 14:03:12 ». */
export function dateTime(ts: number | undefined | null): string {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  return `${d.toLocaleDateString(LOCALE)} ${d.toLocaleTimeString(LOCALE)}`;
}

export function perSec(n: number | undefined | null): string {
  const v = Number(n || 0);
  return t("{n} fichiers/s", { n: v.toLocaleString(LOCALE, { maximumFractionDigits: v < 10 ? 1 : 0 }) });
}

export function duration(seconds: number | undefined): string {
  const s = Math.max(0, Math.round(seconds || 0));
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  if (d) return t("{d} j {h} h", { d, h });
  if (h) return `${h} h ${String(m).padStart(2, "0")}`;
  return `${m} min ${String(s % 60).padStart(2, "0")} s`;
}

/** Graduations rondes d'un axe : 0, 25, 50, 75, 100 Mio/s plutôt que 0, 23,4, 46,8… */
export function niceMax(v: number): number {
  if (v <= 0) return 1024;
  // l'échelle se lit dans l'unité affichée : arrondir dans cette unité (puissances de 1024)
  let unit = 1;
  while (v / unit >= 1000) unit *= 1024;
  const x = v / unit;
  const p = Math.pow(10, Math.floor(Math.log10(x)));
  // multiples dont le quart reste rond (graduations 0, ¼, ½, ¾, max)
  // (au-delà de 1000 dans l'unité, l'affichage passe à l'unité suivante : 1 Mio plutôt que 1000 Kio)
  for (const m of [1, 1.2, 1.6, 2, 2.4, 3.2, 4, 5, 6, 8, 10]) if (m * p >= x) return m * p >= 1000 ? unit * 1024 : m * p * unit;
  return unit * 1024;
}

export const STATUS: Record<string, { label: string; tone: string }> = {
  running: { label: t("En cours"), tone: "blue" },
  starting: { label: t("Démarrage"), tone: "blue" },
  waiting_source: { label: t("Source indisponible"), tone: "amber" },
  waiting_s3: { label: t("S3 indisponible"), tone: "amber" },
  scanning: { label: t("Scan de la source"), tone: "blue" },
  throttled: { label: t("Bridée"), tone: "amber" },
  scheduled_pause: { label: t("Pause planifiée"), tone: "gray" },
  paused: { label: t("En pause"), tone: "gray" },
  completed: { label: t("Terminée"), tone: "green" },
  failed: { label: t("Échecs"), tone: "red" },
  interrupted: { label: t("Interrompue"), tone: "amber" },
  error: { label: t("Erreur"), tone: "red" },
  never_run: { label: t("Jamais lancée"), tone: "gray" },
};

export const FILE_STATUS: Record<string, { label: string; tone: string }> = {
  done: { label: t("copié"), tone: "green" },
  skipped: { label: t("identique"), tone: "gray" },
  failed: { label: t("échec"), tone: "red" },
  pending: { label: t("à copier"), tone: "blue" },
  in_progress: { label: t("en cours"), tone: "blue" },
  excluded: { label: t("exclu"), tone: "amber" },
  deferred: { label: t("reporté"), tone: "amber" },
  vanished: { label: t("disparu"), tone: "gray" },
};

export const LOG_LEVELS: Record<string, { label: string; hint: string }> = {
  errors: { label: t("Erreurs seulement"), hint: t("avertissements et erreurs") },
  normal: { label: t("Normal"), hint: t("étapes, planning, résumé et erreurs") },
  files: { label: t("Détaillé : chaque fichier"), hint: t("en plus, une ligne horodatée par fichier copié, identique ou en échec, avec durée et débit") },
  debug: { label: t("Débogage"), hint: t("en plus, chaque part envoyée, les reprises et les nouveaux essais (volumineux)") },
};

/** Ce que copie un profil, en une ligne : le répertoire, ou s3://bucket/préfixe (adresse). */
export function sourceLabel(src: { type?: string; path?: string; s3?: { endpoint?: string; region?: string; bucket: string; prefix?: string } }): string {
  if (src.type === "s3" && src.s3) {
    const prefix = src.s3.prefix ? src.s3.prefix.replace(/^\/+/, "").replace(/\/?$/, "/") : "";
    return `s3://${src.s3.bucket}/${prefix} (${src.s3.endpoint || `AWS ${src.s3.region || "us-east-1"}`})`;
  }
  return src.path || "";
}
