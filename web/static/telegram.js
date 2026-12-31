/* The TELEGRAM panel on the PC: connects your bot and links your Telegram account.
   Everything from the server is set with textContent. */
(() => {
  const el = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const button = (label, onClick) => {
    const node = el('button', '', label);
    node.type = 'button';
    node.addEventListener('click', onClick);
    return node;
  };
  const webLink = (label, url) => {
    const node = el('a', '', label);
    if (/^https:\/\/t\.me\//.test(url)) node.href = url;
    node.target = '_blank';
    node.rel = 'noopener noreferrer';
    return node;
  };

  const dialog = el('dialog', 'connectors');
  dialog.setAttribute('aria-labelledby', 'telegramTitle');
  const heading = el('h2', '', 'Telegram');
  heading.id = 'telegramTitle';
  const top = el('div', 'connector-top');
  top.append(heading, button('CLOSE', () => dialog.close()));
  const body = el('div');
  const message = el('p', 'connector-message');
  message.setAttribute('role', 'status');
  dialog.append(top, body, message);
  document.body.append(dialog);
  let timer;

  async function call(path, data) {
    const options = data === undefined ? {} : {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
    };
    const response = await fetch('/telegram' + path, options);
    let result = {};
    try { result = await response.json(); } catch (e) { /* an error page, reported below */ }
    if (!response.ok) throw new Error(result.error || 'Something went wrong.');
    return result;
  }
  async function change(path, data) {
    message.textContent = '';
    try { render(await call(path, data)); } catch (error) { message.textContent = error.message; }
  }

  function tokenForm() {
    const steps = el('ol', 'telegram-steps');
    for (const step of ['On your iPhone, install Telegram and sign in.',
      'In Telegram, open @BotFather (blue tick) and send /newbot. Pick any name, then a username that ends in "bot".',
      'BotFather replies with a token. Paste it here, never into a chat.']) steps.append(el('li', '', step));
    const form = el('form', 'connector-form');
    const input = el('input');
    input.type = 'password';
    input.autocomplete = 'off';
    input.placeholder = 'Bot token';
    input.setAttribute('aria-label', 'Bot token');
    const submit = el('button', '', 'CONNECT');
    form.append(webLink('OPEN BOTFATHER', 'https://t.me/BotFather'), input, submit);
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      submit.disabled = true;
      const token = input.value;
      await change('/connect', { token });
      submit.disabled = false;
    });
    return [steps, form];
  }

  function render(state) {
    clearTimeout(timer);
    const parts = [];
    if (!state.bot) {
      parts.push(el('p', '', 'Chat with Wolfex from Telegram on your iPhone, at home or away. Wolfex keeps running on this PC.'),
        ...tokenForm());
    } else {
      const line = el('div', 'connector-top');
      const toggle = button(state.on ? 'ON' : 'OFF', () => change('/switch', { on: !state.on }));
      toggle.className = 'connector-switch';
      toggle.setAttribute('role', 'switch');
      toggle.setAttribute('aria-checked', String(state.on));
      toggle.setAttribute('aria-label', 'Telegram');
      line.append(el('h3', '', '@' + state.bot), toggle);
      parts.push(line);
      if (state.problem) parts.push(el('p', 'connector-message', state.problem));
      if (state.linked) parts.push(el('p', '', `Linked to ${state.linked_to}. Nobody else gets an answer.`));
      if (state.on && state.link) {
        parts.push(el('p', '', 'Scan this with the iPhone camera, then tap START in Telegram. It works once, for 10 minutes. Don\'t share it.'));
        if (state.qr) {
          const qr = el('img', 'telegram-qr');
          qr.src = state.qr;
          qr.alt = 'QR code that links your Telegram account';
          parts.push(qr);
        }
        parts.push(webLink('OPEN ON THIS PC', state.link));
        if (dialog.open) timer = setTimeout(async () => {
          try { const now = await call(''); if (dialog.open) render(now); } catch (e) { /* the next click reports it */ }
        }, 3000);
      }
      const row = el('div', 'telegram-row');
      if (state.on) row.append(button(state.linked ? 'LINK ANOTHER ACCOUNT INSTEAD' : 'NEW LINK', () => change('/link', {})));
      row.append(button('REMOVE BOT', () => change('/forget', {})));
      parts.push(row);
      if (state.problem) parts.push(...tokenForm().slice(1));
    }
    const alerts = el('section', 'connector');
    alerts.append(el('h3', '', 'Security alerts'),
      el('p', '', 'Sent to this window, Windows, your iPhone app and Telegram.'), el('p', 'connector-note', state.security),
      button('SEND TEST ALERT', async () => { await change('/test', {}); }));
    parts.push(alerts, el('p', 'connector-note', 'Telegram can read bot chats. Don\'t send passwords there.'));
    body.replaceChildren(...parts);
  }

  dialog.addEventListener('close', () => clearTimeout(timer));
  document.getElementById('telegramBtn').addEventListener('click', () => {
    body.replaceChildren(el('p', '', 'Loading...'));
    dialog.showModal();
    change('');
  });
})();
