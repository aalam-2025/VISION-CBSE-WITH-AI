(() => {
  const pingUrl = document.body.dataset.presencePingUrl;
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  if (!pingUrl || !csrf) return;
  const feedUrl = document.querySelector('[data-presence-directory]') ? '/presence/feed/' : '';
  const ping = () => fetch(pingUrl, {method:'POST',headers:{'X-CSRFToken':csrf,'X-Requested-With':'XMLHttpRequest'},credentials:'same-origin',keepalive:true}).catch(()=>{});
  const updateDirectory = async () => {
    if (!feedUrl) return;
    try {
      const response = await fetch(feedUrl, {credentials:'same-origin'}); if (!response.ok) return;
      const data = await response.json();
      (data.users || []).forEach(person => {
        const nodes = document.querySelectorAll(`[data-presence-state="${person.id}"]`); if (!nodes.length) return;
        let label;
        if (person.online) label = '<i class="presence-dot online"></i>Online';
        else if (person.last_seen) label = `<i class="presence-dot offline"></i>Last seen ${new Date(person.last_seen).toLocaleString()}`;
        else label = '<i class="presence-dot offline"></i>Offline';
        nodes.forEach(node => { if (node.closest('.presence-person') || node.closest('.contact-row') || node.closest('.conversation-card') || node.closest('.messenger-chat-heading')) node.innerHTML = label; });
      });
    } catch (_) {}
  };
  ping(); updateDirectory();
  setInterval(ping, 25000); setInterval(updateDirectory, 25000);
})();
