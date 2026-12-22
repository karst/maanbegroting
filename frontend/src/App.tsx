import { useQueryClient } from "@tanstack/react-query";
import { lazy, Suspense, useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import { BrowserRouter, Navigate, Route, Routes } from "react-router";
import { Providers } from "./components/Providers";
import { Shell } from "./components/Shell";
import { useToast } from "./components/Toast";
import { Button, Loaded } from "./components/ui";
import { sessionEnded } from "./lib/api";
import { isEmbedded } from "./lib/embedded";
import { useApi } from "./lib/hooks";
import i18n from "./lib/i18n";
import type { Status } from "./lib/types";
import { Accounts } from "./pages/Accounts";
import { Dashboard } from "./pages/Dashboard";
import { Energy } from "./pages/Energy";
import { Login, Setup } from "./pages/Entry";
import { Subscriptions } from "./pages/Subscriptions";
import { Transactions } from "./pages/Transactions";

// The only page with the chart library, which is most of the download.
const Budget = lazy(() => import("./pages/Budget"));

export default function App() {
  return (
    <Providers>
      <Gate />
    </Providers>
  );
}

function Gate() {
  const client = useQueryClient();
  const status = useApi<Status>("/auth/status");
  useEffect(() => {
    const check = () => void client.invalidateQueries({ queryKey: ["/auth/status"] });
    sessionEnded.addEventListener("end", check);
    return () => sessionEnded.removeEventListener("end", check);
  }, [client]);
  const enter = () => void client.invalidateQueries();

  return (
    <Loaded query={status}>
      {({ is_initialized, is_authenticated, reset_allowed }) =>
        !is_initialized ? (
          <Setup onDone={enter} />
        ) : !is_authenticated && isEmbedded ? (
          <FrameEnded onRetry={enter} />
        ) : !is_authenticated ? (
          <Login resetAllowed={reset_allowed} onDone={enter} />
        ) : (
          <Home />
        )
      }
    </Loaded>
  );
}

/** Never the login screen inside another page: a password does not belong there. */
function FrameEnded({ onRetry }: { onRetry: () => void }) {
  const { t } = useTranslation();
  return (
    <main className="grid min-h-dvh place-content-center justify-items-center gap-5 p-6 text-center">
      <h1 className="text-2xl">{t("home.frame_ended")}</h1>
      <p className="max-w-prose text-ink-2">{t("home.frame_ended_hint")}</p>
      <Button onClick={onRetry}>{t("home.try_again")}</Button>
    </main>
  );
}

function Home() {
  const { t } = useTranslation();
  const toast = useToast();
  const me = useApi<{ locale: string }>("/auth/me");
  const saved = me.data?.locale;
  useEffect(() => {
    if (saved) void i18n.changeLanguage(saved);
  }, [saved]);

  // The bank sends people back to /?bank=connected or /?bank=failed.
  const handled = useRef(false);
  useEffect(() => {
    const result = new URLSearchParams(window.location.search).get("bank");
    if (!result || handled.current) return;
    handled.current = true;
    window.history.replaceState(null, "", window.location.pathname);
    if (result === "connected") toast(t("bank.connected"));
    else toast(t("bank.not_completed"), "bad");
  }, [toast, t]);

  return (
    <BrowserRouter>
      <Shell>
        <Suspense>
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/transactions" element={<Transactions />} />
            <Route path="/budget" element={<Budget />} />
            <Route path="/subscriptions" element={<Subscriptions />} />
            <Route path="/accounts" element={<Accounts />} />
            <Route path="/energy" element={<Energy />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </Suspense>
      </Shell>
    </BrowserRouter>
  );
}
