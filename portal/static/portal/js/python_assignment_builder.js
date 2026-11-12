(() => {
  const list = document.getElementById("pw-question-form-list");
  const template = document.getElementById("pw-empty-question-template");
  const addButton = document.getElementById("pw-add-question");
  const totalInput = document.getElementById("id_questions-TOTAL_FORMS");
  if (!list || !template || !addButton || !totalInput) return;

  function refreshNumbers() {
    let visible = 0;
    list.querySelectorAll("[data-question-form]").forEach(card => {
      const deleted = card.querySelector('input[name$="-DELETE"]')?.checked;
      if (!deleted) {
        visible += 1;
        const number = card.querySelector("[data-question-number]");
        if (number) number.textContent = String(visible);
      }
    });
    addButton.disabled = visible >= 50;
    addButton.textContent = visible >= 50 ? "Maximum 50 questions" : "＋ Add another question";
  }

  list.addEventListener("click", event => {
    const button = event.target.closest("[data-remove-question]");
    if (!button) return;
    const card = button.closest("[data-question-form]");
    const deleteInput = card?.querySelector('input[name$="-DELETE"]');
    if (deleteInput) {
      deleteInput.checked = true;
      card.classList.add("is-deleted");
      card.setAttribute("aria-hidden", "true");
      card.querySelectorAll("input, textarea, select, button").forEach(el => {
        if (el !== deleteInput) el.disabled = true;
      });
    }
    refreshNumbers();
  });

  addButton.addEventListener("click", () => {
    const index = Number.parseInt(totalInput.value, 10) || 0;
    const fragment = template.content.cloneNode(true);
    const wrapper = document.createElement("div");
    wrapper.appendChild(fragment);
    wrapper.innerHTML = wrapper.innerHTML.replaceAll("__prefix__", String(index)).replaceAll("__number__", String(index + 1));
    const newCard = wrapper.querySelector("[data-question-form]");
    if (!newCard) return;
    list.appendChild(newCard);
    totalInput.value = String(index + 1);
    refreshNumbers();
    newCard.querySelector("input:not([type=checkbox]), textarea, select")?.focus();
  });

  refreshNumbers();
})();
