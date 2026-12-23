(() => {
  const media = matchMedia("(prefers-color-scheme: dark)");
  let choice = "system";
  function apply() {
    try { choice = localStorage.getItem("bicf.theme") || "system"; } catch { /* use device setting */ }
    const dark = choice === "dark" || (choice === "system" && media.matches);
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", dark ? "#0e1723" : "#182a42");
    document.querySelectorAll<HTMLInputElement>('.appearance input').forEach(input => input.checked = input.value === choice);
  }
  apply();
  media.addEventListener("change", apply);
  window.addEventListener("pageshow", apply);
  window.addEventListener("storage", event => { if (!event.key || event.key === "bicf.theme") apply(); });
  document.addEventListener("change", event => {
    const input = event.target;
    if (input instanceof HTMLInputElement && input.matches(".appearance input")) {
      choice = input.value;
      try { localStorage.setItem("bicf.theme", choice); } catch { /* this page only */ }
      apply();
    }
  });
})();
