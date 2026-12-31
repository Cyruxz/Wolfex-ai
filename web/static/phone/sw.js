// Shows a helpful page when the PC can't be reached, and shows notifications.
// It never stores your chat.

const page = (title, text) => new Response(`<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"><title>Wolfex</title>
<style>body{margin:0;min-height:100dvh;display:grid;place-items:center;background:#05070C;color:#E7ECF5;
font:17px/1.5 -apple-system,system-ui,sans-serif;padding:24px;box-sizing:border-box}main{max-width:340px}
h1{font-size:22px}li{margin-bottom:8px}a{display:block;margin-top:24px;padding:13px;text-align:center;
background:#63E6E6;color:#05070C;font-weight:600;text-decoration:none}</style></head>
<body><main><h1>${title}</h1>${text}<a href="/">Try again</a></main></body></html>`,
  { headers: { 'Content-Type': 'text/html; charset=utf-8' } });

const unreachable = () => page("I can't reach your PC", `<p>Check that:</p><ul>
<li>your PC is on and awake</li><li>Wolfex is running on it</li>
<li>if you use Tailscale, it is connected on this phone and on the PC</li>
<li>if you use home Wi-Fi, this phone is on the same Wi-Fi as the PC</li></ul>`);
const refused = () => page("Your PC isn't letting this phone in", `<p>On your PC, open Wolfex and press PHONE.</p><ul>
<li>If you haven't signed in on this phone yet, press Get a sign-in code, then try again here.</li>
<li>Check that phone access is on.</li>
<li>If you use Tailscale, check that this phone uses the same Tailscale account.</li></ul>`);

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()));

self.addEventListener('fetch', (event) => {
  if (event.request.mode !== 'navigate') return;
  event.respondWith(fetch(event.request).then(
    (res) => (res.status === 403 ? refused() : res.status >= 502 ? unreachable() : res),
    unreachable,
  ));
});

self.addEventListener('push', (event) => {
  let data = {};
  try { data = event.data.json(); } catch (e) { /* still has to show something, or iOS stops delivering */ }
  event.waitUntil(self.registration.showNotification(data.title || 'Wolfex', {
    body: data.body || 'Open Wolfex to see what is new.',
    icon: '/static/phone/icon-192.png',
  }));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  event.waitUntil(self.clients.matchAll({ type: 'window' }).then(
    (open) => (open.length ? open[0].focus() : self.clients.openWindow('/')),
  ));
});
