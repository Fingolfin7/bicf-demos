// Crossroads site behaviour: the phone menu, the "More" drop-down and
// friendly checks on the contact form and prayer box. Everything works
// without JavaScript; this only makes it smoother. The server does the
// real validation and only reports success after a message is saved.
// Loaded as a classic deferred script, so no imports or exports here.

(() => {
  /* ---------- phone menu ---------- */
  const menuBtn = document.querySelector<HTMLButtonElement>('.x-menu-btn');
  const menu = document.getElementById('x-menu');
  if (menuBtn && menu) {
    const label = menuBtn.querySelector<HTMLElement>('.x-menu-btn__label');
    const setOpen = (open: boolean): void => {
      menuBtn.setAttribute('aria-expanded', String(open));
      if (label) label.textContent = open ? 'Close' : 'Menu';
      menu.hidden = !open;
      document.body.classList.toggle('x-locked', open);
    };
    menuBtn.addEventListener('click', () => setOpen(menuBtn.getAttribute('aria-expanded') !== 'true'));
    document.addEventListener('keydown', (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !menu.hidden) {
        setOpen(false);
        menuBtn.focus();
      }
    });
    // Close when a link inside is followed (e.g. a #fragment on the same page).
    menu.addEventListener('click', (e: MouseEvent) => {
      if ((e.target as Element | null)?.closest('a')) setOpen(false);
    });
  }

  /* ---------- "More" drop-down: close on outside click or Escape, one open at a time ---------- */
  const mores = Array.from(document.querySelectorAll<HTMLDetailsElement>('[data-more]'));
  document.addEventListener('click', (e: MouseEvent) => {
    mores.forEach((m) => {
      if (m.open && !m.contains(e.target as Node)) m.open = false;
    });
  });
  document.addEventListener('keydown', (e: KeyboardEvent) => {
    if (e.key !== 'Escape') return;
    mores.forEach((m) => {
      if (!m.open) return;
      m.open = false;
      m.querySelector<HTMLElement>('summary')?.focus();
    });
  });
  mores.forEach((m) =>
    m.addEventListener('toggle', () => {
      if (m.open) mores.forEach((o) => { if (o !== m) o.open = false; });
    }),
  );

  /* ---------- contact form and prayer box ---------- */
  const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
  type Input = HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement;

  const showError = (input: Input, bad: boolean): void => {
    input.setAttribute('aria-invalid', String(bad));
    const err = document.getElementById(`${input.id}-err`);
    if (!err) return;
    if (bad && err.dataset.default) err.textContent = err.dataset.default;
    err.hidden = !bad;
  };

  const isBad = (input: Input): boolean => {
    if (input instanceof HTMLInputElement && input.type === 'checkbox') return input.required && !input.checked;
    const value = input.value.trim();
    if (input.required && !value) return true;
    return input instanceof HTMLInputElement && input.type === 'email' && value !== '' && !EMAIL.test(value);
  };

  document.querySelectorAll<HTMLElement>('[data-bf]').forEach((root) => {
    root.querySelector<HTMLElement>('[data-bf-success]')?.focus();

    const form = root.querySelector<HTMLFormElement>('[data-bf-form]');
    if (!form) return;
    const status = root.querySelector<HTMLElement>('.bf-status');
    const button = root.querySelector<HTMLButtonElement>('.bf-submit');
    const inputs = (): Input[] =>
      Array.from(form.querySelectorAll<Input>('.bf-input, .bf-consent input'));

    const validate = (): Input | null => {
      let firstBad: Input | null = null;
      for (const input of inputs()) {
        const bad = isBad(input);
        showError(input, bad);
        if (bad && firstBad === null) firstBad = input;
      }
      return firstBad;
    };

    form.addEventListener('input', (e: Event) => {
      const t = e.target as Input | null;
      if (t && t.getAttribute('aria-invalid') === 'true') showError(t, isBad(t));
    });
    form.addEventListener('change', (e: Event) => {
      const t = e.target as Input | null;
      if (t && t.getAttribute('aria-invalid') === 'true') showError(t, isBad(t));
    });

    form.addEventListener('submit', (e: SubmitEvent) => {
      const bad = validate();
      if (bad) {
        e.preventDefault();
        if (status) status.textContent = 'Some fields need attention.';
        bad.focus();
        return;
      }
      if (!navigator.onLine) {
        e.preventDefault();
        if (status) status.textContent = 'You’re offline, so this hasn’t been sent. Please try again when you’re connected.';
        return;
      }
      if (button?.disabled) {
        e.preventDefault(); // already sending: don't send twice
        return;
      }
      if (button) {
        button.disabled = true;
        button.dataset.busy = '';
      }
      if (status) status.textContent = 'Sending…';
    });

    // Re-enable the button if the page is restored from the back/forward cache.
    window.addEventListener('pageshow', () => {
      if (button) {
        button.disabled = false;
        delete button.dataset.busy;
      }
    });
  });
})();
