import { Plus, Trash2, Upload } from "lucide-react";
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { api } from "../lib/api";
import { useApi, useMoney, useSave } from "../lib/hooks";
import {
  type DocumentData,
  type PayslipFields,
  type ReceiptItem,
  SUB_CATEGORIES,
  type Transaction,
} from "../lib/types";
import { Button, Field, IconButton, Loaded, MoneyField, Note } from "./ui";

/** A receipt for money out, a payslip for money in. What was read is always shown for
 *  correction before it is saved. */
export function DocumentPanel({ transaction }: { transaction: Transaction }) {
  const { t } = useTranslation();
  const kind = transaction.amount_cents < 0 ? "receipt" : "payslip";
  const path = `/transactions/${transaction.id}/${kind}`;
  const [present, setPresent] = useState(transaction.documents.includes(kind));
  const [byHand, setByHand] = useState(false);
  const document = useApi<DocumentData>(path, present);
  const input = useRef<HTMLInputElement>(null);
  const upload = useSave(
    (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return api<DocumentData>(path, "POST", form);
    },
    {
      onDone: () => {
        setPresent(true);
        setByHand(false);
      },
    },
  );
  const leave = () => {
    setPresent(false);
    setByHand(false);
  };

  return (
    <section>
      <h3 className="mb-3 text-lg">{t(`document.${kind}`)}</h3>
      <input
        ref={input}
        type="file"
        hidden
        accept=".pdf,.jpg,.jpeg,.png,.webp"
        onChange={(event) => {
          const file = event.target.files?.[0];
          if (file) upload.mutate(file);
          event.target.value = "";
        }}
      />
      {!present && !byHand && (
        <div className="flex flex-wrap gap-2">
          <Button look="accent" busy={upload.isPending} onClick={() => input.current?.click()}>
            <Upload size={18} aria-hidden />
            {upload.isPending ? t("document.reading") : t(`document.upload_${kind}`)}
          </Button>
          <Button look="text" onClick={() => setByHand(true)}>
            {t("document.type_in")}
          </Button>
        </div>
      )}
      {(present || byHand) && (
        <Loaded query={present ? document : { data: emptyDocument(kind), error: null, refetch: leave }}>
          {(data) => (
            <div className="grid grid-cols-1 gap-4">
              {data.parse_status === "needs_review" && <Note tone="warn">{t("document.check")}</Note>}
              {data.parse_status === "failed" && <Note tone="warn">{t("document.failed")}</Note>}
              {kind === "receipt" ? (
                <ReceiptForm key={data.id} data={data} transaction={transaction} path={path} onSaved={() => setPresent(true)} />
              ) : (
                <PayslipForm key={data.id} data={data} transaction={transaction} path={path} onSaved={() => setPresent(true)} />
              )}
              <div className="-ml-3 flex flex-wrap">
                {data.has_file && (
                  <a
                    href={`/api${path}/file`}
                    className="morph inline-flex min-h-10 items-center px-4 text-sm font-semibold text-primary hover:bg-surface-3"
                  >
                    {t("document.download")}
                  </a>
                )}
                {present && (
                  <>
                    <Button look="text" small busy={upload.isPending} onClick={() => input.current?.click()}>
                      {upload.isPending ? t("document.reading") : t("document.replace")}
                    </Button>
                    <DeleteDocument path={path} onDone={leave} />
                  </>
                )}
              </div>
            </div>
          )}
        </Loaded>
      )}
    </section>
  );
}

const emptyDocument = (kind: "receipt" | "payslip"): DocumentData => ({
  id: 0,
  doc_type: kind,
  parse_status: "confirmed",
  has_file: false,
  fields: {},
  items: [],
  difference_cents: null,
});

function DeleteDocument({ path, onDone }: { path: string; onDone: () => void }) {
  const { t } = useTranslation();
  const [asking, setAsking] = useState(false);
  const remove = useSave(() => api(path, "DELETE"), { done: t("document.deleted"), onDone });
  return (
    <Button
      look={asking ? "danger" : "text"}
      small
      onClick={() => (asking ? remove.mutate(undefined) : setAsking(true))}
    >
      {asking ? t("common.sure_delete") : t("common.delete")}
    </Button>
  );
}

function Difference({ cents }: { cents: number | null }) {
  const { t } = useTranslation();
  const money = useMoney();
  if (cents === null) return null;
  const text =
    cents === 0
      ? t("document.matches")
      : t(cents < 0 ? "document.less" : "document.more", { amount: money(Math.abs(cents)) });
  return <p className={`font-medium ${cents === 0 ? "text-good" : "text-warn"}`}>{text}</p>;
}

interface FormProps {
  data: DocumentData;
  transaction: Transaction;
  path: string;
  onSaved: () => void;
}

type Draft = Omit<ReceiptItem, "line_total_cents" | "discount_cents"> & {
  line_total_cents: number | null;
  discount_cents: number | null;
  row: number;
};

let nextRow = 0;
const newLine = (): Draft => ({
  row: nextRow++,
  item_name: "",
  quantity: 1,
  line_total_cents: null,
  discount_cents: 0,
  sub_category: null,
});

function ReceiptForm({ data, transaction, path, onSaved }: FormProps) {
  const { t } = useTranslation();
  const [lines, setLines] = useState<Draft[]>(() =>
    data.items.length ? data.items.map((item) => ({ ...item, row: nextRow++ })) : [newLine()],
  );
  const complete = lines.every(
    (l) => l.item_name.trim() && l.line_total_cents !== null && l.discount_cents !== null,
  );
  const total = lines.reduce((sum, l) => sum + (l.line_total_cents ?? 0) - (l.discount_cents ?? 0), 0);
  const change = (row: number, part: Partial<Draft>) =>
    setLines((all) => all.map((l) => (l.row === row ? { ...l, ...part } : l)));
  const save = useSave(
    () => api(path, "PUT", { items: lines.map(({ row: _, ...item }) => item) }),
    { done: t("document.receipt_saved"), onDone: onSaved },
  );

  return (
    <>
      <ul className="stack">
        {lines.map((line, index) => {
          const n = index + 1;
          return (
            <li key={line.row} className="grid grid-cols-[minmax(0,1fr)_9.5rem] gap-2 p-3">
              <input
                className="field"
                aria-label={t("document.item_name", { n })}
                placeholder={t("document.item")}
                value={line.item_name}
                onChange={(e) => change(line.row, { item_name: e.target.value })}
              />
              <MoneyField
                hideLabel
                label={t("document.item_price", { n })}
                cents={line.line_total_cents}
                onChange={(cents) => change(line.row, { line_total_cents: cents })}
              />
              <div className="flex items-center gap-1">
                <select
                  className="field min-h-11 py-2 text-sm"
                  aria-label={t("document.item_kind", { n })}
                  value={line.sub_category ?? ""}
                  onChange={(e) =>
                    change(line.row, {
                      sub_category: (e.target.value || null) as Draft["sub_category"],
                    })
                  }
                >
                  <option value="">{t("document.no_kind")}</option>
                  {SUB_CATEGORIES.map((key) => (
                    <option key={key} value={key}>
                      {t(`enums.receipt_sub_category.${key}`)}
                    </option>
                  ))}
                </select>
                <IconButton
                  label={t("document.remove_line", { n })}
                  onClick={() => setLines((all) => all.filter((l) => l.row !== line.row))}
                >
                  <Trash2 size={18} />
                </IconButton>
              </div>
              <label className="flex items-center justify-end gap-2 text-sm text-ink-3">
                <span className="whitespace-nowrap" aria-hidden>{t("document.discount")}</span>
                <span className="w-20 [&_input]:min-h-11 [&_input]:px-3">
                  <MoneyField
                    hideLabel
                    label={t("document.item_discount", { n })}
                    cents={line.discount_cents}
                    onChange={(cents) => change(line.row, { discount_cents: cents })}
                  />
                </span>
              </label>
            </li>
          );
        })}
      </ul>
      <Button look="tonal" onClick={() => setLines((all) => [...all, newLine()])}>
        <Plus size={18} aria-hidden /> {t("document.add_line")}
      </Button>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Difference cents={lines.length ? total + transaction.amount_cents : null} />
        <Button
          disabled={!complete || lines.length === 0}
          busy={save.isPending}
          onClick={() => save.mutate(undefined)}
        >
          {t("document.save_receipt")}
        </Button>
      </div>
    </>
  );
}

const PAY_FIELDS = [
  "net_cents",
  "gross_cents",
  "holiday_pay_accrued_cents",
  "reimbursements_cents",
] as const;

function PayslipForm({ data, transaction, path, onSaved }: FormProps) {
  const { t } = useTranslation();
  const [fields, setFields] = useState<Partial<PayslipFields>>({
    ...data.fields,
    period_month: data.fields.period_month ?? transaction.booked_on.slice(0, 7),
  });
  const [hours, setHours] = useState(data.fields.hours_worked?.toString() ?? "");
  const hoursWorked = hours.trim() ? Number(hours.replace(",", ".")) : null;
  const net = fields.net_cents ?? null;
  const save = useSave(
    () => api(path, "PUT", { ...pick(fields), hours_worked: hoursWorked }),
    { done: t("document.payslip_saved"), onDone: onSaved },
  );
  return (
    <>
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        {PAY_FIELDS.map((name) => (
          <MoneyField
            key={name}
            label={t(`document.${name}`)}
            cents={fields[name] ?? null}
            onChange={(cents) => setFields((f) => ({ ...f, [name]: cents }))}
          />
        ))}
        <Field
          label={t("document.period_month")}
          type="month"
          value={fields.period_month ?? ""}
          onChange={(e) => setFields((f) => ({ ...f, period_month: e.target.value }))}
        />
        <Field
          label={t("document.hours_worked")}
          inputMode="decimal"
          value={hours}
          onChange={(e) => setHours(e.target.value)}
        />
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Difference cents={net === null ? null : net - transaction.amount_cents} />
        <Button
          disabled={net === null || !fields.period_month || Number.isNaN(hoursWorked)}
          busy={save.isPending}
          onClick={() => save.mutate(undefined)}
        >
          {t("document.save_payslip")}
        </Button>
      </div>
    </>
  );
}

const pick = (f: Partial<PayslipFields>) => ({
  ...Object.fromEntries(PAY_FIELDS.map((name) => [name, f[name] ?? null])),
  period_month: f.period_month,
});
