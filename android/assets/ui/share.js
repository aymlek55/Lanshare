/* The Share tab: pick things on this phone and serve them to the network. */
(function () {
  'use strict';
  var LS = window.LS, S = LS.S, el = LS.el, icon = LS.icon, A = LS.bridge;
  var Sh = { state: 'idle', picks: [], urls: [], port: 0, count: 0, hasPin: false, log: [], error: '', pin: '' };
  var logBox = null;

  function button(text, cls, onClick, iconName) {
    var node = el('button', { class: cls, type: 'button' }, [iconName ? icon(iconName) : null, text ? text : null]);
    node.addEventListener('click', onClick);
    return node;
  }
  LS.button = button;

  function describe(event) {
    if (event.event === 'client') return event.client + ' connected';
    if (event.event === 'download') {
      return event.client + (event.complete ? ' downloaded ' : ' stopped ') + event.name +
             (event.complete ? ' (' + LS.size(event.size) + ')' : ' partway');
    }
    return '';
  }

  function addLog(text, stamp) {
    if (!text) return;
    Sh.log.unshift({ t: LS.clock(stamp), text: text });
    if (Sh.log.length > 60) Sh.log.length = 60;
    paintLog();
  }

  function paintLog() {
    if (!logBox) return;
    logBox.textContent = '';
    Sh.log.forEach(function (entry) {
      logBox.appendChild(el('div', {}, [el('time', { text: entry.t }), el('span', { dir: 'auto', text: entry.text })]));
    });
  }

  function persist() {
    S.prefs.picks = Sh.picks;
    LS.savePrefs();
  }

  function addPicks(entries) {
    var known = {};
    Sh.picks.forEach(function (pick) { known[pick.path] = true; });
    entries.forEach(function (entry) {
      if (known[entry.path]) return;
      known[entry.path] = true;
      Sh.picks.push({ name: entry.name, path: entry.path, dir: !!entry.dir, size: entry.size || 0 });
    });
    Sh.error = '';
    persist();
    render();
  }

  function needAccess() {
    if (S.filesAccess) return false;
    LS.toast('Allow access to your files first');
    return true;
  }

  function addFolder() {
    if (!needAccess()) LS.pick({ mode: 'folder', title: 'Choose a folder to share', onDone: addPicks });
  }

  function addFiles() {
    if (!needAccess()) LS.pick({ mode: 'files', title: 'Choose files to share', onDone: addPicks });
  }

  function start() {
    if (needAccess()) return;
    var pin = Sh.pin.trim();
    if (pin && pin.length < 4) {
      Sh.error = 'Use at least 4 characters for the PIN, or leave it empty.';
      render();
      return;
    }
    LS.ensureNotifications();
    Sh.error = '';
    Sh.state = 'starting';
    render();
    var paths = Sh.picks.map(function (pick) { return pick.path; });
    var reply = LS.ask(function () { return A.startShare(JSON.stringify({ paths: paths, port: 8000, pin: pin })); });
    if (!reply || reply.ok === false) {
      Sh.state = 'idle';
      Sh.error = (reply && reply.error) || 'Could not start sharing.';
      render();
    }
  }

  function stop() {
    LS.ask(function () { return A.stopShare(); });
    Sh.state = 'idle';
    Sh.log = [];
    render();
  }

  /* ---------- views ---------- */
  function permissionCard() {
    return el('div', { class: 'card warn' }, [
      el('h3', { text: 'Allow access to your files' }),
      el('p', { class: 'small', text: 'LanShare needs your permission to see the folders and files you pick, and to save downloads.' }),
      button('Allow access', 'btn', function () { LS.ask(function () { return A.askFileAccess(); }); })
    ]);
  }
  LS.permissionCard = permissionCard;

  function pickRow(pick, index) {
    var remove = el('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Remove' }, [icon('close')]);
    remove.addEventListener('click', function () {
      Sh.picks.splice(index, 1);
      persist();
      render();
    });
    return el('div', { class: 'item' }, [
      icon(pick.dir ? 'folder' : 'file', 'ficon' + (pick.dir ? '' : ' file')),
      el('div', { class: 'grow' + (LS.rtl(pick.name) ? ' rtl' : '') }, [
        el('div', { class: 'name', dir: 'auto', text: pick.name }),
        el('div', { class: 'meta', text: (pick.dir ? 'Folder' : LS.size(pick.size)) + '  ·  ' + LS.friendly(pick.path) })
      ]),
      remove
    ]);
  }

  function idleView() {
    var frag = document.createDocumentFragment();
    frag.appendChild(el('h2', { text: 'Share from this phone' }));
    frag.appendChild(el('p', { class: 'muted', text: 'Pick folders or files and start sharing. LanShare on a phone or PC on the same Wi-Fi then finds this phone by itself. A web browser works too.' }));
    if (!S.filesAccess) frag.appendChild(permissionCard());

    var list = el('div', { class: 'list' });
    if (!Sh.picks.length) list.appendChild(el('div', { class: 'empty', text: 'Nothing picked yet.' }));
    Sh.picks.forEach(function (pick, index) { list.appendChild(pickRow(pick, index)); });
    frag.appendChild(el('div', { class: 'card' }, [
      el('h3', { text: 'What to share' }),
      el('div', { class: 'two' }, [button('Add folder', 'btn soft', addFolder, 'plus'), button('Add files', 'btn soft', addFiles, 'plus')]),
      list
    ]));

    var pin = el('input', { type: 'password', autocomplete: 'off', placeholder: 'Leave empty for no PIN', maxlength: '32', value: Sh.pin });
    pin.addEventListener('input', function () { Sh.pin = pin.value; });
    frag.appendChild(el('div', { class: 'card' }, [
      el('label', { class: 'field' }, ['PIN (optional)', pin]),
      el('div', { class: 'small muted', text: 'With a PIN, people must type it before they can see or download anything.' })
    ]));

    if (Sh.error) frag.appendChild(el('div', { class: 'err', text: Sh.error }));
    var go = button('Start sharing', 'btn wide', start);
    go.disabled = !Sh.picks.length;
    frag.appendChild(go);
    return frag;
  }

  function runningView() {
    var starting = Sh.state === 'starting';
    var frag = document.createDocumentFragment();
    frag.appendChild(el('div', { class: 'card ok' }, [el('div', { class: 'row split' }, [
      el('div', { class: 'row' }, [el('span', { class: 'dot' }),
        el('strong', { text: starting ? 'Starting…' : 'Sharing ' + Sh.count + (Sh.count === 1 ? ' item' : ' items') })]),
      starting ? null : button('Stop', 'btn danger small', stop)
    ])]));
    if (starting) return frag;

    var card = el('div', { class: 'card' }, [el('h3', { text: 'Open this address on the other device' })]);
    Sh.urls.forEach(function (url) {
      var text = 'http://' + url.ip + ':' + Sh.port;
      var copy = button('Copy', 'btn soft small', function () {
        LS.ask(function () { return A.copy(text); });
        LS.toast('Address copied');
      }, 'copy');
      card.appendChild(el('div', { class: 'url' }, [el('code', {}, [el('span', { class: 'lbl', text: url.label }), text]), copy]));
    });
    if (!Sh.urls.length) {
      card.appendChild(el('p', { class: 'small muted', text: 'No Wi-Fi network found. Connect this phone to Wi-Fi, or turn on its hotspot, then stop and start sharing again.' }));
    } else {
      var hint = 'In LanShare on the other device, choose Download: it finds this phone by itself. If it does not, type ' +
                 Sh.urls[0].ip + ':' + Sh.port + ' there, or open the address in any web browser.';
      if (Sh.hasPin) hint += ' People will be asked for the PIN you set.';
      card.appendChild(el('div', { class: 'small muted', text: hint }));
    }
    frag.appendChild(card);

    logBox = el('div', { class: 'log' });
    frag.appendChild(el('div', { class: 'card' }, [el('h3', { text: 'Activity' }), logBox]));
    return frag;
  }

  function render() {
    var root = LS.$('#screen-share');
    var scroll = root.scrollTop;
    root.textContent = '';
    logBox = null;
    root.appendChild(Sh.state === 'idle' ? idleView() : runningView());
    paintLog();
    root.scrollTop = scroll;
  }

  /* ---------- messages ---------- */
  function apply(state) {
    if (!state) return;
    if (state.state === 'running') {
      Sh.state = 'running';
      Sh.urls = state.urls || [];
      Sh.port = state.port;
      Sh.count = state.count;
      Sh.hasPin = !!state.pin;
      Sh.error = '';
    } else if (state.state === 'starting') {
      Sh.state = 'starting';
    } else if (state.state === 'error') {
      Sh.state = 'idle';
      Sh.log = [];
      Sh.error = state.message || 'Sharing stopped.';
    } else if (state.state === 'stopped') {
      Sh.state = 'idle';
      Sh.log = [];
    }
  }

  LS.screens.share = {
    init: function () {
      Sh.picks = (S.prefs.picks || []).filter(function (pick) { return pick && typeof pick.path === 'string'; });
      render();
    },
    restore: function (state) {
      if (state && state.share) apply(state.share);
      if (state && Array.isArray(state.log) && Sh.state === 'running') {
        Sh.log = [];
        state.log.slice().reverse().forEach(function (event) {
          var text = describe(event);
          if (text) Sh.log.unshift({ t: LS.clock(event.ts), text: text });
        });
        Sh.log.reverse();
        Sh.log.unshift({ t: LS.clock(), text: 'Sharing is on' });
      }
      render();
    },
    render: render,
    onNative: function (message) {
      if (message.type === 'share') {
        var wasRunning = Sh.state === 'running';
        apply(message);
        if (message.state === 'running' && !wasRunning) Sh.log = [{ t: LS.clock(), text: 'Sharing started' }];
        render();
      } else if (message.type === 'shareEvent' && Sh.state === 'running') {
        addLog(describe(message.event), message.event.ts);
      }
    }
  };
})();
