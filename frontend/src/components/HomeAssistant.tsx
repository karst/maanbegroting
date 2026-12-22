import { Zap } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { api } from "../lib/api";
import { formatMoment } from "../lib/dates";
import { isEmbedded } from "../lib/embedded";
import { useApi, useSave } from "../lib/hooks";
import type { EnergyReport, HomeLink } from "../lib/types";
import { Steps } from "./BankSetup";
import { Button, Loaded, Note, Sheet } from "./ui";

/** Connecting Home Assistant, and ending that again. */
export function HomeAssistant() {
  const { t } = useTranslation();
  const energy = useApi<EnergyReport>("/energy");
  return (
    <section>
      <h2 className="mb-3 text-2xl">Home Assistant</h2>
      <div className="grid grid-cols-1 gap-3">
        {!isEmbedded && <Connection />}
        {!!energy.data?.meters.length && (
          <Link
            to="/energy"
            className="flex min-h-14 items-center gap-3 rounded-[24px] bg-surface-1 px-5 py-3 font-medium hover:bg-surface-2"
          >
            <Zap size={20} className="text-primary" aria-hidden /> {t("energy.title")}
          </Link>
        )}
      </div>
    </section>
  );
}

function Connection() {
  const { t, i18n } = useTranslation();
  const link = useApi<HomeLink>("/integrations/ha");
  const [pairing, setPairing] = useState(false);
  const [isSure, setSure] = useState(false);
  const unlink = useSave(() => api("/integrations/ha/unlink", "POST"), {
    done: t("home.disconnected"),
    onDone: () => setSure(false),
  });
  return (
    <Loaded query={link}>
      {(data) => (
        <article className="rounded-[28px] bg-surface-1 p-5">
          {data.status === "active" ? (
            <>
              <h3 className="text-lg">{t("home.connected")}</h3>
              <p className="mt-1 text-ink-2">
                {t("home.who", { names: new Intl.ListFormat(i18n.language).format(data.users) })}
              </p>
              <p className="mt-1 text-sm text-ink-3">{data.origins.join(", ")}</p>
              {data.last_seen_at && (
                <p className="text-sm text-ink-3">
                  {t("home.last_seen", { when: formatMoment(data.last_seen_at, i18n.language) })}
                </p>
              )}
              <Button
                small
                look={isSure ? "danger" : "tonal"}
                className="mt-4"
                busy={unlink.isPending}
                onClick={() => (isSure ? unlink.mutate(undefined) : setSure(true))}
              >
                {t(isSure ? "home.sure" : "home.disconnect")}
              </Button>
            </>
          ) : (
            <>
              <h3 className="text-lg">
                {t(data.status === "revoked" ? "home.ended" : "home.offer")}
              </h3>
              <p className="mt-1 mb-4 text-ink-2">{t("home.what")}</p>
              <Button onClick={() => setPairing(true)}>{t("home.connect")}</Button>
            </>
          )}
          {pairing && data.status !== "active" && <Pairing onClose={() => setPairing(false)} />}
        </article>
      )}
    </Loaded>
  );
}

function Pairing({ onClose }: { onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const [code, setCode] = useState<{ code: string; expires_at: string } | null>(null);
  const make = useSave(
    () => api<{ code: string; expires_at: string }>("/integrations/ha/pair", "POST"),
    { onDone: setCode },
  );
  // Closes by itself once Home Assistant has used the code.
  useApi<HomeLink>("/integrations/ha", true, code ? 3000 : false);
  return (
    <Sheet title={t("home.connect")} onClose={onClose}>
      <div className="grid grid-cols-1 gap-5">
        <Steps
          items={[
            t("home.step_install"),
            t("home.step_restart"),
            t("home.step_add"),
            t("home.step_code"),
          ]}
        />
        {code ? (
          <div className="rounded-[24px] bg-primary-box p-5 text-center text-on-primary-box">
            <p className="amount text-2xl font-semibold tracking-wider sm:text-3xl">{code.code}</p>
            <p className="mt-2 text-sm">
              {t("home.valid_until", { when: formatMoment(code.expires_at, i18n.language) })}
            </p>
          </div>
        ) : (
          <Button busy={make.isPending} onClick={() => make.mutate(undefined)}>
            {t("home.show_code")}
          </Button>
        )}
        <Note>{t("home.address", { url: window.location.origin })}</Note>
      </div>
    </Sheet>
  );
}
