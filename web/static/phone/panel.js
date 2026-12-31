/* The PHONE panel on the PC: two ways to connect a phone, each with its own switch. */
(() => {
  const dialog = document.getElementById('phonePanel');
  const body = document.getElementById('phonePanelBody');
  let timer = null;
  let codeShown = null;     // { code, qr, way, address, ends }
  let certificate = null;   // { url, qr } while its steps are showing

  function add(tag, text, className, parent = body) {
    const el = document.createElement(tag);
    if (text) el.textContent = text;
    if (className) el.className = className;
    parent.appendChild(el);
    return el;
  }
  function button(text, parent, onClick) {
    const el = add('button', text, '', parent);
    el.type = 'button';
    el.addEventListener('click', onClick);
    return el;
  }

  function link(address, parent) {
    if (!address || !address.startsWith('https://')) return;
    const a = add('a', address, '', add('div', '', '', parent));
    a.href = address; a.target = '_blank'; a.rel = 'noopener';
  }

  async function call(path, data) {
    body.querySelectorAll('button').forEach((b) => { b.disabled = true; });
    let res, answer;
    try {
      res = await fetch('/phone/admin/' + path, data === undefined ? {} : {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
      });
      answer = await res.json();
    } catch (e) { answer = { error: 'Wolfex did not answer. Is it still running?' }; }
    return answer;
  }

  async function act(path, data) {
    const answer = await call(path, data);
    if (answer.code) {
      certificate = null;
      codeShown = {
        code: answer.code, qr: answer.qr, way: answer.code_way, address: answer.code_address,
        ends: Date.now() + answer.code_seconds * 1000,
      };
    }
    if (answer.certificate_url) { codeShown = null; certificate = { url: answer.certificate_url, qr: answer.certificate_qr }; }
    if (answer.error) {
      const now = await call('status');
      draw(now.error ? null : now, answer);
    } else draw(answer);
  }

  function qr(image, address, parent) {
    if (image) {
      const img = add('img', '', 'qr', parent);
      img.src = image;
      img.alt = 'QR code for ' + address;
    }
    add('p', address, 'quiet', parent);
  }

  // Redraws by itself once the phone has done its part.
  function watch(state, finished, everySecond) {
    let count = 0;
    timer = setInterval(async () => {
      if (everySecond && !everySecond()) return;
      count += 1;
      if (count % 3) return;
      const now = await fetch('/phone/admin/status').then((r) => r.json()).catch(() => null);
      if (now && dialog.open && finished(now)) { codeShown = null; draw(now); }
    }, 1000);
  }

  function drawCode(parent, state) {
    add('p', codeShown.way === 'wifi'
      ? 'Scan this with the iPhone camera, open it in Safari and add Wolfex to the Home Screen.'
      : 'Scan this with the iPhone camera and add Wolfex to the Home Screen.', '', parent);
    qr(codeShown.qr, codeShown.address, parent);
    if (codeShown.way === 'wifi' && state.wifi.backup_address) {
      add('p', `If it doesn't open, type this in Safari instead: ${state.wifi.backup_address}/phone/welcome`, 'quiet', parent);
    }
    add('p', 'Then open Wolfex from its icon and enter this code:', '', parent);
    add('p', codeShown.code.replace(/(....)(....)/, '$1 $2'), 'code', parent);
    const left = add('p', '', 'quiet', parent);
    const tick = () => {
      if (!codeShown) return false;
      const seconds = Math.round((codeShown.ends - Date.now()) / 1000);
      if (seconds <= 0) { act('status'); return false; }
      left.textContent = `Works once, for ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')} more.`;
      return true;
    };
    tick();
    watch(state, (now) => !now.code_waiting, tick);
  }

  function drawCertificate(parent, state) {
    const wifi = state.wifi;
    add('p', 'Keep the iPhone on the same Wi-Fi as this PC, scan this with its camera, open it in Safari and tap Allow.', '', parent);
    qr(certificate.qr, certificate.url, parent);
    if (wifi.certificate_taken) add('p', 'Your iPhone downloaded it. Now, on the iPhone:', 'good', parent);
    else add('p', 'After it downloads, on the iPhone:', '', parent);
    const steps = add('ol', '', '', parent);
    [`Open Settings, tap Profile Downloaded, check that it says "${wifi.certificate}", and tap Install.`,
      `Go to Settings, General, About, Certificate Trust Settings (at the very bottom), and switch on "${wifi.certificate}".`,
    ].forEach((text) => add('li', text, '', steps));
    add('p', "Nothing opens? Windows may be blocking the phone. On the PC, open Windows Security, Firewall & network "
      + 'protection, Allow an app through firewall, and tick Private for every Python in the list.', 'quiet', parent);
    if (!wifi.certificate_taken) watch(state, (now) => now.wifi.certificate_taken);
  }

  function drawPhones(parent, phones) {
    if (!phones.length) return;
    const list = add('ul', '', 'phones', parent);
    phones.forEach((phone) => {
      const li = add('li', '', '', list);
      add('span', `${phone.name}, added ${new Date(phone.added * 1000).toLocaleDateString()}`, '', li);
      button('Sign out', li, () => act('remove', { id: phone.id }));
    });
  }

  function drawTailscale(state) {
    const box = add('section');
    add('h3', state.enabled ? 'Tailscale: on' : 'Tailscale: off', '', box);
    add('p', 'Works at home and away. Install Tailscale on this PC and the iPhone, and sign in to the same account on both.', 'quiet', box);
    if (codeShown && codeShown.way === 'tailscale') drawCode(box, state);
    if (state.checks) {
      const list = add('ul', '', 'checks', box);
      state.checks.forEach((check) => {
        const li = add('li', (check.ok ? '✓ ' : '✗ ') + check.text, check.ok ? 'good' : 'problem', list);
        link(check.link, li);
      });
    }
    drawPhones(box, state.phones.filter((p) => p.way === 'tailscale'));
    const row = add('div', '', 'row', box);
    if (!state.enabled) {
      button('Turn on', row, (e) => { e.target.textContent = 'Turning on, up to 2 minutes...'; act('on', { way: 'tailscale' }); });
      return;
    }
    button('Get a sign-in code', row, () => act('code', { way: 'tailscale' }));
    button('Check connection', row, (e) => { e.target.textContent = 'Checking...'; act('check', {}); });
    button('Turn off', row, () => act('off', { way: 'tailscale' }));
  }

  function drawWifi(state) {
    const wifi = state.wifi;
    const box = add('section');
    add('h3', wifi.enabled ? 'Home Wi-Fi: on' : 'Home Wi-Fi: off', '', box);
    add('p', 'Works only at home, with no account. You install a certificate on the iPhone once.', 'quiet', box);
    if (wifi.problem) add('p', wifi.problem, 'problem', box);
    if (certificate) drawCertificate(box, state);
    if (codeShown && codeShown.way === 'wifi') drawCode(box, state);
    const last = state.last_try.wifi;
    if (wifi.running && last && last.refused && last.seconds < 600 && !last.refused.includes('no sign-in code')) add('p', `Last try blocked: ${last.refused}.`, 'quiet', box);
    drawPhones(box, state.phones.filter((p) => p.way === 'wifi'));
    const row = add('div', '', 'row', box);
    if (!wifi.enabled) {
      button('Turn on', row, (e) => { e.target.textContent = 'Turning on...'; act('on', { way: 'wifi' }); });
      add('p', 'If Windows asks about the firewall, tick Private networks and press Allow.', 'quiet', box);
      return;
    }
    if (wifi.running) {
      button('1. Certificate', row, () => act('certificate', {}));
      button('2. Get a sign-in code', row, () => act('code', { way: 'wifi' }));
      if (certificate) button('Make a new certificate', row, () => act('certificate', { fresh: true }));
    }
    button('Turn off', row, () => act('off', { way: 'wifi' }));
  }

  function draw(state, problem) {
    clearInterval(timer);
    body.textContent = '';
    if (codeShown && Date.now() > codeShown.ends) codeShown = null;
    if (problem) {
      const p = add('p', problem.error, 'problem');
      link(problem.link, p);
    }
    if (!state) return;
    if (codeShown && !(codeShown.way === 'wifi' ? state.wifi.running : state.enabled)) codeShown = null;
    if (!state.wifi.running) certificate = null;
    if (state.note) add('p', state.note, 'problem');
    add('p', state.enabled || state.wifi.enabled ? 'Only phones you signed in can use Wolfex.'
      : 'Phone access is off. Only this PC can use Wolfex. Choose one way to connect your iPhone. Nothing is opened to the internet.');
    drawWifi(state);
    drawTailscale(state);
    const news = body.querySelector('.problem, .code, .qr');
    if (news) news.scrollIntoView({ block: 'nearest' });
  }

  document.getElementById('phoneBtn').addEventListener('click', () => {
    body.textContent = 'Loading...';
    dialog.showModal();
    act('status');
  });
  document.getElementById('phoneClose').addEventListener('click', () => dialog.close());
  dialog.addEventListener('close', () => { clearInterval(timer); certificate = null; });
})();
