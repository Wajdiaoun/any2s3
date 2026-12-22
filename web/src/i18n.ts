// Langue de l'interface : français (texte du code) ou anglais (catalogue i18n.en.json).
//
// Les textes sont écrits en français et passés à t() ; t("{n} fichier(s)", { n: 3 }) complète les
// accolades. La langue est fixée au chargement de la page : choix enregistré de l'utilisateur, sinon
// langue du navigateur. Changer de langue enregistre le choix puis recharge la page.

import EN from "./i18n.en.json";

export type Lang = "fr" | "en";
export const LANGS: { code: Lang; label: string }[] = [
  { code: "fr", label: "Français" },
  { code: "en", label: "English" },
];
const KEY = "any2s3_lang";

function normalize(value: string | null | undefined): Lang | null {
  const code = (value || "").toLowerCase().split(/[-_]/)[0];
  return code === "fr" || code === "en" ? code : null;
}

function detect(): Lang {
  try {
    const saved = normalize(window.localStorage.getItem(KEY));
    if (saved) return saved;
  } catch {
    /* stockage indisponible */
  }
  for (const l of navigator.languages || [navigator.language]) {
    const n = normalize(l);
    if (n) return n;
  }
  return "fr";
}

export const lang: Lang = detect();
/** Locale pour les nombres et les dates (séparateurs, noms des jours). */
export const LOCALE = lang === "en" ? "en-GB" : "fr-FR";
if (typeof document !== "undefined") document.documentElement.lang = lang;

const catalog: Record<string, string> = lang === "en" ? (EN as Record<string, string>) : {};

export function t(text: string, vars?: Record<string, string | number | null | undefined>): string {
  const out = catalog[text] ?? text;
  if (!vars) return out.replace(/\{\{|\}\}/g, (m) => m[0]);
  return out.replace(/\{\{|\}\}|\{(\w+)\}/g, (m, name) => (name ? String(vars[name] ?? "") : m[0]));
}

/** Pluriel : plural(n, "fichier", "fichiers") → « 1 fichier », « 3 fichiers » (texte déjà traduit). */
export function plural(n: number, one: string, many: string): string {
  // français : singulier jusqu'à 1 (« 0 fichier ») ; anglais : seulement pour 1 (« 0 files »)
  return (lang === "en" ? Math.abs(n) === 1 : Math.abs(n) < 2) ? one : many;
}

/** Retient la langue de cette personne sur ce navigateur ; renvoie vrai s'il faut recharger la page. */
export function remember(l: string | null | undefined): boolean {
  const n = normalize(l);
  if (!n) return false;
  try {
    window.localStorage.setItem(KEY, n);
  } catch {
    return false;   // sans stockage, recharger ne changerait rien (et bouclerait)
  }
  return n !== lang;
}
