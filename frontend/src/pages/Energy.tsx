import { useState } from "react";
import { useTranslation } from "react-i18next";
import { STATUS_COLOR } from "../components/EnergyCard";
import {
  Amount,
  Button,
  Checkbox,
  Empty,
  Field,
  Loaded,
  MoneyField,
  Note,
  Sheet,
} from "../components/ui";
import { api } from "../lib/api";
import { formatDay, todayIso } from "../lib/dates";
import { useApi, useMoney, usePercent, useSave } from "../lib/hooks";
import { parseTariff, tariffToInput } from "../lib/money";
import type { EnergyForecast, EnergyReport, Utility } from "../lib/types";

export function Energy() {
  const { t } = useTranslation();
  const report = useApi<EnergyReport>("/energy");
  const [editing, setEditing] = useState<EnergyForecast | null>(null);
  return (
    <div className="grid grid-cols-1 gap-6">
      <header className="px-2">
        <h1 className="text-3xl">{t("energy.title")}</h1>
        <p className="mt-2 text-ink-2">{t("energy.intro")}</p>
      </header>
      <Loaded query={report}>
        {({ meters, contracts }) => {
          const shown = contracts.filter((c) =>
            c.kind === "water" ? meters.includes("water") : meters.some((m) => m !== "water"),
          );
          return shown.length ? (
            <>
              {shown.map((c) => (
                <Contract key={c.kind} forecast={c} onEdit={() => setEditing(c)} />
              ))}
              {editing && (
                <ContractSheet
                  forecast={editing}
                  meters={meters}
                  onClose={() => setEditing(null)}
                />
              )}
            </>
          ) : (
            <Empty title={t("energy.none")}>{t("energy.none_hint")}</Empty>
          );
        }}
      </Loaded>
    </div>
  );
}

function Contract({ forecast: c, onEdit }: { forecast: EnergyForecast; onEdit: () => void }) {
  const { t, i18n } = useTranslation();
  const money = useMoney();
  const percent = usePercent();
  const amount = (value: number, unit: string) =>
    `${new Intl.NumberFormat(i18n.language, { maximumFractionDigits: value < 10 ? 1 : 0 }).format(value)} ${unit}`;
  const difference = c.difference_cents;
  return (
    <section className="rounded-[36px] bg-surface-1 p-5 md:p-8">
      <h2 className="text-xl">{t(`energy.kind.${c.kind}`)}</h2>
      {c.is_set && (
        <p className="text-sm text-ink-3">
          {t("energy.year", {
            from: formatDay(c.year_from, i18n.language),
            to: formatDay(c.year_to, i18n.language),
          })}
        </p>
      )}
      {c.expected_cents !== null && (
        <>
          {c.status && (
            <p className={`mt-4 text-lg font-medium ${STATUS_COLOR[c.status]}`}>
              {t(`energy.status.${c.status}`)}
            </p>
          )}
          <p className="amount-hero mt-1 text-[clamp(2.25rem,10vw,3.5rem)]">
            {money(Math.abs(difference ?? c.expected_cents), { whole: true })}
          </p>
          <dl className="mt-4 grid grid-cols-1 gap-1.5">
            <Row label={t("energy.expected")} cents={c.expected_cents} />
            {c.advance_year_cents !== null && (
              <Row label={t("energy.advance")} cents={c.advance_year_cents} />
            )}
            {difference !== null && (
              <Row
                label={t(difference < 0 ? "energy.extra" : "energy.back")}
                cents={Math.abs(difference)}
              />
            )}
          </dl>
          {c.advised_monthly_cents !== null && c.status !== "on_track" && (
            <p className="mt-3 text-ink-2">
              {t(c.status ? "energy.advised" : "energy.actual", {
                amount: money(c.advised_monthly_cents),
              })}
            </p>
          )}
          {c.factor !== null && c.factor_from && (
            <p className="mt-2 text-sm text-ink-3">
              {t(`energy.factor_${c.factor_from}`, {
                percent: `${c.factor >= 1 ? "+" : "−"}${percent(Math.abs(Math.round((c.factor - 1) * 100)))}`,
              })}
            </p>
          )}
          {c.is_early && <p className="mt-3 text-sm text-warn">{t("energy.early")}</p>}
        </>
      )}
      <ul className="mt-6 grid grid-cols-1 gap-4">
        {c.usage.map((u) => (
          <li key={u.utility}>
            <p className="flex items-baseline justify-between gap-4">
              <span className="font-medium">{t(`energy.utility.${u.utility}`)}</span>
              <span className="amount text-sm text-ink-2">
                {t("energy.estimated", { amount: amount(u.expected, u.unit) })}
              </span>
            </p>
            <span className="mt-2 block h-3 rounded-full bg-surface-3" aria-hidden>
              <span
                style={{
                  width: `${u.expected ? Math.min(100, (u.measured / u.expected) * 100) : 0}%`,
                }}
                className="block h-full rounded-full bg-income"
              />
            </span>
            <p className="mt-1.5 text-sm text-ink-3">
              {t("energy.so_far", { amount: amount(u.measured, u.unit) })}
            </p>
          </li>
        ))}
      </ul>
      {c.skipped.length > 0 && (
        <details className="mt-5">
          <summary className="flex min-h-11 w-fit items-center text-sm font-medium text-warn">
            {t("energy.skipped", { count: c.skipped.length })}
          </summary>
          <p className="mb-3 text-sm text-ink-2">{t("energy.skipped_hint")}</p>
          <ul className="grid grid-cols-1 gap-1.5 text-sm">
            {c.skipped.map((s) => (
              <li key={`${s.utility}-${s.day}`} className="flex justify-between gap-4">
                <span className="text-ink-2">
                  {t(`energy.utility.${s.utility}`)}, {formatDay(s.day, i18n.language)}
                </span>
                <span className="amount">{amount(s.amount, s.unit)}</span>
              </li>
            ))}
          </ul>
        </details>
      )}
      {!c.is_set && <p className="mt-5 text-ink-2">{t("energy.set_hint")}</p>}
      {c.missing.length > 0 && (
        <div className="mt-5">
          <Note tone="warn">
            {t("energy.missing", {
              names: new Intl.ListFormat(i18n.language).format(
                c.missing.map((m) => t(`energy.utility.${m}`).toLowerCase()),
              ),
            })}
          </Note>
        </div>
      )}
      <Button
        look={c.is_set && !c.missing.length ? "tonal" : "filled"}
        className="mt-5"
        onClick={onEdit}
      >
        {t(c.is_set ? "energy.change" : "energy.set")}
      </Button>
    </section>
  );
}

function Row({ label, cents }: { label: string; cents: number }) {
  return (
    <div className="flex justify-between gap-4">
      <dt className="text-ink-2">{label}</dt>
      <dd>
        <Amount cents={cents} />
      </dd>
    </div>
  );
}

const TARIFF_KEY = {
  electricity: "electricity_microeur",
  solar_export: "return_microeur",
  gas: "gas_microeur",
  water: "water_microeur",
} as const;
const EXAMPLE = { electricity: 253470, solar_export: 60000, gas: 1301250, water: 1450000 };

function ContractSheet({
  forecast,
  meters,
  onClose,
}: {
  forecast: EnergyForecast;
  meters: Utility[];
  onClose: () => void;
}) {
  const { t, i18n } = useTranslation();
  const money = useMoney();
  const { kind, settings: old } = forecast;
  const utilities = meters.filter((m) => (m === "water") === (kind === "water"));
  const [startsOn, setStartsOn] = useState(old?.starts_on ?? todayIso());
  const [tariffs, setTariffs] = useState<Partial<Record<Utility, string>>>(() =>
    Object.fromEntries(
      utilities.map((u) => {
        const value = old?.[TARIFF_KEY[u]] ?? null;
        return [u, value === null ? "" : tariffToInput(value, i18n.language)];
      }),
    ),
  );
  const [fixed, setFixed] = useState<number | null>(old?.fixed_monthly_cents ?? 0);
  const [paysActual, setPaysActual] = useState(old?.pays_actual ?? false);
  const [advance, setAdvance] = useState<number | null>(old?.advance_monthly_cents ?? null);
  const [from, setFrom] = useState(old?.statement_from ?? "");
  const [to, setTo] = useState(old?.statement_to ?? "");
  const [cost, setCost] = useState<number | null>(old?.statement_cents ?? null);

  const wrong = (u: Utility) => !!tariffs[u] && parseTariff(tariffs[u] ?? "") === null;
  const parts = [from, to, cost !== null].filter(Boolean).length;
  const isHalf = !paysActual && parts > 0 && parts < 3;
  const save = useSave(
    () =>
      api(`/energy/${kind}`, "PUT", {
        starts_on: startsOn,
        ...Object.fromEntries(utilities.map((u) => [TARIFF_KEY[u], parseTariff(tariffs[u] ?? "")])),
        fixed_monthly_cents: fixed,
        advance_monthly_cents: paysActual ? null : advance,
        pays_actual: paysActual,
        statement_from: paysActual ? null : from || null,
        statement_to: paysActual ? null : to || null,
        statement_cents: paysActual ? null : cost,
      }),
    { done: t("energy.saved"), onDone: onClose },
  );
  return (
    <Sheet title={t(`energy.kind.${kind}`)} onClose={onClose}>
      <div className="grid grid-cols-1 gap-5">
        <Field
          label={t("energy.start")}
          hint={t("energy.start_hint")}
          type="date"
          value={startsOn}
          onChange={(e) => setStartsOn(e.target.value)}
        />
        {utilities.map((u) => (
          <Field
            key={u}
            label={t(`energy.tariff.${u}`)}
            hint={
              u === "solar_export"
                ? t("energy.return_hint")
                : t("energy.tariff_hint", { example: tariffToInput(EXAMPLE[u], i18n.language) })
            }
            error={wrong(u) ? t("errors.not_an_amount") : null}
            inputMode={u === "solar_export" ? "text" : "decimal"}
            className="amount"
            value={tariffs[u] ?? ""}
            onChange={(e) => setTariffs((all) => ({ ...all, [u]: e.target.value }))}
          />
        ))}
        <MoneyField
          label={t("energy.fixed")}
          hint={t("energy.fixed_hint")}
          allowNegative
          cents={fixed}
          onChange={setFixed}
        />
        <Checkbox label={t("energy.pays_actual")} checked={paysActual} onChange={setPaysActual} />
        {!paysActual && (
          <>
            <MoneyField
              label={t("energy.advance_month")}
              hint={
                forecast.usual_advance_cents
                  ? t("energy.advance_hint", { amount: money(forecast.usual_advance_cents) })
                  : undefined
              }
              cents={advance}
              onChange={setAdvance}
            />
            <fieldset className="grid grid-cols-1 gap-4 rounded-[24px] bg-surface-3/50 p-4">
              <legend className="contents">
                <span className="block font-medium">{t("energy.statement")}</span>
              </legend>
              <p className="text-sm text-ink-2">{t("energy.statement_hint")}</p>
              <Field
                label={t("energy.from_")}
                type="date"
                value={from}
                onChange={(e) => setFrom(e.target.value)}
              />
              <Field
                label={t("energy.to")}
                type="date"
                value={to}
                onChange={(e) => setTo(e.target.value)}
              />
              <MoneyField label={t("energy.cost")} cents={cost} onChange={setCost} />
              {isHalf && <p className="text-sm text-warn">{t("energy.statement_incomplete")}</p>}
            </fieldset>
          </>
        )}
        <Button
          disabled={!startsOn || fixed === null || isHalf || utilities.some(wrong)}
          busy={save.isPending}
          onClick={() => save.mutate(undefined)}
        >
          {t("energy.save")}
        </Button>
      </div>
    </Sheet>
  );
}
