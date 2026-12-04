(function () {
  const loader = document.getElementById('pageLoader');
  window.addEventListener('load', () => { if (loader) { loader.classList.add('loaded'); setTimeout(() => loader.remove(), 650); } });
  const menu = document.getElementById('menuToggle');
  if (menu) menu.addEventListener('click', () => document.getElementById('sidebar')?.classList.toggle('open'));
  document.querySelectorAll('.profile-tile').forEach(tile => tile.addEventListener('click', () => {
    document.querySelectorAll('.profile-tile').forEach(t => t.classList.remove('selected'));
    tile.classList.add('selected');
    const id = document.getElementById('selectedUser');
    const label = document.getElementById('selectedLabel');
    const button = document.getElementById('profileContinue');
    if (id) id.value = tile.dataset.userId;
    if (label) label.textContent = 'Selected: ' + tile.dataset.userName;
    if (button) button.disabled = false;
    document.getElementById('id_password')?.focus();
  }));
  // Subtle original UI tones are generated locally after a user gesture.
  document.querySelectorAll('.btn, .nav-link').forEach(el => el.addEventListener('click', () => {
    try { const C = window.AudioContext || window.webkitAudioContext; if (!C) return; const c = new C(); const o = c.createOscillator(); const g = c.createGain(); o.type='sine'; o.frequency.value=660; g.gain.setValueAtTime(.025,c.currentTime); g.gain.exponentialRampToValueAtTime(.001,c.currentTime+.07); o.connect(g); g.connect(c.destination); o.start(); o.stop(c.currentTime+.07); o.onended=()=>c.close(); } catch (_) {}
  }));
  // Browser notification polling works while a portal page is open. Push alerts
  // while the browser is closed would require a service worker/push service.
  const notificationBridge = document.getElementById('notificationBridge');
  let lastNotificationId = Number(notificationBridge?.dataset.lastId || 0);
  const enableNotifications = document.getElementById('enableBrowserNotifications');
  if (enableNotifications && 'Notification' in window) {
    enableNotifications.addEventListener('click', async () => {
      try {
        const permission = await Notification.requestPermission();
        enableNotifications.textContent = permission === 'granted' ? 'Browser notifications enabled' : 'Browser notifications not enabled';
      } catch (_) { enableNotifications.textContent = 'Browser notifications unavailable'; }
    });
  }
  if (notificationBridge && 'Notification' in window) {
    const pollNotifications = async () => {
      try {
        const url = `${notificationBridge.dataset.feedUrl}?after=${lastNotificationId}`;
        const response = await fetch(url, {credentials: 'same-origin', headers: {'X-Requested-With': 'XMLHttpRequest'}});
        if (!response.ok) return;
        const data = await response.json();
        const badge = document.querySelector('.notification-button i');
        const navButton = document.querySelector('.notification-button');
        if (navButton) {
          if (Number(data.unread_count || 0) > 0) {
            navButton.classList.add('has-unread');
            navButton.setAttribute('aria-label', `${data.unread_count} unread notifications`);
          } else {
            navButton.classList.remove('has-unread');
            navButton.setAttribute('aria-label', 'Notifications');
          }
        }
        if (badge) badge.textContent = Number(data.unread_count || 0) > 0 ? String(data.unread_count) : '';
        for (const item of data.items || []) {
          lastNotificationId = Math.max(lastNotificationId, Number(item.id));
          if (Notification.permission === 'granted') {
            const notice = new Notification(item.title, {body: item.body || 'You have a new VISION CBSE WITH AI update.'});
            notice.onclick = () => { window.focus(); if (item.url) window.location.href = item.url; };
          }
        }
      } catch (_) {}
    };
    window.setInterval(pollNotifications, 30000);
  }
  const music = document.getElementById('backgroundMusic');
  const musicToggle = document.getElementById('musicToggle');
  if (music && musicToggle) musicToggle.addEventListener('click', async () => { try { if (music.paused) { await music.play(); musicToggle.textContent='♫ On'; } else { music.pause(); musicToggle.textContent='♫'; } } catch (_) { musicToggle.title='Your browser could not play this audio file.'; } });
})();
