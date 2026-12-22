import { Check, ChevronRight } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { useAccounts, useApi, useCategories } from "../lib/hooks";
import type { TransactionPage } from "../lib/types";
import { Button } from "./ui";

const STORAGE_KEY = "getting-started-hidden";
const FEW_LEFT = 15; // a handful without a category does not matter

function wasHidden(): boolean {
  try {
    return localStorage.getItem(STORAGE_KEY) === "yes";
  } catch {
    return false; // storage can be blocked
  }
}

/** What to do after the first login, in order, until it is done or put away. */
export function GettingStarted() {
  const { t } = useTranslation();
  const accounts = useAccounts();
  const groups = useCategories();
  const hasAccounts = !!accounts.data?.length;
  const [hidden, setHidden] = useState(wasHidden);
  const uncategorized = useApi<TransactionPage>(
    "/transactions?uncategorized=true&is_internal_transfer=false&limit=1",
    hasAccounts && !hidden,
  );
  if (!accounts.data || !groups.data || (hasAccounts && (hidden || !uncategorized.data))) {
    return null;
  }

  const savings = accounts.data.filter((a) => a.account_type === "savings");
  const left = uncategorized.data?.total ?? 0;
  const steps = [
    { key: "transactions", to: "/accounts#bank", done: hasAccounts },
    ...(savings.length
      ? [
          {
            key: "savings",
            to: "/accounts",
            done: savings.every((a) => a.match_aliases.length > 0),
          },
        ]
      : []),
    { key: "categories", to: "/transactions", done: hasAccounts && left <= FEW_LEFT },
    {
      key: "budget",
      to: "/budget",
      done: groups.data.some((g) => g.categories.some((c) => c.monthly_budget_cents > 0)),
    },
  ];
  const current = steps.findIndex((s) => !s.done);
  if (current < 0) return null;

  const hide = () => {
    setHidden(true);
    try {
      localStorage.setItem(STORAGE_KEY, "yes");
    } catch {
      // not remembered, but it still works now
    }
  };

  return (
    <section>
      <h2 className="mb-1 px-2 text-xl">{t("start.title")}</h2>
      <p className="mb-3 px-2 text-ink-2">{t("start.text")}</p>
      <ol className="stack">
        {steps.map((step, index) => {
          const number = (
            <span
              className={`grid size-8 shrink-0 place-items-center rounded-full text-sm font-semibold ${
                step.done
                  ? "bg-surface-3 text-good"
                  : index === current
                    ? "bg-primary text-on-primary"
                    : "bg-surface-3 text-ink-2"
              }`}
            >
              {step.done ? <Check size={18} aria-label={t("start.done")} /> : index + 1}
            </span>
          );
          return (
            <li key={step.key}>
              {step.done ? (
                <p className="flex items-center gap-4 px-5 py-3 text-ink-3">
                  {number} {t(`start.${step.key}.title`)}
                </p>
              ) : (
                <Link to={step.to} className="flex items-center gap-4 px-5 py-4 hover:bg-surface-2">
                  {number}
                  <span className="min-w-0 flex-1">
                    <span className="block font-medium">{t(`start.${step.key}.title`)}</span>
                    {index === current && (
                      <span className="mt-1 block text-sm text-ink-2">
                        {t(`start.${step.key}.text`, { count: left })}
                      </span>
                    )}
                  </span>
                  <ChevronRight size={20} className="shrink-0 text-ink-3" aria-hidden />
                </Link>
              )}
            </li>
          );
        })}
      </ol>
      {hasAccounts && (
        <Button look="text" small className="mt-1" onClick={hide}>
          {t("start.hide")}
        </Button>
      )}
    </section>
  );
}
