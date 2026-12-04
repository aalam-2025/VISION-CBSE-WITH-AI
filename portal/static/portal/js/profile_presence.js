(() => {
  'use strict';
  const grid = document.getElementById('profilePresenceGrid');
  if (!grid) return;
  const endpoint = grid.dataset.feedUrl;
  const countNode = document.querySelector('[data-online-count]');
  const formatLastSeen = value => {
    if (!value) return 'Never online';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return 'Last seen time unavailable';
    return 'Last seen ' + new Intl.DateTimeFormat(undefined, {
      month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit'
    }).format(date);
  };
  let firstRender = true;
  let inFlight = false;
  const refreshPresence = async () => {
    if (inFlight || document.visibilityState === 'hidden') return;
    inFlight = true;
    try {
      const response = await fetch(endpoint, {
        credentials: 'same-origin',
        headers: {'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json'},
        cache: 'no-store'
      });
      if (!response.ok) return;
      const data = await response.json();
      const people = Array.isArray(data.users) ? data.users : [];
      let onlineCount = 0;
      for (const person of people) {
        const tile = grid.querySelector(`[data-user-id="${CSS.escape(String(person.id))}"]`);
        const badge = grid.querySelector(`[data-profile-presence="${CSS.escape(String(person.id))}"]`);
        const lastSeen = grid.querySelector(`[data-profile-last-seen="${CSS.escape(String(person.id))}"]`);
        if (!badge || !tile) continue;
        const online = Boolean(person.online);
        if (online) onlineCount += 1;
        const wasOnline = badge.classList.contains('is-online');
        const changed = !firstRender && wasOnline !== online;
        badge.classList.toggle('is-online', online);
        badge.classList.toggle('is-offline', !online);
        tile.classList.toggle('is-online', online);
        if (changed) {
          tile.classList.remove('presence-changed');
          // Restart the small status transition only when the state actually changes.
          void tile.offsetWidth;
          tile.classList.add('presence-changed');
          window.setTimeout(() => tile.classList.remove('presence-changed'), 650);
        }
        const label = badge.querySelector('[data-presence-label]');
        if (label) label.textContent = online ? 'Online' : 'Offline';
        if (lastSeen) lastSeen.textContent = online ? 'Active now' : formatLastSeen(person.last_seen);
      }
      if (countNode) {
        countNode.textContent = `${onlineCount} of ${people.length} online`;
        countNode.setAttribute('aria-label', `${onlineCount} of ${people.length} profiles online`);
      }
      firstRender = false;
    } catch (_) {
      // Keep the last known state during a short network interruption.
    } finally {
      inFlight = false;
    }
  };
  refreshPresence();
  window.setInterval(refreshPresence, 15000);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') refreshPresence();
  });
})();
