/* The Download tab: find another LanShare device (or type its address), browse what it shares, save it with wget. */
(function () {
  'use strict';
  var LS = window.LS, S = LS.S, el = LS.el, icon = LS.icon, A = LS.bridge, button = LS.button;
  var STAMP = Math.floor(Date.now() / 1000) % 1000000000;
  var DEFAULT_PORT = 8000;
  var D = {
    address: '', pin: '',
    connected: false, conn: null, name: '', path: '', entries: [], checked: {}, filter: '',
    loading: false, token: STAMP, pending: null, note: '', tone: 'info',
    run: 'idle', progress: null, result: null, dest: '',
    /* looking for devices on the network */
    found: {},          /* address -> {address, port, name, pin} */
    tried: {},          /* addresses the app already connected (or tried to connect) to by itself */
    typed: false,       /* the person typed or chose something: from then on the app does not decide for them */
    scanning: false, scanId: STAMP, scanRound: 0, emptyRounds: 0, failures: 0, lastError: '',
    noNetwork: false, seen: {}, deep: false, timer: 0, watch: 0
  };
  var live = {};   /* the few nodes that change while a download runs or the network is searched */

  function recents() {
    return (Array.isArray(S.prefs.recent) ? S.prefs.recent : []).filter(function (a) { return typeof a === 'string' && a; });
  }

  function remember(address) {
    S.prefs.recent = [address].concat(recents().filter(function (a) { return a !== address; })).slice(0, 5);
    LS.savePrefs();
  }

  function say(text, tone) { D.note = text || ''; D.tone = tone || 'info'; }

  function noteLine() {
    return D.note ? el('div', { class: 'note ' + D.tone, dir: 'auto', text: D.note }) : null;
  }

  /* ---------- looking for devices ---------- */
  /* Only while the Download tab is on screen and this phone is not connected to anything. Each sweep is one short
     helper process in the app; between sweeps nothing runs. */
  function wantScan() { return S.tab === 'download' && !D.connected && !document.hidden; }

  function foundList() {
    return Object.keys(D.found).map(function (key) { return D.found[key]; }).sort(function (a, b) {
      var x = a.name.toLowerCase(), y = b.name.toLowerCase();
      if (x !== y) return x < y ? -1 : 1;
      return a.address < b.address ? -1 : a.address > b.address ? 1 : 0;
    });
  }

  function stopScan() {
    clearTimeout(D.timer); D.timer = 0;
    clearTimeout(D.watch); D.watch = 0;
    if (D.scanning) LS.ask(function () { return A.cancelScan(); });
    D.scanning = false;
    D.scanId += 1;                      /* anything still on its way from the old sweep is ignored */
  }

  function scheduleScan(delay) {
    if (D.timer || D.scanning || !wantScan()) return;
    D.timer = setTimeout(scanTick, delay);
  }

  function delayAfter() {
    if (D.emptyRounds >= 20) return 15000;
    if (D.emptyRounds >= 8) return 8000;
    return foundList().length ? 5000 : 2500;
  }

  function scanTick() {
    D.timer = 0;
    if (D.scanning || !wantScan()) return;
    if (D.loading || D.run !== 'idle') { scheduleScan(1500); return; }
    var networks = LS.ask(function () { return A.networks(); });
    if (!Array.isArray(networks) || !networks.length) {
      D.noNetwork = true;
      paintFinder();
      scheduleScan(4000);
      return;
    }
    D.noNetwork = false;
    var deep = D.scanRound % 5 === 1;   /* now and then also try the ports a busy device moves its share to */
    D.scanRound += 1;
    D.scanId += 1;
    var id = D.scanId;
    D.seen = {}; D.deep = deep; D.scanning = true;
    var request = { networks: networks.map(function (n) { return { ip: n.ip, prefix: n.prefix }; }), deep: deep };
    var reply = LS.ask(function () { return A.scan(id, JSON.stringify(request)); });
    if (!reply || reply.ok === false) {
      D.scanning = false;
      scanFailed(reply && reply.error);
      return;
    }
    /* a safety net: if the end of a sweep never arrives, do not wait for it forever */
    D.watch = setTimeout(function () {
      if (D.scanning && D.scanId === id) onScan({ id: id, event: { event: 'error', message: 'The search got no answer.' } });
    }, 45000);
    paintFinder();
  }

  function scanFailed(message) {
    D.failures += 1;
    D.lastError = message ? String(message) : '';
    if (/not on a network/i.test(D.lastError)) D.noNetwork = true;
    if (!foundList().length) D.emptyRounds += 1;
    paintFinder();
    scheduleScan(5000);
  }

  function onScan(message) {
    if (message.id !== D.scanId || !D.scanning) return;
    var event = message.event || {};
    if (event.event === 'found') {      /* one turned up while the sweep is still running */
      var device = event.device;
      if (device && typeof device.address === 'string') {
        D.seen[device.address] = true;
        D.found[device.address] = { address: device.address, port: device.port, name: String(device.name || ''), pin: !!device.pin };
        paintFinder();
      }
      return;
    }
    if (event.event !== 'done' && event.event !== 'error') return;
    clearTimeout(D.watch); D.watch = 0;
    D.scanning = false;
    if (event.event === 'error') { scanFailed(event.message); return; }
    D.failures = 0; D.lastError = ''; D.noNetwork = false;
    Object.keys(D.found).forEach(function (address) {   /* a device that is gone from the network leaves the list */
      if (!D.seen[address] && (D.deep || D.found[address].port === DEFAULT_PORT)) delete D.found[address];
    });
    D.emptyRounds = foundList().length ? 0 : D.emptyRounds + 1;
    Object.keys(D.tried).forEach(function (address) { if (!D.found[address]) delete D.tried[address]; });
    paintFinder();
    autoConnect();
    scheduleScan(delayAfter());
  }

  function focusPin() {
    var pin = LS.$('#d-pin');
    if (!pin) return;
    pin.focus();
    if (pin.scrollIntoView) pin.scrollIntoView({ block: 'center' });
  }

  /* Exactly one device, nothing typed or chosen yet: connect to it. A device with a PIN needs the person. */
  function autoConnect() {
    if (D.typed || D.connected || D.loading) return;
    var list = foundList();
    if (list.length !== 1) return;      /* none yet, or several: the person picks */
    var device = list[0];
    if (D.tried[device.address]) return;
    D.tried[device.address] = true;
    D.address = device.address;
    D.pin = '';
    if (device.pin) {
      say('Found ' + (device.name || device.address) + '. It needs a PIN: type it, then press Connect.', 'info');
      render();
      focusPin();
    } else {
      request('connect', '');
    }
  }

  function pick(device) {
    if (D.loading) return;
    D.typed = true;
    D.address = device.address;
    if (!device.pin) D.pin = '';
    if (device.pin && !D.pin.trim()) {
      say((device.name || device.address) + ' needs a PIN. Type it, then press Connect.', 'info');
      render();
      focusPin();
    } else {
      request('connect', '');
    }
  }

  /* Look again now. This also lets the phone connect by itself again. */
  function rescan() {
    D.typed = false; D.tried = {}; D.emptyRounds = 0; D.scanRound = 0; D.failures = 0; D.lastError = '';
    stopScan();
    paintFinder();
    scheduleScan(50);
  }

  /* ---------- talking to the other device (through the app's helper process) ---------- */
  function request(action, path) {
    D.token += 1;
    D.pending = { action: action, path: path };
    D.loading = true;
    say(action === 'connect' ? 'Connecting…' : 'Loading…', 'info');
    var connect = action === 'connect';
    var body = { action: action, server: connect ? D.address.trim() : D.conn.server, pin: connect ? D.pin.trim() : D.conn.pin, path: path };
    var token = D.token;
    var reply = LS.ask(function () { return A.browse(token, JSON.stringify(body)); });
    if (reply && reply.ok === false) {
      D.loading = false;
      say(reply.error || 'Could not reach the other device.', 'error');
    } else {
      /* a safety net: if no answer ever comes, do not stay stuck on "Connecting" */
      setTimeout(function () {
        if (D.token === token && D.loading) {
          D.token += 1;
          D.loading = false;
          say('The other device did not answer. Please try again.', 'error');
          render();
        }
      }, 60000);
    }
    render();
  }

  function connect() {
    if (D.loading) return;
    D.typed = true;
    if (!D.address.trim()) {
      say('Type the address shown on the sharing device.', 'error');
      render();
      return;
    }
    request('connect', '');
  }

  function disconnect() {
    D.token += 1;                      /* any reply still on its way is ignored */
    D.connected = false; D.conn = null; D.entries = []; D.checked = {}; D.path = ''; D.loading = false; D.filter = '';
    D.typed = true;                    /* the person chose to leave: do not jump back in by itself */
    say('', 'info');
    render();
    scheduleScan(100);
  }

  function onBrowse(message) {
    if (message.id !== D.token || !D.pending) return;
    var pending = D.pending, reply = message.reply || {};
    D.loading = false;
    if (!reply.ok) {
      say(reply.error || 'Could not load that.', 'error');
      render();
      return;
    }
    if (pending.action === 'connect') {
      D.conn = { server: reply.address || D.address.trim(), pin: D.pin.trim() };
      D.name = reply.name || D.conn.server;
      D.address = D.conn.server;
      D.connected = true;
      remember(D.conn.server);
      stopScan();                      /* found what we were looking for */
    }
    D.path = pending.path;
    D.entries = Array.isArray(reply.entries) ? reply.entries : [];
    D.checked = {};
    D.filter = '';
    say(D.entries.length ? '' : 'Nothing is shared here.', 'info');
    render();
    LS.$('#screen-download').scrollTop = 0;
  }

  function openFolder(entry) {
    if (!D.loading) request('list', entry.path);
  }

  function canGoUp() { return D.connected && !!D.path && !D.loading; }

  function goUp() {
    if (canGoUp()) request('list', D.path.slice(0, Math.max(D.path.lastIndexOf('/'), 0)));
  }

  /* ---------- picking and downloading ---------- */
  function checkedCount() { return Object.keys(D.checked).length; }

  /* What the list shows: everything, or the items whose names contain every word typed in the filter box. */
  function visibleEntries() {
    var wanted = String(D.filter).toLowerCase().split(/\s+/).filter(Boolean);
    if (!wanted.length) return D.entries;
    return D.entries.filter(function (entry) {
      var name = String(entry.name).toLowerCase();
      return wanted.every(function (word) { return name.indexOf(word) >= 0; });
    });
  }

  function toggle(entry, mark) {
    if (D.checked[entry.path]) delete D.checked[entry.path]; else D.checked[entry.path] = true;
    mark.className = 'check' + (D.checked[entry.path] ? ' on' : '');
    paintActions();
  }

  function toggleAll() {
    var shown = visibleEntries();
    if (!shown.length) return;
    var all = shown.every(function (entry) { return D.checked[entry.path]; });
    shown.forEach(function (entry) { if (all) delete D.checked[entry.path]; else D.checked[entry.path] = true; });
    paintList();
  }

  function changeDest() {
    if (!S.filesAccess) { LS.toast('Allow access to your files first'); return; }
    LS.pick({
      mode: 'dest', title: 'Save downloads in', start: D.dest,
      onDone: function (chosen) {
        D.dest = chosen[0].path;
        S.prefs.dest = D.dest;
        LS.savePrefs();
        render();
      }
    });
  }

  function startDownload() {
    if (D.run !== 'idle') return;
    if (!S.filesAccess) { LS.toast('Allow access to your files first'); return; }
    var picked = D.entries.filter(function (entry) { return D.checked[entry.path]; });
    if (!picked.length) picked = visibleEntries().slice();
    if (!picked.length) return;
    LS.ensureNotifications();
    D.result = null;
    D.progress = null;
    D.run = 'running';
    render();
    var job = { server: D.conn.server, pin: D.conn.pin, dest: D.dest, selections: picked };
    var reply = LS.ask(function () { return A.startDownload(JSON.stringify(job)); });
    if (!reply || reply.ok === false) {
      D.run = 'idle';
      D.result = { tone: 'error', title: 'Could not start', lines: [(reply && reply.error) || 'The download could not start.'], dest: '' };
      render();
    }
  }

  function cancelDownload() {
    if (D.run !== 'running') return;
    D.run = 'cancelling';
    LS.ask(function () { return A.cancelDownload(); });
    render();
  }

  function summarize(event) {
    if (event.event === 'error') {
      return { tone: 'error', title: 'Download stopped', lines: [event.message || 'Something went wrong.'], dest: '' };
    }
    var parts = [];
    if (event.saved) parts.push(event.saved + (event.saved === 1 ? ' file saved' : ' files saved'));
    if (event.skipped) parts.push(event.skipped + ' already there');
    if (event.failed_count) parts.push(event.failed_count + ' failed');
    var lines = [parts.length ? (event.cancelled ? 'Cancelled. ' : '') + parts.join(', ') + '.'
                              : event.cancelled ? 'Nothing was saved.' : 'Nothing to download.'];
    (event.failed || []).slice(0, 3).forEach(function (item) { lines.push(item.name + ': ' + item.error); });
    return {
      tone: event.failed_count ? 'error' : (event.saved || event.skipped) && !event.cancelled ? 'ok' : 'plain',
      title: event.failed_count ? 'Finished with problems' : event.cancelled ? 'Cancelled' : 'Done',
      lines: lines, dest: event.saved ? event.dest : ''
    };
  }

  function onDl(event) {
    if (!event) return;
    if (event.event === 'progress') {
      if (D.run === 'idle') D.run = 'running';
      D.progress = event;
      paintProgress();
      return;
    }
    D.run = 'idle';
    D.progress = null;
    D.result = summarize(event);
    render();
  }

  /* ---------- views ---------- */
  function field(label, input) { return el('label', { class: 'field' }, [label, input]); }

  function finderCard() {
    var spin = el('span', { class: 'spin', hidden: true });
    var text = el('strong', { class: 'grow', dir: 'auto' });
    var again = button('Scan again', 'btn plain small', rescan);
    var rows = el('div', { class: 'list' });
    var hint = el('p', { class: 'hint', hidden: true });
    live.finder = { spin: spin, text: text, again: again, rows: rows, hint: hint, sig: null };
    return el('div', { class: 'card finder' }, [el('div', { class: 'row' }, [spin, text, again]), rows, hint]);
  }

  function connectView(frag) {
    frag.appendChild(el('h2', { text: 'Download from another device' }));
    frag.appendChild(el('p', { class: 'muted', text: 'Start sharing on the other device. This phone finds it by itself and connects. Both devices must be on the same Wi-Fi.' }));
    if (!S.filesAccess) frag.appendChild(LS.permissionCard());
    frag.appendChild(finderCard());

    var address = el('input', { id: 'd-address', type: 'text', inputmode: 'url', autocapitalize: 'off', autocomplete: 'off', autocorrect: 'off',
                                spellcheck: 'false', placeholder: '192.168.1.20:8000', dir: 'ltr', value: D.address });
    address.addEventListener('input', function () { D.address = address.value; D.typed = true; });
    address.addEventListener('keydown', function (e) { if (e.key === 'Enter') connect(); });
    var pin = el('input', { id: 'd-pin', type: 'password', autocomplete: 'off', maxlength: '32', placeholder: 'Only if the other device set one', value: D.pin });
    pin.addEventListener('input', function () { D.pin = pin.value; D.typed = true; });
    pin.addEventListener('keydown', function (e) { if (e.key === 'Enter') connect(); });

    var card = el('div', { class: 'card' }, [el('h3', { text: 'Or type an address' }), field('Address', address)]);
    var known = recents();
    if (known.length) {
      var chips = el('div', { class: 'chips' });
      known.forEach(function (text) {
        var chip = el('button', { class: 'chip', type: 'button', dir: 'ltr', text: text });
        chip.addEventListener('click', function () { D.address = text; D.typed = true; address.value = text; });
        chips.appendChild(chip);
      });
      card.appendChild(chips);
    }
    card.appendChild(field('PIN (if there is one)', pin));
    var go = button(D.loading ? 'Connecting…' : 'Connect', 'btn wide', connect);
    go.disabled = D.loading;
    card.appendChild(go);
    frag.appendChild(card);
    var note = noteLine();
    if (note) frag.appendChild(note);
  }

  function runCard() {
    if (D.run !== 'idle') {
      live.fill = el('i');
      live.name = el('div', { class: 'runname', dir: 'auto' });
      live.text = el('div', { class: 'small muted' });
      var stop = button(D.run === 'cancelling' ? 'Cancelling…' : 'Cancel', 'btn danger small', cancelDownload);
      stop.disabled = D.run === 'cancelling';
      return el('div', { class: 'card run' }, [
        el('div', { class: 'row split' }, [el('strong', { text: 'Downloading' }), stop]),
        live.name, el('div', { class: 'progress' }, [live.fill]), live.text
      ]);
    }
    if (!D.result) return null;
    var result = D.result;
    var close = button('OK', 'btn soft small', function () { D.result = null; render(); });
    var card = el('div', { class: 'card run' + (result.tone === 'ok' ? ' ok' : result.tone === 'error' ? ' bad' : '') }, [
      el('div', { class: 'row split' }, [el('strong', { text: result.title }), close])
    ]);
    result.lines.forEach(function (line, index) {
      card.appendChild(el('div', { class: 'line' + (index ? ' muted' : ''), dir: 'auto', text: line }));
    });
    if (result.dest) card.appendChild(el('div', { class: 'small muted dest', dir: 'auto', text: 'Saved in ' + LS.shown(result.dest) }));
    return card;
  }

  function entryRow(entry) {
    var mark = LS.check(!!D.checked[entry.path]);
    var hit = el('button', { class: 'hit', type: 'button', 'aria-label': 'Select' }, [mark]);
    hit.addEventListener('click', function (e) { e.stopPropagation(); toggle(entry, mark); });
    var row = el('div', { class: 'item tap', role: 'button' }, [
      hit,
      icon(entry.dir ? 'folder' : 'file', 'ficon' + (entry.dir ? '' : ' file')),
      el('div', { class: 'grow' + (LS.rtl(entry.name) ? ' rtl' : '') }, [
        el('div', { class: 'name', dir: 'auto', text: entry.name }),
        el('div', { class: 'meta', text: entry.dir ? 'Folder' : LS.size(entry.size) })
      ]),
      entry.dir ? icon('chevron', 'muted') : null
    ]);
    row.addEventListener('click', function () { if (entry.dir) openFolder(entry); else toggle(entry, mark); });
    return row;
  }

  function filterBox() {
    var input = el('input', { class: 'filter', type: 'search', placeholder: 'Filter this folder', autocomplete: 'off', autocapitalize: 'off',
                              autocorrect: 'off', spellcheck: 'false', enterkeyhint: 'search', dir: 'auto', 'aria-label': 'Filter this folder', value: D.filter });
    input.addEventListener('input', function () { D.filter = input.value; paintList(); });
    input.addEventListener('keydown', function (e) { if (e.key === 'Enter') input.blur(); });
    return input;
  }

  function listCard() {
    var names = ['Shared'].concat(D.path.split('/').filter(Boolean)).slice(-3);
    var crumb = el('div', { class: 'crumbline' });
    names.forEach(function (name, index) {
      if (index) crumb.appendChild(document.createTextNode('  ›  '));
      crumb.appendChild(el('bdi', { text: name }));
    });
    var up = el('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Up one folder' }, [icon('back')]);
    up.disabled = !canGoUp();
    up.addEventListener('click', goUp);
    live.all = button('Select all', 'btn plain small', toggleAll);

    live.rows = el('div', { class: 'list listbox' + (D.loading ? ' busy' : '') });
    var parts = [el('div', { class: 'crumbrow' }, [up, crumb, live.all])];
    if (D.entries.length > 7 || D.filter) parts.push(filterBox());   /* only a long list needs searching */
    parts.push(live.rows);
    return el('div', { class: 'card' }, parts);
  }

  function connectedView(frag) {
    frag.appendChild(el('div', { class: 'card ok' }, [el('div', { class: 'row split' }, [
      el('div', { class: 'grow' }, [
        el('div', { class: 'small muted', text: 'Connected to' }),
        el('strong', { dir: 'auto', text: D.name })
      ]),
      button('Disconnect', 'btn soft small', disconnect)
    ])]));
    if (!S.filesAccess) frag.appendChild(LS.permissionCard());
    var note = noteLine();
    if (note) frag.appendChild(note);
    var run = runCard();
    if (run) frag.appendChild(run);
    frag.appendChild(listCard());
    frag.appendChild(el('div', { class: 'card' }, [el('div', { class: 'row split' }, [
      el('div', { class: 'grow' }, [
        el('div', { class: 'small muted', text: 'Save to' }),
        el('div', { class: 'dest', dir: 'auto', text: LS.shown(D.dest) })
      ]),
      button('Change', 'btn soft small', changeDest)
    ])]));
    live.go = button('', 'btn wide', startDownload);
    var bar = el('div', { class: 'actionbar' }, [live.go]);
    bar.hidden = D.run !== 'idle';
    frag.appendChild(bar);
  }

  /* ---------- painting ---------- */
  function paintActions() {
    var count = checkedCount(), shown = visibleEntries();
    if (live.go) {
      live.go.textContent = !D.entries.length ? 'Nothing to download'
        : count ? 'Download ' + count + ' selected'
        : D.filter ? (shown.length ? 'Download ' + shown.length + ' shown' : 'Nothing matches')
        : 'Download everything here';
      live.go.disabled = !D.entries.length || D.loading || (!count && !shown.length);
    }
    if (live.all) {
      live.all.textContent = shown.length && shown.every(function (entry) { return D.checked[entry.path]; }) ? 'Clear' : 'Select all';
      live.all.disabled = !shown.length;
    }
  }

  function paintList() {
    if (!live.rows) return;
    var shown = visibleEntries();
    live.rows.textContent = '';
    if (!shown.length) live.rows.appendChild(el('div', { class: 'empty', text: D.entries.length ? 'No matches.' : 'Nothing here.' }));
    shown.forEach(function (entry) { live.rows.appendChild(entryRow(entry)); });
    paintActions();
  }

  function paintProgress() {
    if (!live.fill) return;
    var p = D.progress;
    if (!p) {
      live.fill.style.width = '0%';
      live.name.textContent = 'Starting…';
      live.text.textContent = '';
      return;
    }
    live.fill.style.width = (p.total ? Math.min(100, 100 * p.done / p.total) : 0).toFixed(1) + '%';
    live.name.textContent = p.name;
    live.text.textContent = LS.size(p.done) + ' of ' + LS.size(p.total) + (p.speed ? '  ·  ' + LS.size(p.speed) + '/s' : '') +
                            '  ·  file ' + p.index + ' of ' + p.count;
  }

  /* The device list is repainted in place, and its rows only when something changed, so typing below it is never disturbed. */
  function paintFinder() {
    var f = live.finder;
    if (!f) return;
    var list = foundList(), text, hint = '', busy = false;
    if (D.loading && D.pending && D.pending.action === 'connect') {
      var target = D.found[D.address.trim()];
      text = 'Connecting to ' + ((target && target.name) || D.address.trim()) + '…';
      busy = true;
    } else if (D.noNetwork) {
      text = 'No network found';
      hint = 'This phone does not seem to be on a Wi-Fi network. Join the same Wi-Fi as the other device.';
    } else if (list.length) {
      text = 'Found ' + list.length + (list.length === 1 ? ' device' : ' devices') + ' on your network';
    } else if (D.failures >= 2) {
      text = 'Could not search the network';
      hint = (D.lastError ? D.lastError + ' ' : '') + 'You can still type the address of the other device below.';
    } else if (D.emptyRounds >= 3) {
      text = 'No device found yet. Still looking…';
      hint = 'On the other device open LanShare, choose Share and press Start sharing. Both devices must be on the same Wi-Fi. ' +
             'If it is a Windows PC, LanShare there has to be allowed through Windows Firewall: it offers to do that when sharing starts.';
      busy = true;
    } else {
      text = 'Looking for devices on your network…';
      busy = true;
    }
    f.text.textContent = text;
    f.spin.hidden = !busy;
    f.hint.textContent = hint;
    f.hint.hidden = !hint;
    var signature = list.map(function (d) { return d.address + '|' + d.name + '|' + d.pin; }).join('\n');
    if (signature === f.sig) return;
    f.sig = signature;
    f.rows.textContent = '';
    f.rows.hidden = !list.length;
    list.slice(0, 6).forEach(function (device) {
      var row = el('div', { class: 'item tap', role: 'button' }, [
        icon('device', 'ficon dev'),
        el('div', { class: 'grow' }, [
          el('div', { class: 'name', dir: 'auto', text: device.name || 'LanShare device' }),
          el('div', { class: 'meta', dir: 'ltr', text: device.address + (device.pin ? '  ·  needs a PIN' : '') })
        ]),
        icon(device.pin ? 'lock' : 'chevron', 'muted')
      ]);
      row.addEventListener('click', function () { pick(device); });
      f.rows.appendChild(row);
    });
  }

  function render() {
    var root = LS.$('#screen-download');
    var scroll = root.scrollTop;
    root.textContent = '';
    live = {};
    var frag = document.createDocumentFragment();
    if (D.connected) {
      connectedView(frag);
    } else {
      connectView(frag);
      var run = runCard();
      if (run) frag.appendChild(run);
    }
    root.appendChild(frag);
    paintList();
    paintProgress();
    paintFinder();
    root.scrollTop = scroll;
    LS.updateBack();
  }

  document.addEventListener('visibilitychange', function () {
    if (document.hidden) stopScan(); else scheduleScan(100);
  });

  LS.screens.download = {
    init: function () {
      D.address = recents()[0] || '';
      D.dest = S.prefs.dest || (S.init && S.init.downloadDir) || '';
      render();
    },
    /* The app tells us what a download is doing when we come back to the screen. */
    restore: function (state) {
      var dl = state && state.dl;
      if (dl && dl.running) {
        if (D.run === 'idle') D.run = 'running';
        if (dl.event && dl.event.event === 'progress') D.progress = dl.event;
      } else if (dl && dl.event && dl.event.event !== 'progress') {
        var fresh = dl.event.ts && Date.now() - dl.event.ts < 30 * 60 * 1000;
        if (D.run !== 'idle' || (fresh && !D.result)) { D.run = 'idle'; D.progress = null; D.result = summarize(dl.event); }
      } else if (D.run === 'running' && dl && !dl.running) {
        D.run = 'idle';
      }
      render();
      /* while the screen was away the app may have dropped what a sweep reported: begin a fresh one */
      if (D.scanning) stopScan();
      scheduleScan(100);
    },
    /* The tab was switched: look for devices only while this one is showing. */
    tabChanged: function (name) {
      if (name === 'download') scheduleScan(50); else stopScan();
    },
    render: render,
    canGoUp: canGoUp,
    goUp: goUp,
    onNative: function (message) {
      if (message.type === 'browse') onBrowse(message);
      else if (message.type === 'dl') onDl(message.event);
      else if (message.type === 'scan') onScan(message);
    }
  };
})();
