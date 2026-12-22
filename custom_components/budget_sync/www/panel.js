/** The budget app in Home Assistant, or a screen that says why it cannot be shown. */

const TEXTS = {
  en: {
    loading: "Opening your budget…",
    revoked: ["Disconnected", "The connection with your budget was ended in the app. Connect again to see it here.", "Connect again"],
    no_access: ["No access", "Your account was not picked to open the budget. Whoever set this up can change that in the settings of the integration.", "Open the settings"],
    offline: ["Your budget cannot be reached", "The app does not answer right now. Is it running?", "Try again"],
  },
  nl: {
    loading: "Je begroting wordt geopend…",
    revoked: ["Koppeling verbroken", "De koppeling met je begroting is in de app verbroken. Koppel opnieuw om die hier te zien.", "Opnieuw verbinden"],
    no_access: ["Geen toegang", "Jouw account is niet gekozen om de begroting te openen. Wie dit heeft ingesteld, kan dat wijzigen bij de instellingen van de integratie.", "Instellingen openen"],
    offline: ["Je begroting is niet bereikbaar", "De app reageert nu niet. Staat hij aan?", "Opnieuw proberen"],
  },
};
const ICONS = {
  revoked: "mdi:link-variant-off",
  no_access: "mdi:lock-outline",
  offline: "mdi:cloud-off-outline",
};

const STYLE = `
  /* Home Assistant gives a panel no height, and keeps room around it for notches. */
  :host { display: block; height: calc(100dvh - var(--safe-area-inset-top, 0px) - var(--safe-area-inset-bottom, 0px)); background: #000; color: #f5e8ed; }
  .page { display: flex; flex-direction: column; height: 100%; }
  .bar { display: flex; align-items: center; min-height: 48px; padding: 0 4px; }
  iframe { flex: 1; width: 100%; border: 0; background: #000; }
  .center { flex: 1; display: grid; place-content: center; justify-items: center; padding: 24px; text-align: center; font-family: system-ui, sans-serif; }
  .shape { display: grid; place-items: center; width: 128px; height: 128px; border-radius: 44px 64px 44px 64px; background: #6e2342; color: #ffd9e3; --mdc-icon-size: 56px; }
  h1 { margin: 28px 0 8px; font-size: 28px; line-height: 1.2; }
  p { max-width: 40ch; margin: 0; color: #cdb9c2; line-height: 1.5; }
  button { margin-top: 28px; min-height: 52px; padding: 0 28px; border: 0; border-radius: 26px; background: #ffb0c8; color: #55102f; font: 600 16px system-ui, sans-serif; cursor: pointer; transition: border-radius 0.2s; }
  button:active { border-radius: 14px; }
  button:focus-visible { outline: 3px solid #ffd9e3; outline-offset: 3px; }
`;

class MaanbegrotingPanel extends HTMLElement {
  #hass;
  #narrow;
  #frame;
  #url;
  #started = false;
  #onMessage = (event) => this.#answer(event);

  set hass(hass) {
    this.#hass = hass;
    const menu = this.shadowRoot?.querySelector("ha-menu-button");
    if (menu) menu.hass = hass;
    this.#start();
  }

  set narrow(narrow) {
    this.#narrow = narrow;
    const bar = this.shadowRoot?.querySelector(".bar");
    if (bar) bar.hidden = !narrow;
    const menu = this.shadowRoot?.querySelector("ha-menu-button");
    if (menu) menu.narrow = narrow;
  }

  connectedCallback() {
    window.addEventListener("message", this.#onMessage);
    this.#start();
  }

  disconnectedCallback() {
    window.removeEventListener("message", this.#onMessage);
    this.#started = false;
  }

  get #texts() {
    return this.#hass?.language?.startsWith("nl") ? TEXTS.nl : TEXTS.en;
  }

  async #start() {
    if (this.#started || !this.#hass || !this.isConnected) return;
    this.#started = true;
    this.#show(`<div class="center"><p>${this.#texts.loading}</p></div>`);
    const session = await this.#session();
    if (session.status !== "ok") return this.#explain(session.status);
    this.#url = session.url;
    this.#show("");
    this.#frame = document.createElement("iframe");
    this.#frame.title = "Maanbegroting";
    this.#frame.src = `${session.url}/ha-panel`;
    this.shadowRoot.querySelector(".page").append(this.#frame);
  }

  async #session() {
    try {
      return await this.#hass.callWS({
        type: "budget_sync/session",
        origin: window.location.origin,
      });
    } catch {
      return { status: "offline" };
    }
  }

  /** The app asks for a session when it opens, and again before that ends. */
  async #answer(event) {
    if (!this.#frame || event.source !== this.#frame.contentWindow) return;
    if (event.origin !== this.#url || event.data?.type !== "maanbegroting:token") return;
    const session = await this.#session();
    if (session.status === "ok") {
      event.source.postMessage({ type: "maanbegroting:token", token: session.token }, this.#url);
    } else if (session.status !== "offline") {
      this.#explain(session.status);
    } else {
      // A short break: what is on the screen can stay there.
      event.source.postMessage({ type: "maanbegroting:token", token: null }, this.#url);
    }
  }

  #show(content) {
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this.#frame = undefined;
    this.shadowRoot.innerHTML = `<style>${STYLE}</style><div class="page"><div class="bar"></div>${content}</div>`;
    // On a phone this is the only way back to the rest of Home Assistant.
    const menu = document.createElement("ha-menu-button");
    menu.hass = this.#hass;
    menu.narrow = this.#narrow;
    this.shadowRoot.querySelector(".bar").append(menu);
    this.shadowRoot.querySelector(".bar").hidden = !this.#narrow;
  }

  #explain(status) {
    const reason = ICONS[status] ? status : "offline";
    const [title, text, action] = this.#texts[reason];
    this.#show(
      `<div class="center" role="alert"><div class="shape"><ha-icon icon="${ICONS[reason]}"></ha-icon></div><h1>${title}</h1><p>${text}</p><button>${action}</button></div>`,
    );
    this.shadowRoot.querySelector("button").addEventListener("click", () => this.#act(reason));
  }

  async #act(reason) {
    if (reason === "offline") {
      this.#started = false;
      return this.#start();
    }
    const type = "budget_sync/reconnect";
    const { path } = reason === "revoked"
      ? await this.#hass.callWS({ type })
      : { path: "/config/integrations/integration/budget_sync" };
    window.history.pushState(null, "", path);
    window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
  }
}

if (!customElements.get("maanbegroting-panel")) {
  customElements.define("maanbegroting-panel", MaanbegrotingPanel);
}
