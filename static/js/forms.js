// Keep the native table layout and header associations inside the scroll area.
for (const table of document.querySelectorAll(".prose table")) {
  const wrapper = document.createElement("div");
  wrapper.className = "overflow-auto";
  wrapper.tabIndex = 0;
  wrapper.setAttribute("role", "region");
  wrapper.setAttribute("aria-label", table.caption?.textContent || "Table");
  table.replaceWith(wrapper);
  wrapper.append(table);
}

// One submit per form: registration and invitations send email, which can take
// a few seconds, and a second click would submit the form again.
document.addEventListener("submit", event => {
  const form = event.target;
  if (form.method.toLowerCase() !== "post" || event.defaultPrevented) return;
  if (form.dataset.submitted) { event.preventDefault(); return; }
  form.dataset.submitted = "1";
  if (event.submitter) event.submitter.setAttribute("aria-busy", "true");
  // Wait until the browser has included the clicked button's value.
  setTimeout(() => {
    if (!form.dataset.submitted) return;
    for (const button of form.querySelectorAll(":is(button, input)[type=submit]:enabled")) {
      button.dataset.pending = "1";
      button.disabled = true;
    }
  });
});
// Coming back with the browser's Back button: allow submitting again.
window.addEventListener("pageshow", () => {
  document.querySelectorAll("form[data-submitted]").forEach(form => {
    delete form.dataset.submitted;
    form.querySelectorAll("[data-pending]").forEach(button => {
      button.disabled = false;
      delete button.dataset.pending;
    });
    form.querySelectorAll('[aria-busy="true"]').forEach(button => button.removeAttribute("aria-busy"));
  });
});
