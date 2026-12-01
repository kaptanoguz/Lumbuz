/* Lumbuz TV: kumanda (D-pad) ile gezinme katmanı.
 * Sayfa her yüklendiğinde enjekte edilir; tek seferlik kurulur. */
(function () {
  if (window.__hfTv) return;
  window.__hfTv = true;

  var style = document.createElement('style');
  style.textContent =
    '.hf-focus{outline:4px solid #fff!important;outline-offset:3px!important;' +
    'box-shadow:0 0 0 8px rgba(229,9,20,.85)!important;border-radius:8px}';
  document.head.appendChild(style);

  var CLICKABLE = 'a[href],button,input:not([type=hidden]),select,textarea,summary,' +
    '[tabindex]:not([tabindex="-1"]),[role=button],[role=link],[role=tab],[role=menuitem],[onclick]';
  var GUESS = 'div,li,span,img,figure,article,section,label';
  var FORM = /^(INPUT|TEXTAREA|SELECT)$/;
  var cur = null;

  function curValid() {
    return cur && document.documentElement.contains(cur) &&
      cur.getBoundingClientRect().width > 0;
  }

  function candidates() {
    var out = [], seen = new Set(), vh = window.innerHeight, vw = window.innerWidth;

    function add(el) {
      if (seen.has(el) || el.disabled) return;
      var r = el.getBoundingClientRect();
      if (r.width < 8 || r.height < 8) return;
      var cs = getComputedStyle(el);
      if (cs.visibility === 'hidden' || cs.display === 'none' ||
          cs.pointerEvents === 'none' || parseFloat(cs.opacity) < 0.05) return;
      var cx = r.left + r.width / 2, cy = r.top + r.height / 2;
      if (cx >= 0 && cx < vw && cy >= 0 && cy < vh) {
        var t = document.elementFromPoint(cx, cy);
        if (t && !(el.contains(t) || t.contains(el))) return;
      }
      seen.add(el);
      out.push({ el: el, r: r });
    }

    var list = document.querySelectorAll(CLICKABLE), i;
    for (i = 0; i < list.length; i++) add(list[i]);

    var g = document.querySelectorAll(GUESS);
    for (i = 0; i < g.length; i++) {
      var el = g[i];
      if (seen.has(el)) continue;
      var r = el.getBoundingClientRect();
      if (r.width < 24 || r.height < 24) continue;
      if (r.bottom < -vh || r.top > vh * 2) continue;
      if (getComputedStyle(el).cursor !== 'pointer') continue;
      var p = el.parentElement;
      if (p && getComputedStyle(p).cursor === 'pointer') continue; // yalnızca en dıştaki
      add(el);
    }
    return out;
  }

  function setCur(el, vertical) {
    if (cur) cur.classList.remove('hf-focus');
    var a = document.activeElement;
    if (a && a !== document.body && a !== el) { try { a.blur(); } catch (e) {} }
    cur = el;
    el.classList.add('hf-focus');
    if (!FORM.test(el.tagName)) {
      if (!el.hasAttribute('tabindex') && !/^(A|BUTTON|SUMMARY)$/.test(el.tagName)) {
        el.setAttribute('tabindex', '-1');
      }
      try { el.focus({ preventScroll: true }); } catch (e) {}
    }
    try {
      el.scrollIntoView({
        block: vertical ? 'center' : 'nearest',
        inline: vertical ? 'nearest' : 'center'
      });
    } catch (e) {}
  }

  function move(dir) {
    var list = candidates();
    if (!list.length) return;

    var a = document.activeElement;
    if (a && a !== document.body && a !== cur && a.matches && a.matches(CLICKABLE)) cur = a;

    var vertical = dir === 'up' || dir === 'down';

    if (!curValid()) {
      var first = null, fs = 1e12;
      list.forEach(function (c) {
        if (c.r.bottom <= 0 || c.r.top >= window.innerHeight) return;
        var s = Math.max(c.r.top, 0) * 2 + c.r.left;
        if (s < fs) { fs = s; first = c.el; }
      });
      setCur(first || list[0].el, vertical);
      return;
    }

    var cr = cur.getBoundingClientRect();
    var ccx = cr.left + cr.width / 2, ccy = cr.top + cr.height / 2;
    var best = null, bs = 1e12;

    list.forEach(function (c) {
      if (c.el === cur) return;
      var r = c.r;
      var dx = r.left + r.width / 2 - ccx, dy = r.top + r.height / 2 - ccy;
      var prim, sec;
      if (dir === 'right') { prim = dx; sec = Math.abs(dy); }
      else if (dir === 'left') { prim = -dx; sec = Math.abs(dy); }
      else if (dir === 'down') { prim = dy; sec = Math.abs(dx); }
      else { prim = -dy; sec = Math.abs(dx); }
      if (prim <= 4) return;
      if (!vertical && sec > Math.max(cr.height, r.height) * 0.8) return; // aynı satırda kal
      var score = prim + sec * (vertical ? 2 : 3);
      if (score < bs) { bs = score; best = c.el; }
    });

    if (best) {
      setCur(best, vertical);
    } else if (vertical) {
      window.scrollBy(0, (dir === 'down' ? 1 : -1) * Math.round(window.innerHeight * 0.7));
    }
  }

  function mainVideo() {
    var vs = document.querySelectorAll('video'), best = null, area = 0;
    for (var i = 0; i < vs.length; i++) {
      var r = vs[i].getBoundingClientRect();
      if (r.width * r.height > area) { area = r.width * r.height; best = vs[i]; }
    }
    return best;
  }

  function playerOpen() {
    var v = mainVideo();
    if (!v) return false;
    var r = v.getBoundingClientRect();
    return r.width * r.height > window.innerWidth * window.innerHeight * 0.5;
  }

  window.hfTvMedia = function (a) {
    // Online sekmesinin oynatıcısı (frameXTV iframe) komutları postMessage ile alır.
    if (typeof onlineCommand === 'function' && typeof OP !== 'undefined' && OP.open) {
      onlineCommand(a);
      return;
    }
    // Lumbuz'un kendi oynatıcı komutları dönüştürülen (mkv/avi) videolarda da doğru sarar.
    if (typeof mediaCommand === 'function') {
      if (typeof P !== 'undefined' && P.open) mediaCommand(a);
      return;
    }
    var v = mainVideo();
    if (!v) return;
    if (a === 'toggle') { v.paused ? v.play() : v.pause(); }
    else if (a === 'play') { v.play(); }
    else if (a === 'pause') { v.pause(); }
    else if (a === 'back') { v.currentTime = Math.max(0, v.currentTime - 10); }
    else if (a === 'fwd') { v.currentTime = Math.min(v.duration || 1e9, v.currentTime + 10); }
  };

  document.addEventListener('keydown', function (e) {
    var k = e.keyCode;
    var isArrow = k >= 37 && k <= 40;
    var isEnter = k === 13 || k === 23;
    if (!isArrow && !isEnter) return;

    var a = document.activeElement;

    // Oynatıcı açıkken yön tuşları uygulamanın kendi kısayollarına kalır.
    if (playerOpen()) {
      if (isEnter && !e.repeat && (!a || a === document.body || a.tagName === 'VIDEO')) {
        e.preventDefault();
        window.hfTvMedia('toggle');
      }
      return;
    }

    var typing = a && (a.tagName === 'TEXTAREA' ||
      (a.tagName === 'INPUT' && !/^(button|submit|checkbox|radio|range|file)$/i.test(a.type)));
    var onRange = a && a.tagName === 'INPUT' && a.type === 'range';
    var onSelect = a && a.tagName === 'SELECT';

    if (isArrow) {
      if ((typing || onRange) && (k === 37 || k === 39)) return;
      if (onSelect) return;
      e.preventDefault();
      e.stopPropagation();
      move(k === 37 ? 'left' : k === 38 ? 'up' : k === 39 ? 'right' : 'down');
      return;
    }

    // Enter / DPAD merkez
    if (typing || onSelect) return;
    if (e.repeat) { e.preventDefault(); return; }
    if (curValid()) {
      e.preventDefault();
      e.stopPropagation();
      if (FORM.test(cur.tagName)) {
        try { cur.focus(); } catch (x) {}
      }
      cur.click();
    }
  }, true);

  if (window.LumbuzApp) {
    (function setupServerSwitcher() {
      var ONLINE_URL = 'https://lumbuz.stream';
      var LOCAL_TV_URL = 'https://tv.lumbuz.stream';

      function isEn() {
        return typeof LANG !== 'undefined' && LANG === 'en';
      }

      function escHtml(s) {
        return String(s == null ? '' : s)
          .replace(/&/g, '&amp;')
          .replace(/</g, '&lt;')
          .replace(/>/g, '&gt;')
          .replace(/"/g, '&quot;')
          .replace(/'/g, '&#39;');
      }

      function curServer() {
        var raw = '';
        try { raw = window.LumbuzApp.getServerUrl(); } catch (e) {}
        if (!raw) raw = location.origin || '';
        return String(raw).replace(/\/+$/, '');
      }

      function sameServer(a, b) {
        return String(a || '').replace(/\/+$/, '').toLowerCase() ===
          String(b || '').replace(/\/+$/, '').toLowerCase();
      }

      function hostOf(u) {
        return String(u || '').replace(/^https?:\/\//i, '').replace(/\/.*$/, '') || u;
      }

      function svgIcon(id, cls) {
        return '<svg class="icon' + (cls ? ' ' + cls : '') + '"><use href="#i-' + id + '"/></svg>';
      }

      function rowHtml(ic, title, sub, attrs, on, endIc) {
        return '<button class="st-row' + (on ? ' on' : '') + '" ' + attrs + '>' +
          (ic ? '<span class="st-ri">' + svgIcon(ic) + '</span>' : '') +
          '<span class="st-rt"><b>' + title + '</b>' +
          (sub ? '<small>' + sub + '</small>' : '') + '</span>' +
          (endIc ? svgIcon(endIc, 'st-end') : '') +
          '</button>';
      }

      function closestAttr(el, attr) {
        while (el && el.nodeType === 1) {
          if (el.hasAttribute(attr)) return el;
          el = el.parentElement;
        }
        return null;
      }

      function renderAppServerPanel() {
        var en = isEn();
        var cur = curServer();
        var onOnline = sameServer(cur, ONLINE_URL);
        var onLocal = sameServer(cur, LOCAL_TV_URL);
        return '<div class="st-tiles one"><div class="st-tile">' +
          '<small>' + escHtml(en ? 'Active server' : 'Aktif sunucu') + '</small>' +
          '<b class="st-mono">' + escHtml(cur) + '</b>' +
          '</div></div>' +
          '<h4 class="st-gl">' + escHtml(en ? 'Preset servers' : 'Hazır sunucular') + '</h4>' +
          rowHtml(
            'globe',
            '<span class="st-mono">lumbuz.stream</span>',
            escHtml(en ? 'Online server (Default)' : 'Online sunucu (Varsayılan)'),
            'data-app-server="' + ONLINE_URL + '"',
            onOnline,
            onOnline ? 'check' : 'right'
          ) +
          rowHtml(
            'tv',
            '<span class="st-mono">tv.lumbuz.stream</span>',
            escHtml(en ? 'Local / TV server' : 'Yerel / TV sunucusu'),
            'data-app-server="' + LOCAL_TV_URL + '"',
            onLocal,
            onLocal ? 'check' : 'right'
          ) +
          '<h4 class="st-gl">' + escHtml(en ? 'Other options' : 'Diğer seçenekler') + '</h4>' +
          rowHtml(
            'settings',
            escHtml(en ? 'Enter custom server address' : 'Özel sunucu adresi gir'),
            escHtml(en ? 'Type another domain name or local IP address.' : 'Farklı bir alan adı veya yerel IP adresi yazın.'),
            'data-app-server-custom="1"',
            false,
            'right'
          ) +
          rowHtml(
            'wifi',
            escHtml(en ? 'Find automatically on home network' : 'Ev ağında otomatik bul'),
            escHtml(en ? 'Search for local Lumbuz servers on the same Wi-Fi.' : 'Aynı Wi-Fi ağındaki yerel Lumbuz sunucularını arar.'),
            'data-app-server-discover="1"',
            false,
            'right'
          ) +
          '<p class="st-hint">' +
          escHtml(en
            ? 'Default server is https://lumbuz.stream. Your choice is saved on this device.'
            : 'Varsayılan sunucu https://lumbuz.stream adresidir. Seçiminiz bu cihazda hatırlanır.') +
          '</p>';
      }

      if (typeof window.stCats === 'function' && typeof ST_PANELS === 'object' && ST_PANELS && !ST_PANELS.app_server) {
        var origStCats = window.stCats;
        window.stCats = function () {
          var cats = origStCats() || [];
          var en = isEn();
          var i;
          for (i = 0; i < cats.length; i++) {
            if (cats[i] && cats[i][0] === 'app_server') return cats;
          }
          return [[
            'app_server',
            'globe',
            en ? 'Server' : 'Sunucu',
            en ? 'Choose which Lumbuz server this app connects to.' : 'Uygulamanın bağlanacağı Lumbuz sunucusunu seçin.'
          ]].concat(cats);
        };
        ST_PANELS.app_server = renderAppServerPanel;
      }

      if (!window.__lzServerClick) {
        window.__lzServerClick = true;
        document.addEventListener('click', function (e) {
          var b = closestAttr(e.target, 'data-app-server');
          if (b) {
            e.stopPropagation();
            window.LumbuzApp.setServerUrl(b.getAttribute('data-app-server'));
            return;
          }
          if (closestAttr(e.target, 'data-app-server-custom')) {
            e.stopPropagation();
            window.LumbuzApp.openAddressDialog();
            return;
          }
          if (closestAttr(e.target, 'data-app-server-discover')) {
            e.stopPropagation();
            window.LumbuzApp.discoverServers();
            return;
          }
          if (closestAttr(e.target, 'data-app-server-dialog')) {
            e.stopPropagation();
            window.LumbuzApp.openServerDialog();
          }
        });
      }

      var sheet = document.getElementById('settings-sheet');
      if (sheet && typeof MutationObserver === 'function') {
        var obs = new MutationObserver(function () {
          var hasTab = sheet.querySelector('[data-st-cat="app_server"]');
          var body = sheet.querySelector('#st-panel .st-body');
          if (!hasTab && body && !document.getElementById('lz-server-fallback')) {
            var wrap = document.createElement('div');
            var en = isEn();
            wrap.innerHTML = rowHtml(
              'globe',
              escHtml(en ? 'App Server' : 'Uygulama Sunucusu'),
              '<span class="st-mono">' + escHtml(hostOf(curServer())) + '</span>',
              'id="lz-server-fallback" data-app-server-dialog="1"',
              false,
              'right'
            );
            if (wrap.firstChild) body.insertBefore(wrap.firstChild, body.firstChild);
          }
        });
        obs.observe(sheet, { childList: true, subtree: true });
      }

      var loginForm = document.querySelector('form[action="/login"]');
      if (loginForm && !document.getElementById('lz-server-btn')) {
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.id = 'lz-server-btn';
        btn.style.cssText = 'background:#16161d;color:#d4d4d8;border:2px solid #333;font-weight:500;font-size:15px';
        btn.textContent = (isEn() ? 'Change server' : 'Sunucu değiştir') + ' · ' + hostOf(curServer());
        btn.addEventListener('click', function () {
          window.LumbuzApp.openServerDialog();
        });
        loginForm.appendChild(btn);
      }
    })();
  }
})();
