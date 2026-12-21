import { createContext, type ReactNode, useCallback, useContext, useEffect, useState } from "react";

type Tone = "good" | "bad";
type Show = (text: string, tone?: Tone) => void;

const ToastContext = createContext<Show>(() => {});
export const useToast = () => useContext(ToastContext);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [message, setMessage] = useState<{ text: string; tone: Tone; id: number } | null>(null);
  const show = useCallback<Show>(
    (text, tone = "good") => setMessage({ text, tone, id: Date.now() }),
    [],
  );
  useEffect(() => {
    if (!message) return;
    const timer = setTimeout(() => setMessage(null), message.tone === "bad" ? 8000 : 3500);
    return () => clearTimeout(timer);
  }, [message]);

  return (
    <ToastContext.Provider value={show}>
      {children}
      {/* popover puts it above an open dialog */}
      <ToastView message={message} />
    </ToastContext.Provider>
  );
}

function ToastView({ message }: { message: { text: string; tone: Tone; id: number } | null }) {
  const attach = useCallback((node: HTMLDivElement | null) => node?.showPopover?.(), []);
  return (
    <>
      <div role="status" className="sr-only">
        {message?.text}
      </div>
      {message && (
        <div
          key={message.id}
          ref={attach}
          popover="manual"
          aria-hidden
          className={`fixed inset-x-4 top-5 bottom-auto mx-auto w-fit max-w-md rounded-[20px] px-5 py-3 font-medium ${
            message.tone === "bad"
              ? "bg-bad-box text-on-primary-box"
              : "bg-on-primary-box text-on-primary"
          }`}
        >
          {message.text}
        </div>
      )}
    </>
  );
}
