import { useState } from "react";
import { useTranslation } from "react-i18next";
import { api } from "../lib/api";
import { useCategories, useSave } from "../lib/hooks";
import type { Category } from "../lib/types";
import { Button, Field, MoneyField, SelectField, Sheet } from "./ui";

/** Also opens on top of another sheet, for example while labelling a transaction. */
export function CategorySheet({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated?: (id: number) => void;
}) {
  const { t } = useTranslation();
  const groups = useCategories();
  const [name, setName] = useState("");
  const [group, setGroup] = useState("");
  const [cents, setCents] = useState<number | null>(0);
  const save = useSave(
    () =>
      api<Category>("/categories", "POST", {
        group_id: Number(group),
        custom_name: name.trim(),
        monthly_budget_cents: cents,
      }),
    {
      done: t("budget.category_added"),
      onDone: (category) => {
        onCreated?.(category.id);
        onClose();
      },
    },
  );
  return (
    <Sheet title={t("budget.new_category")} onClose={onClose}>
      <div className="grid grid-cols-1 gap-5">
        <Field label={t("common.name")} maxLength={120} value={name} onChange={(e) => setName(e.target.value)} />
        <SelectField label={t("budget.group")} value={group} onChange={(e) => setGroup(e.target.value)}>
          <option value="" disabled>
            {t("common.choose")}
          </option>
          {groups.data?.map((g) => (
            <option key={g.id} value={g.id}>
              {t(`category_groups.${g.key}`)}
            </option>
          ))}
        </SelectField>
        <MoneyField label={t("budget.per_month")} cents={cents} onChange={setCents} />
        <Button
          disabled={!name.trim() || !group || cents === null}
          busy={save.isPending}
          onClick={() => save.mutate(undefined)}
        >
          {t("budget.add_category")}
        </Button>
      </div>
    </Sheet>
  );
}
