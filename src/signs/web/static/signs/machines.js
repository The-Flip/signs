// Machine signs: filtering the list, previewing main text, and warning before
// unsaved edits are lost. Every page works without it.

const PREVIEW_DELAY_MS = 300;

function setUpFilter(input) {
  const scope = document.querySelector(`[data-filter-scope="${input.dataset.filter}"]`);
  const empty = document.querySelector("[data-filter-empty]");
  input.addEventListener("input", () => {
    const words = input.value.toLowerCase().split(/\s+/).filter(Boolean);
    let shown = 0;
    for (const group of scope.querySelectorAll("[data-filter-group]")) {
      let shownInGroup = 0;
      for (const item of group.querySelectorAll("[data-filter-text]")) {
        const matches = words.every((word) => item.dataset.filterText.includes(word));
        item.hidden = !matches;
        shownInGroup += matches;
      }
      group.hidden = shownInGroup === 0;
      shown += shownInGroup;
    }
    if (empty) empty.hidden = shown > 0;
  });
}

function setUpPreview(target) {
  const form = target.closest("form");
  const textarea = form.elements.main_text;
  const csrf = form.elements.csrfmiddlewaretoken.value;
  let timer;
  let latest = 0;
  textarea.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const request = ++latest;
      const body = new FormData();
      body.append("main_text", textarea.value);
      try {
        const response = await fetch(target.dataset.previewUrl, {
          method: "POST",
          body,
          headers: { "X-CSRFToken": csrf },
          credentials: "same-origin",
        });
        if (!response.ok) return;
        const html = await response.text();
        // Only the newest answer counts, whatever order they arrive in.
        if (request === latest) target.innerHTML = html;
      } catch {
        // The preview is a convenience; saving still checks the text.
      }
    }, PREVIEW_DELAY_MS);
  });
}

function setUpUnsavedWarning(form) {
  // A form sent back unsaved, for errors or a conflict, starts out unsaved.
  let dirty = form.dataset.unsavedWarning === "unsaved";
  form.addEventListener("input", () => (dirty = true));
  // A PDF preview opens in another tab and saves nothing, so the form stays unsaved.
  form.addEventListener("submit", (event) => {
    if (!event.submitter?.hasAttribute("data-preview-pdf")) dirty = false;
  });
  window.addEventListener("beforeunload", (event) => {
    if (dirty) event.preventDefault();
  });
}

document.querySelectorAll("[data-filter]").forEach(setUpFilter);
document.querySelectorAll("[data-preview-url]").forEach(setUpPreview);
document.querySelectorAll("[data-unsaved-warning]").forEach(setUpUnsavedWarning);
