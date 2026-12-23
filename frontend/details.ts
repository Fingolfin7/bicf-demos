(() => {
  const profile = document.querySelector<HTMLFormElement>("#profile");
  const signup = document.querySelector<HTMLFormElement>(".signup__form[data-autofill]");
  const receipt = document.querySelector<HTMLElement>("[data-reviewed]")?.dataset.reviewed;
  if (!profile && !signup && !receipt) return;
  const key = "bicf.signup.v1";
  const fields = ["name", "email", "phone", "street", "unit", "city", "postcode", "country", "nickname", "shirt"] as const;
  type Details = Record<typeof fields[number], string> & { enabled: boolean; remember: boolean; reviews: string[] };
  const blank: Details = { name: "", email: "", phone: "", street: "", unit: "", city: "", postcode: "",
    country: "", nickname: "", shirt: "", enabled: true, remember: false, reviews: [] };
  const stored = (): Details | null => {
    const saved = JSON.parse(localStorage.getItem(key) || "null");
    if (!saved) return null;
    const data = { ...blank, ...saved };
    return fields.every(field => typeof data[field] === "string") && Array.isArray(data.reviews) ? data : null;
  };
  if (receipt) {
    try {
      const data = stored();
      if (data?.remember && !data.reviews.includes(receipt)) {
        data.reviews = [...data.reviews, receipt].slice(-20);
        localStorage.setItem(key, JSON.stringify(data));
      }
    } catch { /* The booking is complete even without local storage. */ }
    return;
  }

  function offerAgreement(form: HTMLFormElement, data: Details) {
    const review = form.dataset.review;
    if (!review || !data.remember || !data.reviews.length) return;
    const status = form.querySelector<HTMLElement>("[data-review-status]")!;
    status.hidden = false;
    status.textContent = "This notice or set of questions is new or has changed. Please review it below.";
    if (!data.reviews.includes(review) || !form.requestSubmit) return;
    const consent = form.querySelector<HTMLInputElement>("input[name=consent]")!;
    const submit = form.querySelector<HTMLButtonElement>("button[type=submit]")!;
    status.textContent = "You’ve reviewed these terms and questions before. Confirm again for this signup.";
    const notice = form.querySelector<HTMLElement>("#privacy-notice")!;
    const disclosure = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = "Read the full notice";
    notice.before(disclosure);
    disclosure.append(summary, notice);
    // Keep the actual wording visible. Only an explicit press of this button
    // sends consent. Enter in a text field must never imply agreement.
    const agree = document.createElement("button");
    agree.type = "button";
    agree.textContent = submit.textContent === "Send" ? "Agree and send" : "Agree and sign up";
    consent.hidden = consent.disabled = true;
    submit.hidden = submit.disabled = true;
    submit.after(agree);
    agree.addEventListener("click", () => {
      submit.name = "consent";
      submit.value = "on";
      submit.disabled = false;
      try { form.requestSubmit(submit); }
      finally {
        submit.disabled = true;
        submit.removeAttribute("name");
      }
    });
  }

  function questionValue(label: string, d: Details) {
    const normalized = label.toLowerCase().replace(/[-–]/g, " ").replace(/\(optional\)|[?:*]/g, "")
      .trim().replace(/^your /, "").replace(/\s+/g, " ");
    const address = [d.street, d.unit, [d.postcode, d.city].filter(Boolean).join(" "), d.country].filter(Boolean);
    switch (normalized) {
      case "address": case "home address": case "postal address": case "mailing address":
      case "full address": case "delivery address": return address.join(", ");
      case "street": case "street address": case "street and house number": case "address line 1": return d.street;
      case "apartment": case "apartment or unit": case "unit": case "address line 2": return d.unit;
      case "city": case "town": case "city or town": case "city/town": return d.city;
      case "zip": case "zip code": case "postal code": case "postcode": case "post code": return d.postcode;
      case "country": case "country of residence": return d.country;
      case "preferred name": case "nickname": case "name for badge": return d.nickname;
      case "t shirt size": case "shirt size": case "tshirt size": return d.shirt;
      default: return "";
    }
  }
  if (signup) {
    try {
      const data = stored();
      if (data) offerAgreement(signup, data);
      if (!data?.enabled) return;
      let filled = false;
      for (const field of ["name", "email", "phone"] as const) {
        const input = signup.elements.namedItem(field);
        if (input instanceof HTMLInputElement && !input.value && data[field]) {
          input.value = data[field];
          filled = true;
        }
      }
      for (const container of signup.querySelectorAll(".field--question")) {
        const element = container.querySelector<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>(
          "input[type=text],textarea,select");
        if (!element || element.value) continue;
        const value = questionValue(container.querySelector("label")?.textContent || "", data);
        if (!value) continue;
        if (element instanceof HTMLSelectElement) {
          const option = [...element.options].find(o => o.value.toLowerCase() === value.toLowerCase());
          if (!option) continue;
          element.value = option.value;
        } else {
          if (element.maxLength >= 0 && value.length > element.maxLength) continue;
          element.value = value;
        }
        filled = true;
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
      input("remember").checked = data?.remember ?? false;
      document.getElementById("review-count")!.textContent = data?.reviews.length
        ? "Remembered notices on this device: " + data.reviews.length : "";
      save.disabled = false;
    } catch {
      status.textContent = "Device storage is unavailable. You can still enter details on each signup.";
    }
  }
  profile.addEventListener("submit", event => {
    event.preventDefault();
    const data = { ...blank, enabled: input("enabled").checked, remember: input("remember").checked };
    for (const field of fields) data[field] = input(field).value.trim();
    try {
      if (!data.remember && !fields.some(field => data[field])) {
        clear.click();
        return;
      }
      if (data.remember) data.reviews = stored()?.reviews || [];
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
