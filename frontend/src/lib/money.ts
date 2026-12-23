/** Money is always a whole number of cents. */

export type Language = "nl" | "en";

const localeOf = (language: string) => (language === "nl" ? "nl-NL" : "en-GB");

export function formatCents(
  cents: number,
  language: string,
  options: { whole?: boolean; sign?: boolean } = {},
): string {
  return new Intl.NumberFormat(localeOf(language), {
    style: "currency",
    currency: "EUR",
    maximumFractionDigits: options.whole ? 0 : 2,
    minimumFractionDigits: options.whole ? 0 : 2,
    signDisplay: options.sign ? "exceptZero" : "auto",
  }).format((cents || 0) / 100); // `|| 0` turns -0 into 0
}

/** For money that only moved between own accounts: nothing gained, nothing lost. */
export const formatRouted = (cents: number, language: string) =>
  `±${formatCents(Math.abs(cents), language)}`;

/** Accepts 1.234,56 and 1,234.56. Returns null when it is not an amount. */
export function parseCents(text: string): number | null {
  const value = text.replace(/[€\s\u00a0]/g, "");
  const match = /^(-?)(\d{1,3}(?:([.,])\d{3})(?:\3\d{3})*|\d+)(?:([.,])(\d{1,2}))?$/.exec(value);
  if (!match) return null;
  const [, minus, whole, group, decimal, fraction = "0"] = match;
  if (group && group === decimal) return null;
  const cents = Number(whole!.replace(/[.,]/g, "")) * 100 + Number(fraction.padEnd(2, "0"));
  if (!Number.isSafeInteger(cents)) return null;
  return minus && cents ? -cents : cents;
}

export function centsToInput(cents: number, language: string): string {
  const text = (Math.abs(cents) / 100).toFixed(2);
  return (cents < 0 ? "-" : "") + (language === "nl" ? text.replace(".", ",") : text);
}

/** A year has 52 weeks and 12 months. */
export const toMonth = (weekly: number) => Math.round((weekly * 52) / 12);
export const toWeek = (monthly: number) => Math.round((monthly * 12) / 52);
export const wholeEuro = (cents: number) => Math.round(cents / 100) * 100;

/** Tariffs need more decimals than cents: they are in millionths of a euro. */
export function parseTariff(text: string): number | null {
  const value = text.replace(/[€\s\u00a0]/g, "").replace(",", ".");
  if (!/^-?\d{1,3}(\.\d{1,6})?$/.test(value)) return null;
  return Math.round(Number(value) * 1_000_000);
}

export function tariffToInput(microeur: number, language: string): string {
  const text = (microeur / 1_000_000).toFixed(6).replace(/0{1,4}$/, "");
  return language === "nl" ? text.replace(".", ",") : text;
}
