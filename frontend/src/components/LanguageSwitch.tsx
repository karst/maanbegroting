import { useTranslation } from "react-i18next";
import { api } from "../lib/api";
import type { Language } from "../lib/money";

export function LanguageSwitch({ saveToAccount }: { saveToAccount?: boolean }) {
  const { t, i18n } = useTranslation();
  const choose = (language: Language) => {
    void i18n.changeLanguage(language);
    if (saveToAccount) api("/auth/me", "PATCH", { locale: language }).catch(() => {});
  };
  return (
    <div role="group" aria-label={t("common.language")} className="flex rounded-full bg-surface-2 p-1">
      {(["nl", "en"] as const).map((language) => (
        <button
          key={language}
          type="button"
          lang={language}
          aria-label={language === "nl" ? "Nederlands" : "English"}
          aria-pressed={i18n.language === language}
          onClick={() => choose(language)}
          className={`min-h-9 min-w-11 rounded-full px-3 text-sm font-semibold uppercase ${
            i18n.language === language ? "bg-primary-box text-on-primary-box" : "text-ink-2"
          }`}
        >
          {language}
        </button>
      ))}
    </div>
  );
}
