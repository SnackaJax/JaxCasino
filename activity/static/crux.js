// The crux screen: a player who started /crux (a break from the casino) sees this instead of the games, with the
// time left counting down. Every page loads this file; it defines window.showCrux(until), until in unix seconds.
// It also shows messages from the admin panel: window.showAnnounce({text, style, seconds}) (see the end of this file).
(function () {
  const pad = (n) => String(n).padStart(2, '0');
  function left(s) {
    if (s <= 0) return '0:00';
    const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60), sec = Math.floor(s % 60);
    return d ? `${d}d ${pad(h)}:${pad(m)}:${pad(sec)}` : h ? `${h}:${pad(m)}:${pad(sec)}` : `${m}:${pad(sec)}`;
  }
  const css = `
.crux-screen { position: fixed; inset: 0; z-index: 2147483000; display: grid; place-items: center; padding: 20px;
  background: radial-gradient(ellipse at 50% 30%, #13325a 0%, #071426 70%); color: #e6f0ff;
  font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; text-align: center; }
.crux-card { max-width: 440px; width: 100%; padding: 28px 24px; border-radius: 18px; background: rgba(255,255,255,.05);
  border: 1px solid rgba(160, 200, 255, .25); box-shadow: 0 20px 60px rgba(0,0,0,.45); }
.crux-ice { font-size: 56px; line-height: 1; margin-bottom: 10px; }
.crux-card h1 { margin: 0 0 6px; font-size: 24px; letter-spacing: .5px; }
.crux-card p { margin: 6px 0; color: #b9cbe6; font-size: 14px; line-height: 1.5; }
.crux-left { margin: 18px 0 4px; font-size: 40px; font-weight: 800; font-variant-numeric: tabular-nums; color: #9fd0ff; }
.crux-label { font-size: 11px; text-transform: uppercase; letter-spacing: 2px; color: #7f9cc4; }
.crux-small { font-size: 12px; color: #7f9cc4; }
.crux-btn { margin-top: 16px; padding: 10px 18px; border-radius: 10px; border: 0; font-weight: 700; cursor: pointer;
  background: #9fd0ff; color: #08203c; }`;
  window.showCrux = function (until) {
    until = Number(until) || 0;
    let el = document.getElementById('cruxScreen');
    if (!el) {
      const style = document.createElement('style');
      style.textContent = css;
      document.head.appendChild(style);
      el = document.createElement('div');
      el.id = 'cruxScreen';
      el.className = 'crux-screen';
      el.setAttribute('role', 'alert');
      document.body.appendChild(el);
    }
    const ends = new Date(until * 1000).toLocaleString([], { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
    el.innerHTML = `<div class="crux-card">
      <div class="crux-ice">🧊</div>
      <h1>You have a crux</h1>
      <p>You're taking a break from the casino. The games and the bot's commands (except the shop) are off for you until it ends.</p>
      <div class="crux-label">Time left</div>
      <div class="crux-left" id="cruxLeft">${left(until - Date.now() / 1000)}</div>
      <p class="crux-small">Ends ${ends}</p>
      <p class="crux-small">Only a server admin can end it early.</p>
    </div>`;
    clearInterval(window.__cruxTimer);
    window.__cruxTimer = setInterval(() => {
      const s = until - Date.now() / 1000;
      const out = document.getElementById('cruxLeft');
      if (out) out.textContent = left(s);
      if (s <= 0) {
        clearInterval(window.__cruxTimer);
        el.querySelector('.crux-card').innerHTML = `<div class="crux-ice">✨</div><h1>Your crux is over</h1>
          <p>Welcome back! The casino is open for you again.</p>
          <button class="crux-btn" type="button">Back to the casino</button>`;
        el.querySelector('.crux-btn').addEventListener('click', () => {
          try { window.top.location.reload(); } catch (e) { location.reload(); }
        });
      }
    }, 1000);
  };
})();

// Messages from the admin panel ({"type": "announce"} on a game's connection; activity/server.py announce): a card at
// the top of the page that goes away by itself after `seconds`, or when tapped. Several stack up.
(function () {
  const css = `
.announce-stack { position: fixed; top: 10px; left: 50%; transform: translateX(-50%); z-index: 2147482000;
  width: min(460px, calc(100vw - 20px)); display: flex; flex-direction: column; gap: 8px; pointer-events: none;
  font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
.announce { position: relative; overflow: hidden; pointer-events: auto; cursor: pointer; display: flex; gap: 12px;
  align-items: flex-start; padding: 12px 14px 14px; border-radius: 14px; color: #f3f6ff; text-align: left;
  background: linear-gradient(135deg, #1b2c52, #121b33); border: 1px solid rgba(140, 180, 255, .45);
  box-shadow: 0 14px 40px rgba(0,0,0,.6); animation: announce-in .35s cubic-bezier(.2, 1.3, .4, 1); }
.announce.warning { background: linear-gradient(135deg, #5a3a0c, #2e1d06); border-color: rgba(255, 196, 80, .7); }
.announce.celebrate { background: linear-gradient(135deg, #5b1d6e, #2a0f45); border-color: rgba(255, 140, 230, .7); }
.announce.out { animation: announce-out .3s ease-in forwards; }
.announce-icon { font-size: 26px; line-height: 1; flex: none; }
.announce-body { min-width: 0; flex: 1; }
.announce-label { font-size: 10px; font-weight: 800; letter-spacing: 1.2px; text-transform: uppercase; opacity: .7; }
.announce-text { margin-top: 2px; font-size: 15px; font-weight: 700; line-height: 1.35; white-space: pre-wrap;
  overflow-wrap: anywhere; }
.announce-close { flex: none; font-size: 14px; opacity: .6; }
.announce-bar { position: absolute; left: 0; bottom: 0; height: 3px; width: 100%; background: currentColor; opacity: .35;
  transform-origin: left; animation: announce-bar linear forwards; }
@keyframes announce-in { from { opacity: 0; transform: translateY(-16px) scale(.96); } }
@keyframes announce-out { to { opacity: 0; transform: translateY(-12px); } }
@keyframes announce-bar { to { transform: scaleX(0); } }`;
  const ICONS = { info: '📣', warning: '⚠️', celebrate: '🎉' };
  window.showAnnounce = function (m) {
    const text = String((m && m.text) || '').trim();
    if (!text) return;
    const style = ICONS[m.style] ? m.style : 'info';
    const seconds = Math.max(3, Math.min(60, Number(m.seconds) || 8));
    let stack = document.getElementById('announceStack');
    if (!stack) {
      const st = document.createElement('style');
      st.textContent = css;
      document.head.appendChild(st);
      stack = document.createElement('div');
      stack.id = 'announceStack';
      stack.className = 'announce-stack';
      stack.setAttribute('aria-live', 'polite');
      document.body.appendChild(stack);
    }
    const el = document.createElement('div');
    el.className = `announce ${style}`;
    el.setAttribute('role', 'status');
    el.innerHTML = `<div class="announce-icon"></div><div class="announce-body"><div class="announce-label">Message from the casino</div>
      <div class="announce-text"></div></div><div class="announce-close">✕</div><div class="announce-bar"></div>`;
    el.querySelector('.announce-icon').textContent = ICONS[style];
    el.querySelector('.announce-text').textContent = text;   // text, never HTML
    el.querySelector('.announce-bar').style.animationDuration = `${seconds}s`;
    let gone = false;
    const close = () => {
      if (gone) return;
      gone = true;
      el.classList.add('out');
      setTimeout(() => el.remove(), 320);
    };
    el.addEventListener('click', close);
    setTimeout(close, seconds * 1000);
    stack.appendChild(el);
    while (stack.children.length > 4) stack.firstElementChild.remove();
  };
})();
