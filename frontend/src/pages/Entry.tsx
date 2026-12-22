import { useQueryClient } from "@tanstack/react-query";
import { type FormEvent, type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";
import { Steps } from "../components/BankSetup";
import { LanguageSwitch } from "../components/LanguageSwitch";
import { Button, Checkbox, Field, Note, Sheet } from "../components/ui";
import { ApiError, api } from "../lib/api";
import { useErrorText, useSave } from "../lib/hooks";

function EntryFrame(props: { title: string; intro?: string; children: ReactNode }) {
  return (
    <main className="mx-auto flex min-h-dvh w-full max-w-md flex-col px-5 py-6">
      <div className="flex items-center justify-between">
        <img src="/icon.svg" alt="Maanbegroting" className="size-11" />
        <LanguageSwitch />
      </div>
      <div className="my-auto py-10">
        <h1 className="text-4xl">{props.title}</h1>
        {props.intro && <p className="mt-3 text-ink-2">{props.intro}</p>}
        <div className="mt-8">{props.children}</div>
      </div>
    </main>
  );
}

function CodeField({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const { t } = useTranslation();
  return (
    <Field
      label={t("auth.code")}
      inputMode="numeric"
      autoComplete="one-time-code"
      maxLength={6}
      required
      value={value}
      onChange={(e) => onChange(e.target.value.replace(/\D/g, ""))}
      className="amount"
    />
  );
}

// --- First run ---

interface Started {
  setup_token: string;
  totp_secret: string;
  qr_svg: string;
  otpauth_uri: string;
}

export function Setup({ onDone }: { onDone: () => void }) {
  const [started, setStarted] = useState<Started | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  if (codes) return <RecoveryCodes codes={codes} onDone={onDone} />;
  if (started) {
    return <ConfirmCode started={started} onConfirmed={setCodes} onBack={() => setStarted(null)} />;
  }
  return <ChoosePassword onStarted={setStarted} />;
}

/** Runs a form's request; keeps the button busy and shows what went wrong. */
function useSubmit(send: () => Promise<void>) {
  const errorText = useErrorText();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    try {
      await send();
    } catch (failure) {
      setError(errorText(failure));
      setBusy(false);
    }
  };
  return { submit, busy, error, setError };
}

function ChoosePassword({ onStarted }: { onStarted: (started: Started) => void }) {
  const { t, i18n } = useTranslation();
  const [password, setPassword] = useState("");
  const [repeat, setRepeat] = useState("");
  const form = useSubmit(async () =>
    onStarted(await api<Started>("/auth/setup", "POST", { password, locale: i18n.language })),
  );
  const check = (event: FormEvent) => {
    const problem =
      password.length < 12
        ? t("setup.too_short")
        : password !== repeat
          ? t("setup.not_the_same")
          : null;
    form.setError(problem);
    if (problem) event.preventDefault();
    else void form.submit(event);
  };
  return (
    <EntryFrame title={t("setup.title")} intro={t("setup.intro")}>
      <form onSubmit={check} className="grid grid-cols-1 gap-5" noValidate>
        <Field
          label={t("auth.password")}
          hint={t("setup.password_hint")}
          type="password"
          autoComplete="new-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
        <Field
          label={t("setup.repeat_password")}
          type="password"
          autoComplete="new-password"
          value={repeat}
          onChange={(e) => setRepeat(e.target.value)}
        />
        {form.error && <Note tone="bad">{form.error}</Note>}
        <Button type="submit" busy={form.busy}>
          {t("common.continue")}
        </Button>
      </form>
    </EntryFrame>
  );
}

function ConfirmCode(props: {
  started: Started;
  onConfirmed: (codes: string[]) => void;
  onBack: () => void;
}) {
  const { t } = useTranslation();
  const [code, setCode] = useState("");
  const form = useSubmit(async () => {
    const body = { setup_token: props.started.setup_token, code };
    const done = await api<{ recovery_codes: string[] }>("/auth/setup/confirm", "POST", body);
    props.onConfirmed(done.recovery_codes);
  });
  return (
    <EntryFrame title={t("setup.scan_title")} intro={t("setup.scan_intro")}>
      <form onSubmit={form.submit} className="grid grid-cols-1 gap-5">
        <img
          src={`data:image/svg+xml;utf8,${encodeURIComponent(props.started.qr_svg)}`}
          alt={t("setup.qr_alt")}
          className="mx-auto w-56 rounded-[28px] bg-white p-2"
        />
        <Steps items={["app", "scan", "code"].map((key) => t(`setup.scan_${key}`))} />
        <a
          href={props.started.otpauth_uri}
          className="morph inline-flex min-h-12 items-center justify-center bg-surface-3 px-6 text-center font-semibold hover:bg-line md:hidden"
        >
          {t("setup.same_phone")}
        </a>
        <details className="text-sm text-ink-2">
          <summary className="min-h-8 font-medium text-primary">{t("setup.cannot_scan")}</summary>
          <p className="mt-2">{t("setup.type_secret")}</p>
          <p className="mt-2 rounded-[14px] bg-surface-2 p-3 tracking-wider break-all text-ink select-all">
            {props.started.totp_secret}
          </p>
        </details>
        <CodeField value={code} onChange={setCode} />
        {form.error && <Note tone="bad">{form.error}</Note>}
        <Button type="submit" busy={form.busy} disabled={code.length !== 6}>
          {t("setup.turn_on")}
        </Button>
        <Button look="text" onClick={props.onBack}>
          {t("setup.other_password")}
        </Button>
      </form>
    </EntryFrame>
  );
}

function RecoveryCodes({ codes, onDone }: { codes: string[]; onDone: () => void }) {
  const { t } = useTranslation();
  const [saved, setSaved] = useState(false);
  const [copied, setCopied] = useState(false);
  const copy = () =>
    // There is no clipboard without HTTPS; the codes can still be selected by hand.
    navigator.clipboard?.writeText(codes.join("\n")).then(
      () => setCopied(true),
      () => {},
    );
  return (
    <EntryFrame title={t("setup.codes_title")} intro={t("setup.codes_intro")}>
      <ul className="amount grid gap-x-6 gap-y-2 rounded-[28px] bg-surface-1 p-6 select-all min-[26rem]:grid-cols-2">
        {codes.map((code) => (
          <li key={code}>{code}</li>
        ))}
      </ul>
      <div className="mt-5 grid grid-cols-1 gap-3">
        <Button look="tonal" onClick={copy}>
          {copied ? t("setup.copied") : t("setup.copy_codes")}
        </Button>
        <Checkbox label={t("setup.codes_saved")} checked={saved} onChange={setSaved} />
        <Button disabled={!saved} onClick={onDone}>
          {t("setup.open_app")}
        </Button>
      </div>
    </EntryFrame>
  );
}

// --- Login ---

export function Login({ resetAllowed, onDone }: { resetAllowed: boolean; onDone: () => void }) {
  const { t, i18n } = useTranslation();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [useRecovery, setUseRecovery] = useState(false);
  const [resetting, setResetting] = useState(false);
  const form = useSubmit(async () => {
    const second = useRecovery ? { recovery_code: code } : { code };
    try {
      const me = await api<{ locale: string }>("/auth/login", "POST", { password, ...second });
      await i18n.changeLanguage(me.locale);
      onDone();
    } catch (failure) {
      // An app code works once, so it has to be typed again anyway.
      if (failure instanceof ApiError && failure.status === 401 && !useRecovery) setCode("");
      throw failure;
    }
  });
  return (
    <EntryFrame title={t("auth.title")}>
      <form onSubmit={form.submit} className="grid grid-cols-1 gap-5" noValidate>
        <Field
          label={t("auth.password")}
          type="password"
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
        {useRecovery ? (
          <Field
            label={t("auth.recovery_code")}
            hint={t("auth.recovery_hint")}
            autoComplete="off"
            autoCapitalize="none"
            value={code}
            onChange={(e) => setCode(e.target.value)}
          />
        ) : (
          <CodeField value={code} onChange={setCode} />
        )}
        {form.error && <Note tone="bad">{form.error}</Note>}
        <Button type="submit" busy={form.busy}>
          {t("auth.log_in")}
        </Button>
        <div className="grid grid-cols-1 gap-1">
          <Button
            look="text"
            onClick={() => {
              setUseRecovery(!useRecovery);
              setCode("");
            }}
          >
            {useRecovery ? t("auth.use_code") : t("auth.use_recovery")}
          </Button>
          {resetAllowed && (
            <Button look="text" onClick={() => setResetting(true)}>
              {t("auth.forgot")}
            </Button>
          )}
        </div>
      </form>
      {resetting && <ResetSheet onClose={() => setResetting(false)} />}
    </EntryFrame>
  );
}

function ResetSheet({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const [word, setWord] = useState("");
  const [sure, setSure] = useState(false);
  const reset = useSave(
    () => api("/auth/reset", "POST", { confirmation: "RESET", acknowledged: true }),
    {
      onDone: () => {
        onClose();
        void client.resetQueries();
      },
    },
  );
  return (
    <Sheet title={t("reset.title")} onClose={onClose}>
      <div className="grid grid-cols-1 gap-5">
        <p className="text-ink-2">{t("reset.explain")}</p>
        <Field
          label={t("reset.type_word")}
          autoComplete="off"
          autoCapitalize="characters"
          value={word}
          onChange={(e) => setWord(e.target.value)}
        />
        <Checkbox label={t("reset.understand")} checked={sure} onChange={setSure} />
        <Button
          look="danger"
          disabled={word !== "RESET" || !sure}
          busy={reset.isPending}
          onClick={() => reset.mutate(undefined)}
        >
          {t("reset.erase")}
        </Button>
      </div>
    </Sheet>
  );
}
