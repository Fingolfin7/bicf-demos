(() => {
  const tab = document.body.dataset.tab;
  const slides = document.querySelector<HTMLElement>(".slides");
  const controls = document.querySelector<HTMLElement>(".controls");
  if (slides && controls && slides.children.length > 1) {
    controls.hidden = false;
    const buttons = controls.querySelectorAll("button");
    const cards = [...slides.querySelectorAll<HTMLElement>(".slide")];
    let index = 0;
    const sync = () => {
      index = Math.round(slides.scrollLeft / (cards[1].offsetLeft - cards[0].offsetLeft));
      controls.querySelector("span")!.textContent = (index + 1) + " / " + cards.length;
      buttons[0].disabled = index <= 0;
      buttons[1].disabled = index >= cards.length - 1;
    };
    buttons.forEach(button => button.addEventListener("click", () => {
      const card = cards[index + Number(button.dataset.step)];
      if (card) slides.scrollTo({ left: card.offsetLeft - cards[0].offsetLeft,
        behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth" });
    }));
    slides.addEventListener("scroll", sync, { passive: true });
    window.addEventListener("resize", sync);
    sync();
  }
  function readingHistory() {
    try {
      const key = "bicf.read.v1";
      const current = document.querySelector<HTMLElement>("[data-reading]")?.dataset.reading;
      const history: string[] = JSON.parse(localStorage.getItem(key) || "[]");
      if (current && !history.includes(current)) localStorage.setItem(key, JSON.stringify([...history, current].slice(-100)));
      document.querySelectorAll<HTMLElement>("[data-story]").forEach(link => {
        link.querySelector<HTMLElement>("small span")!.hidden = !history.includes(link.dataset.story!);
      });
    } catch { /* Reading also works without storage. */ }
  }
  window.addEventListener("pageshow", readingHistory);
  const fresh = document.querySelector<HTMLAnchorElement>("#fresh")!;
  let latest = Number(document.querySelector<HTMLElement>("[data-notice]")?.dataset.notice || 0);
  let initialized = tab === "home" || tab === "updates";
  function announce(id: number) {
    if (initialized && id > latest) fresh.hidden = false;
    latest = id;
    initialized = true;
  }
  async function check() {
    if (document.hidden || !navigator.onLine) return;
    try {
      const response = await fetch("/app/latest/", { cache: "no-store" });
      if (response.ok) announce((await response.json()).id);
    } catch { /* The next visible check retries. */ }
  }
  if (!initialized) void check();
  setInterval(check, 45000);
  document.addEventListener("visibilitychange", check);
  window.addEventListener("online", check);
  navigator.serviceWorker?.addEventListener("message", event => {
    if (event.data?.type === "announcement") {
      initialized = true;
      announce(event.data.id);
    }
  });

  const panel = document.getElementById("notifications");
  if (!panel) return;
  const status = document.getElementById("push-status")!;
  const toggle = document.querySelector<HTMLButtonElement>("#toggle")!;
  const guide = document.getElementById("guide")!;
  const csrf = panel.querySelector<HTMLInputElement>("input")!.value;
  const key = panel.dataset.key!;
  const ios = /iPhone|iPad|iPod/.test(navigator.userAgent) ||
    (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
  if (ios && !matchMedia("(display-mode: standalone)").matches &&
      !(navigator as Navigator & { standalone?: boolean }).standalone) {
    status.textContent = "On iPhone or iPad, add BICF to your Home Screen in Safari, then open it from there.";
    return;
  }
  if (!window.isSecureContext || !("Notification" in window) || !("PushManager" in window) ||
      !("serviceWorker" in navigator)) {
    guide.hidden = true;
    status.textContent = "This browser can’t receive alerts here. Read updates below or use a browser with Web Push.";
    return;
  }

  let active = false;
  function showState(on: boolean) {
    active = on;
    guide.hidden = on;
    toggle.hidden = false;
    toggle.textContent = on ? "Turn off notifications" : "Turn on notifications";
    status.textContent = on ? "Notifications are on for this device." : "Notifications are off for this device.";
    if (!on && Notification.permission === "denied") {
      guide.hidden = true;
      toggle.hidden = true;
      status.textContent = "Notifications are blocked. Allow notifications for BICF in your device or browser settings, then reopen the app.";
    }
  }
  async function save(sub: PushSubscription, action: string) {
    const response = await fetch("/app/device/", {
      method: "POST", headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
      body: JSON.stringify({ ...sub.toJSON(), action }),
    });
    if (!response.ok || response.redirected) throw Error();
    return action === "status" && (await response.json()).active;
  }
  async function manager() {
    const registration = await Promise.race([
      navigator.serviceWorker.ready,
      new Promise<never>((_, reject) => setTimeout(reject, 12000)),
    ]);
    return registration.pushManager;
  }
  async function initialize() {
    try {
      const sub = await (await manager()).getSubscription();
      showState(Boolean(sub && await save(sub, "status")));
    } catch {
      status.textContent = "Can’t check this device. Reconnect and reload Updates.";
    }
  }
  toggle.addEventListener("click", async () => {
    toggle.disabled = true;
    try {
      if (!active && await Notification.requestPermission() !== "granted") {
        showState(false);
        if (Notification.permission === "default") status.textContent = "Permission skipped. You can try again anytime.";
        return;
      }
      const push = await manager();
      const existing = await push.getSubscription();
      if (active) {
        if (existing) {
          await save(existing, "unsubscribe");
          await existing.unsubscribe().catch(() => false);
        }
        showState(false);
      } else {
        const bytes = Uint8Array.from(atob(key.replace(/-/g, "+").replace(/_/g, "/")), c => c.charCodeAt(0));
        const sub = existing || await push.subscribe({ userVisibleOnly: true, applicationServerKey: bytes });
        await save(sub, "subscribe");
        showState(true);
      }
    } catch {
      status.textContent = "We couldn’t save that change. Check your connection and notification settings, then try again.";
    } finally {
      toggle.disabled = false;
    }
  });
  void initialize();
})();
