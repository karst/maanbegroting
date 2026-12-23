import { ChevronLeft, ChevronRight, X } from "lucide-react";
import {
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
  type ReactNode,
  type SelectHTMLAttributes,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";
import { currentPeriod, formatPeriod, shiftPeriod } from "../lib/dates";
import { useErrorText, useMoney } from "../lib/hooks";
import { centsToInput, parseCents, formatRouted } from "../lib/money";
import { useSheetGestures } from "../lib/sheet";

const BUTTON = {
  filled: "bg-primary text-on-primary hover:bg-on-primary-box",
  tonal: "bg-surface-3 text-ink hover:bg-line",
  accent: "bg-primary-box text-on-primary-box hover:bg-[#833050]",
  text: "text-primary hover:bg-surface-3",
  danger: "bg-bad-box text-on-primary-box hover:bg-[#80301f]",
};

export function Button({
  look = "filled",
  small,
  busy,
  className = "",
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  look?: keyof typeof BUTTON;
  small?: boolean;
  busy?: boolean;
}) {
  return (
    <button
      type="button"
      {...props}
      disabled={props.disabled || busy}
      aria-busy={busy || undefined}
      className={`morph inline-flex items-center justify-center gap-2 font-semibold disabled:opacity-45 ${
        small ? "min-h-10 px-4 text-sm" : "min-h-12 px-6"
      } ${BUTTON[look]} ${className}`}
    />
  );
}

export function IconButton({
  label,
  className = "",
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { label: string }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      {...props}
      className={`morph grid size-11 shrink-0 place-items-center text-ink-2 hover:bg-surface-3 hover:text-ink disabled:opacity-40 ${className}`}
    />
  );
}

/** One choice out of a few. */
export function Chips<T extends string>({
  label,
  options,
  value,
  onChange,
  wrap,
}: {
  label: string;
  options: { value: T; label: string }[];
  value: T | null;
  onChange: (value: T) => void;
  wrap?: boolean;
}) {
  return (
    <div
      role="group"
      aria-label={label}
      className={`flex gap-2 ${wrap ? "flex-wrap" : "-mx-4 overflow-x-auto px-4 py-1 [scrollbar-width:none] md:mx-0 md:flex-wrap md:px-0"}`}
    >
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={value === option.value}
          onClick={() => onChange(option.value)}
          className={`min-h-10 shrink-0 px-4 text-sm font-medium transition-[border-radius,background-color] duration-200 ${
            value === option.value
              ? "rounded-[12px] bg-primary-box text-on-primary-box"
              : "rounded-[20px] bg-surface-2 text-ink-2 hover:bg-surface-3 in-[dialog]:bg-surface-3 in-[dialog]:hover:bg-line"
          }`}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

export function Field({
  label,
  hint,
  error,
  ...props
}: InputHTMLAttributes<HTMLInputElement> & { label: string; hint?: string; error?: string | null }) {
  const id = useId();
  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block text-sm font-medium text-ink-2">
        {label}
      </label>
      <input
        id={id}
        aria-invalid={error ? true : undefined}
        aria-describedby={hint || error ? `${id}-note` : undefined}
        {...props}
        className={`field ${props.className ?? ""}`}
      />
      {(error || hint) && (
        <p id={`${id}-note`} className={`mt-1.5 text-sm ${error ? "text-bad" : "text-ink-3"}`}>
          {error ?? hint}
        </p>
      )}
    </div>
  );
}

export function SelectField({
  label,
  children,
  ...props
}: SelectHTMLAttributes<HTMLSelectElement> & { label: string }) {
  const id = useId();
  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block text-sm font-medium text-ink-2">
        {label}
      </label>
      <select id={id} {...props} className="field">
        {children}
      </select>
    </div>
  );
}

/** Keeps what is typed as typed; reports cents, or null while it is not an amount. */
export function MoneyField({
  label,
  hideLabel,
  cents,
  onChange,
  allowNegative,
  hint,
}: {
  label: string;
  hideLabel?: boolean;
  cents: number | null;
  onChange: (cents: number | null) => void;
  allowNegative?: boolean;
  hint?: string;
}) {
  const { t, i18n } = useTranslation();
  const [text, setText] = useState(cents === null ? "" : centsToInput(cents, i18n.language));
  const read = (value: string) => {
    const parsed = parseCents(value);
    return parsed !== null && parsed < 0 && !allowNegative ? null : parsed;
  };
  const invalid = text !== "" && read(text) === null;
  const shared = {
    inputMode: allowNegative ? ("text" as const) : ("decimal" as const),
    value: text,
    onChange: (event: { target: { value: string } }) => {
      setText(event.target.value);
      onChange(read(event.target.value));
    },
  };
  if (hideLabel) {
    return (
      <input
        {...shared}
        aria-label={label}
        aria-invalid={invalid || undefined}
        className="field amount text-right"
      />
    );
  }
  return (
    <Field
      {...shared}
      label={label}
      hint={hint}
      error={invalid ? t("errors.not_an_amount") : null}
      className="amount"
    />
  );
}

export function Checkbox({
  label,
  checked,
  onChange,
}: {
  label: ReactNode;
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    <label className="flex min-h-11 cursor-pointer items-center gap-3">
      <input
        type="checkbox"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
        className="size-5 shrink-0 accent-primary"
      />
      <span>{label}</span>
    </label>
  );
}

/** Slides up on a phone, a centred dialog on a larger screen. */
export function Sheet({
  title,
  onClose,
  children,
}: {
  title: ReactNode;
  onClose: () => void;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useSheetGestures(ref, onClose);
  useEffect(() => {
    const dialog = ref.current;
    if (dialog && !dialog.open) dialog.showModal();
    const { overflow } = document.documentElement.style;
    document.documentElement.style.overflow = "hidden";
    return () => {
      document.documentElement.style.overflow = overflow;
    };
  }, []);
  return (
    <dialog
      ref={ref}
      className="sheet"
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      onMouseDown={(event) => event.target === ref.current && onClose()}
    >
      <div className="p-5 pt-3 pb-8 md:p-7">
        {/* Shows on phones that the card can be swiped away. */}
        <div className="mx-auto mb-3 h-1 w-9 rounded-full bg-ink-3 md:hidden" aria-hidden />
        <header className="mb-5 flex items-start justify-between gap-4">
          <h2 id={titleId} className="pt-1.5 text-2xl">
            {title}
          </h2>
          <IconButton label={t("common.close")} onClick={onClose}>
            <X size={22} />
          </IconButton>
        </header>
        {children}
      </div>
    </dialog>
  );
}

export function PeriodPicker({
  period,
  last = currentPeriod(),
  onChange,
}: {
  period: string;
  last?: string;
  onChange: (period: string) => void;
}) {
  const { t, i18n } = useTranslation();
  const [choosing, setChoosing] = useState(false);
  return (
    <div className="flex w-full items-center justify-center gap-1 md:w-auto md:justify-start">
      <IconButton
        label={t("common.previous_month")}
        onClick={() => onChange(shiftPeriod(period, -1))}
      >
        <ChevronLeft />
      </IconButton>
      <h1 className="text-2xl md:text-3xl">
        <button
          type="button"
          aria-haspopup="dialog"
          title={t("common.choose_month")}
          onClick={() => setChoosing(true)}
          className="min-h-12 min-w-52 rounded-[16px] px-3 text-center first-letter:uppercase hover:bg-surface-1 md:min-w-64"
        >
          {formatPeriod(period, i18n.language)}
        </button>
      </h1>
      <IconButton
        label={t("common.next_month")}
        disabled={period >= last}
        onClick={() => onChange(shiftPeriod(period, 1))}
      >
        <ChevronRight />
      </IconButton>
      {choosing && (
        <MonthSheet
          period={period}
          last={last}
          onChoose={(next) => {
            setChoosing(false);
            if (next !== period) onChange(next);
          }}
          onClose={() => setChoosing(false)}
        />
      )}
    </div>
  );
}

function MonthSheet({
  period,
  last,
  onChoose,
  onClose,
}: {
  period: string;
  last: string;
  onChoose: (period: string) => void;
  onClose: () => void;
}) {
  const { t, i18n } = useTranslation();
  const [year, setYear] = useState(Number(period.slice(0, 4)));
  const now = currentPeriod();
  const months = Array.from({ length: 12 }, (_, i) => `${year}-${String(i + 1).padStart(2, "0")}`);
  return (
    <Sheet title={t("common.choose_month")} onClose={onClose}>
      <div className="mb-4 flex items-center justify-between">
        <IconButton label={t("common.previous_year")} onClick={() => setYear(year - 1)}>
          <ChevronLeft />
        </IconButton>
        <p className="amount text-xl font-semibold" aria-live="polite">
          {year}
        </p>
        <IconButton
          label={t("common.next_year")}
          disabled={`${year + 1}-01` > last}
          onClick={() => setYear(year + 1)}
        >
          <ChevronRight />
        </IconButton>
      </div>
      <div className="grid grid-cols-3 gap-2">
        {months.map((month) => (
          <button
            key={month}
            type="button"
            aria-label={formatPeriod(month, i18n.language)}
            aria-pressed={month === period}
            aria-current={month === now ? "date" : undefined}
            disabled={month > last}
            onClick={() => onChoose(month)}
            className={`min-h-14 rounded-[18px] font-medium first-letter:uppercase disabled:opacity-35 ${
              month === period
                ? "bg-primary text-on-primary"
                : `bg-surface-3 enabled:hover:bg-line ${month === now ? "ring-2 ring-primary ring-inset" : ""}`
            }`}
          >
            {formatPeriod(month, i18n.language, true)}
          </button>
        ))}
      </div>
      {period !== now && (
        <Button look="tonal" className="mt-5 w-full" onClick={() => onChoose(now)}>
          {t("common.this_month")}
        </Button>
      )}
    </Sheet>
  );
}

export function Amount({
  cents,
  sign,
  className = "",
}: {
  cents: number;
  sign?: boolean;
  className?: string;
}) {
  const money = useMoney();
  return <span className={`amount ${className}`}>{money(cents, { sign })}</span>;
}

/** Money that only moved between own accounts. */
export function RoutedAmount({ cents, className = "" }: { cents: number; className?: string }) {
  const { i18n } = useTranslation();
  return <span className={`amount text-ink-3 ${className}`}>{formatRouted(cents, i18n.language)}</span>;
}

export function Note({ tone = "plain", children }: { tone?: "plain" | "bad" | "warn"; children: ReactNode }) {
  const colors = { plain: "bg-surface-2 text-ink-2", bad: "bg-bad-box text-on-primary-box", warn: "bg-[#3d3012] text-warn" };
  return (
    <div role={tone === "bad" ? "alert" : undefined} className={`rounded-[18px] px-4 py-3 ${colors[tone]}`}>
      {children}
    </div>
  );
}

/** Loading and failure look the same everywhere. */
export function Loaded<T>({
  query,
  children,
}: {
  query: { data: T | undefined; error: unknown; refetch: () => unknown };
  children: (data: T) => ReactNode;
}) {
  const { t } = useTranslation();
  const errorText = useErrorText();
  if (query.data !== undefined) return children(query.data);
  if (query.error) {
    return (
      <Note tone="bad">
        <p>{errorText(query.error)}</p>
        <Button look="tonal" small className="mt-3" onClick={() => query.refetch()}>
          {t("common.try_again")}
        </Button>
      </Note>
    );
  }
  return (
    <div role="status" className="py-10 text-center text-ink-3">
      {t("common.loading")}
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="rounded-[28px] bg-surface-1 px-6 py-10">
      <h2 className="text-xl">{title}</h2>
      {children && <div className="mt-2 max-w-prose text-ink-2">{children}</div>}
    </div>
  );
}
