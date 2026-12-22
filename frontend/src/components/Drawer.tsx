import { ChevronDown } from "lucide-react";
import { type ReactNode, useId, useState } from "react";

function remembered(key: string): boolean | null {
  try {
    const hidden = localStorage.getItem(`${key}-hidden`);
    return hidden === null ? null : hidden !== "yes";
  } catch {
    return null; // storage can be blocked
  }
}

/** A section that opens and closes with its title. The choice is remembered on this device. */
export function Drawer({
  name,
  title,
  summary,
  startsOpen = true,
  children,
}: {
  name: string;
  title: ReactNode;
  /** Shown while closed, so nothing that matters goes unnoticed. */
  summary?: ReactNode;
  startsOpen?: boolean;
  children: ReactNode;
}) {
  const [choice, setChoice] = useState(() => remembered(name));
  const isOpen = choice ?? startsOpen;
  const contentId = useId();
  const toggle = () => {
    setChoice(!isOpen);
    try {
      localStorage.setItem(`${name}-hidden`, isOpen ? "yes" : "no");
    } catch {
      // not remembered, but it still works now
    }
  };
  return (
    <section>
      <h2 className="text-xl">
        <button
          type="button"
          aria-expanded={isOpen}
          aria-controls={contentId}
          onClick={toggle}
          className="flex min-h-12 w-full items-center gap-3 rounded-[16px] px-2 text-left hover:bg-surface-1"
        >
          <span className="flex min-w-0 flex-1 items-center gap-2">{title}</span>
          {!isOpen && summary && (
            <span className="shrink-0 font-sans text-sm font-medium text-ink-2">{summary}</span>
          )}
          <ChevronDown
            size={22}
            aria-hidden
            className={`shrink-0 text-ink-2 transition-transform duration-200 ${isOpen ? "rotate-180" : ""}`}
          />
        </button>
      </h2>
      <div id={contentId} hidden={!isOpen} className="mt-1">
        {isOpen && children}
      </div>
    </section>
  );
}
