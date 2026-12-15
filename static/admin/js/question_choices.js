// Registration question form: show "Choices" only for Pick one / Pick any.
document.addEventListener("DOMContentLoaded", () => {
  const type = document.getElementById("id_field_type");
  const choices = document.getElementById("id_choices");
  if (!type || !choices) return;
  const row = choices.closest(".form-row") || choices.parentElement;
  const choiceTypes = (type.dataset.choiceTypes || "choice,multi").split(",");
  const update = () => { row.hidden = !choiceTypes.includes(type.value); };
  type.addEventListener("change", update);
  update();
});
