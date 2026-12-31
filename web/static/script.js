const socket = io();

const conversation = document.getElementById('conversation');
const emptyState = document.getElementById('emptyState');
const messageInput = document.getElementById('messageInput');
const sendBtn = document.getElementById('sendBtn');
const ring = document.getElementById('presenceRing');
const statusLabel = document.getElementById('statusLabel');
const brainBadge = document.getElementById('brainBadge');
const memBadge = document.getElementById('memBadge');

function renderMessageContent(container, text) {
  // Splits text on markdown code fences (```lang\ncode```) and renders each
  // part appropriately: plain text as paragraphs, code as a formatted,
  // syntax-highlighted panel with a copy button.
  const codeFenceRegex = /```(\w*)\n?([\s\S]*?)```/g;
  let lastIndex = 0;
  let match;
  let hasContent = false;

  while ((match = codeFenceRegex.exec(text)) !== null) {
    const before = text.slice(lastIndex, match.index).trim();
    if (before) {
      appendTextBlock(container, before);
      hasContent = true;
    }

    const language = match[1] || 'plaintext';
    const code = match[2].replace(/\n$/, '');
    appendCodeBlock(container, language, code);
    hasContent = true;

    lastIndex = codeFenceRegex.lastIndex;
  }

  const remaining = text.slice(lastIndex).trim();
  if (remaining) {
    appendTextBlock(container, remaining);
    hasContent = true;
  }

  if (!hasContent) {
    appendTextBlock(container, text);
  }
}

function appendTextBlock(container, text) {
  const p = document.createElement('div');
  p.className = 'text-block';
  p.textContent = text;
  container.appendChild(p);
}

function appendCodeBlock(container, language, code) {
  const wrapper = document.createElement('div');
  wrapper.className = 'code-block';

  const header = document.createElement('div');
  header.className = 'code-header';

  const langLabel = document.createElement('span');
  langLabel.className = 'code-lang';
  langLabel.textContent = language.toUpperCase();

  const copyBtn = document.createElement('button');
  copyBtn.className = 'code-copy-btn';
  copyBtn.textContent = 'COPY';
  copyBtn.addEventListener('click', () => {
    navigator.clipboard.writeText(code).then(() => {
      copyBtn.textContent = 'COPIED';
      setTimeout(() => { copyBtn.textContent = 'COPY'; }, 1500);
    });
  });

  header.appendChild(langLabel);
  header.appendChild(copyBtn);

  const pre = document.createElement('pre');
  const codeEl = document.createElement('code');
  codeEl.className = `language-${language}`;
  codeEl.textContent = code;
  pre.appendChild(codeEl);

  wrapper.appendChild(header);
  wrapper.appendChild(pre);
  container.appendChild(wrapper);

  if (window.hljs) {
    hljs.highlightElement(codeEl);
  }
}

function addMessage(sender, text) {
  if (emptyState) emptyState.style.display = 'none';

  const msg = document.createElement('div');
  msg.className = `msg ${sender}`;

  const bubble = document.createElement('div');
  bubble.className = 'bubble';
  renderMessageContent(bubble, text);

  const meta = document.createElement('div');
  meta.className = 'msg-meta';
  const time = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  meta.textContent = sender === 'user' ? `you · ${time}` : `wolfex · ${time}`;

  msg.appendChild(bubble);
  conversation.appendChild(msg);
  conversation.appendChild(meta);
  conversation.scrollTop = conversation.scrollHeight;
}

function setStatus(state, label) {
  ring.className = 'reticle ' + state;   // '', 'listening', 'thinking', 'speaking'
  statusLabel.textContent = label.toUpperCase();
}

function sendMessage() {
  const text = messageInput.value.trim();
  if (!text) return;
  if (!socket.connected) { toast('Not connected to Wolfex. Try again in a moment.', true); return; }
  addMessage('user', text);
  socket.emit('user_message', { text });
  messageInput.value = '';
  setStatus('thinking', 'processing...');
}

sendBtn.addEventListener('click', sendMessage);
messageInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.isComposing) sendMessage();
});

socket.on('connect', () => {
  setStatus('', 'standby :: awaiting "hey jarvis"');
});

socket.on('status_update', (data) => {
  setStatus(data.state === 'idle' ? '' : data.state, data.label);
});

socket.on('user_transcribed', (data) => {
  addMessage('user', data.text);
});

socket.on('wolfex_reply', (data) => {
  addMessage('wolfex', data.text);
  setStatus('', 'standby :: awaiting "hey jarvis"');
});

// Tells Wolfex this window can now show reminders, including any missed while it was closed.
socket.on('connect', () => socket.emit('window_ready'));
socket.on('reminder_alert', (data) => {
  addMessage('wolfex', '⏰ ' + data.text);
});

socket.on('security_alert', (data) => {
  addMessage('wolfex', '🛡️ ' + data.text);
});

socket.on('system_info', (data) => {
  if (data.brain_mode) brainBadge.innerHTML = `<i class="dot"></i>BRAIN: ${data.brain_mode.toUpperCase()}`;
  if (data.memory_count !== undefined) memBadge.innerHTML = `<i class="dot"></i>MEM: ${data.memory_count}`;
});


/* ======================= Attachments ======================= */
const attachBtn = document.getElementById('attachBtn');
const attachMenu = document.getElementById('attachMenu');
const attachTray = document.getElementById('attachTray');
const pickers = {
  files: document.getElementById('filePicker'),
  folder: document.getElementById('folderPicker'),
  images: document.getElementById('imagePicker'),
};
const toastEl = document.getElementById('toast');
const dropOverlay = document.getElementById('dropOverlay');

const JUNK_DIRS = new Set(['node_modules', '.git', '__pycache__', '.venv', 'venv', 'env', 'dist', 'build', '.idea', '.vscode', '.next', '.cache']);
const JUNK_EXT = /\.(pyc|pyo|dll|exe|so|dylib|class|o|bin|zip|7z|rar|iso|msi|lock)$/i;
const MAX_FILES = 300;

let toastTimer = null;
function toast(msg, isError) {
  toastEl.textContent = msg;               // textContent only: filenames are untrusted
  toastEl.className = 'toast' + (isError ? ' error' : '');
  toastEl.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toastEl.hidden = true; }, 3500);
}

function isJunk(relPath) {
  const parts = relPath.split('/');
  if (parts.slice(0, -1).some(p => JUNK_DIRS.has(p))) return true;
  return JUNK_EXT.test(parts[parts.length - 1]);
}

function closeMenu() {
  attachMenu.hidden = true;
  attachBtn.setAttribute('aria-expanded', 'false');
}
attachBtn.addEventListener('click', (e) => {
  e.stopPropagation();
  const open = attachMenu.hidden;
  attachMenu.hidden = !open;
  attachBtn.setAttribute('aria-expanded', String(open));
});
document.addEventListener('click', (e) => {
  if (!attachMenu.contains(e.target) && e.target !== attachBtn) closeMenu();
});
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeMenu(); });

attachMenu.querySelectorAll('[data-pick]').forEach(btn => {
  btn.addEventListener('click', () => {
    closeMenu();
    const picker = pickers[btn.dataset.pick];
    picker.value = '';    // so the same file can be picked again
    picker.click();
  });
});
Object.values(pickers).forEach(input => {
  input.addEventListener('change', () => {
    if (!input.files.length) return;
    // The picker is not emptied here, because its files are still being read.
    uploadEntries(Array.from(input.files).map(f => ({ file: f, path: f.webkitRelativePath || f.name })));
  });
});

async function uploadEntries(entries) {
  const kept = entries.filter(en => !isJunk(en.path));
  const dropped = entries.length - kept.length;
  if (!kept.length) { toast('Nothing to attach (junk files skipped).', true); return; }
  const limited = kept.slice(0, MAX_FILES);
  const form = new FormData();
  const paths = [];
  limited.forEach(en => { form.append('files', en.file, en.file.name); paths.push(en.path); });
  form.append('paths', JSON.stringify(paths));
  toast(`Uploading ${limited.length} file(s)...`);
  try {
    const res = await fetch('/attachments/upload', { method: 'POST', body: form });
    if (res.status === 403) { toast('Attachments only work on the PC running Wolfex.', true); return; }
    if (res.status === 413) { toast('That is too big (limit 250 MB per upload).', true); return; }
    const data = await res.json();
    if (!res.ok) { toast(data.error || 'Upload failed.', true); return; }
    const n = data.added.length;
    const skipped = data.skipped.length + dropped + (kept.length - limited.length);
    toast(`Attached ${n} file(s)` + (skipped ? ` · ${skipped} skipped` : ''));
    refreshAttachments();
  } catch (err) {
    toast('Upload failed: ' + err.message, true);
  }
}

function renderTray(list) {
  attachTray.textContent = '';
  attachTray.hidden = list.length === 0;
  const MAX_CHIPS = 12;
  list.slice(0, MAX_CHIPS).forEach(a => {
    const chip = document.createElement('span');
    chip.className = 'chip';
    const name = document.createElement('span');
    name.className = 'chip-name';
    name.textContent = a.name;
    name.title = a.name;
    const x = document.createElement('button');
    x.textContent = '×';
    x.setAttribute('aria-label', 'Remove ' + a.name);
    x.addEventListener('click', async () => {
      await fetch('/attachments/remove', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: a.id }) });
      refreshAttachments();
    });
    chip.append(name, x);
    attachTray.appendChild(chip);
  });
  if (list.length > MAX_CHIPS) {
    const more = document.createElement('span');
    more.className = 'chip';
    more.textContent = `+${list.length - MAX_CHIPS} more`;
    attachTray.appendChild(more);
  }
  if (list.length > 1) {
    const clr = document.createElement('button');
    clr.className = 'chip clear-all';
    clr.textContent = 'CLEAR ALL';
    clr.addEventListener('click', async () => {
      await fetch('/attachments/clear', { method: 'POST' });
      refreshAttachments();
    });
    attachTray.appendChild(clr);
  }
}

async function refreshAttachments() {
  try {
    const res = await fetch('/attachments');
    if (res.status === 403) {
      attachBtn.disabled = true;
      attachBtn.title = 'Attachments only work on the PC running Wolfex';
      return;
    }
    renderTray((await res.json()).attachments || []);
  } catch (e) { /* offline - ignore */ }
}

/* Drag & drop (files and whole folders) */
async function walkEntry(entry, prefix, out) {
  if (out.length >= MAX_FILES) return;
  if (entry.isFile) {
    const file = await new Promise((ok, no) => entry.file(ok, no));
    out.push({ file, path: prefix + entry.name });
  } else if (entry.isDirectory) {
    if (JUNK_DIRS.has(entry.name)) return;
    const reader = entry.createReader();
    let batch;
    do {
      batch = await new Promise((ok, no) => reader.readEntries(ok, no));
      for (const child of batch) await walkEntry(child, prefix + entry.name + '/', out);
    } while (batch.length && out.length < MAX_FILES);
  }
}
let dragDepth = 0;
window.addEventListener('dragenter', (e) => {
  if (!e.dataTransfer || !Array.from(e.dataTransfer.types || []).includes('Files')) return;
  e.preventDefault(); dragDepth++; dropOverlay.hidden = false;
});
window.addEventListener('dragover', (e) => { e.preventDefault(); });
window.addEventListener('dragleave', () => { dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) dropOverlay.hidden = true; });
window.addEventListener('drop', async (e) => {
  e.preventDefault(); dragDepth = 0; dropOverlay.hidden = true;
  const items = Array.from((e.dataTransfer && e.dataTransfer.items) || []);
  const out = [];
  try {
    if (items.length && items[0].webkitGetAsEntry) {
      const entries = items.map(i => i.webkitGetAsEntry()).filter(Boolean);
      for (const en of entries) await walkEntry(en, '', out);
    } else {
      Array.from(e.dataTransfer.files).forEach(f => out.push({ file: f, path: f.name }));
    }
  } catch (err) { toast('Could not read the dropped items.', true); return; }
  uploadEntries(out);
});

/* Paste an image straight into the box */
document.addEventListener('paste', (e) => {
  const imgs = Array.from((e.clipboardData && e.clipboardData.files) || []).filter(f => f.type.startsWith('image/'));
  if (!imgs.length) return;
  uploadEntries(imgs.map((f, i) => ({ file: f, path: `pasted-${Date.now()}-${i}.${(f.type.split('/')[1] || 'png').replace('jpeg', 'jpg')}` })));
});

/* File cards (created / edited files) */
function fmtSize(n) {
  if (!n && n !== 0) return '';
  return n < 1048576 ? Math.max(1, Math.round(n / 1024)) + ' KB' : (n / 1048576).toFixed(1) + ' MB';
}
async function postJSON(url, body) {
  const res = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  if (!res.ok) { let m = 'Failed'; try { m = (await res.json()).error || m; } catch (e) {} toast(m, true); }
}
function addFileCard(card) {
  const wrap = document.createElement('div');
  wrap.className = 'file-card';
  const name = document.createElement('div');
  name.className = 'fc-name';
  name.textContent = card.name;
  const meta = document.createElement('div');
  meta.className = 'fc-meta';
  meta.textContent = `${(card.ext || '').replace('.', '').toUpperCase()} · ${fmtSize(card.size)}`;
  const actions = document.createElement('div');
  actions.className = 'fc-actions';
  const open = document.createElement('button');
  open.textContent = 'OPEN';
  open.addEventListener('click', () => postJSON('/files/open', { area: 'outputs', name: card.name }));
  const show = document.createElement('button');
  show.textContent = 'SHOW IN FOLDER';
  show.addEventListener('click', () => postJSON('/files/reveal', { area: 'outputs', name: card.name }));
  const dl = document.createElement('a');
  dl.textContent = 'DOWNLOAD';
  dl.href = '/media/outputs/' + encodeURIComponent(card.name) + '?download=1';
  dl.setAttribute('download', card.name);
  actions.append(open, show, dl);
  wrap.append(name, meta, actions);
  conversation.appendChild(wrap);
  conversation.scrollTop = conversation.scrollHeight;
}

socket.on('file_ready', (card) => { if (emptyState) emptyState.style.display = 'none'; addFileCard(card); });
socket.on('attachments_updated', (data) => renderTray(data.attachments || []));
socket.on('connect', refreshAttachments);
refreshAttachments();

/* ======================= Approvals ======================= */
let approvalCard = null;   // { id, close }

function closeApproval(label) {
  if (!approvalCard) return;
  approvalCard.close(label);
  approvalCard = null;
}

function showApproval(approval) {
  const wrap = document.createElement('div');
  wrap.className = 'file-card approval-card';
  const title = document.createElement('div');
  title.className = 'fc-name';
  title.textContent = 'Approve this?';
  const list = document.createElement('ol');
  approval.steps.forEach(step => {
    const li = document.createElement('li');
    li.textContent = step;                 // textContent only: steps can contain model text
    list.appendChild(li);
  });
  const actions = document.createElement('div');
  actions.className = 'fc-actions';
  const answer = (approved) => {
    if (!socket.connected) { toast('Not connected to Wolfex. Try again in a moment.', true); return; }
    closeApproval(approved ? 'Approved' : 'Cancelled');
    setStatus('thinking', 'processing...');
    socket.emit('approval_answer', { id: approval.id, approved });
  };
  const yes = document.createElement('button');
  yes.textContent = 'APPROVE';
  yes.addEventListener('click', () => answer(true));
  const no = document.createElement('button');
  no.textContent = 'CANCEL';
  no.addEventListener('click', () => answer(false));
  actions.append(yes, no);
  wrap.append(title, list, actions);
  conversation.appendChild(wrap);
  conversation.scrollTop = conversation.scrollHeight;

  const timer = setTimeout(() => closeApproval('Expired'), approval.seconds * 1000);
  approvalCard = {
    id: approval.id,
    close: (label) => { clearTimeout(timer); title.textContent = label; actions.remove(); },
  };
}

socket.on('approval_state', ({ approval }) => {
  if (approvalCard && approval && approvalCard.id === approval.id) return;
  closeApproval('No longer waiting');
  if (approval) showApproval(approval);
});
