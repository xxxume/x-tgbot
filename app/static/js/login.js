/* X-TG Bot 登录页逻辑 */
(function () {
  'use strict';

  const form = document.getElementById('login-form');
  const errorBox = document.getElementById('login-error');
  const button = document.getElementById('login-btn');

  function showError(message) {
    errorBox.textContent = message;
    errorBox.hidden = false;
  }

  form.addEventListener('submit', async function (event) {
    event.preventDefault();
    errorBox.hidden = true;

    const username = document.getElementById('username').value.trim();
    const password = document.getElementById('password').value;
    if (!username || !password) {
      showError('请输入账号和密码');
      return;
    }

    button.disabled = true;
    button.textContent = '登录中...';
    try {
      const res = await fetch('/api/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({ username: username, password: password })
      });
      const data = await res.json().catch(function () { return {}; });
      if (!res.ok) {
        showError(data.detail || '登录失败');
        return;
      }
      window.location.href = '/app';
    } catch (err) {
      showError('网络请求失败，请重试');
    } finally {
      button.disabled = false;
      button.textContent = '登录';
    }
  });
})();
