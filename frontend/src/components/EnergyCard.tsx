import { ChevronRight, Zap } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { useApi, useMoney } from "../lib/hooks";
import type { EnergyForecast, EnergyReport } from "../lib/types";

export const STATUS_COLOR = { buffer: "text-good", on_track: "text-good", risk: "text-warn" };

/** On the overview, as soon as there is something to say. */
export function EnergyCard() {
  const { t } = useTranslation();
  const report = useApi<EnergyReport>("/energy");
  const known = report.data?.contracts.filter((c) => c.expected_cents !== null) ?? [];
  if (!known.length) return null;
  return (
    <Link
      to="/energy"
      className="flex items-center gap-4 rounded-[28px] bg-surface-1 p-5 hover:bg-surface-2"
    >
      <span className="grid size-12 shrink-0 place-items-center rounded-[18px] bg-primary-box text-on-primary-box">
        <Zap size={22} aria-hidden />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block font-medium">{t("energy.title")}</span>
        {known.map((c) => (
          <Outcome key={c.kind} forecast={c} />
        ))}
      </span>
      <ChevronRight size={20} className="shrink-0 text-ink-3" aria-hidden />
    </Link>
  );
}

function Outcome({ forecast: c }: { forecast: EnergyForecast }) {
  const { t } = useTranslation();
  const money = useMoney();
  const amount = money(Math.abs(c.difference_cents ?? c.expected_cents ?? 0), { whole: true });
  return (
    <span className="block text-sm text-ink-2">
      {t(`energy.kind.${c.kind}`)}:{" "}
      {c.status ? (
        <span className={STATUS_COLOR[c.status]}>
          {t(`energy.status.${c.status}`)}
          {c.status !== "on_track" && ` (${amount})`}
        </span>
      ) : (
        `${t("energy.expected").toLowerCase()} ${amount}`
      )}
    </span>
  );
}
