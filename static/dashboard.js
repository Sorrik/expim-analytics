// The same two-way control switches the comparison and the operation form.
function selectPane(button) {
  for (const option of button.parentElement.querySelectorAll("button")) {
    option.setAttribute("aria-pressed", String(option === button));
    document.getElementById(option.getAttribute("aria-controls")).hidden = option !== button;
  }
}
for (const button of document.querySelectorAll("button[aria-controls]")) {
  button.addEventListener("click", () => selectPane(button));
}

const dialog = document.querySelector("#operation");
const create = document.querySelector("#create");
selectPane(dialog.querySelector(`[aria-controls="${dialog.dataset.initial}"]`));
create.addEventListener("click", () => dialog.showModal());
for (const button of dialog.querySelectorAll("[data-close]")) {
  button.addEventListener("click", () => dialog.close());
}
dialog.addEventListener("click", event => {
  if (event.target !== dialog) return;
  const rect = dialog.getBoundingClientRect();
  if (event.clientX < rect.left || event.clientX > rect.right ||
      event.clientY < rect.top || event.clientY > rect.bottom) dialog.close();
});
dialog.addEventListener("close", () => create.focus({preventScroll: true}));

for (const form of dialog.querySelectorAll("form")) {
  const {day, start, end} = form.elements;
  function showDateNote() {
    form.querySelector(".date-note").hidden = !day.value ||
      (day.value >= start.value && day.value <= end.value);
  }
  day.addEventListener("input", showDateNote);
  showDateNote();
  form.addEventListener("input", () => form.querySelector('[role="alert"]')?.remove());
  form.addEventListener("submit", () => { form.querySelector(".primary").disabled = true; });
}
window.addEventListener("pageshow", () => {
  for (const button of dialog.querySelectorAll(".primary")) button.disabled = false;
});

// A rejected write returns the report with the attempted values and the error.
if (dialog.querySelector('[role="alert"]')) {
  dialog.showModal();
  const period = new URLSearchParams(new FormData(document.querySelector(".filter")));
  history.replaceState(null, "", "/?" + period);
}
const url = new URL(location.href);
if (url.searchParams.has("saved")) {
  url.searchParams.delete("saved");
  history.replaceState(null, "", url);
}
