import { type KeyboardEvent, type PointerEvent, useState } from "react";
import { useTranslation } from "react-i18next";
import { formatDay } from "../lib/dates";
import { useMoney } from "../lib/hooks";
import type { CalendarDay } from "../lib/types";

/** Rent would flatten every other day, so the scale stops at a few typical days.
 *  Taller days get a notch and always show their real amount when selected. */
export function scaleTop(days: CalendarDay[], perDay: number): number {
  const spent = days.map((d) => d.spent_cents).filter((c) => c > 0).sort((a, b) => a - b);
  const typical = spent[Math.floor(spent.length / 2)] ?? 0;
  return Math.max(typical * 3, perDay * 1.6, 1000);
}

/** The month as a row of days: spent so far, and what each day left may cost. */
export function MonthStrip({
  days,
  today,
  perDay,
}: {
  days: CalendarDay[];
  today: string;
  perDay: number;
}) {
  const { t, i18n } = useTranslation();
  const money = useMoney();
  const todayIndex = Math.max(0, days.findIndex((d) => d.date === today));
  const [selected, setSelected] = useState(todayIndex);
  const top = scaleTop(days, perDay);
  const day = days[selected];
  if (!day) return null;

  const move = (event: KeyboardEvent) => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (!step) return;
    event.preventDefault();
    setSelected((s) => Math.min(days.length - 1, Math.max(0, s + step)));
  };
  const point = (event: PointerEvent<HTMLDivElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    const index = Math.floor(((event.clientX - box.left) / box.width) * days.length);
    setSelected(Math.min(days.length - 1, Math.max(0, index)));
  };

  const parts = [];
  if (day.date <= today) parts.push(t("month.spent", { amount: money(day.spent_cents) }));
  else parts.push(t("month.may_spend", { amount: money(perDay) }));
  for (const e of day.expected) {
    parts.push(t("month.expected", { name: e.name, amount: money(e.amount_cents) }));
  }
  for (const e of day.expected_income) {
    parts.push(t("month.income", { name: e.name, amount: money(e.amount_cents) }));
  }
  const reading = `${formatDay(day.date, i18n.language, true)}: ${parts.join(", ")}`;

  return (
    <div>
      <div
        role="slider"
        tabIndex={0}
        aria-label={t("month.label")}
        aria-valuemin={1}
        aria-valuemax={days.length}
        aria-valuenow={selected + 1}
        aria-valuetext={reading}
        onKeyDown={move}
        onPointerDown={point}
        onPointerMove={point}
        onPointerLeave={() => setSelected(todayIndex)}
        className="flex h-32 touch-pan-y items-end rounded-[12px] md:h-40"
      >
        {days.map((d, index) => {
          const future = d.date > today;
          const cents = future ? perDay : d.spent_cents;
          const height = Math.min(100, (cents / top) * 100);
          const clipped = !future && cents > top;
          return (
            <div key={d.date} className="relative flex h-full flex-1 flex-col justify-end px-[1.5px] md:px-[3px]">
              {d.expected_income.length > 0 && (
                <span className="mx-auto mb-1 size-1.5 shrink-0 rounded-full bg-good md:size-2" />
              )}
              {d.expected.length > 0 && (
                <span className="mx-auto mb-1 size-1.5 shrink-0 rounded-full bg-warn md:size-2" />
              )}
              <div
                style={{ height: `${Math.max(height, 4)}%` }}
                className={`relative min-h-0 overflow-hidden rounded-full transition-[border-radius] duration-200 ${
                  index === selected ? "rounded-[3px]" : ""
                } ${
                  future
                    ? index === selected
                      ? "bg-line"
                      : "bg-surface-3"
                    : d.date === today
                      ? "bg-primary"
                      : cents === 0
                        ? "bg-line"
                        : "bg-spend"
                }`}
              >
                {clipped && <span className="absolute inset-x-0 top-3 h-[3px] -rotate-12 bg-surface-1" />}
              </div>
            </div>
          );
        })}
      </div>
      <div className="amount mt-2 flex justify-between text-xs text-ink-3" aria-hidden>
        <span>1</span>
        <span>{days.length}</span>
      </div>
      <p className="mt-2 min-h-12 text-ink-2 first-letter:uppercase md:min-h-6">{reading}</p>
    </div>
  );
}
