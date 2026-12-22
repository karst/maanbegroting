import { useState } from "react";
import { useTranslation } from "react-i18next";
import { formatDay } from "../lib/dates";
import { useAccounts } from "../lib/hooks";
import type { Prediction, Transaction } from "../lib/types";
import { TransactionRow } from "./TransactionRow";
import { TransactionSheet } from "./TransactionSheet";
import { Amount, Sheet } from "./ui";

/** Why something is expected: its rhythm, and the payments that showed it. */
export function PredictionSheet({
  prediction: p,
  category,
  payments,
  onClose,
}: {
  prediction: Prediction;
  category: string;
  payments: Transaction[];
  onClose: () => void;
}) {
  const { t, i18n } = useTranslation();
  const accounts = useAccounts();
  const [open, setOpen] = useState<Transaction | null>(null);
  const account = accounts.data?.find((a) => a.id === p.account_id);
  const date = formatDay(p.date, i18n.language);
  const isIncome = p.kind === "income";
  const rhythm = isIncome && p.rhythm === "monthly" ? "income_monthly" : p.rhythm;

  return (
    <>
      <Sheet title={p.name} onClose={onClose}>
        <div className="grid grid-cols-1 gap-7">
          <div>
            <Amount
              cents={p.amount_cents}
              sign={p.amount_cents > 0}
              className="amount-hero text-4xl"
            />
            <p className={`mt-2 ${p.is_late ? "text-warn" : "text-ink-2"}`}>
              {t(p.is_late ? "predictions.late" : "predictions.expected", { date })}
            </p>
            <p className="mt-1 text-ink-2">
              {category}
              {account && `, ${account.name}`}
            </p>
          </div>
          {payments.length ? (
            <>
              <p className="text-ink-2">
                {t(`predictions.why.${rhythm}`)}{" "}
                {isIncome
                  ? t("predictions.amount_income")
                  : payments[0]?.amount_cents === p.amount_cents && t("predictions.amount_charge")}
              </p>
              <section>
                <h3 className="mb-2 text-lg">{t("predictions.based_on")}</h3>
                <div className="stack">
                  {payments.map((tx) => (
                    <div key={tx.id}>
                      <TransactionRow
                        transaction={tx}
                        title={formatDay(tx.booked_on, i18n.language)}
                        onOpen={() => setOpen(tx)}
                      />
                    </div>
                  ))}
                </div>
              </section>
            </>
          ) : (
            <p className="text-ink-2">{t("predictions.no_history")}</p>
          )}
        </div>
      </Sheet>
      {open && <TransactionSheet key={open.id} transaction={open} onClose={() => setOpen(null)} />}
    </>
  );
}
