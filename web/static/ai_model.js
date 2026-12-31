/* The AI MODEL panel, only on the PC: choose Claude, Gemini or the local model. */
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
    if (onClick) node.addEventListener('click', onClick);
    return node;
  };

  const dialog = el('dialog', 'connectors');
  dialog.setAttribute('aria-labelledby', 'modelTitle');
  const heading = el('h2', '', 'AI model');
  heading.id = 'modelTitle';
  const list = el('div');
  const top = el('div', 'connector-top');
  top.append(heading, button('CLOSE', () => dialog.close()));
  dialog.append(top, list);
  document.body.append(dialog);

  async function call(path, body) {
    const options = body === undefined ? {} : {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    };
    const response = await fetch('/brain' + path, options);
    let data = {};
    try { data = await response.json(); } catch (e) { /* an error page, reported below */ }
    if (!response.ok) throw new Error(data.error || 'Something went wrong.');
    return data;
  }

  function row(option, state) {
    const used = option.id === state.provider;
    const form = el('form', 'connector');
    const message = el('p', 'connector-message');
    message.setAttribute('role', 'status');
    const line = el('div', 'connector-top');
    line.append(el('h3', '', option.name));
    if (used) line.append(el('span', 'model-used', 'IN USE'));
    form.append(line, el('p', '', option.description));

    if (option.models) {
      const choices = el('div', 'model-options');
      choices.setAttribute('role', 'radiogroup');
      choices.setAttribute('aria-label', `${option.name} model`);
      option.models.forEach((model) => {
        const label = el('label');
        const radio = el('input');
        radio.type = 'radio';
        radio.name = 'model';
        radio.value = model.id;
        radio.checked = model.id === state.claude_model;
        const text = el('div', '', model.name + ' ');
        text.append(el('span', '', model.note));
        label.append(radio, text);
        choices.append(label);
      });
      form.append(choices);
    }

    const controls = el('div', 'connector-form');
    let input;
    if (option.key_label && !option.key) {
      input = el('input');
      input.type = 'password';
      input.autocomplete = 'off';
      input.placeholder = option.key_label;
      input.setAttribute('aria-label', option.key_label);
      const link = el('a', '', 'GET A KEY');
      link.href = option.key_url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      controls.append(link, input);
    }
    const submit = el('button', '', used && option.models ? 'SAVE' : `USE ${option.name.toUpperCase()}`);
    if (!used || option.models) controls.append(submit);
    if (option.key === 'saved') {
      controls.append(button('REMOVE KEY', () => change('/forget-key', { provider: option.id })));
    }
    form.append(controls, message);

    async function change(path, body) {
      submit.disabled = true;
      message.textContent = 'Checking...';
      try {
        render(await call(path, body));
      } catch (error) {
        message.textContent = error.message;
        submit.disabled = false;
      }
    }
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      if (input && !input.value.trim()) { message.textContent = 'Paste your key first.'; return; }
      const picked = form.querySelector('input[name=model]:checked');
      change('/choose', { provider: option.id, model: picked && picked.value, key: input && input.value });
    });
    return form;
  }

  function render(state) {
    list.replaceChildren(...state.options.map((option) => row(option, state)));
  }

  document.getElementById('modelBtn').addEventListener('click', async () => {
    list.replaceChildren(el('p', '', 'Loading...'));
    dialog.showModal();
    try {
      render(await call(''));
    } catch (error) {
      list.replaceChildren(el('p', 'connector-message', error.message));
    }
  });
})();
