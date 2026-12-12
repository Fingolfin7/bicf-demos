(() => {
  if ("serviceWorker" in navigator && window.top === window.self) {
    navigator.serviceWorker.register("/sw.js").catch(() => {
      document.querySelector(".bicf-install")?.setAttribute("hidden", "");
    });
  }
  const install = document.querySelector<HTMLButtonElement>("#install-bicf");
  window.addEventListener("beforeinstallprompt", (event) => {
    if (!install) return;
    event.preventDefault();
    install.hidden = false;
    install.onclick = async () => {
      install.hidden = true;
      await (event as Event & { prompt(): Promise<void> }).prompt();
    };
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
