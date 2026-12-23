(() => {
  const profile = document.querySelector<HTMLFormElement>("#profile");
  const signup = document.querySelector<HTMLFormElement>(".signup__form[data-autofill]");
  if (!profile && !signup) return;
  const key = "bicf.signup.v1";
  const fields = ["name", "email", "phone"] as const;
  type Details = Record<typeof fields[number], string> & { enabled: boolean };
  const blank: Details = { name: "", email: "", phone: "", enabled: true };
  const stored = (): Details | null => {
    const data = JSON.parse(localStorage.getItem(key) || "null");
    return data && fields.every(field => typeof data[field] === "string") ? data : null;
  };
  if (signup) {
    try {
      const data = stored();
      if (!data?.enabled) return;
      let filled = false;
      for (const field of fields) {
        const input = signup.elements.namedItem(field);
        if (input instanceof HTMLInputElement && !input.value && data[field]) {
          input.value = data[field];
          filled = true;
        }
      }
      if (filled) signup.querySelector("[data-fill-status]")!.textContent = "Filled from this device. Review before submitting. ";
    } catch { /* Storage is optional for registration. */ }
    return;
  }
  if (!profile) return;
  const slug = new URLSearchParams(location.search).get("signup");
  const back = document.querySelector<HTMLAnchorElement>("#back-to-signup")!;
  if (slug && /^[a-zA-Z0-9_-]+$/.test(slug)) {
    back.href = "/signup/" + slug + "/?app=1";
    back.hidden = false;
  }
  const input = (field: keyof Details) => profile.querySelector<HTMLInputElement>("#profile-" + field)!;
  const save = profile.querySelector<HTMLButtonElement>("[type=submit]")!;
  const clear = profile.querySelector<HTMLButtonElement>(".clear")!;
  const status = profile.querySelector<HTMLElement>("[role=status]")!;
  function renderDetails() {
    try {
      const data = stored();
      clear.hidden = !data;
      for (const field of fields) input(field).value = data?.[field] || "";
      input("enabled").checked = data?.enabled ?? true;
      save.disabled = false;
    } catch {
      status.textContent = "Device storage is unavailable. You can still enter details on each signup.";
    }
  }
  profile.addEventListener("submit", event => {
    event.preventDefault();
    const data = { ...blank, enabled: input("enabled").checked };
    for (const field of fields) data[field] = input(field).value.trim();
    if (!fields.some(field => data[field])) {
      status.textContent = "Enter at least one detail, or choose Clear details.";
      return;
    }
    try {
      localStorage.setItem(key, JSON.stringify(data));
      renderDetails();
      status.textContent = data.enabled ? "Saved on this device. Autofill is on." : "Saved on this device. Autofill is off.";
    } catch {
      status.textContent = "Couldn’t save. Check your browser’s storage settings.";
    }
  });
  clear.addEventListener("click", () => {
    try {
      localStorage.removeItem(key);
      renderDetails();
      status.textContent = "Details cleared from this device.";
    } catch {
      status.textContent = "Couldn’t clear details. Check your browser’s storage settings.";
    }
  });
  renderDetails();
  window.addEventListener("pageshow", event => { if (event.persisted) renderDetails(); });
  window.addEventListener("storage", event => { if (!event.key || event.key === key) renderDetails(); });
})();
