/* Extras for the phone. Loaded after script.js, and only on a signed-in phone. */

/* ---------------- Status words that fit a phone ---------------- */
const pcStatus = setStatus;
window.setStatus = (state, label) => {
  pcStatus(state, /hey jarvis/i.test(label) ? 'ready' : label);
};
setStatus('', 'connecting...');

/* ---------------- Connection ---------------- */
// Signed out from the PC, or phone access turned off: go to the page that explains it.
async function leaveIfSignedOut() {
  try {
    const res = await fetch('/attachments');
    if (res.status === 403) location.replace('/');
  } catch (e) { /* no connection; socket.io keeps trying */ }
}
socket.on('disconnect', (reason) => {
  setStatus('', 'not connected to your pc');
  if (reason === 'io server disconnect') leaveIfSignedOut();   // socket.io doesn't retry after this
});
socket.on('connect_error', () => {
  setStatus('', "can't reach your pc");
  leaveIfSignedOut();
});
document.addEventListener('visibilitychange', () => {
  const open = document.visibilityState === 'visible';
  if (!open) { stopRecording(false); stopSpeaking(); }
  if (socket.connected) socket.emit(open ? 'window_ready' : 'phone_open', open ? undefined : false);
  else if (open) socket.connect();
});

/* ---------------- Catch up on what was said while iOS had the app paused ---------------- */
socket.on('history', ({ items }) => {
  if (!items.length) return;
  closeApproval('');    // it is sent again right after this, if it is still waiting
  conversation.querySelectorAll(':scope > :not(#emptyState)').forEach((el) => el.remove());
  items.forEach(({ event, data, at }) => {
    if (event === 'file_ready') { addFileCard(data); return; }
    if (event === 'link_card') { addLinkCard(data); return; }
    const icon = { reminder_alert: '⏰ ', security_alert: '🛡️ ' }[event] || '';
    const text = icon + data.text;
    const who = event === 'user_transcribed' ? 'user' : 'wolfex';
    addMessage(who, text);
    const time = new Date(at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    conversation.lastElementChild.textContent = `${who === 'user' ? 'you' : 'wolfex'} · ${time}`;
  });
});

/* ---------------- Files: save or share on the phone instead of opening on the PC ---------------- */
const pcFileCard = addFileCard;
window.addFileCard = (card) => {
  pcFileCard(card);
  const actions = conversation.lastElementChild.querySelector('.fc-actions');
  const share = document.createElement('button');
  share.textContent = 'SAVE OR SHARE';
  let file = null;
  share.addEventListener('click', async () => {
    try {
      if (!file) {
        share.disabled = true;
        const res = await fetch('/media/outputs/' + encodeURIComponent(card.name));
        if (!res.ok) throw new Error('not found');
        const blob = await res.blob();
        file = new File([blob], card.name, { type: blob.type });
      }
    } catch (e) { toast("Couldn't get that file from your PC.", true); return; } finally { share.disabled = false; }
    if (!navigator.canShare || !navigator.canShare({ files: [file] })) {
      toast("This phone can't share that kind of file.", true);
      return;
    }
    try { await navigator.share({ files: [file] }); } catch (e) {
      if (e.name === 'NotAllowedError') toast('Ready. Tap SAVE OR SHARE once more.');
    }
  });
  actions.replaceChildren(share);
};

/* ---------------- iPhone photos (HEIC) become JPEG, which Wolfex can read and edit ---------------- */
async function asJpeg(entry) {
  if (!/\.(heic|heif)$/i.test(entry.path) && !/^image\/hei[cf]/.test(entry.file.type)) return entry;
  const url = URL.createObjectURL(entry.file);
  try {
    const photo = new Image();
    photo.src = url;
    await photo.decode();
    const canvas = document.createElement('canvas');
    canvas.width = photo.naturalWidth;
    canvas.height = photo.naturalHeight;
    canvas.getContext('2d').drawImage(photo, 0, 0);
    const blob = await new Promise((done) => { canvas.toBlob(done, 'image/jpeg', 0.92); });
    if (!blob) return entry;
    const name = entry.path.replace(/\.(heic|heif)$/i, '') + '.jpg';
    return { file: new File([blob], name, { type: 'image/jpeg' }), path: name };
  } catch (e) {
    return entry;    // send it unchanged
  } finally { URL.revokeObjectURL(url); }
}
const pcUpload = uploadEntries;
window.uploadEntries = async (entries) => {
  const ready = [];
  for (const entry of entries) ready.push(await asJpeg(entry));    // one at a time to spare memory
  return pcUpload(ready);
};

/* ---------------- Keep the message box above the keyboard ---------------- */
function fitScreen() {
  document.documentElement.style.setProperty('--screen-h', visualViewport.height + 'px');
  window.scrollTo(0, 0);
  conversation.scrollTop = conversation.scrollHeight;
}
if (window.visualViewport) { visualViewport.addEventListener('resize', fitScreen); fitScreen(); }

/* ---------------- Reading replies aloud (only after you spoke) ---------------- */
function stopSpeaking() { if (window.speechSynthesis) speechSynthesis.cancel(); }
socket.on('phone_speech', ({ text }) => {
  if (!window.speechSynthesis || document.visibilityState !== 'visible') return;
  stopSpeaking();
  speechSynthesis.speak(new SpeechSynthesisUtterance(text));
});

/* ---------------- Tap to talk ---------------- */
const VOICE_RATE = 16000;
const MAX_SECONDS = 45;
const micBtn = document.getElementById('micBtn');
let recorder = null;
let keepRecording = false;
let startingMic = false;
let stopTimer = null;

function stopRecording(keep) {
  keepRecording = keep;
  clearTimeout(stopTimer);
  if (recorder && recorder.state !== 'inactive') recorder.stop();
}

micBtn.addEventListener('click', async () => {
  if (recorder) { stopRecording(true); return; }
  if (startingMic) return;
  if (!socket.connected) { toast("Not connected to your PC yet.", true); return; }
  stopSpeaking();
  // iOS only lets the page speak later if it first speaks during a tap.
  if (window.speechSynthesis) speechSynthesis.speak(new SpeechSynthesisUtterance(''));
  startingMic = true;
  let mic;
  try {
    mic = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true } });
    if (document.visibilityState !== 'visible') { mic.getTracks().forEach((t) => t.stop()); return; }
    const pieces = [];
    recorder = new MediaRecorder(mic);
    recorder.ondataavailable = (e) => { if (e.data.size) pieces.push(e.data); };
    recorder.onstop = () => {
      mic.getTracks().forEach((t) => t.stop());
      const sound = new Blob(pieces, { type: recorder.mimeType });
      recorder = null;
      micBtn.classList.remove('on');
      micBtn.setAttribute('aria-label', 'Tap to talk');
      if (keepRecording) sendVoice(sound); else setStatus('', 'ready');
    };
    recorder.start();
    stopTimer = setTimeout(() => stopRecording(true), MAX_SECONDS * 1000);
    micBtn.classList.add('on');
    micBtn.setAttribute('aria-label', 'Stop and send');
    setStatus('listening', 'listening... tap the mic to send');
  } catch (e) {
    if (mic) mic.getTracks().forEach((t) => t.stop());
    recorder = null;
    toast(e.name === 'NotAllowedError'
      ? 'Microphone is blocked. Allow it for this site in iPhone Settings.'
      : "I couldn't start the microphone.", true);
  } finally { startingMic = false; }
});

/* Converts the recording here, so the PC needs nothing extra to read iPhone audio. */
async function toPcm(blob) {
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  let sound;
  try { sound = await ctx.decodeAudioData(await blob.arrayBuffer()); } finally { ctx.close(); }
  const offline = new OfflineAudioContext(1, Math.max(1, Math.ceil(sound.duration * VOICE_RATE)), VOICE_RATE);
  const source = offline.createBufferSource();
  source.buffer = sound;
  source.connect(offline.destination);
  source.start();
  const samples = (await offline.startRendering()).getChannelData(0);
  const pcm = new DataView(new ArrayBuffer(samples.length * 2));
  samples.forEach((s, i) => pcm.setInt16(i * 2, Math.max(-1, Math.min(1, s)) * 32767, true));
  return pcm.buffer;
}

async function sendVoice(blob) {
  setStatus('thinking', 'understanding...');
  try {
    const res = await fetch('/phone/voice', {
      method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: await toPcm(blob),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error);
    if (!data.text) { toast("I didn't catch that. Try again."); setStatus('', 'ready'); return; }
    if (!socket.connected) { messageInput.value = data.text; toast('Not connected to your PC. Your words are in the box.', true); return; }
    addMessage('user', data.text);
    socket.emit('user_message', { text: data.text, voice: true });
    setStatus('thinking', 'processing...');
  } catch (e) {
    setStatus('', 'ready');
    toast('Voice failed: ' + (e.message || 'unknown problem'), true);
  }
}

/* ---------------- Notifications ---------------- */
const bellBtn = document.getElementById('bellBtn');
const bytes = (b64) => Uint8Array.from(atob(b64.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0));

function showBell(on) {
  bellBtn.classList.toggle('on', on);
  bellBtn.setAttribute('aria-pressed', String(on));
}

(async () => {
  if (!('serviceWorker' in navigator)) return;
  await navigator.serviceWorker.register('/sw.js');
  const worker = await navigator.serviceWorker.ready;
  if (!worker.pushManager) return;    // plain Safari tab: only the Home Screen app can notify
  bellBtn.hidden = false;
  const saveOnPc = async (sub) => {
    const res = await fetch('/phone/notifications', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(sub),
    });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error);
  };
  showBell(!!(await worker.pushManager.getSubscription()));

  bellBtn.addEventListener('click', async () => {
    bellBtn.disabled = true;
    try {
      const current = await worker.pushManager.getSubscription();
      if (current) {
        await fetch('/phone/notifications', { method: 'DELETE' });
        await current.unsubscribe();
        showBell(false);
        toast('Notifications are off.');
        return;
      }
      if (await Notification.requestPermission() !== 'granted') {
        toast('Notifications are blocked. Allow them for Wolfex in iPhone Settings.', true);
        return;
      }
      const res = await fetch('/phone/notifications');
      const data = await res.json();
      if (!res.ok) throw new Error(data.error);
      const sub = await worker.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes(data.key) });
      try { await saveOnPc(sub); } catch (e) { await sub.unsubscribe(); throw e; }
      showBell(true);
      toast('Notifications are on.');
    } catch (e) {
      toast(e.message || "Couldn't change notifications.", true);
    } finally { bellBtn.disabled = false; }
  });
})().catch((e) => console.warn('Notifications unavailable:', e));
