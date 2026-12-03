// Appearance only: no device state, persistence or network calls.
"use strict";
document.querySelectorAll(".themes button").forEach(button => {
  button.addEventListener("click", () => {
    document.documentElement.dataset.theme = button.dataset.theme;
    document.querySelectorAll(".themes button").forEach(peer => {
      peer.setAttribute("aria-pressed", String(peer === button));
    });
  });
});
