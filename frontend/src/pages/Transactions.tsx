import { useInfiniteQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { useDeferredValue, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router";
import { CardStatements } from "../components/CardStatements";
import { Predictions } from "../components/Predictions";
import { RoutedRow, TransactionRow } from "../components/TransactionRow";
import { SuggestedTransfer, TransactionSheet } from "../components/TransactionSheet";
import { Button, Chips, Empty, Loaded, PeriodPicker } from "../components/ui";
import { type ApiError, api, query } from "../lib/api";
import { currentPeriod, formatDay, shiftPeriod } from "../lib/dates";
import { useApi, useCategories, useCategoryName } from "../lib/hooks";
import {
  ACCOUNT_TYPES,
  type AccountType,
  type Transaction,
  type TransactionPage,
  type TransferLink,
} from "../lib/types";

const PAGE = 100;
const MONTHS_AHEAD = 12; // as far as the server predicts

export function Transactions() {
  const { t, i18n } = useTranslation();
  const [params, setParams] = useSearchParams();
  const period = params.get("period") ?? currentPeriod();
  const categoryId = params.get("category");
  const [type, setType] = useState<AccountType | "all" | "uncategorized">("all");
  const [text, setText] = useState("");
  const search = useDeferredValue(text.trim());
  const [open, setOpen] = useState<Transaction | null>(null);
  const suggestions = useApi<TransferLink[]>("/transfers?status=suggested");
  const groups = useCategories();
  const nameOf = useCategoryName();
  const category = groups.data?.flatMap((g) => g.categories).find((c) => String(c.id) === categoryId);

  // On the list of one kind of account it does matter whether money came in or went out.
  const isWhole = type === "all";
  const filters = {
    // Searching looks through all months.
    period: search ? null : period,
    search,
    category_id: categoryId,
    account_type: type === "all" || type === "uncategorized" ? null : type,
    ...(type === "uncategorized" ? { uncategorized: true, is_internal_transfer: false } : {}),
    ...(isWhole ? { merge_transfers: true } : {}),
    limit: PAGE,
  };
  const pages = useInfiniteQuery<TransactionPage, ApiError>({
    queryKey: ["/transactions", filters],
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      api(`/transactions${query({ ...filters, offset: pageParam as number })}`),
    getNextPageParam: (last, all) => {
      const loaded = all.reduce((n, page) => n + page.items.length, 0);
      return loaded < last.total && last.items.length ? loaded : undefined;
    },
    placeholderData: (previous) => previous,
  });
  const change = (changes: Record<string, string | null>) =>
    setParams((old) => {
      const next = new URLSearchParams(old);
      for (const [key, value] of Object.entries(changes)) {
        if (value) next.set(key, value);
        else next.delete(key);
      }
      return next;
    });
  // Later months are for a quick look ahead: opening the page always starts at this month.
  useEffect(() => {
    if (period > currentPeriod()) change({ period: null });
    // Only when the page opens.
  }, []);
  const isLater = period > currentPeriod();
  const showPredictions =
    !search && !categoryId && type !== "uncategorized";

  return (
    <div className="grid grid-cols-1 gap-5">
      <div className="flex flex-col items-start gap-4 md:flex-row md:items-center md:justify-between">
        <PeriodPicker
          period={period}
          last={shiftPeriod(currentPeriod(), MONTHS_AHEAD)}
          onChange={(next) => change({ period: next === currentPeriod() ? null : next })}
        />
        <label className="relative w-full md:w-72">
          <span className="sr-only">{t("transactions.search")}</span>
          <Search size={20} className="absolute top-1/2 left-4 -translate-y-1/2 text-ink-3" aria-hidden />
          <input
            type="search"
            className="field rounded-full pl-12"
            placeholder={t("transactions.search")}
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
        </label>
      </div>
      <Chips
        label={t("transactions.filter")}
        value={type}
        onChange={setType}
        options={[
          { value: "all" as const, label: t("transactions.all") },
          ...ACCOUNT_TYPES.map((value) => ({ value, label: t(`enums.account_type.${value}`) })),
          { value: "uncategorized" as const, label: t("common.uncategorized") },
        ]}
      />
      {category && (
        <p className="flex items-center gap-2 text-ink-2">
          {t("transactions.only_category", { name: nameOf(category.key, category.custom_name) })}
          <Button look="text" small onClick={() => change({ category: null })}>
            {t("transactions.show_all")}
          </Button>
        </p>
      )}
      {!search && !categoryId && !isLater && !!suggestions.data?.length && (
        <section className="grid grid-cols-1 gap-3">
          <h2 className="text-xl">{t("transfer.suggestions")}</h2>
          {suggestions.data.slice(0, 3).map((link) => (
            <SuggestedTransfer key={link.id} link={link} />
          ))}
        </section>
      )}
      {!search && !categoryId && !isLater && (type === "all" || type === "credit_card") && (
        <CardStatements period={period} />
      )}
      {showPredictions && (
        <Predictions key={period} period={period} accountType={type === "all" ? null : type} />
      )}
      <Loaded query={pages}>
        {(data) => {
          const items = data.pages.flatMap((page) => page.items);
          if (!items.length && isLater && showPredictions) return null;
          if (!items.length) {
            return (
              <Empty title={t(search ? "transactions.nothing_found" : "transactions.none")}>
                {t(search ? "transactions.nothing_found_hint" : "transactions.none_hint")}
              </Empty>
            );
          }
          return (
            <>
              {byDay(items).map(([day, list]) => (
                <section key={day}>
                  <h2 className="mb-2 px-2 font-sans text-sm font-medium text-ink-2 first-letter:uppercase">
                    {formatDay(day, i18n.language, true)}
                  </h2>
                  <div className="stack">
                    {list.map((tx) => (
                      <div key={tx.id}>
                        {isWhole && tx.is_internal_transfer ? (
                          <RoutedRow transaction={tx} onOpen={() => setOpen(tx)} />
                        ) : (
                          <TransactionRow transaction={tx} onOpen={() => setOpen(tx)} />
                        )}
                      </div>
                    ))}
                  </div>
                </section>
              ))}
              {pages.hasNextPage && (
                <Button look="tonal" busy={pages.isFetchingNextPage} onClick={() => pages.fetchNextPage()}>
                  {t("transactions.more")}
                </Button>
              )}
            </>
          );
        }}
      </Loaded>
      {open && <TransactionSheet key={open.id} transaction={open} onClose={() => setOpen(null)} />}
    </div>
  );
}

function byDay(items: Transaction[]): [string, Transaction[]][] {
  const days = new Map<string, Transaction[]>();
  for (const item of items) days.set(item.booked_on, [...(days.get(item.booked_on) ?? []), item]);
  return [...days];
}
