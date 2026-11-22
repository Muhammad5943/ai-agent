// Skrip halaman Toko Kopi Senja. Tanpa framework dan tanpa build step.

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

const form = document.getElementById("newsletter-form");
if (form) {
  const input = form.querySelector("#nl-email");
  const error = form.querySelector("#nl-error");
  const success = form.querySelector(".form-success");

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const value = input.value.trim();
    success.hidden = true;
    if (!EMAIL.test(value)) {
      error.textContent = value ? "Format email tidak valid." : "Email wajib diisi.";
      error.hidden = false;
      input.setAttribute("aria-invalid", "true");
      input.focus();
      return;
    }
    error.hidden = true;
    error.textContent = "";
    input.removeAttribute("aria-invalid");
    input.value = "";
    success.hidden = false;
  });
}
