import { createContext, type ReactNode, useContext, useState } from "react";
import { useTranslation } from "react-i18next";
import { Chips } from "../components/ui";
import { toWeek } from "./money";

export type Per = "month" | "week";

const STORAGE_KEY = "budget-per";
const Context = createContext<{ per: Per; choose: (per: Per) => void }>({
  per: "month",
  choose: () => {},
});

function remembered(): Per {
  try {
    return localStorage.getItem(STORAGE_KEY) === "week" ? "week" : "month";
  } catch {
    return "month"; // storage can be blocked
  }
}

/** Whether the budget page counts by the month or by the week. Remembered on this device. */
export function PerProvider({ children }: { children: ReactNode }) {
  const [per, setPer] = useState(remembered);
  const choose = (next: Per) => {
    setPer(next);
    try {
      localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // then only for now
    }
  };
  return <Context value={{ per, choose }}>{children}</Context>;
}

export function usePer() {
  const { per } = useContext(Context);
  const isWeek = per === "week";
  return {
    per,
    isWeek,
    /** For t(): picks the text ending in _week, when there is one. */
    context: isWeek ? "week" : undefined,
    rate: (cents: number) => (isWeek ? toWeek(cents) : cents),
  };
}

export function PerSwitch() {
  const { t } = useTranslation();
  const { per, choose } = useContext(Context);
  return (
    <Chips
      wrap
      label={t("habits.how_often")}
      value={per}
      onChange={choose}
      options={[
        { value: "month", label: t("habits.by_month") },
        { value: "week", label: t("habits.by_week") },
      ]}
    />
  );
}
