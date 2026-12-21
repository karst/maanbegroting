import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useToast } from "../components/Toast";
import { ApiError, api } from "./api";
import { formatCents } from "./money";
import type { Account, CategoryGroup } from "./types";

/** GET with caching. The path is the key. */
export function useApi<T>(path: string, enabled = true) {
  return useQuery<T, ApiError>({ queryKey: [path], queryFn: () => api<T>(path), enabled });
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
