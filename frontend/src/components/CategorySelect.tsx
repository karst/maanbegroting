import { useTranslation } from "react-i18next";
import { useCategories, useCategoryName } from "../lib/hooks";
import { SelectField } from "./ui";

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
  return (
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
  );
}
