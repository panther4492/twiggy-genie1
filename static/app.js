let authToken = localStorage.getItem('twiggy_token') || '';
let sessionId = 'web_' + Math.random().toString(36).slice(2, 10);
let voiceOutEnabled = false;
let activeOrderSource = null;

const LIFECYCLE = ['PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED'];

async function api(path, opts = {}) {
  const headers = { 'Content-Type': 'application/json', ...(opts.headers || {}) };
  if (authToken) headers['Authorization'] = 'Bearer ' + authToken;
  const res = await fetch(path, { ...opts, headers });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || 'Request failed');
  }
  return res.json();
}

async function ensureAuth() {
  if (!authToken) {
    const data = await api('/api/auth/demo', { method: 'POST' });
    authToken = data.token;
    localStorage.setItem('twiggy_token', authToken);
  }
  try {
    await loadProfile();
  } catch {
    const data = await api('/api/auth/demo', { method: 'POST' });
    authToken = data.token;
    localStorage.setItem('twiggy_token', authToken);
    await loadProfile();
  }
}

async function loadProfile() {
  const p = await api('/api/profile');
  document.getElementById('profCity').value = p.city;
  document.getElementById('profDiet').value = p.diet;
  document.getElementById('profAllergens').value = (p.allergens || []).join(', ');
  document.getElementById('profBudget').value = p.budget;
  document.getElementById('profAddress').value = p.address;
  document.getElementById('profileSummary').textContent =
    `${p.city} • ${p.diet.toUpperCase()} • Allergens: ${(p.allergens || []).join(', ') || 'none'} • Budget: ₹${p.budget}`;

  const ctx = await api('/api/context');
  document.getElementById('weatherContext').textContent = ctx.context;
  await refreshCart();
}

async function refreshCart() {
  const cart = await api('/api/cart');
  renderCart(cart);
}

function renderCart(cart) {
  const el = document.getElementById('cartContainer');
  if (!cart.items || cart.items.length === 0) {
    el.innerHTML = '<span style="color:var(--muted);">Cart is empty</span>';
    return;
  }
  let html = `<div style="font-weight:600;margin-bottom:6px;color:var(--text);">${cart.restaurant_name} (ETA ${cart.eta_minutes}m)</div>`;
  for (const item of cart.items) {
    html += `
      <div class="cart-item">
        <div>
          <div>${item.dish_name}</div>
          <div style="font-size:0.74rem;color:var(--muted);">₹${item.unit_price} × ${item.quantity}</div>
        </div>
        <div style="font-weight:600;">₹${item.line_total}</div>
      </div>`;
  }
  html += `<div style="display:flex;justify-content:space-between;margin-top:10px;font-weight:700;color:var(--text);">
    <span>Total</span><span>₹${cart.total_amount}</span>
  </div>`;
  el.innerHTML = html;
}

function formatMarkdown(text) {
  const escaped = text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
  return escaped
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/`([^`]+)`/g, '<code style="background:rgba(255,255,255,0.08);padding:1px 5px;border-radius:4px;">$1</code>')
    .replace(/\n/g, '<br>');
}

function appendMessage(role, text = '', traces = []) {
  const box = document.getElementById('messages');
  const div = document.createElement('div');
  div.className = 'msg ' + role;

  if (traces.length) {
    const trWrap = document.createElement('div');
    trWrap.className = 'tool-traces';
    for (const tr of traces) {
      const pill = document.createElement('span');
      pill.className = `tool-pill ${tr.status}`;
      pill.textContent = `🔧 ${tr.tool} (${tr.duration_ms}ms) — ${tr.summary}`;
      pill.title = JSON.stringify(tr.args);
      trWrap.appendChild(pill);
    }
    div.appendChild(trWrap);
  }

  const body = document.createElement('div');
  body.className = 'msg-body';
  body.innerHTML = formatMarkdown(text);
  div.appendChild(body);
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
  return { div, body };
}

function speak(text) {
  if (!voiceOutEnabled || !('speechSynthesis' in window)) return;
  window.speechSynthesis.cancel();
  const clean = text.replace(/[*_`#⚠️🚫✅📦]/g, '');
  const utter = new SpeechSynthesisUtterance(clean);
  utter.lang = 'en-IN';
  window.speechSynthesis.speak(utter);
}

function startOrderTracking(order) {
  const card = document.getElementById('orderCard');
  card.style.display = 'block';
  document.getElementById('orderIdBadge').textContent = order.order_id;
  updateOrderUI(order.status, order.eta_minutes);

  if (activeOrderSource) activeOrderSource.close();
  activeOrderSource = new EventSource(`/api/orders/${order.order_id}/events?token=${encodeURIComponent(authToken)}`);
  activeOrderSource.onmessage = (ev) => {
    const data = JSON.parse(ev.data);
    updateOrderUI(data.status, data.eta_minutes);
    if (data.status === 'DELIVERED' || data.status === 'CANCELLED') {
      activeOrderSource.close();
    }
  };
}

function updateOrderUI(status, eta) {
  document.getElementById('orderStatusText').textContent = `Status: ${status} • ETA: ${eta} mins`;
  const stepsEl = document.getElementById('orderSteps');
  const idx = LIFECYCLE.indexOf(status);
  stepsEl.innerHTML = LIFECYCLE.map((s, i) =>
    `<span class="order-step ${i <= idx ? 'active' : ''}">${s.replace(/_/g, ' ')}</span>`
  ).join('');
}

async function sendMessage(text, confirmOrder = false) {
  if (!text.trim()) return;
  appendMessage('user', text);

  const { div, body } = appendMessage('assistant', '');
  const traceContainer = document.createElement('div');
  traceContainer.className = 'tool-traces';
  div.insertBefore(traceContainer, body);

  const res = await fetch('/api/chat/stream', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Authorization': 'Bearer ' + authToken,
    },
    body: JSON.stringify({ message: text, session_id: sessionId, confirm_order: confirmOrder }),
  });

  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    body.textContent = `❌ Error: ${err.detail || 'Request failed'}`;
    return;
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let fullReply = '';

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n');
    const parts = buffer.split('\n\n');
    buffer = parts.pop() || '';

    for (const part of parts) {
      const lines = part.split('\n');
      let event = 'message';
      let dataStr = '';
      for (const line of lines) {
        if (line.startsWith('event:')) event = line.slice(6).trim();
        if (line.startsWith('data:')) dataStr += line.slice(5).trim();
      }
      if (!dataStr) continue;
      const payload = JSON.parse(dataStr);

      if (event === 'tool_call') {
        const pill = document.createElement('span');
        pill.className = `tool-pill ${payload.status}`;
        pill.textContent = `🔧 ${payload.tool} (${payload.duration_ms}ms) — ${payload.summary}`;
        pill.title = JSON.stringify(payload.args);
        traceContainer.appendChild(pill);
      } else if (event === 'cart_update') {
        renderCart(payload);
      } else if (event === 'token') {
        fullReply += payload.text;
        body.innerHTML = formatMarkdown(fullReply);
      } else if (event === 'done') {
        fullReply = payload.reply;
        body.innerHTML = formatMarkdown(fullReply);
        speak(fullReply);
        if (payload.needs_confirmation && payload.preview) {
          const actions = document.createElement('div');
          actions.className = 'preview-actions';
          const btn = document.createElement('button');
          btn.textContent = payload.preview.requires_high_value_confirmation
            ? `✅ Confirm High-Value (₹${payload.preview.total_amount})`
            : `✅ Confirm & Place Order (₹${payload.preview.total_amount})`;
          btn.onclick = () => {
            actions.remove();
            sendMessage('yes', true);
          };
          actions.appendChild(btn);
          div.appendChild(actions);
        }
        if (payload.order) {
          startOrderTracking(payload.order);
        }
      }
      const box = document.getElementById('messages');
      box.scrollTop = box.scrollHeight;
    }
  }
}

document.getElementById('chatForm').addEventListener('submit', (e) => {
  e.preventDefault();
  const inp = document.getElementById('chatInput');
  const val = inp.value;
  inp.value = '';
  sendMessage(val);
});

document.querySelectorAll('.chip').forEach((chip) => {
  chip.addEventListener('click', () => sendMessage(chip.dataset.prompt));
});

document.getElementById('saveProfileBtn').addEventListener('click', async () => {
  const allergens = document.getElementById('profAllergens').value
    .split(',').map((s) => s.trim().toLowerCase()).filter(Boolean);
  await api('/api/profile', {
    method: 'PUT',
    body: JSON.stringify({
      city: document.getElementById('profCity').value,
      diet: document.getElementById('profDiet').value,
      allergens,
      budget: Number(document.getElementById('profBudget').value) || 500,
      address: document.getElementById('profAddress').value,
    }),
  });
  await loadProfile();
  appendMessage('assistant', '✅ Profile updated! All future searches and safety guardrails use your updated settings.');
});

document.getElementById('clearCartBtn').addEventListener('click', async () => {
  const cart = await api('/api/cart', { method: 'DELETE' });
  renderCart(cart);
});

document.getElementById('copyTokenBtn').addEventListener('click', async () => {
  await navigator.clipboard.writeText(authToken);
  alert('Bearer token copied! Use it in Claude Desktop / Cursor / MCP Inspector for /mcp.');
});

document.getElementById('voiceToggleBtn').addEventListener('click', (e) => {
  voiceOutEnabled = !voiceOutEnabled;
  e.target.textContent = voiceOutEnabled ? '🔊 Voice Out: ON' : '🔊 Voice Out: OFF';
});

document.getElementById('newChatBtn').addEventListener('click', () => {
  sessionId = 'web_' + Math.random().toString(36).slice(2, 10);
  document.getElementById('messages').innerHTML = '';
  appendMessage('assistant', 'Hi! I am Twiggy Genie 🧞. Tell me what you want to eat (English or Hinglish), or tap a quick suggestion below!');
});

// Voice Input (Web Speech API)
const micBtn = document.getElementById('micBtn');
const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
if (SpeechRecognition) {
  const rec = new SpeechRecognition();
  rec.lang = 'en-IN';
  rec.interimResults = false;
  micBtn.addEventListener('click', () => {
    micBtn.classList.add('recording');
    rec.start();
  });
  rec.onresult = (e) => {
    micBtn.classList.remove('recording');
    const transcript = e.results[0][0].transcript;
    document.getElementById('chatInput').value = transcript;
    sendMessage(transcript);
  };
  rec.onerror = () => micBtn.classList.remove('recording');
  rec.onend = () => micBtn.classList.remove('recording');
} else {
  micBtn.title = 'Speech recognition not supported in this browser';
}

// Group Order (Bonus)
document.getElementById('createGroupBtn').addEventListener('click', async () => {
  const g = await api('/api/group-orders', { method: 'POST' });
  const url = `${window.location.origin}/group/${g.id}`;
  document.getElementById('groupOrderInfo').innerHTML = `
    <div>Group ID: <b>${g.id}</b></div>
    <div style="margin:6px 0;word-break:break-all;"><a href="${url}" target="_blank" style="color:var(--accent);">${url}</a></div>
    <button class="secondary" onclick="syncGroup('${g.id}')" style="padding:4px 8px;font-size:0.75rem;">Sync Group Items to Cart</button>
  `;
});

window.syncGroup = async (groupId) => {
  const cart = await api(`/api/group-orders/${groupId}/sync`, { method: 'POST' });
  renderCart(cart);
  appendMessage('assistant', `👥 Synced group order ${groupId} into your cart!`);
};

ensureAuth().then(() => {
  appendMessage('assistant', 'Hi! I am Twiggy Genie 🧞. Tell me what you want to eat (e.g. "order something spicy under ₹300 in 30 mins, no peanuts"), and I will safely find, preview, and place your order.');
});

