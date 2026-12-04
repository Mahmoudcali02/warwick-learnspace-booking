// Booking form: redraw the timeline as soon as the date or the room changes, by pressing
// Check availability for the person. Without JavaScript that button does the same job.
document.addEventListener("DOMContentLoaded", () => {
  const check = document.querySelector('button[name="action"][value="check"]');
  if (!check) return;
  for (const field of check.form.querySelectorAll('[name="date"], [name="resource_id"]')) {
    field.addEventListener("change", () => check.form.requestSubmit(check));
  }
});
