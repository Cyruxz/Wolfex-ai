const addSteps = document.getElementById('addSteps');
const codeForm = document.getElementById('codeForm');
const codeInput = document.getElementById('code');
const errorText = document.getElementById('error');
const submit = document.getElementById('submit');

// The Home Screen app doesn't share Safari's sign-in, so the code is best used inside the app.
const inApp = navigator.standalone === true || matchMedia('(display-mode: standalone)').matches;

function showForm() {
  addSteps.hidden = true;
  codeForm.hidden = false;
}
if (inApp) showForm(); else addSteps.hidden = false;
document.getElementById('useHere').addEventListener('click', () => { showForm(); codeInput.focus(); });

if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});

codeForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  errorText.textContent = '';
  submit.disabled = true;
  try {
    const res = await fetch('/phone/sign-in', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code: codeInput.value }),
    });
    if (res.ok) { location.replace('/'); return; }
    const data = await res.json().catch(() => ({}));
    errorText.textContent = data.error || 'Your PC refused this phone. Check that phone access is on.';
    codeInput.select();
  } catch (err) {
    errorText.textContent = "I can't reach your PC. Is it awake, with Wolfex running?";
  }
  submit.disabled = false;
});
