import { ArrowLeft, Check, Copy, ExternalLink, Upload } from "lucide-react";
import { type ReactNode, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { ApiError, api } from "../lib/api";
import { useErrorText, useSave } from "../lib/hooks";
import type { BankStatus } from "../lib/types";
import { Button, Field, Note } from "./ui";

const STEPS = ["start", "account", "register", "key", "link", "connect"] as const;
const KEY_STEP = STEPS.indexOf("key");
const STORAGE_KEY = "bank-setup-step";

function rememberedStep(): number {
  try {
    const step = Number(localStorage.getItem(STORAGE_KEY));
    return Number.isInteger(step) && step > 0 && step < STEPS.length ? step : 0;
  } catch {
    return 0; // storage can be blocked
  }
}

/** Connecting a bank, one step at a time. The step is remembered, because most of it happens
 *  on another website. */
export function BankSetup({ status, onConnect }: { status: BankStatus; onConnect: () => void }) {
  const { t } = useTranslation();
  const [chosen, setChosen] = useState(rememberedStep);
  // The key decides what is possible: before it nothing can be connected.
  const index = status.is_configured
    ? Math.max(chosen, KEY_STEP + 1)
    : Math.min(chosen, KEY_STEP);
  const step = STEPS[index];
  const go = (next: number) => {
    setChosen(next);
    try {
      localStorage.setItem(STORAGE_KEY, String(next));
    } catch {
      // not remembered, but it still works now
    }
  };
  const next = () => go(index + 1);
  const reset = useSave(() => api("/bank/app", "DELETE"), { onDone: () => go(2) });
  const hasHttps = status.redirect_url.startsWith("https://");
  const site = status.redirect_url.replace(/\/api\/bank\/callback$/, "");

  return (
    <div className="rounded-[28px] bg-surface-1 p-5 md:p-6">
      {index > 0 && (
        <div className="mb-4">
          <p className="text-sm font-medium text-ink-2">
            {t("guide.progress", { step: index, total: STEPS.length - 1 })}
          </p>
          <div className="mt-2 flex gap-1" aria-hidden>
            {STEPS.slice(1).map((name, i) => (
              <span
                key={name}
                className={`h-1.5 flex-1 rounded-full ${i < index ? "bg-primary" : "bg-surface-3"}`}
              />
            ))}
          </div>
        </div>
      )}
      <h3 className="text-xl">{t(`guide.${step}.title`)}</h3>
      <div className="mt-3 grid grid-cols-1 gap-4">
        {step === "start" && (
          <>
            <p className="text-ink-2">{t("guide.start.text")}</p>
            <List items={["safe", "free", "time"].map((key) => t(`guide.start.${key}`))} />
            {hasHttps ? (
              <Button className="justify-self-start" onClick={next}>
                {t("guide.start.go")}
              </Button>
            ) : (
              <Note tone="warn">
                <p className="font-semibold">{t("guide.https.title")}</p>
                <p className="mt-1">{t("guide.https.text")}</p>
                <code className="mt-2 block break-all">PUBLIC_BASE_URL=https://…</code>
              </Note>
            )}
          </>
        )}
        {step === "account" && (
          <>
            <Steps items={["open", "email", "link"].map((key) => t(`guide.account.${key}`))} />
            <SiteLink href="https://enablebanking.com/sign-in/">{t("guide.account.go")}</SiteLink>
            <Next onBack={() => go(index - 1)} onNext={next}>
              {t("guide.account.done")}
            </Next>
          </>
        )}
        {step === "register" && (
          <>
            <Steps
              items={["open", "production", "generate"].map((key) => t(`guide.register.${key}`))}
            />
            <SiteLink href="https://enablebanking.com/cp/applications">
              {t("guide.register.go")}
            </SiteLink>
            <p className="text-ink-2">{t("guide.register.copy")}</p>
            <div className="grid grid-cols-1 gap-2">
              <CopyRow label={t("guide.register.name")} value="Maanbegroting" />
              <CopyRow label={t("guide.register.redirect")} value={status.redirect_url} />
              <CopyRow
                label={t("guide.register.description")}
                value={t("guide.register.description_value")}
              />
              <CopyRow label={t("guide.register.privacy")} value={site} />
              <CopyRow label={t("guide.register.terms")} value={site} />
            </div>
            <p className="text-ink-2">{t("guide.register.email")}</p>
            <p className="text-ink-2">{t("guide.register.finish")}</p>
            <Help title={t("guide.register.help")}>{t("guide.register.help_text")}</Help>
            <Next onBack={() => go(index - 1)} onNext={next}>
              {t("guide.register.done")}
            </Next>
          </>
        )}
        {step === "key" && <KeyStep onBack={() => go(index - 1)} onDone={next} />}
        {step === "link" && (
          <>
            <Note>
              <span className="flex items-center gap-2 text-good">
                <Check size={18} className="shrink-0" aria-hidden /> {t("guide.link.key_works")}
              </span>
            </Note>
            <p className="text-ink-2">{t("guide.link.text")}</p>
            <Steps items={["open", "bank", "each"].map((key) => t(`guide.link.${key}`))} />
            <SiteLink href="https://enablebanking.com/cp/applications">
              {t("guide.register.go")}
            </SiteLink>
            <Help title={t("guide.link.help")}>{t("guide.link.help_text")}</Help>
            <Next onNext={next}>{t("guide.link.done")}</Next>
          </>
        )}
        {step === "connect" && (
          <>
            <p className="text-ink-2">{t("guide.connect.text")}</p>
            <Steps items={["choose", "approve", "back"].map((key) => t(`guide.connect.${key}`))} />
            <Help title={t("guide.connect.help")}>{t("guide.connect.help_text")}</Help>
            <Next onBack={() => go(index - 1)} onNext={onConnect}>
              {t("bank.connect")}
            </Next>
          </>
        )}
        {status.is_configured && status.can_reset && (
          <Button
            look="text"
            small
            className="-ml-3 justify-self-start"
            busy={reset.isPending}
            onClick={() => reset.mutate(undefined)}
          >
            {t("guide.start_over")}
          </Button>
        )}
      </div>
    </div>
  );
}

function KeyStep({ onBack, onDone }: { onBack: () => void; onDone: () => void }) {
  const { t } = useTranslation();
  const errorText = useErrorText();
  const input = useRef<HTMLInputElement>(null);
  const [appId, setAppId] = useState("");
  const [unnamed, setUnnamed] = useState<File | null>(null);
  const send = useSave(
    (file: File) => {
      const form = new FormData();
      form.append("file", file);
      if (appId.trim()) form.append("app_id", appId.trim());
      return api("/bank/app", "PUT", form);
    },
    { quiet: true, onDone },
  );
  const upload = (file: File) =>
    send.mutate(file, {
      onError: (error) =>
        setUnnamed(error instanceof ApiError && error.code === "app_id_needed" ? file : null),
    });
  return (
    <>
      <p className="text-ink-2">{t("guide.key.text")}</p>
      <p className="rounded-[12px] bg-surface-2 px-3 py-2 text-sm break-all text-ink-2">
        aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee.pem
      </p>
      <input
        ref={input}
        type="file"
        hidden
        aria-label={t("guide.key.choose")}
        onChange={(event) => {
          const file = event.target.files?.[0];
          if (file) upload(file);
          event.target.value = "";
        }}
      />
      {send.error && !unnamed ? <Note tone="bad">{errorText(send.error)}</Note> : null}
      {unnamed && (
        <div className="grid grid-cols-1 gap-3">
          <Note tone="warn">{t("guide.key.renamed")}</Note>
          <Field
            label={t("guide.key.app_id")}
            hint={t("guide.key.app_id_hint")}
            autoCapitalize="none"
            autoComplete="off"
            value={appId}
            onChange={(e) => setAppId(e.target.value)}
          />
          <Button
            look="accent"
            className="justify-self-start"
            disabled={!appId.trim()}
            busy={send.isPending}
            onClick={() => upload(unnamed)}
          >
            {t("guide.key.try")}
          </Button>
        </div>
      )}
      <p className="text-sm text-ink-3">{t("guide.key.safe")}</p>
      <Help title={t("guide.key.help")}>{t("guide.key.help_text")}</Help>
      <div className="flex flex-wrap gap-2">
        <Back onClick={onBack} />
        <Button busy={send.isPending} onClick={() => input.current?.click()}>
          <Upload size={18} aria-hidden />
          {send.isPending ? t("guide.key.checking") : t("guide.key.choose")}
        </Button>
      </div>
    </>
  );
}

// --- Parts ---

export function Steps({ items }: { items: string[] }) {
  return (
    <ol className="grid list-decimal gap-2.5 pl-5 marker:font-semibold marker:text-primary">
      {items.map((item) => (
        <li key={item} className="pl-1">
          {item}
        </li>
      ))}
    </ol>
  );
}

function List({ items }: { items: string[] }) {
  return (
    <ul className="grid gap-2">
      {items.map((item) => (
        <li key={item} className="flex gap-3">
          <Check size={18} className="mt-1 shrink-0 text-good" aria-hidden />
          <span>{item}</span>
        </li>
      ))}
    </ul>
  );
}

export function SiteLink({ href, children }: { href: string; children: string }) {
  const { t } = useTranslation();
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className="morph inline-flex min-h-12 items-center gap-2 justify-self-start bg-primary-box px-6 font-semibold text-on-primary-box hover:bg-[#833050]"
    >
      {children}
      <ExternalLink size={18} aria-label={t("guide.new_tab")} />
    </a>
  );
}

function CopyRow({ label, value }: { label: string; value: string }) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  const copy = () =>
    navigator.clipboard?.writeText(value).then(
      () => {
        setCopied(true);
        setTimeout(() => setCopied(false), 2000);
      },
      () => {}, // it can still be selected by hand
    );
  return (
    <div className="flex items-center gap-2 rounded-[16px] bg-surface-2 py-2 pr-2 pl-4">
      <span className="min-w-0 flex-1">
        <span className="block text-sm text-ink-3">{label}</span>
        <span className="block break-all select-all">{value}</span>
      </span>
      <Button
        look="text"
        small
        className="shrink-0"
        aria-label={t("guide.copy_name", { name: label })}
        onClick={copy}
      >
        {copied ? <Check size={16} aria-hidden /> : <Copy size={16} aria-hidden />}
        {copied ? t("setup.copied") : t("guide.copy")}
      </Button>
    </div>
  );
}

function Help({ title, children }: { title: string; children: ReactNode }) {
  return (
    <details>
      <summary className="flex min-h-11 w-fit items-center text-sm font-medium text-primary">
        {title}
      </summary>
      <p className="text-sm whitespace-pre-line text-ink-2">{children}</p>
    </details>
  );
}

function Back({ onClick }: { onClick: () => void }) {
  const { t } = useTranslation();
  return (
    <Button look="tonal" onClick={onClick}>
      <ArrowLeft size={18} aria-hidden /> {t("guide.back")}
    </Button>
  );
}

function Next({
  onBack,
  onNext,
  children,
}: {
  onBack?: () => void;
  onNext: () => void;
  children: string;
}) {
  return (
    <div className="flex flex-wrap gap-2">
      {onBack && <Back onClick={onBack} />}
      <Button onClick={onNext}>{children}</Button>
    </div>
  );
}
