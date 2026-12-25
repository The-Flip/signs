// Files: ask before a delete, which can't be undone. Without this script,
// deleting still works, just without the question.

document.querySelectorAll("form[data-confirm]").forEach((form) => {
  form.addEventListener("submit", (event) => {
    if (!window.confirm(form.dataset.confirm)) event.preventDefault();
  });
});
