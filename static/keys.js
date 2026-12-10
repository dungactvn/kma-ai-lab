const statusLine = document.querySelector('#status');
const forms = new Map();

let lastStates;

function render(states) {
  lastStates = states;
  for (const [provider, form] of forms) {
    const state = states[provider];
    form.querySelector('.state').textContent = state.environment
      ? 'Đang dùng biến môi trường. Khóa cục bộ: ' + (state.local ? 'đã lưu.' : 'chưa lưu.')
      : (state.local ? 'Đã lưu khóa trên máy này.' : 'Chưa cấu hình.');
    form.querySelector('[data-action="delete"]').disabled = !state.local;
    form.querySelector('[data-action="check"]').disabled = !state.local && !state.environment;
  }
}

async function loadKeys(options) {
  const response = await fetch('/api/local-keys', options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Yêu cầu thất bại.');
  render(data);
}

for (const [provider, name] of [['gemini', 'Gemini'], ['groq', 'Groq']]) {
  const form = document.querySelector('#provider').content.firstElementChild.cloneNode(true);
  const input = form.querySelector('input');
  form.querySelector('h2').textContent = name;
  forms.set(provider, form);
  document.querySelector('#forms').append(form);

  async function submit(action) {
    if (document.querySelector('#forms').inert || !lastStates) return;
    const payload = {provider, action};
    if (action === 'save') {
      if (!input.value.trim()) { statusLine.textContent = 'Nhập khóa ' + name + ' trước khi lưu.'; input.focus(); return; }
      payload.key = input.value.trim();
    }
    if (action === 'check' && input.value.trim()) {
      statusLine.textContent = name + ' · Bạn đang nhập khóa mới. Lưu trước khi kiểm tra, hoặc xóa nội dung ô để kiểm tra khóa đang dùng.';
      input.focus();
      return;
    }
    if (action === 'delete' && !confirm('Xóa khóa ' + name + ' đã lưu trên máy này?')) return;
    document.querySelector('#forms').inert = true;
    statusLine.textContent = name + '…';
    try {
      await loadKeys({method: 'POST', headers: {'Content-Type': 'application/json', 'X-KMA-Lab': '1'},
        body: JSON.stringify(payload)});
      if (action === 'save' || action === 'delete') input.value = '';
      statusLine.textContent = name + ' · ' + {save: 'Đã lưu', delete: 'Đã xóa khóa cục bộ',
        check: lastStates[provider].environment ? 'Đã kiểm tra khóa từ biến môi trường' : 'Đã kiểm tra khóa cục bộ đã lưu'}[action];
    } catch (error) { statusLine.textContent = name + ' · ' + error.message; }
    finally { document.querySelector('#forms').inert = false; }
  }
  form.addEventListener('submit', event => { event.preventDefault(); submit('save'); });
  for (const button of form.querySelectorAll('[data-action]')) {
    button.addEventListener('click', () => submit(button.dataset.action));
  }
}
loadKeys().catch(error => { statusLine.textContent = error.message; });
