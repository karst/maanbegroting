import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useToast } from "../components/Toast";
import { ApiError, api } from "./api";
import { formatCents } from "./money";
import type { Account, CategoryGroup, Transaction } from "./types";

/** GET with caching. The path is the key. */
export function useApi<T>(path: string, enabled = true, everyMs: number | false = false) {
  return useQuery<T, ApiError>({
    queryKey: [path],
    queryFn: () => api<T>(path),
    enabled,
    refetchInterval: everyMs,
  });
}

export const useAccounts = () => useApi<Account[]>("/accounts");
export const useCategories = () => useApi<CategoryGroup[]>("/categories");

export function useErrorText() {
  const { t, i18n } = useTranslation();
  return (error: unknown): string => {
    const code = error instanceof ApiError ? error.code : "unknown";
    return i18n.exists(`errors.${code}`) ? t(`errors.${code}`) : t("errors.unknown", { code });
  };
}

/** A change on the server. Everything on screen is refreshed after it, because one label
 *  can change balances, budgets and the inbox at once. */
export function useSave<Input, Output = unknown>(
  save: (input: Input) => Promise<Output>,
  options: { done?: string; onDone?: (output: Output) => void; quiet?: boolean } = {},
) {
  const client = useQueryClient();
  const toast = useToast();
  const errorText = useErrorText();
  return useMutation<Output, unknown, Input>({
    mutationFn: save,
    onSuccess: async (output) => {
      options.onDone?.(output);
      if (options.done) toast(options.done);
      await client.invalidateQueries();
    },
    onError: (error) => {
      if (!options.quiet) toast(errorText(error), "bad");
    },
  });
}

export function useMoney() {
  const { i18n } = useTranslation();
  return (cents: number, options?: { whole?: boolean; sign?: boolean }) =>
    formatCents(cents, i18n.language, options);
}

/** Built-in categories have a key to translate, own ones a name. */
export function useCategoryName() {
  const { t } = useTranslation();
  return (key: string | null, name: string | null) =>
    name ?? (key ? t(`categories.${key}`) : t("common.uncategorized"));
}

export function usePercent() {
  const { i18n } = useTranslation();
  return (percent: number) =>
    new Intl.NumberFormat(i18n.language === "nl" ? "nl-NL" : "en-GB", {
      style: "percent",
      maximumFractionDigits: 1,
    }).format(percent / 100);
}

/** Own transfers go by the names the person gave the accounts, not the bank's wording. */
export function useTransactionNames() {
  const { t } = useTranslation();
  const accounts = useAccounts();
  const nameOf = (id: number | null) => accounts.data?.find((a) => a.id === id)?.name;
  return {
    account: (tx: Transaction) => nameOf(tx.account_id),
    title: (tx: Transaction) =>
      (tx.is_internal_transfer && nameOf(tx.transfer_account_id)) ||
      tx.counterparty_name ||
      tx.description ||
      t("transaction.no_name"),
    /** Where the money of an own transfer came from, and where it went. */
    route: (tx: Transaction) => {
      const here = nameOf(tx.account_id) ?? t("transaction.internal");
      const other =
        nameOf(tx.transfer_account_id) || tx.counterparty_name || t("transaction.internal_unknown");
      return tx.amount_cents < 0 ? { from: here, to: other } : { from: other, to: here };
    },
    transfer: (tx: Transaction) => {
      const account = nameOf(tx.account_id);
      if (!account) return t("transaction.internal");
      return tx.amount_cents < 0
        ? t("transaction.internal_from", { account })
        : t("transaction.internal_to", { account });
    },
  };
}
