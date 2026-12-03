/* X-TG Bot 管理端前端逻辑（原生 JS，无构建步骤） */
(function () {
  'use strict';

  const $ = function (selector, root) {
    return (root || document).querySelector(selector);
  };
  const $$ = function (selector, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(selector));
  };

  const state = {
    bots: [],
    botId: null,
    bot: null,
    archived: 0,
    q: '',
    conversations: [],
    conv: null,
    messages: [],
    hasMore: false,
    file: null,
    drawerTab: 'bot',
    pollTimer: null,
    toastTimer: null
  };

  let drawerRenderToken = 0;

  // ---------------------------------------------------------------------
  // 通用工具
  // ---------------------------------------------------------------------
  function esc(value) {
    return String(value === null || value === undefined ? '' : value).replace(
      /[&<>"']/g,
      function (ch) {
        return {
          '&': '&amp;',
          '<': '&lt;',
          '>': '&gt;',
          '"': '&quot;',
          "'": '&#39;'
        }[ch];
      }
    );
  }

  function pad(number) {
    return number < 10 ? '0' + number : String(number);
  }

  function parseDate(iso) {
    if (!iso) return null;
    const date = new Date(iso);
    return isNaN(date.getTime()) ? null : date;
  }

  function fmtTime(iso) {
    const date = parseDate(iso);
    if (!date) return '';
    const now = new Date();
    const hm = pad(date.getHours()) + ':' + pad(date.getMinutes());
    const sameDay =
      date.getFullYear() === now.getFullYear() &&
      date.getMonth() === now.getMonth() &&
      date.getDate() === now.getDate();
    return sameDay ? hm : date.getMonth() + 1 + '-' + date.getDate() + ' ' + hm;
  }

  function fmtFullTime(iso) {
    const date = parseDate(iso);
    if (!date) return '';
    return (
      date.getFullYear() +
      '-' +
      pad(date.getMonth() + 1) +
      '-' +
      pad(date.getDate()) +
      ' ' +
      pad(date.getHours()) +
      ':' +
      pad(date.getMinutes())
    );
  }

  function fmtSize(bytes) {
    const size = Number(bytes || 0);
    if (!size) return '';
    const units = ['B', 'KB', 'MB', 'GB'];
    let value = size;
    let index = 0;
    while (value >= 1024 && index < units.length - 1) {
      value = value / 1024;
      index += 1;
    }
    return value.toFixed(value >= 10 || index === 0 ? 0 : 1) + ' ' + units[index];
  }

  function initials(name) {
    const clean = String(name || '')
      .replace(/\(@[^)]*\)/g, '')
      .trim();
    return clean ? clean.slice(0, 1).toUpperCase() : '?';
  }

  function linkify(text) {
    return esc(text)
      .replace(
        /(https?:\/\/[^\s<]+)/g,
        '<a href="$1" target="_blank" rel="noopener noreferrer">$1</a>'
      )
      .replace(/\n/g, '<br>');
  }

  function toast(message, type) {
    const el = $('#toast');
    el.textContent = message;
    el.className = 'toast' + (type ? ' ' + type : '');
    el.hidden = false;
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(function () {
      el.hidden = true;
    }, 3200);
  }

  function api(path, options) {
    const opts = options || {};
    const init = {
      method: opts.method || 'GET',
      credentials: 'same-origin',
      headers: {}
    };
    if (opts.form) {
      init.body = opts.form;
    } else if (opts.body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(opts.body);
    }

    return fetch(path, init)
      .then(function (res) {
        const type = res.headers.get('content-type') || '';
        const parsed = type.indexOf('application/json') >= 0
          ? res.json().catch(function () { return {}; })
          : res.text();
        return parsed.then(function (data) {
          if (res.status === 401) {
            window.location.href = '/login';
            const err = new Error('登录已过期');
            err.unauthorized = true;
            throw err;
          }
          if (!res.ok) {
            let message = '请求失败';
            if (data && typeof data === 'object' && data.detail) {
              message = Array.isArray(data.detail)
                ? data.detail.map(function (item) { return item.msg || JSON.stringify(item); }).join('; ')
                : String(data.detail);
            } else if (typeof data === 'string' && data) {
              message = data.slice(0, 200);
            }
            throw new Error(message);
          }
          return data;
        });
      })
      .catch(function (err) {
        if (err && err.unauthorized) throw err;
        if (err instanceof TypeError) throw new Error('网络请求失败，请检查服务状态');
        throw err;
      });
  }

  // ---------------------------------------------------------------------
  // 初始化与基础事件
  // ---------------------------------------------------------------------
  document.addEventListener('DOMContentLoaded', init);

  async function init() {
    bindBaseEvents();
    try {
      await api('/api/me');
      await refreshBots();

      const params = new URLSearchParams(window.location.search);
      const botParam = parseInt(params.get('bot'), 10);
      const convParam = parseInt(params.get('conv'), 10);
      const savedBot = parseInt(window.localStorage.getItem('xtg_bot_id'), 10);

      let target = null;
      if (botParam && state.bots.some(function (b) { return b.id === botParam; })) {
        target = botParam;
      } else if (savedBot && state.bots.some(function (b) { return b.id === savedBot; })) {
        target = savedBot;
      } else if (state.bots.length) {
        target = state.bots[0].id;
      }

      if (target) {
        await selectBot(target, false);
        if (convParam) {
          try {
            await openConversation(convParam);
          } catch (err) {
            toast(err.message, 'error');
          }
        } else if (state.conversations.length) {
          await openConversation(state.conversations[0].id);
        }
      } else {
        renderChatHeader();
        renderConversations();
        openDrawer('add');
      }

      startPolling();
    } catch (err) {
      if (!err.unauthorized) toast(err.message || '加载失败', 'error');
    }
  }

  function bindBaseEvents() {
    $('#btn-manage').addEventListener('click', function () {
      openDrawer('bot');
    });
    $('#btn-add-bot').addEventListener('click', function () {
      openDrawer('add');
    });
    $('#btn-logout').addEventListener('click', async function () {
      try {
        await api('/api/logout', { method: 'POST' });
      } catch (err) {
        /* 忽略登出错误 */
      }
      window.location.href = '/login';
    });

    $('#btn-close-drawer').addEventListener('click', closeDrawer);
    $('#drawer-mask').addEventListener('click', closeDrawer);
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') closeDrawer();
    });

    $$('#drawer-nav button').forEach(function (button) {
      button.addEventListener('click', function () {
        const tab = button.getAttribute('data-tab');
        if (tab !== 'logs' && !state.bot) {
          toast('请先添加或选择一个 Bot', 'error');
          return;
        }
        state.drawerTab = tab;
        renderDrawerNav();
        renderDrawer();
      });
    });

    $('#bot-list').addEventListener('click', function (event) {
      const item = event.target.closest('.bot-item');
      if (!item) return;
      const id = parseInt(item.getAttribute('data-id'), 10);
      if (id && id !== state.botId) selectBot(id, true);
    });

    $('#conv-list').addEventListener('click', function (event) {
      const item = event.target.closest('.conv-item');
      if (!item) return;
      const id = parseInt(item.getAttribute('data-id'), 10);
      if (id) openConversation(id);
    });

    $$('.tabs .tab').forEach(function (tab) {
      tab.addEventListener('click', function () {
        state.archived = parseInt(tab.getAttribute('data-archived'), 10) ? 1 : 0;
        updateArchivedTabs();
        loadConversations().catch(function (err) { toast(err.message, 'error'); });
      });
    });

    $('#conv-search').addEventListener('input', function () {
      const value = this.value;
      clearTimeout(state.searchTimer);
      state.searchTimer = setTimeout(function () {
        state.q = value.trim();
        loadConversations().catch(function (err) { toast(err.message, 'error'); });
      }, 300);
    });

    $('#btn-note').addEventListener('click', editNote);
    $('#btn-archive').addEventListener('click', toggleArchive);
    $('#btn-block').addEventListener('click', toggleBlock);

    $('#btn-send').addEventListener('click', sendCurrent);
    $('#message-input').addEventListener('keydown', function (event) {
      if (event.key === 'Enter' && !event.shiftKey) {
        event.preventDefault();
        sendCurrent();
      }
    });
    $('#file-input').addEventListener('change', function () {
      const file = this.files && this.files[0];
      state.file = file || null;
      $('#file-name').textContent = file ? file.name + '（' + fmtSize(file.size) + '）' : '';
    });

    $('#messages').addEventListener('click', async function (event) {
      const button = event.target.closest('#btn-load-more');
      if (!button || !state.conv || !state.messages.length) return;
      const firstId = state.messages[0].id;
      button.disabled = true;
      try {
        const data = await api(
          '/api/conversations/' + state.conv.id + '/messages?limit=60&before_id=' + firstId
        );
        if (data.messages.length) {
          state.hasMore = data.has_more;
          const box = $('#messages');
          const oldHeight = box.scrollHeight;
          state.messages = data.messages.concat(state.messages);
          renderMessages(false);
          box.scrollTop = box.scrollHeight - oldHeight;
        } else {
          state.hasMore = false;
          renderMessages(false);
        }
      } catch (err) {
        toast(err.message, 'error');
        button.disabled = false;
      }
    });
  }

  function updateArchivedTabs() {
    $$('.tabs .tab').forEach(function (tab) {
      const archived = parseInt(tab.getAttribute('data-archived'), 10);
      tab.classList.toggle('active', archived === state.archived);
    });
  }

  // ---------------------------------------------------------------------
  // Bot 列表
  // ---------------------------------------------------------------------
  async function refreshBots() {
    state.bots = await api('/api/bots');
    if (state.botId) {
      const found = state.bots.find(function (b) { return b.id === state.botId; });
      state.bot = found || null;
      if (!found) state.botId = null;
    }
    renderBots();
    $('#current-bot-label').textContent = state.bot ? state.bot.name : '未选择 Bot';
  }

  function renderBots() {
    const list = $('#bot-list');
    if (!state.bots.length) {
      list.innerHTML = '<div class="empty-mini">暂无 Bot<br>点击右上角 ＋ 添加</div>';
      return;
    }
    list.innerHTML = state.bots
      .map(function (bot) {
        return (
          '<div class="bot-item ' + (bot.id === state.botId ? 'active' : '') + '" data-id="' + bot.id + '">' +
          '<div class="bot-avatar">' + esc(initials(bot.name)) + '</div>' +
          '<div class="bot-meta"><div class="bot-name">' + esc(bot.name) + '</div>' +
          '<div class="bot-sub">' + (bot.conversation_count || 0) + ' 个会话</div></div>' +
          (bot.unread_total ? '<span class="badge">' + bot.unread_total + '</span>' : '') +
          '</div>'
        );
      })
      .join('');
  }

  async function selectBot(id, openFirst) {
    const bot = state.bots.find(function (b) { return b.id === id; });
    if (!bot) return;
    state.botId = id;
    state.bot = bot;
    state.conv = null;
    state.messages = [];
    state.archived = 0;
    state.q = '';
    $('#conv-search').value = '';
    window.localStorage.setItem('xtg_bot_id', String(id));
    updateArchivedTabs();
    renderBots();
    renderChatHeader();
    $('#current-bot-label').textContent = bot.name;
    await loadConversations();
    if (openFirst && state.conversations.length) {
      await openConversation(state.conversations[0].id);
    }
  }

  // ---------------------------------------------------------------------
  // 会话列表与消息
  // ---------------------------------------------------------------------
  async function loadConversations() {
    if (!state.botId) {
      state.conversations = [];
      renderConversations();
      return;
    }
    const params = new URLSearchParams();
    params.set('archived', String(state.archived));
    if (state.q) params.set('q', state.q);
    state.conversations = await api(
      '/api/bots/' + state.botId + '/conversations?' + params.toString()
    );
    renderConversations();
  }

  function renderConversations() {
    const list = $('#conv-list');
    if (!state.conversations.length) {
      list.innerHTML = '<div class="empty-mini">' +
        (state.archived ? '暂无归档会话' : '暂无会话，等待用户私聊 Bot') + '</div>';
      return;
    }
    list.innerHTML = state.conversations
      .map(function (conv) {
        const active = state.conv && state.conv.id === conv.id ? 'active' : '';
        const tags = [];
        if (conv.is_blocked) tags.push('<span class="tag blocked">已拉黑</span>');
        if (conv.is_archived) tags.push('<span class="tag">已归档</span>');
        return (
          '<div class="conv-item ' + active + '" data-id="' + conv.id + '">' +
          '<div class="avatar">' + esc(initials(conv.display_name)) + '</div>' +
          '<div class="conv-main">' +
          '<div class="conv-top"><span class="conv-name">' + esc(conv.display_name) + '</span>' +
          '<span class="conv-time">' + fmtTime(conv.last_message_at) + '</span></div>' +
          '<div class="conv-bottom"><span class="conv-preview">' +
          esc(conv.last_message_preview || '暂无消息') + '</span>' +
          (conv.unread_count ? '<span class="badge">' + conv.unread_count + '</span>' : '') +
          '</div>' +
          (conv.note ? '<div class="conv-note">备注：' + esc(conv.note) + '</div>' : '') +
          (tags.length ? '<div class="conv-tags">' + tags.join('') + '</div>' : '') +
          '</div></div>'
        );
      })
      .join('');
  }

  async function openConversation(id) {
    if (!id) return;
    let conv = state.conversations.find(function (c) { return c.id === id; });
    if (!conv) {
      conv = await api('/api/conversations/' + id);
      if (conv.bot_id !== state.botId) {
        const bot = state.bots.find(function (b) { return b.id === conv.bot_id; });
        if (bot) {
          state.botId = conv.bot_id;
          state.bot = bot;
          window.localStorage.setItem('xtg_bot_id', String(bot.id));
          $('#current-bot-label').textContent = bot.name;
          renderBots();
          await loadConversations();
        }
      }
    }

    state.conv = conv;
    renderConversations();
    renderChatHeader();
    clearFile();
    await loadMessages(true);

    try {
      await api('/api/conversations/' + id + '/read', { method: 'POST' });
      const item = state.conversations.find(function (c) { return c.id === id; });
      if (item) item.unread_count = 0;
      renderConversations();
      refreshBots().catch(function () {});
    } catch (err) {
      /* 标记已读失败不影响查看 */
    }
  }

  async function loadMessages(scrollBottom) {
    if (!state.conv) return;
    const data = await api(
      '/api/conversations/' + state.conv.id + '/messages?limit=60'
    );
    state.messages = data.messages;
    state.hasMore = data.has_more;
    renderMessages(scrollBottom);
  }

  async function refreshMessages() {
    if (!state.conv) return;
    const data = await api(
      '/api/conversations/' + state.conv.id + '/messages?limit=60'
    );
    const oldLast = state.messages.length
      ? state.messages[state.messages.length - 1].id
      : 0;
    const newLast = data.messages.length
      ? data.messages[data.messages.length - 1].id
      : 0;
    if (newLast === oldLast && data.messages.length === state.messages.length) return;

    const box = $('#messages');
    const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 120;
    state.messages = data.messages;
    state.hasMore = data.has_more;
    renderMessages(nearBottom);

    if (newLast > oldLast) {
      try {
        await api('/api/conversations/' + state.conv.id + '/read', { method: 'POST' });
        const item = state.conversations.find(function (c) { return c.id === state.conv.id; });
        if (item) item.unread_count = 0;
        renderConversations();
      } catch (err) {
        /* 忽略 */
      }
    }
  }

  function userLabel() {
    return state.conv ? state.conv.display_name : '';
  }

  function messageHtml(message) {
    const isOut = message.direction === 'out';
    const parts = [];

    if (message.has_file) {
      const isImage =
        message.local_ready && String(message.mime_type || '').indexOf('image/') === 0;
      if (isImage) {
        parts.push(
          '<a href="/api/files/' + message.id + '" target="_blank" rel="noopener">' +
          '<img class="msg-image" src="/api/files/' + message.id + '?inline=1" alt="' +
          esc(message.file_name || '图片') + '" loading="lazy"></a>'
        );
      } else if (message.local_ready) {
        const mime = String(message.mime_type || '');
        const previewable = /^(application\/pdf|text\/plain|text\/csv)/.test(mime);
        const info =
          '<span class="file-icon">FILE</span>' +
          '<span class="file-info"><b>' + esc(message.file_name || '文件') + '</b><small>' +
          fmtSize(message.file_size) +
          (message.webdav_status === 'success' ? ' · 已备份 WebDAV' : '') +
          '</small></span>';
        if (previewable) {
          parts.push(
            '<div class="msg-file-group">' +
            '<a class="msg-file" href="/api/files/' + message.id +
            '?inline=1" target="_blank" rel="noopener">' + info + '</a>' +
            '<a class="file-preview" href="/api/files/' + message.id +
            '" download="' + esc(message.file_name) + '">下载</a></div>'
          );
        } else {
          parts.push(
            '<a class="msg-file" href="/api/files/' + message.id + '" download="' +
            esc(message.file_name) + '">' + info + '</a>'
          );
        }
      } else {
        parts.push(
          '<div class="msg-file pending"><span class="file-icon">FILE</span>' +
          '<span class="file-info"><b>' + esc(message.file_name || '文件') +
          '</b><small>文件接收中…</small></span></div>'
        );
      }
    }

    if (message.text) {
      parts.push('<div class="msg-text">' + linkify(message.text) + '</div>');
    }
    if (!parts.length) {
      parts.push('<div class="msg-text">[消息]</div>');
    }

    let extra = '';
    if (message.webdav_status === 'failed') {
      extra = '<span class="tag fail">WebDAV 失败</span>';
    } else if (message.webdav_status === 'success') {
      extra = '<span class="tag ok">WebDAV</span>';
    }

    return (
      '<div class="msg-row ' + (isOut ? 'out' : 'in') + '">' +
      '<div class="msg-bubble">' + parts.join('') +
      '<div class="msg-meta"><span>' + (isOut ? '我' : esc(userLabel())) + '</span>' +
      '<span>' + fmtFullTime(message.created_at) + '</span>' + extra + '</div>' +
      '</div></div>'
    );
  }

  function renderMessages(scrollBottom) {
    const box = $('#messages');
    if (!state.conv) {
      box.innerHTML = '<div class="empty-state">暂未选择会话</div>';
      return;
    }
    if (!state.messages.length) {
      box.innerHTML = '<div class="empty-state">暂无消息，发送第一条消息开始对话</div>';
      return;
    }
    const more = state.hasMore
      ? '<div class="load-more"><button class="btn small ghost" id="btn-load-more">加载更多历史消息</button></div>'
      : '';
    box.innerHTML = more + state.messages.map(messageHtml).join('');
    if (scrollBottom) box.scrollTop = box.scrollHeight;
  }

  function renderChatHeader() {
    const actions = $('#chat-actions');
    const composer = $('#composer');
    const conv = state.conv;

    if (!conv) {
      $('#chat-avatar').textContent = '-';
      $('#chat-name').textContent = '请选择会话';
      $('#chat-sub').textContent = '从左侧列表打开一个用户会话';
      actions.hidden = true;
      composer.hidden = true;
      return;
    }

    $('#chat-avatar').textContent = initials(conv.display_name);
    $('#chat-name').textContent = conv.display_name;
    const parts = ['ID: ' + conv.tg_user_id];
    if (conv.is_blocked) parts.push('已拉黑');
    if (conv.is_archived) parts.push('已归档');
    if (conv.note) parts.push('备注: ' + conv.note);
    $('#chat-sub').textContent = parts.join(' · ');

    $('#btn-archive').textContent = conv.is_archived ? '取消归档' : '归档';
    $('#btn-block').textContent = conv.is_blocked ? '解除拉黑' : '拉黑';
    $('#btn-block').classList.toggle('danger-text', !conv.is_blocked);
    actions.hidden = false;
    composer.hidden = false;
    $('#message-input').disabled = !!conv.is_blocked;
    $('#btn-send').disabled = !!conv.is_blocked;
    $('#message-input').placeholder = conv.is_blocked
      ? '该用户已被拉黑，解除拉黑后才能发送消息'
      : '输入要发送给用户的消息...';
  }

  async function editNote() {
    if (!state.conv) return;
    const note = window.prompt('为用户设置备注（留空则清除）', state.conv.note || '');
    if (note === null) return;
    try {
      const updated = await api('/api/conversations/' + state.conv.id, {
        method: 'PUT',
        body: { note: note }
      });
      state.conv = updated;
      renderChatHeader();
      await loadConversations();
      toast('备注已保存', 'success');
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  async function toggleArchive() {
    if (!state.conv) return;
    const target = !state.conv.is_archived;
    try {
      const updated = await api('/api/conversations/' + state.conv.id, {
        method: 'PUT',
        body: { is_archived: target }
      });
      state.conv = updated;
      renderChatHeader();
      toast(target ? '会话已归档' : '已取消归档', 'success');
      await loadConversations();
      if (target && state.archived === 0) {
        state.conv = null;
        state.messages = [];
        renderChatHeader();
        renderMessages(false);
        if (state.conversations.length) await openConversation(state.conversations[0].id);
      }
      refreshBots().catch(function () {});
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  async function toggleBlock() {
    if (!state.conv) return;
    const target = !state.conv.is_blocked;
    const label = target ? '拉黑' : '解除拉黑';
    if (!window.confirm('确定要' + label + '用户 ' + state.conv.display_name + ' 吗？')) return;
    try {
      const updated = await api('/api/conversations/' + state.conv.id, {
        method: 'PUT',
        body: { is_blocked: target }
      });
      state.conv = updated;
      renderChatHeader();
      await loadConversations();
      toast(label + '成功', 'success');
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  // ---------------------------------------------------------------------
  // 发送消息
  // ---------------------------------------------------------------------
  function clearFile() {
    state.file = null;
    $('#file-input').value = '';
    $('#file-name').textContent = '';
  }

  async function sendCurrent() {
    if (!state.conv) return;
    if (state.conv.is_blocked) {
      toast('该用户已被拉黑，无法发送消息', 'error');
      return;
    }
    const input = $('#message-input');
    const text = input.value.trim();
    const file = state.file;
    if (!text && !file) return;

    const button = $('#btn-send');
    button.disabled = true;
    button.textContent = '发送中';

    const form = new FormData();
    if (text) form.append('text', text);
    if (file) form.append('file', file, file.name);

    try {
      const message = await api(
        '/api/conversations/' + state.conv.id + '/send',
        { method: 'POST', form: form }
      );
      state.messages.push(message);
      renderMessages(true);
      input.value = '';
      clearFile();
      await loadConversations();
      refreshBots().catch(function () {});
    } catch (err) {
      toast(err.message, 'error');
    } finally {
      button.disabled = false;
      button.textContent = '发送';
    }
  }

  // ---------------------------------------------------------------------
  // 轮询刷新
  // ---------------------------------------------------------------------
  function startPolling() {
    if (state.pollTimer) clearInterval(state.pollTimer);
    state.pollTimer = setInterval(pollTick, 5000);
  }

  async function pollTick() {
    if (document.hidden || !state.botId) return;
    try {
      await loadConversations();
      if (state.conv) await refreshMessages();
      await refreshBots();
    } catch (err) {
      /* 轮询失败静默处理 */
    }
  }

  // ---------------------------------------------------------------------
  // 抽屉
  // ---------------------------------------------------------------------
  function openDrawer(tab) {
    if (tab !== 'add' && !state.bot) {
      tab = 'add';
    }
    state.drawerTab = tab;
    $('#drawer').hidden = false;
    $('#drawer-mask').hidden = false;
    renderDrawerNav();
    renderDrawer();
  }

  function closeDrawer() {
    $('#drawer').hidden = true;
    $('#drawer-mask').hidden = true;
  }

  function renderDrawerNav() {
    $$('#drawer-nav button').forEach(function (button) {
      button.classList.toggle(
        'active',
        button.getAttribute('data-tab') === state.drawerTab
      );
    });
  }

  async function renderDrawer() {
    const body = $('#drawer-body');
    const tab = state.drawerTab;
    const token = ++drawerRenderToken;

    if (tab === 'add') {
      body.innerHTML = addBotHtml();
      bindAddBot();
      return;
    }
    if (!state.bot) {
      body.innerHTML = '<div class="empty-mini">请先选择一个 Bot</div>';
      return;
    }

    if (tab === 'bot') {
      body.innerHTML = botSettingsHtml();
      bindBotSettings();
      return;
    }
    if (tab === 'webdav') {
      body.innerHTML = webdavHtml();
      bindWebdav();
      return;
    }
    if (tab === 'notify') {
      body.innerHTML = notifyHtml();
      bindNotify();
      return;
    }
    if (tab === 'blocked') {
      body.innerHTML = '<div class="empty-mini">加载中...</div>';
      try {
        const list = await api('/api/bots/' + state.botId + '/blocked');
        if (token !== drawerRenderToken || state.drawerTab !== tab) return;
        body.innerHTML = blockedHtml(list);
        bindBlocked();
      } catch (err) {
        body.innerHTML = '<div class="form-error">' + esc(err.message) + '</div>';
      }
      return;
    }
    if (tab === 'archived') {
      body.innerHTML = '<div class="empty-mini">加载中...</div>';
      try {
        const list = await api('/api/bots/' + state.botId + '/conversations?archived=1');
        if (token !== drawerRenderToken || state.drawerTab !== tab) return;
        body.innerHTML = archivedHtml(list);
        bindArchived();
      } catch (err) {
        body.innerHTML = '<div class="form-error">' + esc(err.message) + '</div>';
      }
      return;
    }
    if (tab === 'logs') {
      body.innerHTML = logsHtml();
      bindLogs();
      loadLogs();
      return;
    }
  }

  async function saveBot(payload, successMessage) {
    const updated = await api('/api/bots/' + state.botId, {
      method: 'PUT',
      body: payload
    });
    const index = state.bots.findIndex(function (b) { return b.id === updated.id; });
    if (index >= 0) state.bots[index] = updated;
    state.bot = updated;
    renderBots();
    $('#current-bot-label').textContent = updated.name;
    if (successMessage) toast(successMessage, 'success');
    return updated;
  }

  // ---------------------------------------------------------------------
  // 抽屉：新增 Bot
  // ---------------------------------------------------------------------
  function addBotHtml() {
    return (
      '<div class="section-title">新增 Bot</div>' +
      '<label class="field"><span>Bot 名称（可选）</span><input id="new-name" placeholder="例如：客服一号"></label>' +
      '<label class="field"><span>Bot Token（必填）</span><input id="new-token" placeholder="123456789:AAxxxxxxxxxxxxxxxx"></label>' +
      '<label class="field"><span>公网访问地址（可选，用于生成 Webhook）</span><input id="new-base" placeholder="https://bot.example.com"></label>' +
      '<p class="hint">Token 从 @BotFather 创建 Bot 后获取。保存时系统会调用 getMe 校验 Token。</p>' +
      '<div class="form-actions"><button class="btn primary" id="btn-create-bot">添加 Bot</button></div>'
    );
  }

  function bindAddBot() {
    const button = $('#btn-create-bot');
    button.addEventListener('click', async function () {
      const token = $('#new-token').value.trim();
      if (!token) {
        toast('请填写 Bot Token', 'error');
        return;
      }
      button.disabled = true;
      button.textContent = '校验中...';
      try {
        const bot = await api('/api/bots', {
          method: 'POST',
          body: {
            name: $('#new-name').value.trim(),
            token: token,
            public_base_url: $('#new-base').value.trim()
          }
        });
        await refreshBots();
        await selectBot(bot.id, false);
        state.drawerTab = 'bot';
        renderDrawerNav();
        renderDrawer();
        toast('Bot 添加成功', 'success');
      } catch (err) {
        toast(err.message, 'error');
        button.disabled = false;
        button.textContent = '添加 Bot';
      }
    });
  }

  // ---------------------------------------------------------------------
  // 抽屉：Bot 基础设置
  // ---------------------------------------------------------------------
  function botSettingsHtml() {
    const bot = state.bot;
    return (
      '<div class="section-title">基础信息</div>' +
      '<label class="field"><span>Bot 名称</span><input id="f-name" value="' + esc(bot.name) + '"></label>' +
      '<label class="field"><span>Bot Token</span><input id="f-token" value="' + esc(bot.token) + '"></label>' +
      '<label class="field"><span>公网访问地址（用于生成 Webhook / 通知链接）</span>' +
      '<input id="f-base" value="' + esc(bot.public_base_url || '') + '" placeholder="https://bot.example.com"></label>' +
      '<p class="hint">@' + esc(bot.tg_username || 'unknown') + ' · 创建于 ' +
      esc(fmtFullTime(bot.created_at)) + '。Telegram 要求 Webhook 必须为 HTTPS。</p>' +

      '<div class="section-title">Webhook</div>' +
      '<div class="webhook-box">' +
      '<code>' + esc(bot.computed_webhook_url || '未配置公网地址，无法生成 Webhook URL') + '</code>' +
      '<div class="row">' +
      '<button class="btn small primary" id="btn-set-webhook">设置 Webhook</button>' +
      '<button class="btn small ghost" id="btn-del-webhook">删除 Webhook</button>' +
      '<button class="btn small ghost" id="btn-check-webhook">刷新状态</button>' +
      '</div>' +
      '<div class="hint" id="webhook-info">设置前请先保存公网地址。可参考 README 使用 Nginx / Caddy 配置 HTTPS。</div>' +
      '</div>' +

      '<div class="section-title">运行模式</div>' +
      '<label class="switch"><input type="checkbox" id="f-polling" ' +
      (bot.polling_enabled ? 'checked' : '') +
      '> 启用 Long Polling（仅本地调试；开启后自动删除 Webhook）</label>' +

      '<div class="form-actions">' +
      '<button class="btn primary" id="btn-save-bot">保存配置</button>' +
      '<button class="btn danger" id="btn-delete-bot">删除 Bot</button>' +
      '</div>'
    );
  }

  function bindBotSettings() {
    $('#btn-save-bot').addEventListener('click', async function () {
      try {
        await saveBot(
          {
            name: $('#f-name').value.trim(),
            token: $('#f-token').value.trim(),
            public_base_url: $('#f-base').value.trim(),
            polling_enabled: $('#f-polling').checked
          },
          'Bot 配置已保存'
        );
        renderDrawer();
      } catch (err) {
        toast(err.message, 'error');
      }
    });

    $('#btn-set-webhook').addEventListener('click', async function () {
      const button = this;
      button.disabled = true;
      try {
        // 先保存表单，确保 Webhook 使用最新公网地址
        await saveBot({
          name: $('#f-name').value.trim(),
          token: $('#f-token').value.trim(),
          public_base_url: $('#f-base').value.trim(),
          polling_enabled: false
        });
        const res = await api('/api/bots/' + state.botId + '/webhook', {
          method: 'POST'
        });
        toast('Webhook 设置成功', 'success');
        $('#webhook-info').textContent = '已设置: ' + res.url;
        await refreshBots();
      } catch (err) {
        toast(err.message, 'error');
      } finally {
        button.disabled = false;
      }
    });

    $('#btn-del-webhook').addEventListener('click', async function () {
      if (!window.confirm('确定删除当前 Webhook 吗？删除后将无法接收 Telegram 消息。')) return;
      try {
        await api('/api/bots/' + state.botId + '/webhook', { method: 'DELETE' });
        toast('Webhook 已删除', 'success');
        await refreshBots();
        renderDrawer();
      } catch (err) {
        toast(err.message, 'error');
      }
    });

    $('#btn-check-webhook').addEventListener('click', async function () {
      const infoBox = $('#webhook-info');
      infoBox.textContent = '查询中...';
      try {
        const res = await api('/api/bots/' + state.botId + '/webhook');
        if (res.error) {
          infoBox.textContent = '查询失败: ' + res.error;
          return;
        }
        const info = res.info || {};
        const lines = [];
        lines.push('当前 Webhook: ' + (info.url || '未设置'));
        lines.push('待处理更新: ' + (info.pending_update_count || 0));
        if (info.last_error_message) {
          lines.push('最近错误: ' + info.last_error_message);
        }
        lines.push('Polling 状态: ' + (res.polling_enabled ? '已开启' : '关闭'));
        infoBox.textContent = lines.join('；');
      } catch (err) {
        infoBox.textContent = '查询失败: ' + err.message;
      }
    });

    $('#btn-delete-bot').addEventListener('click', async function () {
      const message =
        '确定删除 Bot「' + state.bot.name + '」？\n该 Bot 的会话、消息、备注、拉黑记录与本地文件都会被删除，且不可恢复。';
      if (!window.confirm(message)) return;
      try {
        await api('/api/bots/' + state.botId, { method: 'DELETE' });
        closeDrawer();
        state.botId = null;
        state.bot = null;
        state.conv = null;
        state.messages = [];
        await refreshBots();
        renderChatHeader();
        renderConversations();
        if (state.bots.length) {
          await selectBot(state.bots[0].id, true);
        } else {
          openDrawer('add');
        }
        toast('Bot 已删除', 'success');
      } catch (err) {
        toast(err.message, 'error');
      }
    });
  }

  // ---------------------------------------------------------------------
  // 抽屉：WebDAV
  // ---------------------------------------------------------------------
  function webdavHtml() {
    const bot = state.bot;
    return (
      '<div class="section-title">WebDAV 文件备份</div>' +
      '<label class="switch"><input type="checkbox" id="w-enabled" ' +
      (bot.webdav_enabled ? 'checked' : '') +
      '> 开启自动备份（用户发来的图片 / 文件同步上传到 WebDAV）</label>' +
      '<label class="field"><span>WebDAV 地址</span><input id="w-url" value="' +
      esc(bot.webdav_url) + '" placeholder="https://dav.jianguoyun.com/dav/"></label>' +
      '<div class="field-row">' +
      '<label class="field"><span>账号</span><input id="w-username" value="' +
      esc(bot.webdav_username) + '"></label>' +
      '<label class="field"><span>密码 / 应用密码</span><input id="w-password" type="password" value="' +
      esc(bot.webdav_password) + '"></label>' +
      '</div>' +
      '<label class="field"><span>远端目录</span><input id="w-remote" value="' +
      esc(bot.webdav_remote_dir) + '" placeholder="x-tg-bot"></label>' +
      '<p class="hint">远端保存路径：远端目录 / BotID / 日期 / msg_消息ID_原文件名。' +
      '坚果云请使用“应用密码”；Nextcloud 地址示例：https://cloud.example.com/remote.php/dav/files/用户名/。</p>' +
      '<div class="form-actions">' +
      '<button class="btn primary" id="btn-save-webdav">保存配置</button>' +
      '<button class="btn ghost" id="btn-test-webdav">测试上传</button>' +
      '</div>' +
      '<p class="hint" id="webdav-result"></p>'
    );
  }

  function collectWebdav() {
    return {
      webdav_enabled: $('#w-enabled').checked,
      webdav_url: $('#w-url').value.trim(),
      webdav_username: $('#w-username').value.trim(),
      webdav_password: $('#w-password').value,
      webdav_remote_dir: $('#w-remote').value.trim()
    };
  }

  function bindWebdav() {
    $('#btn-save-webdav').addEventListener('click', async function () {
      try {
        await saveBot(collectWebdav(), 'WebDAV 配置已保存');
      } catch (err) {
        toast(err.message, 'error');
      }
    });

    $('#btn-test-webdav').addEventListener('click', async function () {
      const button = this;
      const result = $('#webdav-result');
      button.disabled = true;
      result.textContent = '正在测试上传...';
      try {
        const payload = collectWebdav();
        const res = await api('/api/bots/' + state.botId + '/test-webdav', {
          method: 'POST',
          body: {
            url: payload.webdav_url,
            username: payload.webdav_username,
            password: payload.webdav_password,
            remote_dir: payload.webdav_remote_dir
          }
        });
        result.textContent = res.message;
        toast('WebDAV 连接正常', 'success');
      } catch (err) {
        result.textContent = '测试失败: ' + err.message;
        toast(err.message, 'error');
      } finally {
        button.disabled = false;
      }
    });
  }

  // ---------------------------------------------------------------------
  // 抽屉：通知渠道
  // ---------------------------------------------------------------------
  function channelCard(key, title, hint, enabled, bodyHtml) {
    return (
      '<div class="channel-card">' +
      '<div class="channel-head"><strong>' + title + '</strong>' +
      '<label class="switch"><input type="checkbox" id="n-' + key + '-enabled" ' +
      (enabled ? 'checked' : '') + '> 启用</label></div>' +
      '<div class="channel-body ' + (enabled ? '' : 'off') + '" data-channel="' + key + '">' +
      bodyHtml + '<p class="hint">' + hint + '</p></div></div>'
    );
  }

  function notifyHtml() {
    const cfg = state.bot.notify_config || {};
    const webhook = cfg.webhook || {};
    const smtp = cfg.smtp || {};
    const tg = cfg.telegram || {};
    const wecom = cfg.wecom || {};
    const mode = state.bot.notify_mode || 'all';
    const cooldown = state.bot.notify_cooldown === undefined ? 60 : state.bot.notify_cooldown;

    const webhookType = webhook.type || 'ntfy';
    const typeOptions = [
      ['ntfy', 'ntfy'],
      ['dingtalk', '钉钉机器人'],
      ['feishu', '飞书机器人'],
      ['pushplus', 'pushplus'],
      ['custom', '自定义 JSON']
    ]
      .map(function (item) {
        return '<option value="' + item[0] + '"' +
          (webhookType === item[0] ? ' selected' : '') + '>' + item[1] + '</option>';
      })
      .join('');

    return (
      '<div class="section-title">推送策略</div>' +
      '<label class="switch"><input type="checkbox" id="n-enabled" ' +
      (state.bot.notify_enabled ? 'checked' : '') + '> 开启管理员消息通知</label>' +
      '<div class="field-row">' +
      '<label class="field"><span>推送模式</span><select id="n-mode">' +
      '<option value="all"' + (mode === 'all' ? ' selected' : '') + '>全部消息推送</option>' +
      '<option value="first"' + (mode === 'first' ? ' selected' : '') + '>仅新用户首条消息</option>' +
      '</select></label>' +
      '<label class="field"><span>合并冷却（秒）</span><input id="n-cooldown" type="number" min="0" max="86400" value="' +
      esc(cooldown) + '"></label>' +
      '</div>' +
      '<p class="hint">冷却时间内同一会话的多条消息会合并为一条通知，0 表示不合并。</p>' +

      '<div class="section-title">通知渠道</div>' +

      channelCard(
        'webhook',
        '通用 Webhook',
        'ntfy 填写主题地址（如 https://ntfy.sh/your-topic，可选 Bearer Token）；钉钉 / 飞书填写机器人 Webhook；pushplus 填写 https://www.pushplus.plus/send 与 token。',
        !!webhook.enabled,
        '<label class="field"><span>类型</span><select id="n-webhook-type">' + typeOptions + '</select></label>' +
        '<label class="field"><span>Webhook 地址</span><input id="n-webhook-url" value="' +
        esc(webhook.url || '') + '" placeholder="https://..."></label>' +
        '<label class="field"><span>Token（ntfy / pushplus 需要）</span><input id="n-webhook-token" value="' +
        esc(webhook.token || '') + '"></label>'
      ) +

      channelCard(
        'smtp',
        'SMTP 邮件',
        '端口 465 使用 SSL；587 使用 STARTTLS。收件人多个地址用英文逗号分隔。',
        !!smtp.enabled,
        '<div class="field-row">' +
        '<label class="field"><span>SMTP 服务器</span><input id="n-smtp-host" value="' + esc(smtp.host || '') + '" placeholder="smtp.qq.com"></label>' +
        '<label class="field"><span>端口</span><input id="n-smtp-port" type="number" value="' + esc(smtp.port || 465) + '"></label>' +
        '</div>' +
        '<div class="field-row">' +
        '<label class="field"><span>账号</span><input id="n-smtp-username" value="' + esc(smtp.username || '') + '"></label>' +
        '<label class="field"><span>密码 / 授权码</span><input id="n-smtp-password" type="password" value="' + esc(smtp.password || '') + '"></label>' +
        '</div>' +
        '<label class="field"><span>发件人</span><input id="n-smtp-from" value="' + esc(smtp.from || '') + '" placeholder="bot@example.com"></label>' +
        '<label class="field"><span>收件人</span><input id="n-smtp-to" value="' + esc(smtp.to || '') + '" placeholder="admin@example.com"></label>' +
        '<label class="switch"><input type="checkbox" id="n-smtp-ssl" ' + (smtp.ssl !== false ? 'checked' : '') + '> 使用 SSL（465 端口）</label>'
      ) +

      channelCard(
        'telegram',
        'Telegram 通知',
        '填另一个通知机器人的 Token，以及接收提醒的管理员 chat_id（可先给该机器人发消息，通过 getUpdates 获取）。',
        !!tg.enabled,
        '<label class="field"><span>通知 Bot Token</span><input id="n-tg-token" value="' + esc(tg.token || '') + '"></label>' +
        '<label class="field"><span>管理员 chat_id</span><input id="n-tg-chat" value="' + esc(tg.chat_id || '') + '"></label>'
      ) +

      channelCard(
        'wecom',
        '企业微信自建应用',
        '企业微信管理后台 → 应用管理 → 自建应用，获取 CorpID、Secret、AgentId；接收人填成员账号或 @all。',
        !!wecom.enabled,
        '<label class="field"><span>CorpID</span><input id="n-wecom-corp" value="' + esc(wecom.corp_id || '') + '"></label>' +
        '<label class="field"><span>应用 Secret</span><input id="n-wecom-secret" type="password" value="' + esc(wecom.corp_secret || '') + '"></label>' +
        '<div class="field-row">' +
        '<label class="field"><span>AgentId</span><input id="n-wecom-agent" value="' + esc(wecom.agent_id || '') + '"></label>' +
        '<label class="field"><span>接收人</span><input id="n-wecom-user" value="' + esc(wecom.to_user || '@all') + '"></label>' +
        '</div>'
      ) +

      '<div class="form-actions">' +
      '<button class="btn primary" id="btn-save-notify">保存配置</button>' +
      '<button class="btn ghost" id="btn-test-notify">发送测试通知</button>' +
      '</div>' +
      '<p class="hint" id="notify-result"></p>'
    );
  }

  function collectNotify() {
    function num(id) {
      const value = parseInt($('#' + id).value, 10);
      return isNaN(value) ? 0 : value;
    }
    return {
      notify_enabled: $('#n-enabled').checked,
      notify_mode: $('#n-mode').value,
      notify_cooldown: num('n-cooldown'),
      notify_config: {
        webhook: {
          enabled: $('#n-webhook-enabled').checked,
          type: $('#n-webhook-type').value,
          url: $('#n-webhook-url').value.trim(),
          token: $('#n-webhook-token').value.trim()
        },
        smtp: {
          enabled: $('#n-smtp-enabled').checked,
          host: $('#n-smtp-host').value.trim(),
          port: num('n-smtp-port') || 465,
          username: $('#n-smtp-username').value.trim(),
          password: $('#n-smtp-password').value,
          from: $('#n-smtp-from').value.trim(),
          to: $('#n-smtp-to').value.trim(),
          ssl: $('#n-smtp-ssl').checked
        },
        telegram: {
          enabled: $('#n-tg-enabled').checked,
          token: $('#n-tg-token').value.trim(),
          chat_id: $('#n-tg-chat').value.trim()
        },
        wecom: {
          enabled: $('#n-wecom-enabled').checked,
          corp_id: $('#n-wecom-corp').value.trim(),
          corp_secret: $('#n-wecom-secret').value.trim(),
          agent_id: $('#n-wecom-agent').value.trim(),
          to_user: $('#n-wecom-user').value.trim() || '@all'
        }
      }
    };
  }

  function bindNotify() {
    // 渠道开关控制表单显隐
    $$('.channel-head input[type="checkbox"]', $('#drawer-body')).forEach(function (checkbox) {
      checkbox.addEventListener('change', function () {
        const body = this.closest('.channel-card').querySelector('.channel-body');
        body.classList.toggle('off', !this.checked);
      });
    });

    $('#btn-save-notify').addEventListener('click', async function () {
      try {
        await saveBot(collectNotify(), '通知配置已保存');
      } catch (err) {
        toast(err.message, 'error');
      }
    });

    $('#btn-test-notify').addEventListener('click', async function () {
      const button = this;
      const result = $('#notify-result');
      button.disabled = true;
      result.textContent = '正在保存配置并发送测试通知...';
      try {
        await saveBot(collectNotify());
        const res = await api('/api/bots/' + state.botId + '/test-notify', {
          method: 'POST'
        });
        result.innerHTML = res.results
          .map(function (item) {
            return '<div>' + (item.ok ? '✓ ' : '✗ ') + esc(item.channel) +
              (item.ok ? ' 推送成功' : ' 推送失败：' + esc(item.error)) + '</div>';
          })
          .join('');
        toast(res.ok ? '测试通知已发送' : '部分渠道推送失败', res.ok ? 'success' : 'error');
      } catch (err) {
        result.textContent = '测试失败: ' + err.message;
        toast(err.message, 'error');
      } finally {
        button.disabled = false;
      }
    });
  }

  // ---------------------------------------------------------------------
  // 抽屉：拉黑列表 / 归档会话 / 日志
  // ---------------------------------------------------------------------
  function blockedHtml(list) {
    if (!list.length) {
      return '<div class="section-title">拉黑列表</div><div class="empty-mini">暂无拉黑用户</div>';
    }
    return (
      '<div class="section-title">拉黑列表（' + list.length + '）</div>' +
      '<div class="mini-list">' +
      list
        .map(function (conv) {
          return (
            '<div class="mini-item"><div class="meta">' +
            '<div class="name">' + esc(conv.display_name) + '</div>' +
            '<div class="sub">ID: ' + conv.tg_user_id + ' · 最后消息 ' +
            esc(fmtFullTime(conv.last_message_at)) + '</div></div>' +
            '<div class="mini-actions"><button class="btn small ghost" data-unblock="' +
            conv.id + '">解除拉黑</button></div></div>'
          );
        })
        .join('') +
      '</div>'
    );
  }

  function bindBlocked() {
    $$('[data-unblock]', $('#drawer-body')).forEach(function (button) {
      button.addEventListener('click', async function () {
        const id = parseInt(button.getAttribute('data-unblock'), 10);
        try {
          await api('/api/conversations/' + id, {
            method: 'PUT',
            body: { is_blocked: false }
          });
          toast('已解除拉黑', 'success');
          renderDrawer();
          if (state.conv && state.conv.id === id) {
            state.conv = await api('/api/conversations/' + id);
            renderChatHeader();
          }
          await loadConversations();
        } catch (err) {
          toast(err.message, 'error');
        }
      });
    });
  }

  function archivedHtml(list) {
    if (!list.length) {
      return '<div class="section-title">归档会话</div><div class="empty-mini">暂无归档会话</div>';
    }
    return (
      '<div class="section-title">归档会话（' + list.length + '）</div>' +
      '<div class="mini-list">' +
      list
        .map(function (conv) {
          return (
            '<div class="mini-item"><div class="meta">' +
            '<div class="name">' + esc(conv.display_name) + '</div>' +
            '<div class="sub">ID: ' + conv.tg_user_id + ' · ' +
            esc(conv.last_message_preview || '暂无消息') + '</div></div>' +
            '<div class="mini-actions">' +
            '<button class="btn small ghost" data-open="' + conv.id + '">打开</button>' +
            '<button class="btn small ghost" data-restore="' + conv.id + '">取消归档</button>' +
            '</div></div>'
          );
        })
        .join('') +
      '</div>'
    );
  }

  function bindArchived() {
    $$('[data-open]', $('#drawer-body')).forEach(function (button) {
      button.addEventListener('click', async function () {
        const id = parseInt(button.getAttribute('data-open'), 10);
        closeDrawer();
        state.archived = 1;
        updateArchivedTabs();
        try {
          await loadConversations();
          await openConversation(id);
        } catch (err) {
          toast(err.message, 'error');
        }
      });
    });

    $$('[data-restore]', $('#drawer-body')).forEach(function (button) {
      button.addEventListener('click', async function () {
        const id = parseInt(button.getAttribute('data-restore'), 10);
        try {
          await api('/api/conversations/' + id, {
            method: 'PUT',
            body: { is_archived: false }
          });
          toast('已取消归档', 'success');
          renderDrawer();
          await loadConversations();
          refreshBots().catch(function () {});
        } catch (err) {
          toast(err.message, 'error');
        }
      });
    });
  }

  function logsHtml() {
    return (
      '<div class="section-title">运行日志</div>' +
      '<div class="log-filter">' +
      '<select id="log-category">' +
      '<option value="">全部类别</option>' +
      '<option value="message">消息</option>' +
      '<option value="webdav">WebDAV</option>' +
      '<option value="notify">通知</option>' +
      '<option value="system">系统</option>' +
      '</select>' +
      '<select id="log-level">' +
      '<option value="">全部级别</option>' +
      '<option value="INFO">INFO</option>' +
      '<option value="WARNING">WARNING</option>' +
      '<option value="ERROR">ERROR</option>' +
      '</select>' +
      '<button class="btn small ghost" id="btn-refresh-logs">刷新</button>' +
      '</div>' +
      '<div class="hint">记录消息接收、文件同步、通知推送等关键事件；更多日志可通过 docker logs 查看。</div>' +
      '<div class="log-list" id="log-items"></div>'
    );
  }

  function bindLogs() {
    $('#log-category').addEventListener('change', loadLogs);
    $('#log-level').addEventListener('change', loadLogs);
    $('#btn-refresh-logs').addEventListener('click', loadLogs);
  }

  async function loadLogs() {
    const items = $('#log-items');
    if (!items) return;
    const params = new URLSearchParams();
    params.set('limit', '100');
    if (state.botId) params.set('bot_id', String(state.botId));
    const category = $('#log-category').value;
    const level = $('#log-level').value;
    if (category) params.set('category', category);
    if (level) params.set('level', level);

    try {
      const logs = await api('/api/logs?' + params.toString());
      if (!logs.length) {
        items.innerHTML = '<div class="empty-mini">暂无日志</div>';
        return;
      }
      items.innerHTML = logs
        .map(function (log) {
          const levelClass = log.level === 'ERROR'
            ? 'error'
            : log.level === 'WARNING'
              ? 'warning'
              : '';
          return (
            '<div class="log-item ' + levelClass + '">' +
            '<div class="log-head"><span>' + esc(fmtFullTime(log.created_at)) + '</span>' +
            '<span class="tag">' + esc(log.category) + '</span>' +
            '<span class="tag">' + esc(log.level) + '</span></div>' +
            '<div class="log-message">' + esc(log.message) + '</div>' +
            (log.detail ? '<div class="log-detail">' + esc(log.detail) + '</div>' : '') +
            '</div>'
          );
        })
        .join('');
    } catch (err) {
      items.innerHTML = '<div class="form-error">' + esc(err.message) + '</div>';
    }
  }
})();
