let savedOrderIds = {}; try { savedOrderIds = JSON.parse(localStorage.getItem('twiggy_order_last_ids') || '{}') || {}; } catch {}
const state = { token: localStorage.getItem('twiggy_token') || '', profile: null, sessionId: localStorage.getItem('twiggy_session') || crypto.randomUUID(), busy: false, authMode: 'signup', editingProfile: false, toastTimer: null, orderStreams: new Set(), orderLastId: savedOrderIds, orderSeenStatus: {} };
localStorage.setItem('twiggy_session', state.sessionId);
const $ = (id) => document.getElementById(id);
const messages = $('messages');

function escapeHtml(value) { return String(value).replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
function formatText(text) {
  return escapeHtml(text).replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>').replace(/^• /gm, '• ');
}
function showToast(text) {
  const el = $('toast'); el.textContent = text; el.classList.add('show');
  clearTimeout(state.toastTimer); state.toastTimer = setTimeout(() => el.classList.remove('show'), 2500);
}
function errorText(payload) {
  if (payload?.detail?.message) return payload.detail.message;
  if (typeof payload?.detail === 'string') return payload.detail;
  if (Array.isArray(payload?.detail)) return payload.detail.map((x) => x.msg).join(', ');
  return payload?.message || payload?.error || 'Something went wrong. Please try again.';
}
async function api(path, options = {}) {
  const headers = {'Content-Type':'application/json', ...(options.headers || {})};
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  const response = await fetch(path, {...options, headers});
  const payload = response.status === 204 ? null : await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(errorText(payload));
  return payload;
}
function openAuth(mode = 'signup', edit = false) {
  state.authMode = mode; state.editingProfile = edit;
  $('authModal').classList.remove('hidden');
  $('authError').textContent = '';
  $('authClose').classList.toggle('hidden', !edit);
  $('authTitle').innerHTML = edit ? 'Make it <em>yours.</em>' : mode === 'login' ? 'Welcome<br /><em>back.</em>' : 'A better bite<br /><em>starts with you.</em>';
  $('signupFields').classList.toggle('hidden', mode === 'login' && !edit);
  $('emailField').classList.toggle('hidden', edit);
  $('emailInput').required = !edit;
  $('passwordInput').classList.toggle('hidden', edit);
  $('passwordInput').required = !edit;
  document.querySelector('.auth-tabs').classList.toggle('hidden', edit);
  $('demoButton').classList.toggle('hidden', edit);
  document.querySelector('.auth-divider').classList.toggle('hidden', edit);
  $('authSubmit').innerHTML = edit ? 'Save preferences <span>→</span>' : mode === 'login' ? 'Log in <span>→</span>' : 'Create my account <span>→</span>';
  document.querySelectorAll('.auth-tab').forEach((tab) => tab.classList.toggle('active', tab.dataset.tab === mode));
  if (edit && state.profile) fillProfile(state.profile);
}
function closeAuth() { $('authModal').classList.add('hidden'); }
function fillProfile(profile) {
  state.profile = profile;
  $('profileLabel').textContent = profile.city;
  const initial = (profile.email || 'Genie').slice(0,1).toUpperCase();
  $('avatarInitial').textContent = initial; $('miniAvatar').textContent = initial;
  $('dietInput').value = profile.diet || 'veg'; $('cityInput').value = profile.city || 'Bengaluru';
  $('budgetInput').value = profile.budget || 500; $('addressInput').value = profile.address || '';
  const allergenSet = new Set(profile.allergens || []);
  [...$('allergensInput').options].forEach((option) => option.selected = allergenSet.has(option.value));
  closeAuth();
  refreshCart().catch(() => {});
}
function profilePayload() {
  return {diet:$('dietInput').value, city:$('cityInput').value, allergens:[...$('allergensInput').selectedOptions].map((x) => x.value), budget:Number($('budgetInput').value || 500), address:$('addressInput').value.trim()};
}
function setAuthenticated(result) {
  state.token = result.token; localStorage.setItem('twiggy_token', state.token);
  fillProfile(result.profile);
  showToast('Profile ready — Genie is all set.');
  hydrateHistory().catch(() => {}); hydrateActiveOrders().catch(() => {});
}

document.querySelectorAll('.auth-tab').forEach((tab) => tab.addEventListener('click', () => openAuth(tab.dataset.tab)));
$('authForm').addEventListener('submit', async (event) => {
  event.preventDefault(); $('authError').textContent = '';
  const submit = $('authSubmit'); submit.disabled = true;
  try {
    if (state.editingProfile) {
      const profile = await api('/api/profile', {method:'PATCH', body:JSON.stringify(profilePayload())});
      fillProfile(profile); showToast('Preferences saved.');
    } else if (state.authMode === 'login') {
      const result = await api('/api/auth/login', {method:'POST', body:JSON.stringify({email:$('emailInput').value, password:$('passwordInput').value})});
      setAuthenticated(result);
    } else {
      const result = await api('/api/auth/signup', {method:'POST', body:JSON.stringify({...profilePayload(), email:$('emailInput').value, password:$('passwordInput').value})});
      setAuthenticated(result);
    }
  } catch (error) { $('authError').textContent = error.message; }
  finally { submit.disabled = false; }
});
$('demoButton').addEventListener('click', async () => {
  $('authError').textContent = '';
  try {
    const response = await fetch('/api/eval/token', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({diet:'veg',allergens:[],city:'Bengaluru',budget:500})});
    const result = await response.json(); if (!response.ok) throw new Error(errorText(result));
    state.token = result.token; localStorage.setItem('twiggy_token', state.token);
    state.profile = await api('/api/profile'); fillProfile(state.profile); showToast('Demo profile ready.');
  } catch (error) { $('authError').textContent = error.message; }
});
$('authClose').addEventListener('click', closeAuth);
$('profileButton').addEventListener('click', () => state.token ? openAuth('signup', true) : openAuth('signup'));
$('profileChip').addEventListener('click', () => state.token ? openAuth('signup', true) : openAuth('signup'));

function foodEmoji(name) {
  const value = name.toLowerCase();
  if (/sweet|cake|dessert|gulab|jalebi|kheer|ice/.test(value)) return ['🍮','pink'];
  if (/chicken|prawn|fish|egg/.test(value)) return ['🍛',''];
  if (/dosa|idli|vada|upma/.test(value)) return ['🥞','green'];
  if (/salad|vegan|veg|paneer/.test(value)) return ['🥗','green'];
  return ['🍲',''];
}
function renderCart(cart) {
  const content = $('cartContents');
  const items = cart?.items || [];
  $('cartCount').textContent = cart?.item_count ?? items.reduce((n, item) => n + item.quantity, 0);
  if (!items.length) {
    content.innerHTML = '<div class="empty-cart-art"><div class="plate"><span>🥣</span></div><span class="spark spark-one">✦</span><span class="spark spark-two">·</span></div><h3>Your cart is taking a breather</h3><p>Ask Genie for something delicious and it’ll show up here.</p>';
    $('cartSummary').classList.add('hidden'); return;
  }
  content.innerHTML = '<div class="cart-items">' + items.map((item) => {
    const [emoji, color] = foodEmoji(item.name);
    return `<div class="cart-item"><div class="food-thumb ${color}">${emoji}</div><div><div class="cart-item-name">${escapeHtml(item.name)}</div><div class="cart-item-sub">${escapeHtml(item.restaurant_name || '')}</div><div class="item-controls"><button class="qty-button" data-action="minus" data-id="${escapeHtml(item.dish_id)}">−</button><span class="qty-value">${item.quantity}</span><button class="qty-button" data-action="plus" data-id="${escapeHtml(item.dish_id)}">+</button><button class="remove-item" data-action="remove" data-id="${escapeHtml(item.dish_id)}">Remove</button></div></div><div class="cart-item-price">₹${item.line_total}</div></div>`;
  }).join('') + '</div>';
  $('subtotal').textContent = `₹${cart.total}`;
  $('eta').textContent = cart.eta_minutes ? `~${cart.eta_minutes} min` : '—';
  $('safetyText').textContent = cart.safe_to_order ? 'Diet and allergen checks passed' : 'Cart needs a safety review';
  $('cartSummary').classList.remove('hidden');
}
async function refreshCart() {
  if (!state.token) return renderCart({items:[],item_count:0});
  renderCart(await api('/api/cart'));
}
$('cartContents').addEventListener('click', async (event) => {
  const button = event.target.closest('[data-action]'); if (!button || !state.token) return;
  const id = button.dataset.id; const action = button.dataset.action;
  const row = button.closest('.cart-item'); const quantity = Number(row.querySelector('.qty-value').textContent);
  try {
    if (action === 'remove') await api(`/api/cart/items/${encodeURIComponent(id)}`, {method:'DELETE'});
    else await api(`/api/cart/items/${encodeURIComponent(id)}`, {method:'PATCH',body:JSON.stringify({quantity:Math.max(1, quantity + (action === 'plus' ? 1 : -1))})});
    await refreshCart();
  } catch (error) { showToast(error.message); }
});
$('clearCart').addEventListener('click', async () => {
  if (!state.token) return openAuth();
  try { await api('/api/cart', {method:'DELETE'}); await refreshCart(); showToast('Cart cleared.'); }
  catch (error) { showToast(error.message); }
});

function appendMessage(kind, text = '') {
  const row = document.createElement('div'); row.className = `message-row ${kind === 'user' ? 'user-row' : 'genie-row'}`;
  const avatar = document.createElement('div'); avatar.className = kind === 'user' ? 'user-avatar' : 'genie-avatar'; avatar.textContent = kind === 'user' ? (state.profile?.email || 'Y').slice(0,1).toUpperCase() : '✳';
  const content = document.createElement('div'); content.className = 'message-content';
  if (kind === 'genie') { const meta = document.createElement('div'); meta.className = 'message-meta'; meta.innerHTML = 'GENIE <span>· just now</span>'; content.append(meta); }
  const bubble = document.createElement('div'); bubble.className = `bubble ${kind === 'user' ? 'user-bubble' : 'genie-bubble'}`; bubble.innerHTML = formatText(text); content.append(bubble);
  row.append(avatar, content); messages.append(row); messages.scrollTop = messages.scrollHeight;
  return {row, content, bubble};
}
function beginToolTrace(target, tool) {
  const details = document.createElement('details'); details.className = 'tool-trace';
  const summary = document.createElement('summary');
  const icon = document.createElement('span'); icon.className = 'trace-check trace-running'; icon.textContent = '◌';
  const label = document.createElement('span'); label.textContent = tool.name.replaceAll('_',' ');
  const stateLabel = document.createElement('span'); stateLabel.className = 'trace-state'; stateLabel.textContent = 'running';
  summary.append(icon, label, stateLabel);
  const pre = document.createElement('pre'); pre.textContent = JSON.stringify({input:tool.input}, null, 2);
  details.append(summary, pre); target.content.append(details); target.toolNodes[tool.id] = {details, icon, stateLabel, pre, name:tool.name, input:tool.input};
  messages.scrollTop = messages.scrollHeight;
}
function finishToolTrace(target, tool) {
  let node = target.toolNodes[tool.id];
  if (!node) { beginToolTrace(target, tool); node = target.toolNodes[tool.id]; }
  const failed = tool.status === 'error' || Boolean(tool.result?.error);
  node.icon.textContent = failed ? '!' : '✓'; node.icon.classList.toggle('trace-error', failed); node.icon.classList.remove('trace-running');
  node.stateLabel.textContent = failed ? 'failed' : 'complete'; node.pre.textContent = JSON.stringify({input:tool.input, result:tool.result}, null, 2);
  target.tools.push(tool);
  if (['view_cart','add_to_cart','set_cart_quantity'].includes(tool.name) && tool.result && Array.isArray(tool.result.items)) renderCart(tool.result);
  if (tool.name === 'place_order' && tool.result?.order_id) {
    const status = $('orderStatus'); status.textContent = `Order ${tool.result.order_id} · ${tool.result.status}`; status.classList.remove('hidden');
    watchOrder(tool.result.order_id);
  }
}
function parseSseBlock(block, target) {
  let eventName = 'message'; const dataLines = [];
  for (const line of block.split('\n')) {
    if (line.startsWith('event:')) eventName = line.slice(6).trim();
    else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
  }
  if (!dataLines.length) return;
  let data; try { data = JSON.parse(dataLines.join('\n')); } catch { return; }
  if (eventName === 'tool_start') beginToolTrace(target, data);
  if (eventName === 'tool_result') finishToolTrace(target, data);
  if (eventName === 'tool') finishToolTrace(target, data);
  if (eventName === 'delta') { target.text += data.text || ''; target.bubble.innerHTML = formatText(target.text); messages.scrollTop = messages.scrollHeight; }
  if (eventName === 'reply') { target.text = data.text || target.text; target.bubble.innerHTML = formatText(target.text); messages.scrollTop = messages.scrollHeight; }
  if (eventName === 'notice') showToast(data.message || 'Genie used the safe fallback.');
  if (eventName === 'error') { target.text = data.message || 'Genie could not complete this turn.'; target.bubble.textContent = target.text; }
  if (eventName === 'done') target.done = data;
}
function renderOrderTimeline(orderId, status) {
  const statuses = ['PLACED','ACCEPTED','PREPARING','OUT_FOR_DELIVERY','DELIVERED'];
  const timeline = $('orderStatus'); timeline.classList.remove('hidden');
  const index = statuses.indexOf(status);
  timeline.innerHTML = `<strong>Order ${escapeHtml(orderId)} · ${escapeHtml(status.replaceAll('_',' '))}</strong><div class="order-timeline">${statuses.map((item, i) => `<span class="timeline-step ${i <= index ? 'reached' : ''}"><i></i>${escapeHtml(item.replaceAll('_',' '))}</span>`).join('')}</div>`;
}
function applyOrderEvent(event) {
  const key = `${event.order_id}:${event.status}`;
  if (state.orderSeenStatus[key]) return;
  state.orderSeenStatus[key] = true; state.orderLastId[event.order_id] = event.status;
  localStorage.setItem('twiggy_order_last_ids', JSON.stringify(state.orderLastId));
  renderOrderTimeline(event.order_id, event.status);
  appendMessage('genie', `Live update: order ${event.order_id} is ${event.status.toLowerCase().replaceAll('_',' ')}.`);
}
async function watchOrder(orderId) {
  if (state.orderStreams.has(orderId)) return;
  state.orderStreams.add(orderId);
  const terminal = new Set(['DELIVERED','CANCELLED']);
  try {
    while (state.token && !terminal.has(state.orderLastId[orderId])) {
      try {
        const headers = {Authorization:`Bearer ${state.token}`};
        if (state.orderLastId[orderId]) headers['Last-Event-ID'] = state.orderLastId[orderId];
        const response = await fetch(`/api/orders/${encodeURIComponent(orderId)}/events`, {headers});
        if (!response.ok) throw new Error('Order tracking disconnected.');
        const reader = response.body.getReader(); const decoder = new TextDecoder(); let buffer = '';
        while (true) {
          const {value,done} = await reader.read(); if (done) break;
          buffer += decoder.decode(value,{stream:true});
          const blocks = buffer.split('\n\n'); buffer = blocks.pop() || '';
          for (const block of blocks) {
            let eventName = ''; let id = ''; const dataLines = [];
            for (const line of block.split('\n')) { if (line.startsWith('event:')) eventName = line.slice(6).trim(); else if (line.startsWith('id:')) id = line.slice(3).trim(); else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim()); }
            if (eventName === 'status' && dataLines.length) { try { applyOrderEvent(JSON.parse(dataLines.join('\n'))); if (id) { state.orderLastId[orderId] = id; localStorage.setItem('twiggy_order_last_ids', JSON.stringify(state.orderLastId)); } } catch {} }
          }
        }
      } catch { await new Promise(resolve => setTimeout(resolve, 1800)); }
    }
  } finally { state.orderStreams.delete(orderId); }
}
async function sendMessage(text) {
  const clean = text.trim(); if (!clean || state.busy) return;
  if (!state.token) return openAuth();
  state.busy = true; $('sendButton').disabled = true; $('chatInput').value = '';
  appendMessage('user', clean);
  const answer = appendMessage('genie', ''); answer.bubble.innerHTML = '<span class="typing-dots"><i></i><i></i><i></i></span>';
  const target = {content:answer.content,bubble:answer.bubble,text:'',tools:[],toolNodes:{},done:null};
  try {
    const response = await fetch('/api/chat/stream', {method:'POST',headers:{'Content-Type':'application/json',Authorization:`Bearer ${state.token}`},body:JSON.stringify({text:clean,session_id:state.sessionId,language:$('voiceLanguage').value})});
    if (!response.ok) { const error = await response.json().catch(()=>({})); throw new Error(errorText(error)); }
    const reader = response.body.getReader(); const decoder = new TextDecoder(); let buffer = '';
    while (true) {
      const {value,done} = await reader.read(); if (done) break;
      buffer += decoder.decode(value,{stream:true});
      const blocks = buffer.split('\n\n'); buffer = blocks.pop() || '';
      for (const block of blocks) parseSseBlock(block,target);
    }
    if (buffer.trim()) parseSseBlock(buffer,target);
    if (!target.text) target.bubble.textContent = 'I’m here. Tell me what you’d like to eat.';
    if ($('voiceOutput').getAttribute('aria-pressed') === 'true' && 'speechSynthesis' in window) {
      const speech = new SpeechSynthesisUtterance(target.text.replace(/\*\*/g, '').replace(/^• /gm, '').replace(/\n/g, '. '));
      speech.lang = $('voiceLanguage').value === 'hinglish-IN' ? 'hi-IN' : $('voiceLanguage').value;
      window.speechSynthesis.cancel(); window.speechSynthesis.speak(speech);
    }
    await refreshCart();
  } catch (error) {
    answer.row.remove(); appendMessage('genie', error.message || 'I couldn’t reach Genie. Please try again.');
    if (/token|expired|unauthorized/i.test(error.message)) { state.token = ''; localStorage.removeItem('twiggy_token'); openAuth(); }
  } finally { state.busy = false; $('sendButton').disabled = false; $('chatInput').focus(); }
}
$('chatForm').addEventListener('submit', (event) => { event.preventDefault(); sendMessage($('chatInput').value); });
$('chatInput').addEventListener('keydown', (event) => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); $('chatForm').requestSubmit(); } });
document.querySelectorAll('.suggestion').forEach((button) => button.addEventListener('click', () => sendMessage(button.dataset.prompt)));
$('previewButton').addEventListener('click', () => sendMessage('Review my cart and show the order preview'));
$('attachHint').addEventListener('click', () => showToast('Try a dish, cuisine, budget, allergy or delivery time.'));
$('voiceOutput').addEventListener('click', () => {
  const enabled = $('voiceOutput').getAttribute('aria-pressed') !== 'true';
  $('voiceOutput').setAttribute('aria-pressed', String(enabled));
  $('voiceOutput').classList.toggle('voice-enabled', enabled);
  $('voiceOutput').setAttribute('aria-label', enabled ? 'Turn reply audio off' : 'Turn reply audio on');
  if (!enabled && 'speechSynthesis' in window) window.speechSynthesis.cancel();
  showToast(enabled ? 'Genie will read replies aloud.' : 'Reply audio is off.');
});
$('voiceButton').addEventListener('click', () => {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Recognition) return showToast('Voice input is not available in this browser. Try a Chromium browser.');
  const recognition = new Recognition();
  recognition.lang = $('voiceLanguage').value === 'hinglish-IN' ? 'hi-IN' : $('voiceLanguage').value;
  recognition.interimResults = false; recognition.maxAlternatives = 1;
  const button = $('voiceButton');
  recognition.onstart = () => { button.classList.add('listening'); button.setAttribute('aria-label','Listening'); };
  recognition.onresult = (event) => {
    const spoken = event.results?.[0]?.[0]?.transcript || '';
    $('chatInput').value = spoken;
    if (spoken.trim()) sendMessage(spoken);
  };
  recognition.onerror = (event) => showToast(event.error === 'not-allowed' ? 'Allow microphone access to use voice ordering.' : 'I couldn’t hear that. Please try again.');
  recognition.onend = () => { button.classList.remove('listening'); button.setAttribute('aria-label','Start voice ordering'); };
  try { recognition.start(); } catch { showToast('Voice input is already listening.'); }
});
$('ordersButton').addEventListener('click', async () => {
  if (!state.token) return openAuth();
  try {
    const result = await api('/api/orders');
    if (!result.orders.length) return showToast('No orders yet. Your next one can start here.');
    const latest = result.orders[0]; showToast(`Latest order ${latest.id}: ${latest.status.toLowerCase().replaceAll('_',' ')}`);
    renderOrderTimeline(latest.id, latest.status); if (!['DELIVERED','CANCELLED'].includes(latest.status)) watchOrder(latest.id);
  } catch (error) { showToast(error.message); }
});

async function hydrateHistory() {
  if (!state.token) return;
  const result = await api(`/api/chat/history?session_id=${encodeURIComponent(state.sessionId)}`);
  if (!result.messages?.length) return;
  const welcome = messages.querySelector('.genie-row'); if (welcome) welcome.remove();
  for (const item of result.messages) appendMessage(item.role === 'user' ? 'user' : 'genie', item.text);
}
async function hydrateActiveOrders() {
  if (!state.token) return;
  const result = await api('/api/orders');
  for (const order of result.orders || []) {
    if (['PLACED','ACCEPTED','PREPARING','OUT_FOR_DELIVERY'].includes(order.status)) watchOrder(order.id);
  }
}

async function boot() {
  if (!state.token) { openAuth('signup'); return; }
  try { fillProfile(await api('/api/profile')); await refreshCart(); await hydrateHistory(); await hydrateActiveOrders(); }
  catch { state.token=''; localStorage.removeItem('twiggy_token'); openAuth('signup'); }
}
boot();
