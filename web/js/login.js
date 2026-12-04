(() => {
  const form = document.getElementById('login-form');
  const err = document.getElementById('err');
  const btn = document.getElementById('submit');
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const u = form.username.value.trim(), p = form.password.value;
    form.querySelectorAll('.field').forEach((f) => f.classList.remove('error'));
    if (!u || !p) {
      err.textContent = !u ? '请填写用户名' : '请填写密码';
      (u ? form.password : form.username).closest('.field').classList.add('error');
      return;
    }
    btn.disabled = true; btn.textContent = '正在登录…'; err.textContent = '';
    try {
      const r = await fetch('/api/login', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username: u, password: p }) });
      if (r.ok) { location.replace('/'); return; }
      const j = await r.json().catch(() => ({}));
      err.textContent = j.detail || '登录没有成功，请稍后再试';
      form.password.closest('.field').classList.add('error');
    } catch {
      err.textContent = '连不上服务器，请检查网络后再试';
    }
    btn.disabled = false; btn.textContent = '登录';
  });
})();
