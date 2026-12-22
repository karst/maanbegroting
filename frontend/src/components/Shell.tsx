import { useQueryClient } from "@tanstack/react-query";
import { motion } from "framer-motion";
import { CalendarDays, ChartNoAxesColumn, Landmark, ListOrdered, LogOut, Repeat } from "lucide-react";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { NavLink } from "react-router";
import { api } from "../lib/api";
import { isEmbedded } from "../lib/embedded";
import { useErrorText } from "../lib/hooks";
import { LanguageSwitch } from "./LanguageSwitch";
import { useToast } from "./Toast";
import { IconButton } from "./ui";

export function Shell({ children }: { children: ReactNode }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const toast = useToast();
  const errorText = useErrorText();
  const logout = async () => {
    try {
      await api("/auth/logout", "POST");
    } catch (error) {
      return toast(errorText(error), "bad");
    }
    // Shows the login screen first, then forgets everything that was on screen.
    await client.invalidateQueries({ queryKey: ["/auth/status"] });
    client.removeQueries({ predicate: (q) => q.queryKey[0] !== "/auth/status" });
  };
  const places = [
    { to: "/", icon: CalendarDays, label: t("nav.overview") },
    { to: "/transactions", icon: ListOrdered, label: t("nav.transactions") },
    { to: "/budget", icon: ChartNoAxesColumn, label: t("nav.budget") },
    { to: "/subscriptions", icon: Repeat, label: t("nav.subscriptions"), short: t("nav.subscriptions_short") },
    { to: "/accounts", icon: Landmark, label: t("nav.accounts") },
  ];
  return (
    <div className="md:pl-28">
      <header className="mx-auto flex max-w-5xl items-center justify-between px-4 pt-4 md:justify-end md:px-8">
        <img src="/icon.svg" alt="" className="size-10 md:hidden" />
        <div className="flex items-center gap-1">
          <LanguageSwitch saveToAccount />
          {!isEmbedded && (
            <IconButton label={t("auth.log_out")} onClick={logout}>
              <LogOut size={20} />
            </IconButton>
          )}
        </div>
      </header>
      <main className="mx-auto max-w-5xl px-4 pt-4 pb-32 md:px-8 md:pb-16">{children}</main>

      <nav
        aria-label={t("nav.label")}
        className="fixed inset-x-3 bottom-[max(0.75rem,env(safe-area-inset-bottom))] z-10 rounded-[32px] bg-surface-2 p-1.5 md:inset-y-0 md:right-auto md:left-0 md:flex md:w-28 md:flex-col md:justify-center md:rounded-none md:bg-bg"
      >
        <ul className="grid grid-cols-5 md:grid-cols-1 md:gap-3">
          {places.map(({ to, icon: Icon, label, short }) => (
            <li key={to}>
              <NavLink
                to={to}
                aria-label={label}
                className={({ isActive }) =>
                  `flex flex-col items-center gap-0.5 rounded-[24px] py-1.5 text-[0.6875rem] font-medium md:text-xs ${
                    isActive ? "text-on-primary-box" : "text-ink-2 hover:text-ink"
                  }`
                }
              >
                {({ isActive }) => (
                  <>
                    <span className="relative grid h-8 w-14 place-items-center">
                      {isActive && (
                        <motion.span
                          layoutId="place"
                          className="absolute inset-0 rounded-full bg-primary-box"
                          transition={{ type: "spring", stiffness: 520, damping: 34 }}
                        />
                      )}
                      <Icon size={21} className="relative" aria-hidden />
                    </span>
                    <span className="md:hidden">{short ?? label}</span>
                    <span className="hidden md:inline">{label}</span>
                  </>
                )}
              </NavLink>
            </li>
          ))}
        </ul>
      </nav>
    </div>
  );
}
