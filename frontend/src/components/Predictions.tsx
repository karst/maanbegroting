import { Eye, EyeOff, X } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api } from "../lib/api";
import { formatDay } from "../lib/dates";
import { useAccounts, useApi, useSave } from "../lib/hooks";
import type { AccountType, Prediction, PredictionList } from "../lib/types";
import { Amount, Button, IconButton } from "./ui";

const STORAGE_KEY = "predictions-hidden";

function wasHidden(): boolean {
  try {
    return localStorage.getItem(STORAGE_KEY) === "yes";
  } catch {
    return false; // storage can be blocked
  }
}

/** Income and charges still expected this month. Dashed, because they are not real yet. */
export function Predictions({ accountType }: { accountType: AccountType | null }) {
  const { t, i18n } = useTranslation();
  const list = useApi<PredictionList>("/predictions");
  const accounts = useAccounts();
  const [hidden, setHidden] = useState(wasHidden);
  const remove = useSave(
    (p: Prediction) =>
      api("/predictions/dismissed", "POST", { source: p.source, date: p.date }),
    { done: t("predictions.removed_toast") },
  );
  const restore = useSave((id: number) => api(`/predictions/dismissed/${id}`, "DELETE"), {
    done: t("predictions.restored_toast"),
  });
  if (!list.data) return null;

  const typeOf = new Map(accounts.data?.map((a) => [a.id, a.account_type]));
  const items = list.data.items.filter(
    (p) => !accountType || (p.account_id !== null && typeOf.get(p.account_id) === accountType),
  );
  const removed = accountType ? [] : list.data.dismissed;
  if (!items.length && !removed.length) return null;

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
        <h2 className="text-xl">{t("predictions.title")}</h2>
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
                  key={`${p.source} ${p.date}`}
                  className="flex min-h-16 items-center gap-1 rounded-[20px] border-2 border-dashed border-line py-2 pr-1.5 pl-4.5"
                >
                  <span className="min-w-0 flex-1">
                    <span className="block truncate font-medium text-ink-2">{p.name}</span>
                    <span className={`block text-sm ${p.is_late ? "text-warn" : "text-ink-3"}`}>
                      {p.is_late
                        ? t("predictions.late", { date })
                        : t("predictions.expected", { date })}
                    </span>
                  </span>
                  <Amount
                    cents={p.amount_cents}
                    sign={p.amount_cents > 0}
                    className={p.amount_cents > 0 ? "text-good" : "text-ink-2"}
                  />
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
    </section>
  );
}
