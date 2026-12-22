/** Inside Home Assistant the panel around this page gives it a short session. There is no
 *  cookie, as browsers often block those in a frame. */

const MESSAGE = "maanbegroting:token";
const PATIENCE_MS = 10_000;

export const isEmbedded = window.parent !== window;

let asked: Promise<string | null> | null = null;
let current: string | null | undefined;

function ask(): Promise<string | null> {
  return new Promise((resolve) => {
    const stop = (answer: string | null) => {
      window.removeEventListener("message", listen);
      clearTimeout(timer);
      resolve(answer);
    };
    const listen = (event: MessageEvent) => {
      if (event.source === window.parent && event.data?.type === MESSAGE) stop(event.data.token);
    };
    const timer = setTimeout(() => stop(null), PATIENCE_MS);
    window.addEventListener("message", listen);
    // Holds nothing secret. Only the connected Home Assistant can frame this page.
    window.parent.postMessage({ type: MESSAGE }, "*");
  });
}

/** The current session, or a new one when `refused` is still the current one. Requests that are
 *  refused at the same moment share the new one. */
export async function frameToken(refused?: string | null): Promise<string | null> {
  if (!asked || (refused !== undefined && refused === current)) {
    current = undefined;
    asked = ask().then((token) => {
      current = token;
      if (!token) asked = null; // ask again next time
      return token;
    });
  }
  return asked;
}
