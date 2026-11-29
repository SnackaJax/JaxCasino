// "Add JaxCasino to your home screen", on the website only (never inside Discord, never once installed).
// Android (Chrome, Edge, Samsung): an Install button when the browser offers one (beforeinstallprompt), otherwise
// the menu steps. iPhone/iPad: browsers there can't install from a button, so it shows the Share-menu steps for Safari,
// Chrome, Edge and Firefox, or says to open the page in Safari (in-app browsers, like Discord's, can't add it).
// A dismissed hint stays away for 7 days. The box sits inside the menu, so it's hidden while a game is open.
(function () {
  const KEY = 'jaxcasino-install-dismissed';
  const QUIET_DAYS = 7;
  const params = new URLSearchParams(location.search);
  if (params.get('frame_id') || window.top !== window) return;   // inside Discord, or in a frame
  const standalone = window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
  if (standalone) return;
  try {
    if (Date.now() - Number(localStorage.getItem(KEY) || 0) < QUIET_DAYS * 864e5) return;
  } catch (e) { /* storage blocked: just show it */ }

  const ua = navigator.userAgent;
  const ios = /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
  const android = /Android/.test(ua);
  if (!ios && !android) return;

  const SHARE = '<svg viewBox="0 0 24 24" width="18" height="18" aria-label="Share" style="vertical-align:-3px">'
    + '<path fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" '
    + 'd="M12 3v12M7.5 7.5 12 3l4.5 4.5M6 11H5v10h14V11h-1"/></svg>';
  const DOTS = '<b>⋮</b>';

  let deferred = null;   // Android's install prompt, once the browser offers it
  let box = null;

  function css() {
    const s = document.createElement('style');
    s.textContent = `
      .install { width: 100%; max-width: 440px; display: flex; gap: 12px; align-items: center; padding: 12px 14px;
        border-radius: 14px; background: rgba(42, 6, 16, .92); border: 1.5px solid #d7aa45; color: #fbf3e4;
        font-size: 13.5px; line-height: 1.35; box-shadow: 0 6px 20px rgba(0,0,0,.45); }
      .install img { width: 44px; height: 44px; border-radius: 10px; flex: none; }
      .install .txt { flex: 1; }
      .install .txt > b { display: block; color: #f6dd8a; font-size: 14.5px; margin-bottom: 2px; }
      .install button { font: inherit; cursor: pointer; border-radius: 10px; border: 0; }
      .install .go { background: #e8c063; color: #2a0610; font-weight: 800; padding: 8px 14px; }
      .install .x { background: none; color: #d6b98a; font-size: 20px; padding: 2px 6px; align-self: flex-start; }`;
    document.head.appendChild(s);
  }

  function steps() {
    if (ios) {
      if (/CriOS/.test(ua)) return `Tap ${SHARE} in the address bar, then <b>Add to Home Screen</b>.`;
      if (/EdgiOS/.test(ua)) return `Tap ${SHARE} at the bottom, then <b>Add to phone</b>.`;
      if (/FxiOS/.test(ua)) return `Tap the menu ☰, then ${SHARE} <b>Share</b> → <b>Add to Home Screen</b>.`;
      const safari = /Safari/.test(ua) && !/(FBAN|FBAV|Instagram|Discord|Line|GSA)/.test(ua);
      if (!safari) return 'Open this page in <b>Safari</b>, then tap Share → <b>Add to Home Screen</b>.';
      return `Tap ${SHARE} <b>Share</b>, then <b>Add to Home Screen</b>.`;
    }
    if (/SamsungBrowser/.test(ua)) return 'Tap the menu <b>≡</b>, then <b>Add page to</b> → <b>Home screen</b>.';
    if (/Firefox/.test(ua)) return `Tap ${DOTS}, then <b>Install</b> (or <b>Add to Home screen</b>).`;
    return `Tap ${DOTS} in the address bar, then <b>Add to Home screen</b> or <b>Install app</b>.`;
  }

  function show() {
    if (box) return;
    const wrap = document.querySelector('.wrap');
    if (!wrap) return;
    css();
    box = document.createElement('div');
    box.className = 'install';
    box.setAttribute('role', 'note');
    box.innerHTML = '<img src="/static/app/icon-192.png" alt="">'
      + '<div class="txt"><b>Get the JaxCasino app</b><span></span></div>'
      + (deferred ? '<button class="go" type="button">Install</button>' : '')
      + '<button class="x" type="button" aria-label="Not now">×</button>';
    box.querySelector('.txt span').innerHTML = deferred ? 'Play full-screen, straight from your home screen.'
      : steps();
    box.querySelector('.x').addEventListener('click', () => {
      try { localStorage.setItem(KEY, String(Date.now())); } catch (e) { /* ignore */ }
      box.remove();
    });
    const go = box.querySelector('.go');
    if (go) {
      go.addEventListener('click', async () => {
        deferred.prompt();
        const choice = await deferred.userChoice.catch(() => null);
        deferred = null;
        if (choice && choice.outcome === 'accepted') box.remove();
        else { go.remove(); box.querySelector('.txt span').innerHTML = steps(); }
      });
    }
    wrap.appendChild(box);
  }

  window.addEventListener('beforeinstallprompt', (e) => {
    e.preventDefault();          // our own button instead of the browser's mini bar
    deferred = e;
    if (box) { box.remove(); box = null; }
    show();
  });
  window.addEventListener('appinstalled', () => { if (box) box.remove(); });
  // Android browsers that never offer an install prompt get the menu steps after a moment instead
  setTimeout(show, ios ? 2500 : 4000);
})();
