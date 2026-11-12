(() => {
  const root = document.querySelector('[data-chat-root]');
  if (!root) return;
  const list = document.getElementById('chatMessageList');
  const pollUrl = root.dataset.pollUrl;
  const typingUrl = root.dataset.typingUrl;
  const searchQuery = root.dataset.searchQuery || '';
  const input = document.getElementById('chatMessageInput');
  const typingLabel = document.getElementById('chatTypingIndicator');
  const replyId = document.getElementById('chatReplyId');
  const replyWrap = document.getElementById('chatReplyingTo');
  const replyText = document.getElementById('chatReplyText');
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const escape = value => String(value || '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  let lastId = [...list.querySelectorAll('[data-message-id]')].reduce((m, el) => Math.max(m, Number(el.dataset.messageId || 0)), 0);
  let typingSentAt = 0;
  let historyVersion = Number(root.dataset.historyVersion || 0);
  const scrollBottom = () => { list.scrollTop = list.scrollHeight; };
  scrollBottom();
  const renderMessage = message => {
    const article = document.createElement('article');
    article.className = `chat-message ${message.mine ? 'mine' : ''}`;
    article.dataset.messageId = message.id;
    const initials = (message.sender || '?').split(/\s+/).slice(0,2).map(x=>x.charAt(0)).join('').toUpperCase();
    const reply = message.reply_to ? `<div class="chat-reply-preview"><b>Replying to ${escape(message.reply_to.sender)}</b><span>${escape(message.reply_to.content)}</span></div>` : '';
    const file = message.attachment_url ? (message.attachment_is_image ? `<a class="chat-image-attachment" href="${escape(message.attachment_url)}" target="_blank" rel="noopener"><img src="${escape(message.attachment_url)}" alt="Shared image" loading="lazy"></a>` : `<a class="chat-attachment" href="${escape(message.attachment_url)}">📎 ${escape(message.attachment_name || 'Download attachment')}</a>`) : '';
    const text = message.content ? `<p class="chat-message-text">${escape(message.content)}</p>` : '';
    const status = message.mine ? `<small class="chat-delivery-status">${escape(message.status || 'Sent')}</small>` : '';
    const reactionCounts = (message.reactions || []).length ? `<div class="chat-reaction-counts">${message.reactions.map(item => `<span>${escape(item.emoji)} ${Number(item.count || 0)}</span>`).join('')}</div>` : '';
    const reactionButtons = ['👍','❤️','😂','🎉','🤔','👏'].map(emoji => `<button type="submit" name="emoji" value="${emoji}" title="React ${emoji}">${emoji}</button>`).join('');
    const tools = `<div class="chat-message-tools"><form method="post" action="${escape(message.react_url)}" class="chat-reactions"><input type="hidden" name="csrfmiddlewaretoken" value="${escape(csrf)}">${reactionButtons}</form><button type="button" class="chat-reply-button" data-reply-id="${message.id}" data-reply-label="${escape(message.sender)}" data-reply-content="${escape((message.content || '').slice(0,140))}">Reply</button>${message.can_edit && message.content ? `<details class="chat-edit-details"><summary>Edit</summary><form method="post" action="${escape(message.edit_url)}"><input type="hidden" name="csrfmiddlewaretoken" value="${escape(csrf)}"><textarea name="content" maxlength="10000" required>${escape(message.content)}</textarea><button class="btn btn-glass btn-small">Save edit</button></form></details>` : ''}${message.can_delete ? `<form method="post" action="${escape(message.delete_url)}"><input type="hidden" name="csrfmiddlewaretoken" value="${escape(csrf)}"><button class="chat-delete-button" type="submit">Delete</button></form>` : ''}</div>`;
    article.innerHTML = `<span class="chat-message-avatar">${escape(initials)}</span><div class="chat-message-body"><div class="chat-message-meta"><strong>${escape(message.mine ? 'You' : message.sender)}</strong><time>${new Date(message.created_at).toLocaleString()}</time>${message.is_edited ? '<small>edited</small>' : ''}</div>${reply}${text}${file}${reactionCounts}${tools}${status}</div>`;
    article.querySelectorAll('[data-reply-id]').forEach(button => button.addEventListener('click', () => { replyId.value = button.dataset.replyId; replyText.textContent = `Replying to ${button.dataset.replyLabel}: ${button.dataset.replyContent}`; replyWrap.hidden = false; input?.focus(); }));
    return article;
  };
  async function poll() {
    try {
      const response = await fetch(`${pollUrl}?q=${encodeURIComponent(searchQuery)}`, {headers:{'X-Requested-With':'XMLHttpRequest'},credentials:'same-origin'});
      if (!response.ok) return;
      const payload = await response.json();
      if (Number(payload.history_version || 0) !== historyVersion) {
        historyVersion = Number(payload.history_version || 0);
        root.dataset.historyVersion = String(historyVersion);
        list.replaceChildren();
        lastId = 0;
      }
      const wasAtBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 80;
      const previousScrollTop = list.scrollTop;
      const previousIds = new Set([...list.querySelectorAll('[data-message-id]')].map(el => Number(el.dataset.messageId)));
      if (payload.full_sync) {
        list.replaceChildren();
        (payload.messages || []).forEach(message => list.appendChild(renderMessage(message)));
        lastId = (payload.messages || []).reduce((max, message) => Math.max(max, Number(message.id || 0)), 0);
        if (!(payload.messages || []).length) {
          const empty = document.createElement('div'); empty.className = 'messenger-empty';
          empty.innerHTML = '<span>✉</span><strong>No messages yet</strong><p>Send the first message to begin.</p>';
          list.appendChild(empty);
        }
        if (wasAtBottom) scrollBottom(); else list.scrollTop = previousScrollTop;
      }
      typingLabel.textContent = (payload.typing || []).length ? `${payload.typing.join(', ')} ${payload.typing.length === 1 ? 'is' : 'are'} typing…` : '';
    } catch (_) { /* A later poll will retry after transient connectivity issues. */ }
  }
  setInterval(poll, 5000);
  input?.addEventListener('input', async () => {
    const now = Date.now(); if (!input.value.trim() || now - typingSentAt < 2500) return;
    typingSentAt = now;
    try { await fetch(typingUrl, {method:'POST',headers:{'X-CSRFToken':csrf,'X-Requested-With':'XMLHttpRequest'},credentials:'same-origin'}); } catch (_) {}
  });
  document.querySelectorAll('[data-reply-id]').forEach(button => button.addEventListener('click', () => {
    replyId.value = button.dataset.replyId;
    replyText.textContent = `Replying to ${button.dataset.replyLabel}: ${button.dataset.replyContent}`;
    replyWrap.hidden = false; input?.focus();
  }));
  document.getElementById('chatCancelReply')?.addEventListener('click', () => { replyId.value = ''; replyWrap.hidden = true; });
  document.getElementById('chatComposer')?.addEventListener('submit', event => {
    if (!input?.value.trim() && !document.querySelector('#chatComposer input[type=file]')?.files?.length) {
      event.preventDefault(); input?.focus();
    }
  });
})();
