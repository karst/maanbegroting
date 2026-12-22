import { Eye, EyeOff, X } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api } from "../lib/api";
import { currentPeriod, formatDay, formatPeriod } from "../lib/dates";
import { useAccounts, useApi, useCategories, useCategoryName, useSave } from "../lib/hooks";
import type { AccountType, Prediction, PredictionList } from "../lib/types";
import { PredictionSheet } from "./PredictionSheet";
import { Amount, Button, Empty, IconButton } from "./ui";

const STORAGE_KEY = "predictions-hidden";

function wasHidden(): boolean {
  try {
    return localStorage.getItem(STORAGE_KEY) === "yes";
  } catch {
    return false; // storage can be blocked
  }
}

export const whenKey = (p: Prediction) =>
  p.is_late
    ? "predictions.late"
    : p.awaits_statement
      ? "predictions.awaits"
      : "predictions.expected";

/** Income and charges still expected in this month or a later one. Dashed, because they are not real yet. */
export function Predictions({
  period,
  accountType,
}: {
  period: string;
  accountType: AccountType | null;
}) {
  const { t, i18n } = useTranslation();
  const list = useApi<PredictionList>(`/predictions?period=${period}`);
  const accounts = useAccounts();
  const groups = useCategories();
  const nameOf = useCategoryName();
  const [hidden, setHidden] = useState(wasHidden);
  const [open, setOpen] = useState<string | null>(null);
  const remove = useSave(
    (p: Prediction) => api("/predictions/dismissed", "POST", { source: p.source, date: p.date }),
    { done: t("predictions.removed_toast") },
  );
  const restore = useSave((id: number) => api(`/predictions/dismissed/${id}`, "DELETE"), {
    done: t("predictions.restored_toast"),
  });
  if (!list.data) return null;

  const typeOf = new Map(accounts.data?.map((a) => [a.id, a.account_type]));
  // The latest day on top, like the transactions below.
  const items = list.data.items
    .filter(
      (p) => !accountType || (p.account_id !== null && typeOf.get(p.account_id) === accountType),
    )
    .reverse();
  const removed = accountType ? [] : list.data.dismissed;
  const isLater = period > currentPeriod();
  const isPast = period < currentPeriod();
  if (!items.length && !removed.length) {
    return isLater ? (
      <Empty title={t("predictions.none")}>{t("predictions.none_hint")}</Empty>
    ) : null;
  }
  const categories = new Map(groups.data?.flatMap((g) => g.categories).map((c) => [c.id, c]));
  const isCard = (p: Prediction) => p.rhythm.startsWith("card_");
  const categoryOf = (p: Prediction) => {
    if (isCard(p)) return t(p.is_internal ? "predictions.card_counted" : "card.title");
    const category = p.category_id === null ? undefined : categories.get(p.category_id);
    return nameOf(category?.key ?? null, category?.custom_name ?? null);
  };
  const keyOf = (p: Prediction) => `${p.source} ${p.date}`;
  const opened = items.find((p) => keyOf(p) === open);

  const toggle = () => {
    setHidden(!hidden);
    try {
      localStorage.setItem(STORAGE_KEY, hidden ? "no" : "yes");
    } catch {
      // not remembered, but it still works now
    }
  };

  return (
    <section>
      <div className="mb-2 flex items-center justify-between gap-3 px-2">
        <h2 className="text-xl">
          {isLater
            ? t("predictions.title_later", { month: formatPeriod(period, i18n.language) })
            : t(isPast ? "predictions.title_past" : "predictions.title")}
        </h2>
        <Button look="text" small className="-mr-2" onClick={toggle} aria-expanded={!hidden}>
          {hidden ? <Eye size={18} aria-hidden /> : <EyeOff size={18} aria-hidden />}
          {hidden ? t("predictions.show", { n: items.length }) : t("predictions.hide")}
        </Button>
      </div>
      {!hidden && (
        <>
          <ul className="grid grid-cols-1 gap-1.5">
            {items.map((p) => {
              const date = formatDay(p.date, i18n.language);
              return (
                <li
                  key={keyOf(p)}
                  className="flex min-h-16 items-center rounded-[20px] border-2 border-dashed border-line pr-1.5"
                >
                  <button
                    type="button"
                    aria-haspopup="dialog"
                    onClick={() => setOpen(keyOf(p))}
                    className="flex min-w-0 flex-1 items-center gap-3 self-stretch rounded-[18px] py-2 pr-1 pl-4.5 text-left hover:bg-surface-1"
                  >
                    <span className="min-w-0 flex-1">
                      <span className="block truncate font-medium text-ink-2">{p.name}</span>
                      {groups.data && (
                        <span
                          className={`block truncate text-sm ${p.category_id || isCard(p) ? "text-ink-2" : "text-warn"}`}
                        >
                          {categoryOf(p)}
                        </span>
                      )}
                      <span className={`block text-sm ${p.is_late ? "text-warn" : "text-ink-3"}`}>
                        {t(whenKey(p), { date })}
                      </span>
                    </span>
                    <Amount
                      cents={p.amount_cents}
                      sign={p.amount_cents > 0}
                      className={p.amount_cents > 0 ? "text-good" : "text-ink-2"}
                    />
                  </button>
                  <IconButton
                    label={t("predictions.remove", { name: p.name, date })}
                    disabled={remove.isPending}
                    onClick={() => remove.mutate(p)}
                  >
                    <X size={20} />
                  </IconButton>
                </li>
              );
            })}
          </ul>
          {removed.length > 0 && (
            <details className="mt-1 px-2">
              <summary className="flex min-h-11 w-fit items-center text-sm font-medium text-ink-2">
                {t("predictions.removed", { count: removed.length })}
              </summary>
              <ul className="grid grid-cols-1">
                {removed.map((p) => (
                  <li key={p.id} className="flex min-h-12 items-center gap-3">
                    <span className="min-w-0 flex-1 text-ink-3">
                      <s className="block truncate">{p.name}</s>
                      <span className="block text-sm">{formatDay(p.date, i18n.language)}</span>
                    </span>
                    <Amount cents={p.amount_cents} className="text-ink-3" />
                    <Button
                      look="text"
                      small
                      aria-label={t("predictions.restore_name", { name: p.name })}
                      disabled={restore.isPending}
                      onClick={() => restore.mutate(p.id)}
                    >
                      {t("predictions.restore")}
                    </Button>
                  </li>
                ))}
              </ul>
            </details>
          )}
        </>
      )}
      {opened && (
        <PredictionSheet
          prediction={opened}
          category={categoryOf(opened)}
          payments={list.data.history[opened.source] ?? []}
          onClose={() => setOpen(null)}
        />
      )}
    </section>
  );
}
