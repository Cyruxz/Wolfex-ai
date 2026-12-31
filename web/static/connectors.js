/* Connectors: the panel that turns services on and off, and the link cards they show.
   Everything from the server is set with textContent, because it can hold outside text. */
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
    if (/^https:\/\//i.test(url)) node.href = url;
    node.target = '_blank';
    node.rel = 'noopener noreferrer';
    return node;
  };

  /* ---------------- Link cards ---------------- */
  window.addLinkCard = (link) => {
    const card = el('div', 'file-card');
    card.append(el('div', 'fc-name', link.title));
    card.append(el('div', 'fc-meta', [link.note, link.site].filter(Boolean).join(' · ')));
    const actions = el('div', 'fc-actions');
    actions.append(webLink('OPEN', link.url));
    card.append(actions);
    conversation.append(card);
    conversation.scrollTop = conversation.scrollHeight;
  };
  socket.on('link_card', window.addLinkCard);

  /* ---------------- Panel, only on the PC ---------------- */
  const openButton = document.getElementById('connectorsBtn');
  if (!openButton) return;
  const dialog = el('dialog', 'connectors');
  dialog.setAttribute('aria-labelledby', 'connectorsTitle');
  const heading = el('h2', '', 'Connectors');
  heading.id = 'connectorsTitle';
  const list = el('div', 'connector-list');
  const top = el('div', 'connector-top');
  top.append(heading, button('CLOSE', () => dialog.close()));
  dialog.append(top, list);
  document.body.append(dialog);

  async function call(path, body) {
    const options = body === undefined ? {} : {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    };
    const response = await fetch('/connectors' + path, options);
    let data = {};
    try { data = await response.json(); } catch (e) { /* an error page, reported below */ }
    if (!response.ok) throw new Error(data.error || 'Something went wrong.');
    return data;
  }

  function signInForm(connector, message, change) {
    const form = el('form', 'connector-form');
    const input = el('input');
    input.type = 'password';
    input.autocomplete = 'off';
    input.placeholder = connector.sign_in.label;
    input.setAttribute('aria-label', connector.sign_in.label);
    const submit = el('button', '', 'SIGN IN');
    form.append(el('p', '', connector.sign_in.help), webLink('CREATE ONE', connector.sign_in.url), input, submit);
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const secret = input.value;
      submit.disabled = true;
      message.textContent = 'Checking...';
      await change('sign-in', { secret });
      submit.disabled = false;
    });
    return form;
  }

  function row(connector) {
    const box = el('section', 'connector');
    const message = el('p', 'connector-message');
    message.setAttribute('role', 'status');
    const change = async (what, body) => {
      try {
        render(await call(`/${connector.id}/${what}`, body));
      } catch (error) {
        message.textContent = error.message;
      }
    };

    const line = el('div', 'connector-top');
    const toggle = button(connector.on ? 'ON' : 'OFF', () => change('switch', { on: !connector.on }));
    toggle.className = 'connector-switch';
    toggle.setAttribute('role', 'switch');
    toggle.setAttribute('aria-checked', String(connector.on));
    toggle.setAttribute('aria-label', connector.name);
    line.append(el('h3', '', connector.name), toggle);
    box.append(line, el('p', '', connector.description));
    if (connector.asks_first.length) {
      box.append(el('p', 'connector-note', `Always asks you first: ${connector.asks_first.join(', ')}.`));
    }
    if (connector.sign_in) {
      if (connector.sign_in.account) {
        const signedIn = el('div', 'connector-top');
        signedIn.append(el('p', '', `Signed in as ${connector.sign_in.account}`),
          button('SIGN OUT', () => change('sign-out', {})));
        box.append(signedIn);
      } else {
        box.append(signInForm(connector, message, change));
      }
    }
    box.append(message);
    return box;
  }

  function render(data) {
    list.replaceChildren(...data.connectors.map(row),
      ...data.problems.map((text) => el('p', 'connector-message', `Couldn't load ${text}`)));
  }

  openButton.addEventListener('click', async () => {
    list.replaceChildren(el('p', '', 'Loading...'));
    dialog.showModal();
    try {
      render(await call(''));
    } catch (error) {
      list.replaceChildren(el('p', 'connector-message', error.message));
    }
  });
})();
