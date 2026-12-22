import { Check, CreditCard, Upload } from "lucide-react";
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { api } from "../lib/api";
import { formatDay } from "../lib/dates";
import { useApi, useErrorText, useMoney, useSave } from "../lib/hooks";
import type { CardMonth, CardStatement, Transaction } from "../lib/types";
import { Drawer } from "./Drawer";
import { Amount, Button, Checkbox, Note, Sheet } from "./ui";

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
  const isMissing = settlements.some((s) => !s.has_statement);

  return (
    <Drawer
      name="card"
      startsOpen={isMissing}
      title={
        <>
          <CreditCard size={20} className="shrink-0" aria-hidden /> {t("card.title")}
        </>
      }
      summary={
        isMissing ? (
          <span className="text-warn">{t("card.needed")}</span>
        ) : (
          current?.seen_until && t("card.short", { amount: money(current.spent_cents) })
        )
      }
    >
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
              <p className="mt-1 mb-3 text-ink-2">
                {t("card.ask_period", { range: range(s) })} {t("card.several")}
              </p>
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
    </Drawer>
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

interface ReadFile {
  file: File;
  statement: CardStatement;
}
interface Batch {
  files: ReadFile[];
  failed: { name: string; error: unknown }[];
}

/** Two of the chosen files can be about the same period as well. */
function compareWithinBatch(files: ReadFile[]): ReadFile[] {
  const seen = new Map<string, CardStatement>();
  return files.map((item) => {
    const { statement } = item;
    const key = `${statement.period_end} ${statement.is_final}`;
    const earlier = seen.get(key);
    if (!earlier) {
      seen.set(key, statement);
      return item;
    }
    const isSame = JSON.stringify(earlier.purchases) === JSON.stringify(statement.purchases);
    const compared = isSame ? "same" : "different";
    return { ...item, statement: { ...statement, compared, only_in_file: [], only_in_app: [] } };
  });
}

/** Takes one or more statements. Each is used for its own period, whichever was asked for. */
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
  const [batch, setBatch] = useState<Batch | null>(null);
  const read = useSave(
    async (chosen: File[]): Promise<Batch> => {
      const result: Batch = { files: [], failed: [] };
      for (const file of chosen) {
        try {
          const statement = await api<CardStatement>(
            "/card/statements/read",
            "POST",
            fileForm(file),
          );
          result.files.push({ file, statement });
        } catch (error) {
          if (chosen.length === 1) throw error;
          result.failed.push({ name: file.name, error });
        }
      }
      // Oldest first, so subscriptions are recognised in the order they were paid.
      result.files.sort((a, b) => a.statement.period_end.localeCompare(b.statement.period_end));
      return { ...result, files: compareWithinBatch(result.files) };
    },
    { onDone: setBatch },
  );
  return (
    <>
      <input
        ref={input}
        type="file"
        multiple
        hidden
        aria-label={children}
        accept=".pdf,.jpg,.jpeg,.png,.webp"
        onChange={(event) => {
          const chosen = [...(event.target.files ?? [])];
          if (chosen.length) read.mutate(chosen);
          event.target.value = "";
        }}
      />
      <Button look={look} busy={read.isPending} onClick={() => input.current?.click()}>
        <Upload size={18} aria-hidden />
        {read.isPending ? t("document.reading") : children}
      </Button>
      {batch && <StatementSheet batch={batch} expected={expected} onClose={() => setBatch(null)} />}
    </>
  );
}

function StatementSheet({
  batch: { files, failed },
  expected,
  onClose,
}: {
  batch: Batch;
  expected?: Range;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const range = useRange();
  const errorText = useErrorText();
  const [replaced, setReplaced] = useState<File[]>([]);
  const toAdd = files.filter(
    ({ file, statement }) =>
      statement.compared === "new" ||
      (statement.compared === "different" && replaced.includes(file)),
  );
  const save = useSave(
    async () => {
      for (const { file, statement } of toAdd) {
        const again = statement.compared === "different" ? "?replace=true" : "";
        await api(`/card/statements${again}`, "POST", fileForm(file));
      }
    },
    { done: t("card.added", { count: toAdd.length }), onDone: onClose },
  );
  const only = files.length === 1 && !failed.length ? files[0] : undefined;
  const hasExpected =
    !expected ||
    files.some((f) => f.statement.is_final && f.statement.period_end === expected.period_end);

  return (
    <Sheet
      title={
        only ? range(only.statement) : t("card.files", { count: files.length + failed.length })
      }
      onClose={onClose}
    >
      <div className="grid grid-cols-1 gap-5">
        {!hasExpected && expected && (
          <Note tone="warn">
            <p className="font-semibold">{t("card.other_period")}</p>
            <p>{t("card.other_period_hint", { range: range(expected) })}</p>
          </Note>
        )}
        {files.map(({ file, statement }, index) => (
          <StatementDetails
            // The same file can be chosen only once.
            key={index}
            statement={statement}
            isOnly={!!only}
            replace={replaced.includes(file)}
            onReplace={(yes) =>
              setReplaced((all) => (yes ? [...all, file] : all.filter((f) => f !== file)))
            }
          />
        ))}
        {failed.map(({ name, error }) => (
          <Note key={name} tone="bad">
            <p className="font-semibold">{name}</p>
            <p>{errorText(error)}</p>
          </Note>
        ))}
        {toAdd.length > 0 ? (
          <>
            <p className="text-sm text-ink-2">{t("card.explain")}</p>
            <Button busy={save.isPending} onClick={() => save.mutate(undefined)}>
              {only
                ? t("card.confirm", { count: only.statement.purchases.length })
                : t("card.confirm_files", { count: toAdd.length })}
            </Button>
          </>
        ) : (
          <Button look="tonal" onClick={onClose}>
            {t("common.close")}
          </Button>
        )}
      </div>
    </Sheet>
  );
}

function StatementDetails({
  statement,
  isOnly,
  replace,
  onReplace,
}: {
  statement: CardStatement;
  isOnly: boolean;
  replace: boolean;
  onReplace: (yes: boolean) => void;
}) {
  const { t, i18n } = useTranslation();
  const range = useRange();
  const day = (iso: string) => formatDay(iso, i18n.language);
  const isDifferent = statement.compared === "different";
  const about =
    statement.compared === "same"
      ? t("card.same")
      : isDifferent
        ? t("card.different")
        : !statement.is_final
          ? t("card.is_running")
          : statement.settlement
            ? t("card.matches", { date: day(statement.settlement.booked_on) })
            : t("card.no_charge", { date: day(statement.charged_on ?? statement.period_end) });
  const differences = isDifferent && (
    <>
      <Purchases title={t("card.only_in_file")} purchases={statement.only_in_file} />
      <Purchases title={t("card.only_in_app")} purchases={statement.only_in_app} />
      <Checkbox label={t("card.replace")} checked={replace} onChange={onReplace} />
    </>
  );

  if (isOnly) {
    return (
      <>
        <div>
          <Amount cents={statement.spent_cents} className="amount-hero text-4xl" />
          <p className={`mt-2 ${isDifferent ? "text-warn" : "text-ink-2"}`}>{about}</p>
        </div>
        {differences || <Purchases purchases={statement.purchases} />}
      </>
    );
  }
  return (
    <section className="grid grid-cols-1 gap-3 rounded-[24px] bg-surface-1 p-4 [&_li]:bg-surface-2">
      <div>
        <h3 className="flex items-baseline justify-between gap-4 text-lg">
          {range(statement)}
          <Amount cents={statement.spent_cents} />
        </h3>
        <p className={`mt-1 text-sm ${isDifferent ? "text-warn" : "text-ink-2"}`}>{about}</p>
      </div>
      {differences}
      {statement.compared === "new" && (
        <details>
          <summary className="flex min-h-11 w-fit items-center text-sm font-medium text-primary">
            {t("card.purchases", { count: statement.purchases.length })}
          </summary>
          <Purchases purchases={statement.purchases} />
        </details>
      )}
    </section>
  );
}

function Purchases({
  title,
  purchases,
}: {
  title?: string;
  purchases: CardStatement["purchases"];
}) {
  const { i18n } = useTranslation();
  if (!purchases.length) return null;
  return (
    <div>
      {title && <p className="mb-2 text-sm font-medium text-ink-2">{title}</p>}
      <ul className="stack">
        {purchases.map((p, index) => (
          <li
            // Two equal purchases on one day are possible.
            key={index}
            className="flex items-center justify-between gap-4 px-5 py-2.5"
          >
            <span className="min-w-0">
              <span className="block truncate font-medium">{p.name}</span>
              <span className="block text-sm text-ink-3">{formatDay(p.date, i18n.language)}</span>
            </span>
            <Amount
              cents={p.amount_cents}
              sign={p.amount_cents > 0}
              className={p.amount_cents > 0 ? "text-good" : ""}
            />
          </li>
        ))}
      </ul>
    </div>
  );
}
