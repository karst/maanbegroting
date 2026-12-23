import { ArrowDown, ArrowLeftRight, Paperclip, StickyNote } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useCategoryName, useTransactionNames } from "../lib/hooks";
import type { Transaction } from "../lib/types";
import { Amount, RoutedAmount } from "./ui";

export function TransactionRow({
  transaction: tx,
  onOpen,
  title,
  note,
}: {
  transaction: Transaction;
  onOpen?: () => void;
  title?: string;
  note?: string;
}) {
  const { t } = useTranslation();
  const nameOf = useCategoryName();
  const names = useTransactionNames();
  const detail =
    note ??
    (tx.is_internal_transfer ? names.transfer(tx) : nameOf(tx.category_key, tx.category_name));
  const content = (
    <>
      <span className="min-w-0">
        <span className="block truncate font-medium">{title ?? names.title(tx)}</span>
        <span
          className={`flex items-center gap-1.5 text-sm ${
            tx.category_id || tx.is_internal_transfer || note ? "text-ink-3" : "text-warn"
          }`}
        >
          {tx.is_internal_transfer && <ArrowLeftRight size={14} aria-hidden />}
          <span className="truncate">{detail}</span>
          {tx.documents.length > 0 && (
            <Paperclip size={14} aria-label={t("transaction.has_document")} />
          )}
          {tx.user_note && <StickyNote size={14} aria-label={t("transaction.has_note")} />}
        </span>
      </span>
      <Amount
        cents={tx.amount_cents}
        sign={tx.amount_cents > 0}
        className={
          tx.is_internal_transfer
            ? "text-ink-3"
            : tx.amount_cents > 0
              ? "font-semibold text-good"
              : "font-semibold"
        }
      />
    </>
  );
  const style = "flex w-full min-h-16 items-center justify-between gap-4 px-5 py-2.5 text-left";
  return onOpen ? (
    <button
      type="button"
      onClick={onOpen}
      className={`${style} rounded-[inherit] hover:bg-surface-2`}
    >
      {content}
    </button>
  ) : (
    <div className={style}>{content}</div>
  );
}

/** A transfer between own accounts as one row, whichever side it is. */
export function RoutedRow({
  transaction: tx,
  onOpen,
}: {
  transaction: Transaction;
  onOpen: () => void;
}) {
  const { t } = useTranslation();
  const { from, to } = useTransactionNames().route(tx);
  return (
    <button
      type="button"
      onClick={onOpen}
      className="flex min-h-16 w-full items-center justify-between gap-4 rounded-[inherit] px-5 py-2.5 text-left hover:bg-surface-2"
    >
      <span className="min-w-0 text-ink-2">
        <span className="sr-only">{t("transaction.internal")}: </span>
        <span className="block truncate">{from}</span>
        <span className="flex items-center gap-1.5">
          <ArrowDown size={16} className="shrink-0 text-ink-3" aria-hidden />
          <span className="sr-only">{t("transaction.route_to")}</span>
          <span className="truncate">{to}</span>
          {tx.user_note && (
            <StickyNote
              size={14}
              className="shrink-0 text-ink-3"
              aria-label={t("transaction.has_note")}
            />
          )}
        </span>
      </span>
      <RoutedAmount cents={tx.amount_cents} className="shrink-0" />
    </button>
  );
}
