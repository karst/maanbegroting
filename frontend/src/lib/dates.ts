const localeOf = (language: string) => (language === "nl" ? "nl-NL" : "en-GB");

/** Dates from the API are plain days, so read them as local midnight, not UTC. */
const day = (iso: string) => new Date(`${iso.slice(0, 10)}T00:00:00`);

export function shiftPeriod(period: string, by: number): string {
  const [year, month] = period.split("-").map(Number) as [number, number];
  const index = year * 12 + month - 1 + by;
  return `${Math.floor(index / 12)}-${String((index % 12) + 1).padStart(2, "0")}`;
}

export function todayIso(): string {
  const now = new Date();
  const two = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())}`;
}

export const currentPeriod = () => todayIso().slice(0, 7);

export function formatPeriod(period: string, language: string, short = false): string {
  return new Intl.DateTimeFormat(localeOf(language), {
    month: short ? "short" : "long",
    year: short ? undefined : "numeric",
  }).format(day(`${period}-01`));
}

export function formatDay(iso: string, language: string, weekday = false): string {
  const date = day(iso);
  return new Intl.DateTimeFormat(localeOf(language), {
    weekday: weekday ? "long" : undefined,
    day: "numeric",
    month: weekday ? "long" : "short",
    year: date.getFullYear() === new Date().getFullYear() ? undefined : "numeric",
  }).format(date);
}

export function formatMoment(iso: string, language: string): string {
  return new Intl.DateTimeFormat(localeOf(language), {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(iso));
}
