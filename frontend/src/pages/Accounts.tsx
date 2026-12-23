import { CornerDownRight, Plus, RefreshCw, Upload } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { BankSetup, SiteLink, Steps } from "../components/BankSetup";
import { HomeAssistant } from "../components/HomeAssistant";
import { OwnPartyAccounts } from "../components/OwnParties";
import {
  Amount,
  Button,
  Chips,
  Empty,
  Field,
  Loaded,
  MoneyField,
  Note,
  SelectField,
  Sheet,
} from "../components/ui";
import { ApiError, api } from "../lib/api";
import { formatMoment, todayIso } from "../lib/dates";
import { isEmbedded } from "../lib/embedded";
import { useAccounts, useApi, useErrorText, useMoney, useSave } from "../lib/hooks";
import { ACCOUNT_TYPES, type Account, type AccountType, type BankStatus, type Scope } from "../lib/types";

/** Savings right after the account they belong to. */
function nested(accounts: Account[]): { account: Account; isSub: boolean }[] {
  const ids = new Set(accounts.map((a) => a.id));
  const isSub = (a: Account) => a.parent_id !== null && ids.has(a.parent_id);
  return accounts
    .filter((a) => !isSub(a))
    .flatMap((main) => [
      { account: main, isSub: false },
      ...accounts.filter((a) => a.parent_id === main.id).map((a) => ({ account: a, isSub: true })),
    ]);
}

export function Accounts() {
  const { t } = useTranslation();
  const accounts = useAccounts();
  const [open, setOpen] = useState<Account | "new" | null>(null);
  return (
    <div className="grid grid-cols-1 gap-10">
      <section>
        <h1 className="mb-4 text-3xl">{t("nav.accounts")}</h1>
        <Loaded query={accounts}>
          {(list) =>
            list.length ? (
              <div className="stack">
                {nested(list).map(({ account, isSub }) => (
                  <button
                    key={account.id}
                    type="button"
                    onClick={() => setOpen(account)}
                    className={`flex min-h-16 w-full items-center justify-between gap-4 py-3 pr-5 text-left hover:bg-surface-2 ${isSub ? "pl-6" : "pl-5"} ${account.is_archived ? "opacity-55" : ""}`}
                  >
                    {isSub && (
                      <CornerDownRight size={18} aria-hidden className="-mr-1 shrink-0 text-ink-3" />
                    )}
                    <span className="min-w-0 flex-1">
                      <span className="block truncate font-medium">{account.name}</span>
                      <span className="block truncate text-sm text-ink-3">
                        {t(`enums.account_type.${account.account_type}`)}, {t(`accounts.${account.tracking_mode}`)}
                      </span>
                    </span>
                    <Amount cents={account.balance_cents} className="font-semibold" />
                  </button>
                ))}
              </div>
            ) : (
              <Empty title={t("accounts.none")}>{t("accounts.none_hint")}</Empty>
            )
          }
        </Loaded>
        <Button look="tonal" className="mt-4" onClick={() => setOpen("new")}>
          <Plus size={18} aria-hidden /> {t("accounts.add")}
        </Button>
      </section>
      <OwnPartyAccounts />
      {/* Access is only arranged after a login with password and 2FA. */}
      {!isEmbedded && <BankSection />}
      <HomeAssistant />
      {open === "new" && <AccountForm account={null} onClose={() => setOpen(null)} />}
      {open && open !== "new" && <AccountSheet account={open} onClose={() => setOpen(null)} />}
    </div>
  );
}

// --- One account ---

function AccountSheet({ account, onClose }: { account: Account; onClose: () => void }) {
  const { t } = useTranslation();
  const [step, setStep] = useState<"menu" | "edit" | "check">("menu");
  if (step === "edit") return <AccountForm account={account} onClose={onClose} />;
  if (step === "check") return <CheckBalance account={account} onClose={onClose} />;
  return (
    <Sheet title={account.name} onClose={onClose}>
      <Amount cents={account.balance_cents} className="amount-hero text-4xl" />
      {account.tracking_mode === "shadow_ledger" && (
        <p className="mt-3 text-ink-2">{t("accounts.shadow_explain")}</p>
      )}
      {account.card_cycle && <CardCycle cycle={account.card_cycle} />}
      <div className="mt-7 grid grid-cols-1 gap-6">
        <CsvImport account={account} />
        <div className="grid grid-cols-1 gap-2">
          <Button look="tonal" onClick={() => setStep("check")}>
            {t("accounts.check_balance")}
          </Button>
          <Button look="tonal" onClick={() => setStep("edit")}>
            {t("accounts.edit")}
          </Button>
        </div>
      </div>
    </Sheet>
  );
}

type Cycle = NonNullable<Account["card_cycle"]>;

function useDay() {
  const { t } = useTranslation();
  return (day: number) => (day === 31 ? t("cycle.month_end") : t("cycle.day", { day }));
}

function CardCycle({ cycle }: { cycle: Cycle }) {
  const { t } = useTranslation();
  const day = useDay();
  const source = (own: number | null) =>
    t(own ? "cycle.by_hand" : cycle.has_statements ? "cycle.from_statements" : "cycle.assumed");
  const rows = [
    {
      label: t("cycle.period_end"),
      value: day(cycle.own_period_end_day ?? cycle.period_end_day),
      source: source(cycle.own_period_end_day),
    },
    {
      label: t("cycle.charge"),
      value: day(cycle.own_charge_day ?? cycle.charge_day),
      source: source(cycle.own_charge_day),
    },
  ];
  return (
    <dl className="stack mt-6">
      {rows.map((row) => (
        <div key={row.label} className="flex items-center justify-between gap-4 px-5 py-3">
          <dt>
            {row.label}
            <span className="block text-sm text-ink-3">{row.source}</span>
          </dt>
          <dd className="shrink-0 font-medium">{row.value}</dd>
        </div>
      ))}
    </dl>
  );
}

function DaySelect({
  label,
  hint,
  automatic,
  value,
  onChange,
}: {
  label: string;
  hint?: string;
  automatic: number;
  value: number | null;
  onChange: (day: number | null) => void;
}) {
  const { t } = useTranslation();
  const day = useDay();
  return (
    <label className="block">
      <span className="mb-1.5 block text-sm font-medium text-ink-2">{label}</span>
      <select
        className="field"
        value={value ?? ""}
        onChange={(e) => onChange(e.target.value ? Number(e.target.value) : null)}
      >
        <option value="">{t("cycle.automatic", { day: day(automatic) })}</option>
        {Array.from({ length: 31 }, (_, i) => i + 1).map((n) => (
          <option key={n} value={n}>
            {day(n)}
          </option>
        ))}
      </select>
      {hint && <span className="mt-1.5 block text-sm text-ink-3">{hint}</span>}
    </label>
  );
}

const SCOPE_OF: Record<AccountType, Scope> = {
  joint: "shared",
  personal: "solo",
  savings: "savings",
  credit_card: "solo",
  paypal: "solo",
};

function AccountForm({ account, onClose }: { account: Account | null; onClose: () => void }) {
  const { t } = useTranslation();
  const [name, setName] = useState(account?.name ?? "");
  const [type, setType] = useState<AccountType>(account?.account_type ?? "personal");
  const [iban, setIban] = useState(account?.iban ?? "");
  const [aliases, setAliases] = useState(account?.match_aliases.join(", ") ?? "");
  const [opening, setOpening] = useState<number | null>(account?.opening_balance_cents ?? 0);
  const cycle = account?.card_cycle;
  const [periodEnd, setPeriodEnd] = useState(cycle?.own_period_end_day ?? null);
  const [chargeDay, setChargeDay] = useState(cycle?.own_charge_day ?? null);
  const [parent, setParent] = useState(
    account?.stands_alone ? "none" : String(account?.parent_account_id ?? ""),
  );
  const accounts = useAccounts().data ?? [];
  const mains = accounts.filter((a) => a.account_type === "personal" || a.account_type === "joint");
  const automatic = accounts.find((a) => a.id === account?.auto_parent_id);
  const [deleting, setDeleting] = useState(false);
  const needsAlias = type === "savings" || type === "credit_card";

  const save = useSave(
    () => {
      const body = {
        name: name.trim(),
        account_type: type,
        budget_scope: SCOPE_OF[type],
        iban: iban.trim() || null,
        match_aliases: aliases.split(",").map((a) => a.trim()).filter(Boolean),
        opening_balance_cents: opening,
        parent_account_id: type === "savings" && Number(parent) ? Number(parent) : null,
        stands_alone: type === "savings" && parent === "none",
      };
      if (account) {
        const days = cycle
          ? { card_period_end_day: periodEnd, card_charge_day: chargeDay }
          : {};
        return api(`/accounts/${account.id}`, "PATCH", { ...body, ...days });
      }
      const tracking_mode = type === "savings" ? "shadow_ledger" : "csv_only";
      return api("/accounts", "POST", { ...body, tracking_mode });
    },
    { done: t("accounts.saved"), onDone: onClose },
  );
  const remove = useSave(() => api(`/accounts/${account?.id}`, "DELETE"), {
    done: t("accounts.deleted"),
    onDone: onClose,
  });

  return (
    <Sheet title={account ? t("accounts.edit") : t("accounts.add")} onClose={onClose}>
      <div className="grid grid-cols-1 gap-5">
        <Field label={t("common.name")} maxLength={120} value={name} onChange={(e) => setName(e.target.value)} />
        <div>
          <p className="mb-2 text-sm font-medium text-ink-2">{t("accounts.kind")}</p>
          <Chips
            wrap
            label={t("accounts.kind")}
            value={type}
            onChange={setType}
            options={ACCOUNT_TYPES.map((value) => ({ value, label: t(`enums.account_type.${value}`) }))}
          />
        </div>
        {type !== "paypal" && type !== "credit_card" && (
          <Field
            label="IBAN"
            hint={t("accounts.iban_hint")}
            autoCapitalize="characters"
            value={iban}
            onChange={(e) => setIban(e.target.value)}
          />
        )}
        {needsAlias && (
          <Field
            label={t("accounts.aliases")}
            hint={t(type === "savings" ? "accounts.aliases_savings" : "accounts.aliases_card")}
            value={aliases}
            onChange={(e) => setAliases(e.target.value)}
          />
        )}
        {type === "savings" && mains.length > 0 && (
          <SelectField label={t("accounts.main")} value={parent} onChange={(e) => setParent(e.target.value)}>
            <option value="">
              {automatic ? t("accounts.main_auto_name", { name: automatic.name }) : t("accounts.main_auto")}
            </option>
            {mains.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
            <option value="none">{t("accounts.main_none")}</option>
          </SelectField>
        )}
        {cycle && type === "credit_card" && (
          <>
            <DaySelect
              label={t("cycle.period_end")}
              automatic={cycle.period_end_day}
              value={periodEnd}
              onChange={setPeriodEnd}
            />
            <DaySelect
              label={t("cycle.charge")}
              hint={t("cycle.charge_hint")}
              automatic={cycle.charge_day}
              value={chargeDay}
              onChange={setChargeDay}
            />
          </>
        )}
        {account?.tracking_mode !== "psd2" && (
          <MoneyField
            label={t("accounts.opening")}
            hint={t("accounts.opening_hint")}
            allowNegative
            cents={opening}
            onChange={setOpening}
          />
        )}
        <Button disabled={!name.trim() || opening === null} busy={save.isPending} onClick={() => save.mutate(undefined)}>
          {t("accounts.save")}
        </Button>
        {account &&
          (deleting ? (
            <Note tone="bad">
              <p>{t("accounts.delete_explain")}</p>
              <Button look="tonal" small className="mt-3" busy={remove.isPending} onClick={() => remove.mutate(undefined)}>
                {t("common.sure_delete")}
              </Button>
            </Note>
          ) : (
            <Button look="text" onClick={() => setDeleting(true)}>
              {t("accounts.delete")}
            </Button>
          ))}
      </div>
    </Sheet>
  );
}

const DIFF_KINDS = ["interest", "rounding", "missing_tx", "other"] as const;

function CheckBalance({ account, onClose }: { account: Account; onClose: () => void }) {
  const { t } = useTranslation();
  const money = useMoney();
  const [actual, setActual] = useState<number | null>(null);
  const [kind, setKind] = useState<(typeof DIFF_KINDS)[number] | null>(null);
  const [note, setNote] = useState("");
  const today = todayIso();
  const difference = actual === null ? 0 : actual - account.balance_cents;
  const save = useSave(
    () =>
      api(`/accounts/${account.id}/reconciliations`, "POST", {
        actual_balance_cents: actual,
        reconciled_at: today,
        diff_kind: difference ? kind : null,
        note: note.trim() || null,
      }),
    { done: t("check.saved"), onDone: onClose },
  );
  return (
    <Sheet title={t("accounts.check_balance")} onClose={onClose}>
      <div className="grid grid-cols-1 gap-5">
        <p className="text-ink-2">{t("check.explain", { amount: money(account.balance_cents) })}</p>
        <MoneyField label={t("check.actual")} allowNegative cents={actual} onChange={setActual} />
        {difference !== 0 && (
          <div>
            <p className="mb-3 font-medium text-warn">
              {t("check.difference", { amount: money(difference, { sign: true }) })}
            </p>
            <Chips
              wrap
              label={t("check.why")}
              value={kind}
              onChange={setKind}
              options={DIFF_KINDS.map((value) => ({ value, label: t(`enums.diff_kind.${value}`) }))}
            />
          </div>
        )}
        <Field label={t("transaction.note")} value={note} onChange={(e) => setNote(e.target.value)} />
        <Button
          disabled={actual === null || (difference !== 0 && !kind)}
          busy={save.isPending}
          onClick={() => save.mutate(undefined)}
        >
          {t("check.save")}
        </Button>
      </div>
    </Sheet>
  );
}

// --- CSV import ---

const MAPPABLE = ["date", "amount", "name", "iban", "description", "direction"] as const;

function CsvImport({ account }: { account: Account }) {
  const { t } = useTranslation();
  const errorText = useErrorText();
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [columns, setColumns] = useState<string[] | null>(null);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [result, setResult] = useState<{ added: number; skipped: number; ignored: number } | null>(null);
  const [error, setError] = useState<string | null>(null);

  const send = useSave(
    ({ data, map }: { data: File; map?: Record<string, string> }) => {
      const form = new FormData();
      form.append("file", data);
      if (map) form.append("mapping", JSON.stringify(map));
      return api<{ added: number; skipped: number; ignored: number }>(
        `/accounts/${account.id}/import`,
        "POST",
        form,
      );
    },
    {
      quiet: true,
      onDone: (done) => {
        setResult(done);
        setColumns(null);
        setError(null);
      },
    },
  );
  const start = (data: File, map?: Record<string, string>) => {
    setResult(null);
    send.mutate(
      { data, map },
      {
        onError: (failure) => {
          const detail = failure instanceof ApiError ? (failure.detail as { columns?: string[] }) : null;
          if (failure instanceof ApiError && failure.code === "mapping_needed" && detail?.columns?.length) {
            setColumns(detail.columns);
            setError(null);
          } else if (failure instanceof ApiError && failure.code.startsWith("line ")) {
            setError(t("import.bad_line", { detail: failure.code }));
          } else setError(errorText(failure));
        },
      },
    );
  };

  return (
    <div className="grid grid-cols-1 gap-4">
      <input
        ref={input}
        type="file"
        hidden
        accept=".csv,text/csv"
        onChange={(event) => {
          const chosen = event.target.files?.[0];
          event.target.value = "";
          if (!chosen) return;
          setFile(chosen);
          setMapping({});
          setColumns(null);
          start(chosen);
        }}
      />
      <div>
        <Button busy={send.isPending} onClick={() => input.current?.click()} className="w-full">
          <Upload size={18} aria-hidden /> {send.isPending ? t("import.busy") : t("import.choose")}
        </Button>
        <p className="mt-2 text-sm text-ink-3">{t("import.hint")}</p>
      </div>
      {error && <Note tone="bad">{error}</Note>}
      {result && (
        <Note>
          <span role="status">
            {t("import.added", { count: result.added })}
            {result.skipped > 0 && ` ${t("import.skipped", { count: result.skipped })}`}
            {result.ignored > 0 && ` ${t("import.ignored", { count: result.ignored })}`}
          </span>
        </Note>
      )}
      {columns && file && (
        <div className="grid grid-cols-1 gap-4 rounded-[24px] bg-surface-1 p-4">
          <p>{t("import.map")}</p>
          {MAPPABLE.map((name) => (
            <SelectField
              key={name}
              label={t(`import.column_${name}`)}
              value={mapping[name] ?? ""}
              onChange={(e) => setMapping((m) => ({ ...m, [name]: e.target.value }))}
            >
              <option value="">{t("import.not_in_file")}</option>
              {columns.map((column) => (
                <option key={column}>{column}</option>
              ))}
            </SelectField>
          ))}
          <Button
            disabled={!mapping.date || !mapping.amount}
            busy={send.isPending}
            onClick={() =>
              start(file, Object.fromEntries(Object.entries(mapping).filter(([, column]) => column)))
            }
          >
            {t("import.start")}
          </Button>
        </div>
      )}
    </div>
  );
}

// --- Bank connection ---

function BankSection() {
  const { t, i18n } = useTranslation();
  const errorText = useErrorText();
  const bank = useApi<BankStatus>("/bank");
  const [choosing, setChoosing] = useState(false);
  const [addingPayPal, setAddingPayPal] = useState(false);
  const [removing, setRemoving] = useState<number | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const isReady = bank.data !== undefined;
  useEffect(() => {
    if (isReady && window.location.hash === "#bank") heading.current?.scrollIntoView();
  }, [isReady]);
  const sync = useSave(() => api<{ added: number }>("/bank/sync", "POST"));
  const connect = useSave(
    (bank_name: string) => api<{ url: string }>("/bank/connections", "POST", { bank_name, country: "NL" }),
    { onDone: ({ url }) => window.location.assign(url) },
  );
  const disconnect = useSave((id: number) => api(`/bank/connections/${id}`, "DELETE"), {
    done: t("bank.disconnected"),
    onDone: () => setRemoving(null),
  });

  return (
    <section>
      <h2 ref={heading} className="mb-3 scroll-mt-4 text-2xl">
        {t("bank.title")}
      </h2>
      <Loaded query={bank}>
        {(status) => (
          <div className="grid grid-cols-1 gap-4">
            {status.connections.map((c) => {
              const expired = c.status === "expired";
              const soon = !expired && c.days_left !== null && c.days_left <= 14;
              return (
                <article key={c.id} className="rounded-[28px] bg-surface-1 p-5">
                  <h3 className="text-lg">{c.bank_name}</h3>
                  <p className={expired || soon ? "text-warn" : "text-ink-2"}>
                    {expired ? t("bank.expired") : t("bank.valid", { count: c.days_left ?? 0 })}
                  </p>
                  {c.last_synced_at && (
                    <p className="text-sm text-ink-3">
                      {t("bank.last_sync", { when: formatMoment(c.last_synced_at, i18n.language) })}
                    </p>
                  )}
                  {c.last_error && !expired && (
                    <p className="mt-2 text-sm text-warn">{errorText(new ApiError(0, c.last_error, null))}</p>
                  )}
                  <div className="mt-4 flex flex-wrap gap-2">
                    {!expired && (
                      <Button small look="tonal" busy={sync.isPending} onClick={() => sync.mutate(undefined)}>
                        <RefreshCw size={16} aria-hidden /> {sync.isPending ? t("bank.syncing") : t("bank.sync")}
                      </Button>
                    )}
                    <Button
                      small
                      look={expired || soon ? "filled" : "tonal"}
                      busy={connect.isPending}
                      onClick={() => connect.mutate(c.bank_name)}
                    >
                      {t("bank.renew")}
                    </Button>
                    <Button
                      small
                      look={removing === c.id ? "danger" : "text"}
                      onClick={() => (removing === c.id ? disconnect.mutate(c.id) : setRemoving(c.id))}
                    >
                      {removing === c.id ? t("bank.sure_disconnect") : t("bank.disconnect")}
                    </Button>
                  </div>
                </article>
              );
            })}
            {status.is_configured && status.connections.length > 0 ? (
              <>
                {!status.connections.some((c) => isPayPal(c.bank_name)) && (
                  <article className="rounded-[28px] bg-primary-box p-5 text-on-primary-box">
                    <h3 className="text-lg">{t("paypal.title")}</h3>
                    <p className="mt-1 mb-4">{t("paypal.text")}</p>
                    <Button small onClick={() => setAddingPayPal(true)}>
                      {t("paypal.go")}
                    </Button>
                  </article>
                )}
                <Button className="justify-self-start" onClick={() => setChoosing(true)}>
                  {t("bank.connect")}
                </Button>
              </>
            ) : (
              <BankSetup status={status} onConnect={() => setChoosing(true)} />
            )}
          </div>
        )}
      </Loaded>
      {choosing && (
        <BankPicker busy={connect.isPending} onPick={connect.mutate} onClose={() => setChoosing(false)} />
      )}
      {addingPayPal && (
        <PayPalSheet busy={connect.isPending} onPick={connect.mutate} onClose={() => setAddingPayPal(false)} />
      )}
    </section>
  );
}

const isPayPal = (bank: string) => bank.toLowerCase().includes("paypal");

function PayPalSheet(props: { busy: boolean; onPick: (bank: string) => void; onClose: () => void }) {
  const { t } = useTranslation();
  const banks = useApi<string[]>("/bank/banks");
  return (
    <Sheet title={t("paypal.go")} onClose={props.onClose}>
      <Loaded query={banks}>
        {(names) => {
          const name = names.find(isPayPal);
          if (!name) return <p className="text-ink-2">{t("paypal.missing")}</p>;
          return (
            <div className="grid grid-cols-1 gap-5">
              <p className="text-ink-2">{t("paypal.first")}</p>
              <Steps items={["open", "link", "return"].map((key) => t(`paypal.${key}`))} />
              <SiteLink href="https://enablebanking.com/cp/applications">{t("guide.register.go")}</SiteLink>
              <Button busy={props.busy} onClick={() => props.onPick(name)}>
                {t("paypal.linked")}
              </Button>
              <p className="text-sm text-ink-3">{t("guide.start.safe")}</p>
            </div>
          );
        }}
      </Loaded>
    </Sheet>
  );
}

function BankPicker(props: { busy: boolean; onPick: (bank: string) => void; onClose: () => void }) {
  const { t } = useTranslation();
  const banks = useApi<string[]>("/bank/banks");
  const [chosen, setChosen] = useState("ING");
  return (
    <Sheet title={t("bank.connect")} onClose={props.onClose}>
      <Loaded query={banks}>
        {(names) => {
          const value = names.includes(chosen) ? chosen : "";
          return (
            <div className="grid grid-cols-1 gap-5">
              <SelectField label={t("bank.which")} value={value} onChange={(e) => setChosen(e.target.value)}>
                <option value="" disabled>
                  {t("common.choose")}
                </option>
                {names.map((name) => (
                  <option key={name}>{name}</option>
                ))}
              </SelectField>
              <p className="text-ink-2">{t("bank.what_happens")}</p>
              <Button disabled={!value} busy={props.busy} onClick={() => props.onPick(value)}>
                {t("bank.go")}
              </Button>
            </div>
          );
        }}
      </Loaded>
    </Sheet>
  );
}
