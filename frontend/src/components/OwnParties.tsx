import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api } from "../lib/api";
import { useApi, useMoney, useSave } from "../lib/hooks";
import type { Outlook, OwnPartyList } from "../lib/types";
import { Amount, Button, Chips, Field, MoneyField, Sheet } from "./ui";

function useAnswer() {
  const { t } = useTranslation();
  return useSave(
    (body: { transaction_id: number; is_own: boolean }) => api("/own-parties", "POST", body),
    { done: t("own.answered") },
  );
}

/** Asks about parties that look like an own account the app does not know. */
export function OwnQuestions() {
  const { t } = useTranslation();
  const money = useMoney();
  const list = useApi<OwnPartyList>("/own-parties");
  const answer = useAnswer();
  if (!list.data?.suggested.length) return null;
  return (
    <section>
      <h2 className="mb-1 px-2 text-xl">{t("own.question")}</h2>
      <p className="mb-3 px-2 text-ink-2">{t("own.question_hint")}</p>
      <div className="stack">
        {list.data.suggested.map((s) => (
          <div key={s.transaction_id} className="px-5 py-4">
            <p className="truncate font-medium">{s.name}</p>
            <p className="mt-0.5 mb-3 text-sm text-ink-2">
              {t("own.both_ways", { came: money(s.in_cents), went: money(s.out_cents) })}
            </p>
            <div className="flex flex-wrap gap-2">
              <Button
                small
                disabled={answer.isPending}
                aria-label={t("own.yes_name", { name: s.name })}
                onClick={() => answer.mutate({ transaction_id: s.transaction_id, is_own: true })}
              >
                {t("own.yes")}
              </Button>
              <Button
                small
                look="tonal"
                disabled={answer.isPending}
                aria-label={t("own.no_name", { name: s.name })}
                onClick={() => answer.mutate({ transaction_id: s.transaction_id, is_own: false })}
              >
                {t("own.no")}
              </Button>
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}

/** Everyone who paid in a month, so own money that is taken for income stands out. */
export function IncomeFrom({ parties }: { parties: Outlook["income_from"] }) {
  const { t } = useTranslation();
  const answer = useAnswer();
  if (!parties.length) return null;
  return (
    <ul className="stack">
      {parties.map((p) => (
        <li
          key={p.transaction_id}
          className="flex items-center justify-between gap-3 bg-surface-2! py-2.5 pr-2 pl-4"
        >
          <span className="min-w-0">
            <span className="block truncate">{p.name}</span>
            <Amount cents={p.amount_cents} className="text-sm text-ink-2" />
          </span>
          <Button
            look="text"
            small
            className="shrink-0"
            disabled={answer.isPending}
            aria-label={t("own.yes_name", { name: p.name })}
            onClick={() => answer.mutate({ transaction_id: p.transaction_id, is_own: true })}
          >
            {t("own.mine")}
          </Button>
        </li>
      ))}
    </ul>
  );
}

/** On a single transaction. */
export function MarkAsOwn({ transactionId, onDone }: { transactionId: number; onDone: () => void }) {
  const { t } = useTranslation();
  const answer = useSave(
    () => api("/own-parties", "POST", { transaction_id: transactionId, is_own: true }),
    { done: t("own.answered"), onDone },
  );
  return (
    <Button look="tonal" small busy={answer.isPending} onClick={() => answer.mutate(undefined)}>
      {t("own.yes")}
    </Button>
  );
}

const KINDS = ["savings", "personal", "joint"] as const;

function AddToApp({ party, onClose }: { party: OwnPartyList["own"][number]; onClose: () => void }) {
  const { t } = useTranslation();
  const [name, setName] = useState(party.name.slice(0, 120));
  const [kind, setKind] = useState<(typeof KINDS)[number]>("savings");
  const [cents, setCents] = useState<number | null>(null);
  const add = useSave(
    () =>
      api(`/own-parties/${party.id}/account`, "POST", {
        name: name.trim(),
        account_type: kind,
        balance_cents: cents,
      }),
    { done: t("own.added"), onDone: onClose },
  );
  return (
    <Sheet title={t("own.add_title")} onClose={onClose}>
      <div className="grid grid-cols-1 gap-5">
        <p className="text-ink-2">{t("own.add_explain")}</p>
        <Field
          label={t("common.name")}
          maxLength={120}
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <div>
          <p className="mb-2 text-sm font-medium text-ink-2">{t("accounts.kind")}</p>
          <Chips
            wrap
            label={t("accounts.kind")}
            value={kind}
            onChange={setKind}
            options={KINDS.map((value) => ({ value, label: t(`enums.account_type.${value}`) }))}
          />
        </div>
        <MoneyField
          label={t("own.balance_now")}
          hint={t(kind === "savings" ? "own.balance_savings" : "own.balance_other")}
          allowNegative={kind !== "savings"}
          cents={cents}
          onChange={setCents}
        />
        <Button
          disabled={!name.trim() || cents === null}
          busy={add.isPending}
          onClick={() => add.mutate(undefined)}
        >
          {t("own.add")}
        </Button>
      </div>
    </Sheet>
  );
}

/** What was marked before, to add it to the app or to undo it. */
export function OwnPartyAccounts() {
  const { t } = useTranslation();
  const list = useApi<OwnPartyList>("/own-parties");
  const [adding, setAdding] = useState<OwnPartyList["own"][number] | null>(null);
  const forget = useSave((id: number) => api(`/own-parties/${id}`, "DELETE"), {
    done: t("own.undone"),
  });
  if (!list.data?.own.length) return null;
  return (
    <section>
      <h2 className="mb-1 px-2 text-xl">{t("own.title")}</h2>
      <p className="mb-3 px-2 text-ink-2">{t("own.explain")}</p>
      <ul className="stack">
        {list.data.own.map((p) => (
          <li key={p.id} className="px-5 py-4">
            <p className="truncate font-medium">{p.name}</p>
            {p.iban && <p className="amount text-sm text-ink-3">{p.iban}</p>}
            <div className="mt-3 flex flex-wrap gap-2">
              <Button
                small
                look="tonal"
                aria-label={t("own.add_name", { name: p.name })}
                onClick={() => setAdding(p)}
              >
                {t("own.add")}
              </Button>
              <Button
                look="text"
                small
                disabled={forget.isPending}
                aria-label={t("own.undo_name", { name: p.name })}
                onClick={() => forget.mutate(p.id)}
              >
                {t("own.undo")}
              </Button>
            </div>
          </li>
        ))}
      </ul>
      {adding && <AddToApp party={adding} onClose={() => setAdding(null)} />}
    </section>
  );
}
