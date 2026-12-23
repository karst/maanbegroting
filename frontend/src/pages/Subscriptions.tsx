import { useState } from "react";
import { useTranslation } from "react-i18next";
import { CategorySelect } from "../components/CategorySelect";
import {
  Amount,
  Button,
  Chips,
  Empty,
  Field,
  Loaded,
  MoneyField,
  SelectField,
  Sheet,
} from "../components/ui";
import { api } from "../lib/api";
import { formatDay } from "../lib/dates";
import { useApi, useMoney, useSave } from "../lib/hooks";
import { CADENCES, type Cadence, type Dashboard, type Subscription, TAGS, type Tag } from "../lib/types";

const MONTHS = { monthly: 1, quarterly: 3, yearly: 12 };
const perMonth = (s: Subscription) => s.amount_cents / MONTHS[s.cadence];

export function Subscriptions() {
  const { t } = useTranslation();
  const money = useMoney();
  const all = useApi<Subscription[]>("/subscriptions");
  const [open, setOpen] = useState<Subscription | "new" | null>(null);
  return (
    <div className="grid grid-cols-1 gap-8">
      <Loaded query={all}>
        {(list) => {
          const found = list.filter((s) => s.review_status === "discovered");
          const mine = list
            .filter((s) => s.review_status === "accepted")
            .sort((a, b) => perMonth(b) - perMonth(a));
          const running = mine.filter((s) => s.tag !== "paused");
          const sum = (part: Subscription[]) => Math.round(part.reduce((all, s) => all + perMonth(s), 0));
          const total = sum(running);
          const paypal = running.filter((s) => s.via_paypal);
          return (
            <>
              <header>
                <h1 className="text-3xl">{t("nav.subscriptions")}</h1>
                {running.length > 0 && (
                  <p className="mt-2 text-ink-2">
                    {t("subscriptions.total", { month: money(total), year: money(total * 12) })}
                  </p>
                )}
                {paypal.length > 0 && (
                  <p className="text-sm text-ink-3">
                    {t("subscriptions.paypal_total", { month: money(sum(paypal)) })}
                  </p>
                )}
              </header>
              {found.length > 0 && (
                <section>
                  <h2 className="mb-1 text-2xl">{t("subscriptions.found")}</h2>
                  <p className="mb-4 text-ink-2">{t("subscriptions.found_explain")}</p>
                  <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                    {found.map((s) => (
                      <Found key={s.id} subscription={s} />
                    ))}
                  </div>
                </section>
              )}
              {mine.length > 0 ? (
                <section>
                  <h2 className="mb-3 text-2xl">{t("subscriptions.mine")}</h2>
                  <div className="stack">
                    {mine.map((s) => (
                      <Row key={s.id} subscription={s} onOpen={() => setOpen(s)} />
                    ))}
                  </div>
                </section>
              ) : (
                found.length === 0 && (
                  <Empty title={t("subscriptions.none")}>{t("subscriptions.none_hint")}</Empty>
                )
              )}
              <Removed list={list.filter((s) => s.review_status === "dismissed")} />
              <SinkingFunds />
            </>
          );
        }}
      </Loaded>
      <Button look="tonal" className="justify-self-start" onClick={() => setOpen("new")}>
        {t("subscriptions.add")}
      </Button>
      {open && (
        <SubscriptionSheet subscription={open === "new" ? null : open} onClose={() => setOpen(null)} />
      )}
    </div>
  );
}

function Found({ subscription: s }: { subscription: Subscription }) {
  const { t, i18n } = useTranslation();
  const answer = useSave(
    (review_status: "accepted" | "dismissed") => api(`/subscriptions/${s.id}`, "PATCH", { review_status }),
  );
  return (
    <article className="rounded-[28px] bg-primary-box p-5 text-on-primary-box">
      <h3 className="truncate text-lg">{s.name}</h3>
      <p className="mt-1">
        <Amount cents={s.amount_cents} className="font-semibold" />{" "}
        <span className="lowercase">{t(`enums.cadence.${s.cadence}`)}</span>
      </p>
      {s.last_seen_on && (
        <p className="text-sm">
          {t("subscriptions.last_seen", { date: formatDay(s.last_seen_on, i18n.language) })}
          {s.via_paypal && `, ${t("subscriptions.via_paypal")}`}
        </p>
      )}
      <div className="mt-4 flex flex-wrap gap-2">
        <Button small busy={answer.isPending} onClick={() => answer.mutate("accepted")}>
          {t("subscriptions.accept")}
        </Button>
        <Button
          small
          look="text"
          className="hover:bg-[#833050]"
          disabled={answer.isPending}
          onClick={() => answer.mutate("dismissed")}
        >
          {t("subscriptions.dismiss")}
        </Button>
      </div>
    </article>
  );
}

function Removed({ list }: { list: Subscription[] }) {
  const { t } = useTranslation();
  const restore = useSave((id: number) =>
    api(`/subscriptions/${id}`, "PATCH", { review_status: "accepted" }),
  );
  if (!list.length) return null;
  return (
    <details>
      <summary className="flex min-h-11 w-fit items-center font-medium text-ink-2">
        {t("subscriptions.removed", { count: list.length })}
      </summary>
      <p className="mb-3 text-sm text-ink-3">{t("subscriptions.removed_explain")}</p>
      <ul className="stack">
        {list.map((s) => (
          <li key={s.id} className="flex min-h-14 items-center gap-3 py-2 pr-2 pl-5">
            <span className="min-w-0 flex-1">
              <span className="block truncate">{s.name}</span>
              <span className="block text-sm text-ink-3">{t(`enums.cadence.${s.cadence}`)}</span>
            </span>
            <Amount cents={s.amount_cents} className="text-ink-2" />
            <Button
              look="text"
              small
              aria-label={t("subscriptions.put_back_name", { name: s.name })}
              disabled={restore.isPending}
              onClick={() => restore.mutate(s.id)}
            >
              {t("subscriptions.put_back")}
            </Button>
          </li>
        ))}
      </ul>
    </details>
  );
}

function Row({ subscription: s, onOpen }: { subscription: Subscription; onOpen: () => void }) {
  const { t, i18n } = useTranslation();
  const money = useMoney();
  const paused = s.tag === "paused";
  const raised = s.previous_amount_cents !== null && s.amount_cents > s.previous_amount_cents;
  const details = [
    s.tag && t(`enums.subscription_tag.${s.tag}`),
    !paused &&
      s.next_expected_on &&
      t("subscriptions.next", { date: formatDay(s.next_expected_on, i18n.language) }),
    s.via_paypal && t("subscriptions.via_paypal"),
  ].filter(Boolean);
  return (
    <button
      type="button"
      onClick={onOpen}
      className="flex min-h-16 w-full items-center justify-between gap-4 px-5 py-3 text-left hover:bg-surface-2"
    >
      <span className="min-w-0">
        <span className={`block truncate font-medium ${paused ? "text-ink-3" : ""}`}>{s.name}</span>
        <span className="block text-sm text-ink-3">{details.join(", ")}</span>
        {raised && !paused && (
          <span className="amount block text-sm text-warn">
            {t("subscriptions.was", { amount: money(s.previous_amount_cents!) })}
          </span>
        )}
      </span>
      <span className="text-right">
        <Amount cents={s.amount_cents} className={paused ? "text-ink-3 line-through" : "font-semibold"} />
        <span className="block text-sm text-ink-3 lowercase">{t(`enums.cadence.${s.cadence}`)}</span>
      </span>
    </button>
  );
}

function SinkingFunds() {
  const { t, i18n } = useTranslation();
  const dashboard = useApi<Dashboard>("/dashboard");
  const funds = dashboard.data?.radar.sinking_funds ?? [];
  if (!funds.length) return null;
  return (
    <section>
      <h2 className="mb-1 text-2xl">{t("subscriptions.set_aside")}</h2>
      <p className="mb-4 text-ink-2">{t("subscriptions.set_aside_explain")}</p>
      <ul className="stack">
        {funds.map((fund) => (
          <li key={fund.subscription_id} className="flex justify-between gap-4 px-5 py-3">
            <span className="min-w-0">
              <span className="block truncate font-medium">{fund.name}</span>
              {fund.next_expected_on && (
                <span className="text-sm text-ink-3">
                  {t("subscriptions.next", { date: formatDay(fund.next_expected_on, i18n.language) })}
                </span>
              )}
            </span>
            <span className="text-right">
              <Amount cents={fund.monthly_cents} className="font-semibold" />
              <span className="block text-sm text-ink-3">{t("subscriptions.each_month")}</span>
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function SubscriptionSheet({
  subscription,
  onClose,
}: {
  subscription: Subscription | null;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const [name, setName] = useState(subscription?.name ?? "");
  const [cents, setCents] = useState<number | null>(subscription?.amount_cents ?? null);
  const [cadence, setCadence] = useState<Cadence>(subscription?.cadence ?? "monthly");
  const [tag, setTag] = useState<Tag | null>(subscription?.tag ?? null);
  const [again, setAgain] = useState<number | null>(subscription?.price_if_reenabled_cents ?? null);
  const [next, setNext] = useState(subscription?.next_expected_on ?? "");
  const [category, setCategory] = useState(subscription?.category_id ?? null);
  const shared = {
    name: name.trim(),
    amount_cents: cents,
    tag,
    category_id: category,
    price_if_reenabled_cents: tag === "paused" ? again : null,
    next_expected_on: next || null,
  };
  const save = useSave(
    () =>
      subscription
        ? api(`/subscriptions/${subscription.id}`, "PATCH", shared)
        : api("/subscriptions", "POST", { ...shared, cadence }),
    { done: t("subscriptions.saved"), onDone: onClose },
  );
  const remove = useSave(
    () => api(`/subscriptions/${subscription?.id}`, "PATCH", { review_status: "dismissed" }),
    { onDone: onClose },
  );
  return (
    <Sheet title={subscription ? subscription.name : t("subscriptions.add")} onClose={onClose}>
      <div className="grid grid-cols-1 gap-5">
        <Field label={t("common.name")} value={name} onChange={(e) => setName(e.target.value)} />
        <MoneyField label={t("subscriptions.amount")} cents={cents} onChange={setCents} />
        {!subscription && (
          <SelectField
            label={t("subscriptions.how_often")}
            value={cadence}
            onChange={(e) => setCadence(e.target.value as Cadence)}
          >
            {CADENCES.map((c) => (
              <option key={c} value={c}>
                {t(`enums.cadence.${c}`)}
              </option>
            ))}
          </SelectField>
        )}
        <div>
          <p className="mb-2 text-sm font-medium text-ink-2">{t("subscriptions.opinion")}</p>
          <Chips
            wrap
            label={t("subscriptions.opinion")}
            value={tag}
            onChange={(value) => setTag(value === tag ? null : value)}
            options={TAGS.map((value) => ({ value, label: t(`enums.subscription_tag.${value}`) }))}
          />
        </div>
        {tag === "paused" && (
          <MoneyField label={t("subscriptions.price_again")} cents={again} onChange={setAgain} />
        )}
        <CategorySelect value={category} onChange={setCategory} />
        <Field
          label={t("subscriptions.next_charge")}
          type="date"
          value={next}
          onChange={(e) => setNext(e.target.value)}
        />
        <Button disabled={!name.trim() || cents === null} busy={save.isPending} onClick={() => save.mutate(undefined)}>
          {t("subscriptions.save")}
        </Button>
        {subscription && (
          <Button look="text" busy={remove.isPending} onClick={() => remove.mutate(undefined)}>
            {t("subscriptions.dismiss")}
          </Button>
        )}
      </div>
    </Sheet>
  );
}
