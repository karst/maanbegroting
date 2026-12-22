import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api, query } from "../lib/api";
import { formatDay } from "../lib/dates";
import { useAccounts, useApi, useMoney, useSave, useTransactionNames } from "../lib/hooks";
import { ESSENTIALITY, type Transaction, type TransactionPage, type TransferLink } from "../lib/types";
import { StatementOfCharge } from "./CardStatements";
import { CategorySelect } from "./CategorySelect";
import { DocumentPanel } from "./DocumentPanel";
import { MarkAsOwn } from "./OwnParties";
import { TransactionRow } from "./TransactionRow";
import { Amount, Button, Checkbox, Chips, Sheet } from "./ui";

export function TransactionSheet({
  transaction: tx,
  onClose,
}: {
  transaction: Transaction;
  onClose: () => void;
}) {
  const { t, i18n } = useTranslation();
  const accounts = useAccounts();
  const names = useTransactionNames();
  const title = names.title(tx);
  const [category, setCategory] = useState(tx.category_id);
  const [similar, setSimilar] = useState(false);
  const [level, setLevel] = useState(tx.essentiality);
  const [note, setNote] = useState(tx.user_note ?? "");
  const save = useSave(
    () =>
      api(`/transactions/${tx.id}`, "PATCH", {
        ...(category !== tx.category_id || similar ? { category_id: category } : {}),
        ...(similar && category ? { apply_to_similar: true } : {}),
        ...(level !== tx.essentiality ? { essentiality: level } : {}),
        user_note: note.trim() || null,
      }),
    { done: t("transaction.saved"), onDone: onClose },
  );
  const account = accounts.data?.find((a) => a.id === tx.account_id);

  return (
    <Sheet title={title} onClose={onClose}>
      <div className="grid grid-cols-1 gap-7">
        <div>
          <Amount cents={tx.amount_cents} sign={tx.amount_cents > 0} className="amount-hero text-4xl" />
          <p className="mt-2 text-ink-2">
            {formatDay(tx.booked_on, i18n.language, true)}
            {account && `, ${account.name}`}
          </p>
          {/* The bank's own wording, when the title shows something else. */}
          {tx.counterparty_name && tx.counterparty_name !== title && (
            <p className="mt-2 text-sm text-ink-3">{tx.counterparty_name}</p>
          )}
          {tx.description && <p className="mt-2 text-sm break-words text-ink-3">{tx.description}</p>}
          {tx.counterparty_iban && <p className="amount mt-1 text-sm text-ink-3">{tx.counterparty_iban}</p>}
        </div>

        {!tx.is_internal_transfer && (
          <>
            <div className="grid grid-cols-1 gap-2">
              <CategorySelect value={category} onChange={setCategory} />
              {category && tx.counterparty_name && (
                <Checkbox
                  label={t("transaction.apply_to_similar", { name: tx.counterparty_name })}
                  checked={similar}
                  onChange={setSimilar}
                />
              )}
            </div>
            <div>
              <p className="mb-2 text-sm font-medium text-ink-2">{t("transaction.essentiality")}</p>
              <Chips
                wrap
                label={t("transaction.essentiality")}
                value={level}
                onChange={setLevel}
                options={ESSENTIALITY.map((value) => ({
                  value,
                  label: t(`enums.essentiality.${value}`),
                }))}
              />
            </div>
          </>
        )}
        <label className="block">
          <span className="mb-1.5 block text-sm font-medium text-ink-2">{t("transaction.note")}</span>
          <textarea
            className="field min-h-20"
            maxLength={5000}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
        </label>
        <Button busy={save.isPending} onClick={() => save.mutate(undefined)}>
          {t("transaction.save")}
        </Button>

        {tx.is_card_charge && <StatementOfCharge transaction={tx} />}
        {/* A charge has a statement, not a receipt; one added before can still be removed. */}
        {!tx.is_internal_transfer && (!tx.is_card_charge || tx.documents.length > 0) && (
          <DocumentPanel transaction={tx} />
        )}
        <Links transaction={tx} onClose={onClose} />
      </div>
    </Sheet>
  );
}

function Links({ transaction: tx, onClose }: { transaction: Transaction; onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const names = useTransactionNames();
  const [choosing, setChoosing] = useState(false);
  const links = useApi<TransferLink[]>(`/transfers${query({ transaction_id: tx.id })}`);
  const counterparts = useApi<TransactionPage>(
    `/transactions${query({ amount_cents: -tx.amount_cents, is_internal_transfer: false, limit: 20 })}`,
    choosing,
  );
  const unlink = useSave((id: number) => api(`/transfers/${id}`, "DELETE"), {
    done: t("transfer.unlinked"),
    onDone: onClose,
  });
  const link = useSave(
    (other: Transaction) =>
      api("/transfers", "POST", {
        kind: "own_accounts",
        roles: {
          [tx.id]: tx.amount_cents < 0 ? "outgoing" : "incoming",
          [other.id]: tx.amount_cents < 0 ? "incoming" : "outgoing",
        },
      }),
    { done: t("transfer.linked"), onDone: onClose },
  );
  if (!links.data) return null;

  return (
    <section>
      <h3 className="mb-3 text-lg">{t("transfer.title")}</h3>
      {links.data.map((item) => (
        <div key={item.id} className="mb-3">
          <p className="mb-2 text-sm text-ink-2">{t(`transfer.explain_${item.kind}`)}</p>
          <div className="stack">
            {item.members
              .filter((m) => m.transaction.id !== tx.id)
              .map((m) => (
                <div key={m.transaction.id}>
                  <TransactionRow
                    transaction={m.transaction}
                    title={m.role === "covered" ? undefined : names.account(m.transaction)}
                    note={`${t(`transfer.${m.role}`)}, ${formatDay(m.transaction.booked_on, i18n.language)}`}
                  />
                </div>
              ))}
          </div>
          <Button look="tonal" small className="mt-3" busy={unlink.isPending} onClick={() => unlink.mutate(item.id)}>
            {t("transfer.unlink")}
          </Button>
        </div>
      ))}
      {links.data.length === 0 && !choosing && (
        <>
          <p className="mb-3 text-sm text-ink-2">{t("transfer.none")}</p>
          <div className="flex flex-wrap gap-2">
            <Button look="tonal" small onClick={() => setChoosing(true)}>
              {t("transfer.choose")}
            </Button>
            <MarkAsOwn transactionId={tx.id} onDone={onClose} />
          </div>
          <p className="mt-2 text-sm text-ink-3">{t("own.not_in_app")}</p>
        </>
      )}
      {choosing && counterparts.data && (
        <>
          <p className="mb-3 text-sm text-ink-2">
            {counterparts.data.items.length ? t("transfer.pick") : t("transfer.no_match")}
          </p>
          <div className="stack">
            {counterparts.data.items.map((other) => (
              <div key={other.id}>
                <TransactionRow
                  transaction={other}
                  note={formatDay(other.booked_on, i18n.language)}
                  onOpen={() => link.mutate(other)}
                />
              </div>
            ))}
          </div>
        </>
      )}
    </section>
  );
}

/** A possible transfer the app is not sure about. */
export function SuggestedTransfer({ link }: { link: TransferLink }) {
  const { t, i18n } = useTranslation();
  const money = useMoney();
  const confirm = useSave(() => api(`/transfers/${link.id}/confirm`, "POST"), {
    done: t("transfer.linked"),
  });
  const reject = useSave(() => api(`/transfers/${link.id}`, "DELETE"));
  const amount = Math.abs(link.members[0]?.transaction.amount_cents ?? 0);
  return (
    <article className="rounded-[28px] bg-surface-1 p-2">
      <p className="px-3 pt-3 pb-1 text-ink-2">
        {link.kind === "credit_card"
          ? t("transfer.ask_credit_card", { amount: money(amount) })
          : t("transfer.ask", { amount: money(amount) })}
      </p>
      {link.members.map((m) => (
        <TransactionRow
          key={m.transaction.id}
          transaction={m.transaction}
          note={formatDay(m.transaction.booked_on, i18n.language)}
        />
      ))}
      <div className="flex flex-wrap gap-2 p-3">
        <Button small busy={confirm.isPending} onClick={() => confirm.mutate(undefined)}>
          {t("transfer.yes")}
        </Button>
        <Button small look="tonal" busy={reject.isPending} onClick={() => reject.mutate(undefined)}>
          {t("transfer.no")}
        </Button>
      </div>
    </article>
  );
}
