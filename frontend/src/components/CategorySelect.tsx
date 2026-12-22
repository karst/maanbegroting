import { Plus } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useCategories, useCategoryName } from "../lib/hooks";
import { CategorySheet } from "./CategorySheet";
import { Button, SelectField } from "./ui";

export function CategorySelect({
  value,
  onChange,
}: {
  value: number | null;
  onChange: (id: number | null) => void;
}) {
  const { t } = useTranslation();
  const groups = useCategories();
  const nameOf = useCategoryName();
  const [creating, setCreating] = useState(false);
  return (
    <div>
    <SelectField
      label={t("transaction.category")}
      value={value ?? ""}
      onChange={(e) => onChange(e.target.value ? Number(e.target.value) : null)}
    >
      <option value="">{t("common.uncategorized")}</option>
      {groups.data?.map((group) => (
        <optgroup key={group.id} label={t(`category_groups.${group.key}`)}>
          {group.categories
            .filter((c) => !c.is_archived || c.id === value)
            .map((c) => (
              <option key={c.id} value={c.id}>
                {nameOf(c.key, c.custom_name)}
              </option>
            ))}
        </optgroup>
      ))}
    </SelectField>
      <Button look="text" small className="mt-1 -ml-2" onClick={() => setCreating(true)}>
        <Plus size={16} aria-hidden /> {t("transaction.new_category")}
      </Button>
      {creating && <CategorySheet onClose={() => setCreating(false)} onCreated={onChange} />}
    </div>
  );
}
