"use strict";

const form = document.querySelector("form[data-request]");
if (form) {
  const button = form.querySelector("button");
  button.disabled = false;
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (button.disabled) return;
    button.disabled = true;
    const status = form.querySelector('[role="status"]');
    status.textContent = "Submitting…";
    try {
      const response = await fetch(form.action, {
        method: "POST", headers: {"Content-Type": "application/json"}, body: form.dataset.request
      });
      if (response.ok) {
        window.location.reload();
        return;
      }
      const error = await response.json();
      status.textContent = String(error.detail || "Review unavailable.") + " Reload to check the current review.";
    } catch {
      status.textContent = "Submission outcome unknown. Reload to check the current review.";
    }
  });
}
