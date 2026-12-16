// One submit per form: registration and invitations send email, which can take
// a few seconds, and a second click would submit the form again.
document.addEventListener("submit", event => {
  const form = event.target;
  if (form.method.toLowerCase() !== "post" || event.defaultPrevented) return;
  if (form.dataset.submitted) { event.preventDefault(); return; }
  form.dataset.submitted = "1";
  form.querySelectorAll("button[type=submit], input[type=submit]").forEach(button => {
    button.setAttribute("aria-busy", "true");
    setTimeout(() => { button.disabled = true; });  // after the click's value is sent
  });
});
// Coming back with the browser's Back button: allow submitting again.
window.addEventListener("pageshow", () => {
  document.querySelectorAll("form[data-submitted]").forEach(form => {
    delete form.dataset.submitted;
    form.querySelectorAll("[aria-busy]").forEach(b => { b.disabled = false; b.removeAttribute("aria-busy"); });
  });
});
