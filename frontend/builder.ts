// Signup sheet builder (Wagtail admin): add, remove and reorder slot and
// question rows, show or hide fields that depend on other choices, and suggest
// a signup address from the title. The server validates everything; without
// this script rows can still be removed and reordered with the "Remove" box
// and position numbers. Loaded as a classic deferred script.

(() => {
  const form = document.querySelector<HTMLFormElement>('[data-builder]');
  document.querySelector<HTMLElement>('[data-focus-on-load]')?.focus();
  document.querySelectorAll<HTMLButtonElement>('[data-confirm]').forEach((button) => {
    button.addEventListener('click', (e) => { if (!window.confirm(button.dataset.confirm)) e.preventDefault(); });
  });
  if (!form) return;
  form.classList.add('is-enhanced');

  const status = form.querySelector<HTMLElement>('[data-builder-status]');
  const announce = (message: string): void => {
    if (!status) return;
    status.textContent = '';
    window.setTimeout(() => { status.textContent = message; }, 50);
  };

  /* ---------- text editor ---------- */
  // Wagtail's text editor hands over what was typed a quarter of a second later,
  // so a quick Publish would lose the last words. Hold the form for a moment.
  let held = false;
  let ready = false;
  form.addEventListener('submit', (e: SubmitEvent) => {
    if (ready || e.defaultPrevented || !form.querySelector('.Draftail-Editor')) return;
    e.preventDefault();
    if (held) return;
    held = true;
    const button = e.submitter;
    window.setTimeout(() => {
      held = false;
      ready = true;
      form.requestSubmit(button);
      ready = false;
    }, 400);
  });

  /* ---------- rows ---------- */
  const rowsOf = (list: Element): HTMLElement[] =>
    Array.from(list.children).filter((el): el is HTMLElement => el instanceof HTMLElement && el.hasAttribute('data-row'));

  const rowName = (row: HTMLElement): string =>
    row.querySelector<HTMLInputElement>('[data-row-label] input')?.value.trim() || 'Untitled row';

  const refresh = (list: Element): void => {
    const rows = rowsOf(list);
    rows.forEach((row, index) => {
      const up = row.querySelector<HTMLButtonElement>('[data-move="-1"]');
      const down = row.querySelector<HTMLButtonElement>('[data-move="1"]');
      // aria-disabled (not disabled) so focus stays on the button after a move.
      up?.setAttribute('aria-disabled', String(index === 0));
      down?.setAttribute('aria-disabled', String(index === rows.length - 1));
    });
  };

  const renumber = (list: Element): void => {
    rowsOf(list).forEach((row, index) => {
      const position = row.querySelector<HTMLInputElement>('input[data-position]');
      if (position) position.value = String(index);
    });
    refresh(list);
  };

  const enhanceRow = (row: HTMLElement): void => {
    row.querySelectorAll<HTMLButtonElement>('[data-move]').forEach((b) => { b.hidden = false; });
    const kind = row.querySelector<HTMLSelectElement>('select[name$="-kind"]');
    const choices = row.querySelector<HTMLElement>('[data-choices-field]');
    if (kind && choices) {
      const sync = (): void => { choices.hidden = kind.value !== 'select'; };
      kind.addEventListener('change', sync);
      sync();
    }
  };

  form.querySelectorAll<HTMLElement>('[data-formset]').forEach((section) => {
    const prefix = section.dataset.formset ?? '';
    const list = section.querySelector<HTMLElement>('[data-rows]');
    const template = section.querySelector<HTMLTemplateElement>('template[data-empty-row]');
    const addButton = section.querySelector<HTMLButtonElement>('[data-add-row]');
    const total = form.querySelector<HTMLInputElement>(`#id_${prefix}-TOTAL_FORMS`);
    const max = form.querySelector<HTMLInputElement>(`#id_${prefix}-MAX_NUM_FORMS`);
    if (!list || !template || !addButton || !total) return;

    rowsOf(list).forEach(enhanceRow);
    refresh(list);
    addButton.hidden = false;

    addButton.addEventListener('click', () => {
      const count = Number(total.value);
      if (max && count >= Number(max.value)) {
        announce('You have reached the maximum number of rows.');
        return;
      }
      list.insertAdjacentHTML('beforeend', template.innerHTML.replace(/__prefix__/g, String(count)));
      total.value = String(count + 1);
      const row = rowsOf(list).at(-1);
      if (!row) return;
      enhanceRow(row);
      renumber(list);
      row.querySelector<HTMLInputElement>('[data-row-label] input')?.focus();
      announce(`Added row ${rowsOf(list).length}.`);
    });

    list.addEventListener('click', (e: MouseEvent) => {
      const button = (e.target as Element | null)?.closest<HTMLButtonElement>('[data-move]');
      const row = button?.closest<HTMLElement>('[data-row]');
      if (!button || !row || button.getAttribute('aria-disabled') === 'true') return;
      const up = button.dataset.move === '-1';
      const sibling = up ? row.previousElementSibling : row.nextElementSibling;
      if (!sibling) return;
      sibling.insertAdjacentElement(up ? 'beforebegin' : 'afterend', row);
      renumber(list);
      button.focus();
      announce(`${rowName(row)} moved to position ${rowsOf(list).indexOf(row) + 1} of ${rowsOf(list).length}.`);
    });

    list.addEventListener('change', (e: Event) => {
      const box = e.target as HTMLInputElement | null;
      if (!box?.name?.endsWith('-DELETE')) return;
      const row = box.closest<HTMLElement>('[data-row]');
      row?.classList.toggle('is-removed', box.checked);
      if (row) announce(`${rowName(row)} ${box.checked ? 'will be removed when you save' : 'kept'}.`);
    });

    list.addEventListener('input', (e: Event) => {
      const input = e.target as HTMLInputElement | null;
      if (!input?.closest('[data-row-label]')) return;
      const name = input.closest<HTMLElement>('[data-row]')?.querySelector<HTMLElement>('[data-row-name]');
      if (name) name.textContent = input.value.trim() ? `: ${input.value.trim()}` : '';
    });
  });

  /* ---------- standalone sheets hide event-only fields ---------- */
  const standalone = form.querySelector<HTMLInputElement>('[data-standalone] input[type="checkbox"]');
  if (standalone) {
    const sync = (): void => {
      form.querySelectorAll<HTMLElement>('[data-event-only]').forEach((el) => { el.hidden = standalone.checked; });
    };
    standalone.addEventListener('change', sync);
    sync();
  }

  /* ---------- a tick box or radio button that shows the fields it needs ---------- */
  const toggles = Array.from(form.querySelectorAll<HTMLElement>('[data-toggle]'));
  const send = form.querySelector<HTMLButtonElement>('[data-send-label]');
  const showNeeded = (): void => {
    toggles.forEach((toggle) => {
      const input = toggle.querySelector<HTMLInputElement>('input');
      form.querySelectorAll<HTMLElement>(`[data-shown-by="${toggle.dataset.toggle}"]`)
        .forEach((el) => { el.hidden = !input?.checked; });
      if (send && toggle.dataset.toggle === 'when-now') {
        send.textContent = (input?.checked ? send.dataset.sendLabel : send.dataset.planLabel) ?? '';
      }
    });
    const repeat = form.querySelector<HTMLSelectElement>('select[name="repeat"]');
    const until = form.querySelector<HTMLElement>('[data-repeat-until]');
    if (repeat && until) until.hidden = !repeat.value;
  };
  if (toggles.length) {
    form.addEventListener('change', showNeeded);
    showNeeded();
  }

  /* ---------- suggest the signup address from the title (new sheets only) ---------- */
  const title = form.querySelector<HTMLInputElement>('[data-title-field] input');
  const slug = form.querySelector<HTMLInputElement>('[data-slug-field] input');
  if (title && slug && !slug.disabled) {
    let touched = slug.value.trim() !== '';
    const slugify = (text: string): string =>
      text.normalize('NFKD').replace(/[̀-ͯ]/g, '').toLowerCase()
        .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 100);
    slug.addEventListener('input', () => { touched = slug.value.trim() !== ''; });
    title.addEventListener('input', () => { if (!touched) slug.value = slugify(title.value); });
  }
})();
