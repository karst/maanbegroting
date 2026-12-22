import { Check, CreditCard, Upload } from "lucide-react";
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { api } from "../lib/api";
import { formatDay } from "../lib/dates";
import { useApi, useMoney, useSave } from "../lib/hooks";
import type { CardMonth, CardStatement, Transaction } from "../lib/types";
import { Amount, Button, Note, Sheet } from "./ui";

interface Range {
  period_start: string;
  period_end: string;
}

function useRange() {
  const { t, i18n } = useTranslation();
  return (range: Range) =>
    t("card.range", {
      from: formatDay(range.period_start, i18n.language),
      to: formatDay(range.period_end, i18n.language),
    });
}

/** Asks for the statement of every credit card charge in a month, and keeps count of the
 *  period that is still running. */
export function CardStatements({ period }: { period: string }) {
  const { t, i18n } = useTranslation();
  const money = useMoney();
  const range = useRange();
  const month = useApi<CardMonth>(`/card?period=${period}`);
  if (!month.data) return null;
  const { settlements, current } = month.data;
  if (!settlements.length && !current) return null;
  const day = (iso: string) => formatDay(iso, i18n.language);

  return (
    <section>
      <h2 className="mb-2 flex items-center gap-2 px-2 text-xl">
        <CreditCard size={20} aria-hidden /> {t("card.title")}
      </h2>
      <div className="stack">
        {settlements.map((s) => {
          const amount = money(-s.transaction.amount_cents);
          const date = day(s.transaction.booked_on);
          return s.has_statement ? (
            <p key={s.transaction.id} className="flex items-center gap-3 px-5 py-3.5 text-ink-2">
              <Check size={18} className="shrink-0 text-good" aria-hidden />
              {t("card.done", { amount, date })}
            </p>
          ) : (
            <div key={s.transaction.id} className="px-5 py-4">
              <p>{t("card.ask", { amount, date })}</p>
              <p className="mt-1 mb-3 text-ink-2">{t("card.ask_period", { range: range(s) })}</p>
              <StatementButton expected={s}>{t("card.add")}</StatementButton>
            </div>
          );
        })}
        {current && (
          <div className="px-5 py-4">
            {current.seen_until ? (
              <>
                <p className="flex items-baseline justify-between gap-4">
                  <span>{t("card.so_far")}</span>
                  <Amount cents={current.spent_cents} className="font-semibold" />
                </p>
                <p className="mt-1 mb-3 text-ink-2">
                  {t("card.seen", {
                    from: day(current.period_start),
                    until: day(current.seen_until),
                    date: day(current.charge_on),
                  })}
                </p>
              </>
            ) : (
              <>
                <p>{t("card.running", { range: range(current) })}</p>
                <p className="mt-1 mb-3 text-ink-2">
                  {t("card.running_hint", { date: day(current.charge_on) })}
                </p>
              </>
            )}
            <StatementButton look="tonal">
              {t(current.seen_until ? "card.update" : "card.add_current")}
            </StatementButton>
          </div>
        )}
      </div>
    </section>
  );
}

/** The same question on the charge itself. */
export function StatementOfCharge({ transaction }: { transaction: Transaction }) {
  const { t } = useTranslation();
  const range = useRange();
  const month = useApi<CardMonth>(`/card?period=${transaction.booked_on.slice(0, 7)}`);
  const charge = month.data?.settlements.find((s) => s.transaction.id === transaction.id);
  if (!charge || charge.has_statement) return null;
  return (
    <section>
      <h3 className="mb-2 text-lg">{t("card.statement")}</h3>
      <p className="mb-3 text-ink-2">{t("card.ask_period", { range: range(charge) })}</p>
      <StatementButton expected={charge}>{t("card.add")}</StatementButton>
    </section>
  );
}

function fileForm(file: File) {
  const form = new FormData();
  form.append("file", file);
  return form;
}

function StatementButton({
  expected,
  look = "accent",
  children,
}: {
  expected?: Range;
  look?: "accent" | "tonal";
  children: string;
}) {
  const { t } = useTranslation();
  const input = useRef<HTMLInputElement>(null);
  const [found, setFound] = useState<{ file: File; statement: CardStatement } | null>(null);
  const read = useSave(
    async (file: File) => ({
      file,
      statement: await api<CardStatement>("/card/statements/read", "POST", fileForm(file)),
    }),
    { onDone: setFound },
  );
  return (
    <>
      <input
        ref={input}
        type="file"
        hidden
        aria-label={children}
        accept=".pdf,.jpg,.jpeg,.png,.webp"
        onChange={(event) => {
          const file = event.target.files?.[0];
          if (file) read.mutate(file);
          event.target.value = "";
        }}
      />
      <Button look={look} busy={read.isPending} onClick={() => input.current?.click()}>
        <Upload size={18} aria-hidden />
        {read.isPending ? t("document.reading") : children}
      </Button>
      {found && <StatementSheet {...found} expected={expected} onClose={() => setFound(null)} />}
    </>
  );
}

function StatementSheet({
  file,
  statement,
  expected,
  onClose,
}: {
  file: File;
  statement: CardStatement;
  expected?: Range;
  onClose: () => void;
}) {
  const { t, i18n } = useTranslation();
  const range = useRange();
  const save = useSave(() => api("/card/statements", "POST", fileForm(file)), {
    done: t("card.added"),
    onDone: onClose,
  });
  const isOther =
    expected && (!statement.is_final || statement.period_end !== expected.period_end);
  const day = (iso: string) => formatDay(iso, i18n.language);

  return (
    <Sheet title={range(statement)} onClose={onClose}>
      <div className="grid grid-cols-1 gap-5">
        <div>
          <Amount cents={statement.spent_cents} className="amount-hero text-4xl" />
          <p className="mt-2 text-ink-2">
            {!statement.is_final
              ? t("card.is_running")
              : statement.settlement
                ? t("card.matches", { date: day(statement.settlement.booked_on) })
                : t("card.no_charge", { date: day(statement.charged_on ?? statement.period_end) })}
          </p>
        </div>
        {isOther && <Note tone="warn">{t("card.other_period", { range: range(expected) })}</Note>}
        <ul className="stack">
          {statement.purchases.map((p, index) => (
            <li
              // Two equal purchases on one day are possible.
              key={index}
              className="flex items-center justify-between gap-4 px-5 py-2.5"
            >
              <span className="min-w-0">
                <span className="block truncate font-medium">{p.name}</span>
                <span className="block text-sm text-ink-3">{day(p.date)}</span>
              </span>
              <Amount
                cents={p.amount_cents}
                sign={p.amount_cents > 0}
                className={p.amount_cents > 0 ? "text-good" : ""}
              />
            </li>
          ))}
        </ul>
        <p className="text-sm text-ink-2">{t("card.explain")}</p>
        <Button busy={save.isPending} onClick={() => save.mutate(undefined)}>
          {t("card.confirm", { count: statement.purchases.length })}
        </Button>
      </div>
    </Sheet>
  );
}
