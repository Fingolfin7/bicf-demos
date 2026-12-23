(() => {
  if ("serviceWorker" in navigator && window.top === window.self) {
    navigator.serviceWorker.register("/sw.js").catch(() => undefined);
  }

  type PromptEvent = Event & { prompt(): Promise<void>; userChoice: Promise<{ outcome: string }> };
  const buttons = [...document.querySelectorAll<HTMLButtonElement>("[data-install]")];
  const status = document.querySelector<HTMLElement>("[data-install-status]");
  const say = (text: string) => { if (status) status.textContent = text; };
  const show = (on: boolean) => buttons.forEach((button) => { button.hidden = !on; });
  let deferred: PromptEvent | null = null;

  const ua = navigator.userAgent;
  const ios = /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
  const platform = ios ? "ios" : /Android/.test(ua) ? "android" : "";
  if (platform) document.querySelector(`[data-platform="${platform}"]`)?.setAttribute("data-yours", "");
  if (matchMedia("(display-mode: standalone)").matches || (navigator as Navigator & { standalone?: boolean }).standalone) {
    // Older home-screen installs retain the original start URL.
    if (location.pathname === "/" && window.top === window.self) {
      location.replace("/app/");
      return;
    }
    if (!location.pathname.startsWith("/app/")) {
      document.body.classList.add("installed");
    }
    say("BICF is already installed and open as an app.");
  }

  window.addEventListener("beforeinstallprompt", (event) => {
    if (!buttons.length) return;
    event.preventDefault();
    deferred = event as PromptEvent;
    show(true);
  });
  buttons.forEach((button) => button.addEventListener("click", async () => {
    const event = deferred;
    if (!event) return;
    deferred = null;
    show(false);
    await event.prompt();
    const { outcome } = await event.userChoice;
    if (outcome !== "accepted") say("No problem. You can still install later using the steps below.");
  }));
  window.addEventListener("appinstalled", () => {
    deferred = null;
    show(false);
    say("BICF is installed. Look for it on your home screen.");
  });

  const warning = document.getElementById("offline-warning");
  function sync() {
    if (warning) warning.hidden = navigator.onLine;
  }
  window.addEventListener("online", sync);
  window.addEventListener("offline", sync);
  sync();
  document.addEventListener("submit", (event) => {
    if (!navigator.onLine && event.target instanceof HTMLFormElement && event.target.method === "post") {
      event.preventDefault();
      sync();
    }
  });
})();
