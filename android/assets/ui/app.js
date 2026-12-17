/* LanShare for Android: shared helpers, tabs, the file picker and the bridge to the app.
   All text that comes from other devices is shown with textContent, never as HTML. */
(function () {
  'use strict';
  var LS = window.LS = { screens: {}, S: { tab: 'share', prefs: {}, filesAccess: false, notifications: true } };
  var S = LS.S;
  var A = window.Android;

  /* ---------- helpers ---------- */
  function $(selector, root) { return (root || document).querySelector(selector); }

  function el(tag, props, kids) {
    var node = document.createElement(tag);
    for (var key in (props || {})) {
      var value = props[key];
      if (value === false || value == null) continue;
      if (key === 'class') node.className = value;
      else if (key === 'text') node.textContent = value;
      else node.setAttribute(key, value === true ? '' : value);
    }
    (kids || []).forEach(function (kid) {
      if (kid == null || kid === false) return;
      node.appendChild(typeof kid === 'string' ? document.createTextNode(kid) : kid);
    });
    return node;
  }

  var PATHS = {
    upload: 'M11 16V7.8L7.7 11.1 6.3 9.7 12 4l5.7 5.7-1.4 1.4L13 7.8V16zM5 18h14v2H5z',
    download: 'M13 4v8.2l3.3-3.3 1.4 1.4L12 16l-5.7-5.7 1.4-1.4L11 12.2V4zM5 18h14v2H5z',
    folder: 'M10 4H4a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-8z',
    file: 'M6 2h8l6 6v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2zm7 1.5V9h5.5z',
    back: 'M20 11H7.8l5.6-5.6L12 4l-8 8 8 8 1.4-1.4L7.8 13H20z',
    chevron: 'M9 6l6 6-6 6-1.4-1.4L12.2 12 7.6 7.4z',
    check: 'M9.5 16.2L5.3 12l-1.4 1.4 5.6 5.6L20.1 8.4 18.7 7z',
    close: 'M19 6.4L17.6 5 12 10.6 6.4 5 5 6.4 10.6 12 5 17.6 6.4 19 12 13.4 17.6 19 19 17.6 13.4 12z',
    copy: 'M16 1H4a2 2 0 0 0-2 2v14h2V3h12zm3 4H8a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2zm0 16H8V7h11z',
    plus: 'M19 13h-6v6h-2v-6H5v-2h6V5h2v6h6z',
    logo: 'M8 3.5L4.2 8h2.6v9h2.4V8h2.6zM16 20.5l3.8-4.5h-2.6V7h-2.4v9h-2.6z',
    device: 'M4 6h18V4H4c-1.1 0-2 .9-2 2v11H0v3h14v-3H4V6zm19 2h-6c-.55 0-1 .45-1 1v10c0 .55.45 1 1 1h6c.55 0 1-.45 1-1V9c0-.55-.45-1-1-1zm-1 9h-4v-7h4v7z',
    lock: 'M18 8h-1V6c0-2.76-2.24-5-5-5S7 3.24 7 6v2H6c-1.1 0-2 .9-2 2v10c0 1.1.9 2 2 2h12c1.1 0 2-.9 2-2V10c0-1.1-.9-2-2-2zm-6 9c-1.1 0-2-.9-2-2s.9-2 2-2 2 .9 2 2-.9 2-2 2zm3.1-9H8.9V6c0-1.71 1.39-3.1 3.1-3.1 1.71 0 3.1 1.39 3.1 3.1v2z',
    search: 'M15.5 14h-.79l-.28-.27A6.471 6.471 0 0 0 16 9.5 6.5 6.5 0 1 0 9.5 16c1.61 0 3.09-.59 4.23-1.57l.27.28v.79l5 4.99L20.49 19l-4.99-5zm-6 0C7.01 14 5 11.99 5 9.5S7.01 5 9.5 5 14 7.01 14 9.5 11.99 14 9.5 14z'
  };

  function icon(name, cls) {
    var span = el('span', { class: cls || '' });
    span.innerHTML = '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="' + PATHS[name] + '"/></svg>';
    return span;
  }

  function size(bytes) {
    if (bytes < 1024) return bytes + ' B';
    var units = ['KB', 'MB', 'GB', 'TB'], i = -1;
    do { bytes /= 1024; i++; } while (bytes >= 1024 && i < 3);
    return (bytes >= 100 ? bytes.toFixed(0) : bytes.toFixed(1)) + ' ' + units[i];
  }

  function clock(stamp) {
    var d = stamp ? new Date(stamp) : new Date();
    if (isNaN(d.getTime())) d = new Date();
    return ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2);
  }

  /* A path as people think of it: the phone's main storage is "Internal storage". */
  function friendly(path) {
    return String(path || '').replace(/^\/storage\/emulated\/0(?=\/|$)/, 'Internal storage');
  }

  /* A path for showing: lines may break after a slash (and only there, when it fits). */
  function shown(path) { return friendly(path).replace(/\//g, '/\u200b'); }

  /* True when a name starts with a right-to-left letter (Arabic, Hebrew...), so its row can line up on the right. */
  function rtl(text) {
    var m = /[A-Za-z\u00C0-\u024F\u0590-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFF]/.exec(String(text || ''));
    return !!m && /[\u0590-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFF]/.test(m[0]);
  }

  var toastTimer = 0;
  function toast(message) {
    var box = $('#toast');
    box.textContent = message;
    box.className = 'show';
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { box.className = ''; }, 2600);
  }

  /* Calls into the app. Everything crosses the bridge as a string; most answers are JSON. */
  function ask(fn) {
    try {
      var out = fn();
      return typeof out === 'string' && out ? JSON.parse(out) : out;
    } catch (error) {
      return { ok: false, error: String((error && error.message) || error) };
    }
  }

  function savePrefs() { ask(function () { return A.savePrefs(JSON.stringify(S.prefs)); }); }

  /* Ask for the notification permission once (Android 13+); sharing keeps working without it. */
  var askedNotifications = false;
  function ensureNotifications() {
    if (S.notifications || askedNotifications) return;
    askedNotifications = true;
    ask(function () { return A.askNotifications(); });
  }

  LS.$ = $; LS.el = el; LS.icon = icon; LS.size = size; LS.clock = clock; LS.toast = toast;
  LS.friendly = friendly; LS.shown = shown; LS.rtl = rtl; LS.ensureNotifications = ensureNotifications;
  LS.ask = ask; LS.savePrefs = savePrefs; LS.bridge = A;
  LS.check = function (on) { return el('span', { class: 'check' + (on ? ' on' : '') }, [icon('check')]); };

  /* ---------- tabs and back button ---------- */
  var backEnabled = null;
  function updateBack() {
    var want = !!picker || (S.tab === 'download' && LS.screens.download.canGoUp());
    if (want !== backEnabled) {
      backEnabled = want;
      ask(function () { return A.setBack(want); });
    }
  }
  LS.updateBack = updateBack;

  function showTab(name) {
    S.tab = name;
    ['share', 'download'].forEach(function (key) {
      $('#screen-' + key).className = 'screen' + (key === name ? ' active' : '');
      $('#tab-' + key).className = 'tab' + (key === name ? ' active' : '');
    });
    ['share', 'download'].forEach(function (key) {
      var screen = LS.screens[key];
      if (screen && screen.tabChanged) screen.tabChanged(name);
    });
    updateBack();
  }
  LS.showTab = showTab;

  /* ---------- the picker (folders and files on this phone) ---------- */
  var picker = null;

  function closePicker() {
    stopSearch();
    picker = null;
    $('#picker').hidden = true;
    updateBack();
  }

  function showRoots() {
    clearSearch();
    picker.path = null;
    picker.parent = null;
    picker.entries = picker.roots.map(function (root) { return { name: root.name, path: root.path, dir: true, size: 0 }; });
    renderPicker();
  }

  function openDir(path) {
    var reply = ask(function () { return A.listDir(path); });
    if (!reply || reply.ok === false) {
      toast((reply && reply.error) || 'Could not open that folder');
      return;
    }
    clearSearch();
    picker.path = reply.path;
    picker.parent = reply.parent;
    picker.entries = reply.entries;
    picker.truncated = !!reply.truncated;
    renderPicker();
    $('#picker-list').scrollTop = 0;
  }

  function crumbsFor() {
    var out = [];
    if (picker.roots.length > 1 || picker.path === null) out.push({ label: 'Storage', path: null });
    if (picker.path === null) return out;
    var root = picker.roots.filter(function (r) { return picker.path === r.path || picker.path.indexOf(r.path + '/') === 0; })[0];
    var at = root ? root.path : '';
    out.push({ label: root ? root.name : '/', path: root ? root.path : '/' });
    if (root) {
      picker.path.slice(root.path.length).split('/').filter(Boolean).forEach(function (part) {
        at += '/' + part;
        out.push({ label: part, path: at });
      });
    }
    return out;
  }

  function pickedCount() { return Object.keys(picker.picked).length; }

  function renderFooter() {
    var button = $('#picker-ok');
    if (picker.mode === 'files') {
      var n = pickedCount();
      button.textContent = n ? 'Add ' + n + (n === 1 ? ' file' : ' files') : 'Tick the files to add';
      button.disabled = n === 0;
    } else {
      button.textContent = picker.mode === 'dest' ? 'Save here' : 'Share this folder';
      button.disabled = picker.path === null;
    }
  }

  function renderPicker() {
    $('#picker-title').textContent = picker.title;
    $('#picker-search').placeholder = picker.path === null ? 'Search everywhere' : 'Search in this folder';
    var crumbs = $('#picker-crumbs');
    crumbs.textContent = '';
    crumbsFor().forEach(function (crumb, index) {
      if (index) crumbs.appendChild(el('span', { class: 'sep', text: '›' }));
      var button = el('button', { text: crumb.label, dir: 'auto' });
      button.addEventListener('click', function () {
        if (crumb.path === null) showRoots(); else openDir(crumb.path);
      });
      crumbs.appendChild(button);
    });
    crumbs.scrollLeft = crumbs.scrollWidth;
    renderList();
  }

  /* What the list shows: the folder, or - while something is typed in the search box - the matches in this
     folder (instantly) followed by the ones the app finds below it. */
  function words(text) { return String(text).toLowerCase().split(/\s+/).filter(Boolean); }

  function hasAll(name, wanted) {
    var lower = String(name).toLowerCase();
    return wanted.every(function (word) { return lower.indexOf(word) >= 0; });
  }

  function listedEntries() {
    var usable = function (entry) { return entry.dir || picker.mode === 'files'; };
    if (!picker.query) return picker.entries.filter(usable);
    var wanted = words(picker.query), seen = {}, out = [];
    picker.entries.forEach(function (entry) {
      if (usable(entry) && hasAll(entry.name, wanted)) { seen[entry.path] = true; out.push(entry); }
    });
    picker.remote.forEach(function (entry) {
      if (!seen[entry.path] && usable(entry)) { seen[entry.path] = true; out.push(entry); }
    });
    return out;
  }

  /* Where a search result lives, relative to the folder being searched. */
  function whereIs(entry) {
    var parent = entry.parent;
    if (!parent || parent === picker.path) return '';
    if (picker.path && parent.indexOf(picker.path + '/') === 0) return parent.slice(picker.path.length + 1);
    return friendly(parent);
  }

  function renderList() {
    var list = $('#picker-list');
    var scroll = list.scrollTop;
    list.textContent = '';
    var shown = listedEntries();
    var capped = shown.length > 400;
    if (capped) shown = shown.slice(0, 400);
    if (!shown.length && !picker.searching) {
      list.appendChild(el('div', { class: 'empty', text: picker.query ? 'No matches.' : picker.mode === 'files' ? 'Nothing here.' : 'No folders here.' }));
    }
    shown.forEach(function (entry) {
      var selectable = !entry.dir && picker.mode === 'files';
      var mark = selectable ? LS.check(!!picker.picked[entry.path]) : (entry.dir ? icon('chevron', 'muted') : null);
      var where = whereIs(entry);
      var row = el('div', { class: 'item tap', role: 'button' }, [
        icon(entry.dir ? 'folder' : 'file', 'ficon' + (entry.dir ? '' : ' file')),
        el('div', { class: 'grow' + (rtl(entry.name) ? ' rtl' : '') }, [
          el('div', { class: 'name', dir: 'auto', text: entry.name }),
          el('div', { class: 'meta', text: entry.dir ? 'Folder' : size(entry.size) }),
          where ? el('div', { class: 'where', text: where }) : null
        ]),
        mark
      ]);
      row.addEventListener('click', function () {
        if (entry.dir) { openDir(entry.path); return; }
        if (!selectable) return;
        if (picker.picked[entry.path]) delete picker.picked[entry.path]; else picker.picked[entry.path] = entry;
        mark.className = 'check' + (picker.picked[entry.path] ? ' on' : '');
        renderFooter();
      });
      list.appendChild(row);
    });
    if (picker.searching) list.appendChild(el('div', { class: 'searching' }, [el('span', { class: 'spin' }), el('span', { text: ' Searching…' })]));
    if (picker.searchNote) list.appendChild(el('div', { class: 'empty small', text: picker.searchNote }));
    else if (picker.query && (picker.cut || capped)) list.appendChild(el('div', { class: 'empty small', text: 'Showing only the first matches. Type more to narrow it down.' }));
    if (picker.truncated && !picker.query) list.appendChild(el('div', { class: 'empty small', text: 'Only the first items are shown.' }));
    list.scrollTop = scroll;
    renderFooter();
  }

  /* ---------- searching in the picker ---------- */
  var searchTimer = 0;
  var searchSeq = Math.floor(Date.now() / 1000) % 1000000;

  function endSearch() {                 /* stops a search that is running, in the app too */
    if (!picker) return;
    if (picker.searchId) ask(function () { return A.cancelSearch(); });
    picker.searchId = 0;
    picker.searching = false;
  }

  function stopSearch() {
    clearTimeout(searchTimer);
    endSearch();
  }

  function clearSearch() {
    stopSearch();
    if (!picker) return;
    picker.query = ''; picker.remote = []; picker.cut = false; picker.searchNote = '';
    $('#picker-search').value = '';
    $('#picker-search-clear').hidden = true;
  }

  function onSearchInput() {
    var input = $('#picker-search');
    $('#picker-search-clear').hidden = !input.value;
    if (!picker) return;
    stopSearch();
    picker.query = input.value.trim();
    picker.remote = []; picker.cut = false; picker.searchNote = '';
    if (picker.query) {
      picker.searching = true;           /* shown at once; the app is asked after a short pause in typing */
      searchTimer = setTimeout(startSearch, 250);
    }
    renderList();
  }

  function startSearch() {
    if (!picker || !picker.query) return;
    searchSeq += 1;
    var id = picker.searchId = searchSeq;
    var request = { root: picker.path || '', query: picker.query, dirsOnly: picker.mode !== 'files' };
    var reply = ask(function () { return A.search(id, JSON.stringify(request)); });
    if (!reply || reply.ok === false) {
      picker.searchId = 0;
      picker.searching = false;
      picker.searchNote = (reply && reply.error) || 'Could not search.';
      renderList();
      return;
    }
    /* if the screen was away when the app finished, no last message arrives: do not search forever */
    setTimeout(function () {
      if (picker && picker.searchId === id && picker.searching) { picker.searching = false; renderList(); }
    }, 12000);
  }

  function onSearch(message) {
    if (!picker || message.id !== picker.searchId) return;
    var known = {};
    picker.remote.forEach(function (entry) { known[entry.path] = true; });
    (message.items || []).forEach(function (entry) {
      if (entry && typeof entry.path === 'string' && !known[entry.path]) { known[entry.path] = true; picker.remote.push(entry); }
    });
    if (message.done) { picker.searching = false; picker.searchId = 0; picker.cut = !!message.truncated; }
    renderList();
  }

  /* options: mode ('folder' | 'files' | 'dest'), title, start (path), onDone(entries) */
  LS.pick = function (options) {
    var roots = ask(function () { return A.roots(); });
    picker = { mode: options.mode, title: options.title, onDone: options.onDone, picked: {}, path: null, parent: null,
               entries: [], roots: Array.isArray(roots) ? roots : [], query: '', remote: [], searching: false, searchId: 0,
               cut: false, searchNote: '' };
    $('#picker-search').value = '';
    $('#picker-search-clear').hidden = true;
    $('#picker').hidden = false;
    if (options.start) openDir(options.start);
    else if (picker.roots.length === 1) openDir(picker.roots[0].path);
    else showRoots();
    updateBack();
  };

  function pickerBack() {
    if (picker.query) { clearSearch(); renderList(); return; }
    if (picker.path === null) closePicker();
    else if (picker.parent) openDir(picker.parent);
    else if (picker.roots.length > 1) showRoots();
    else closePicker();
  }

  LS.back = function () {
    if (picker) { pickerBack(); return; }
    if (S.tab === 'download' && LS.screens.download.canGoUp()) LS.screens.download.goUp();
  };

  /* ---------- messages from the app ---------- */
  LS.native = function (message) {
    try {
      if (message.type === 'perm') {
        S.filesAccess = !!message.filesAccess;
        S.notifications = message.notifications !== false;
        LS.screens.share.render();
        LS.screens.download.render();
      } else if (message.type === 'share' || message.type === 'shareEvent') {
        LS.screens.share.onNative(message);
      } else if (message.type === 'browse' || message.type === 'dl' || message.type === 'scan') {
        LS.screens.download.onNative(message);
      } else if (message.type === 'search') {
        onSearch(message);
      }
    } catch (error) {
      if (window.console) console.log('LanShare UI: ' + error);
    }
  };

  /* The app calls this when the phone switches between light and dark mode. */
  LS.setTheme = function (dark) {
    document.documentElement.setAttribute('data-theme', dark ? 'dark' : 'light');
  };

  LS.resync = function () {
    var state = ask(function () { return A.getState(); }) || {};
    LS.screens.share.restore(state);
    LS.screens.download.restore(state);
  };

  /* ---------- start ---------- */
  function boot() {
    var init = ask(function () { return A.getInit(); });
    if (!init || init.ok === false) {
      document.body.textContent = 'LanShare could not start: ' + ((init && init.error) || 'the app engine is missing.');
      return;
    }
    S.init = init;
    S.prefs = init.prefs || {};
    S.filesAccess = !!init.filesAccess;
    S.notifications = init.notifications !== false;
    document.documentElement.setAttribute('data-theme', init.dark ? 'dark' : 'light');
    $('#logo').appendChild(icon('logo'));
    $('#tab-share .ico').appendChild(icon('upload'));
    $('#tab-download .ico').appendChild(icon('download'));
    $('#picker-back').appendChild(icon('back'));
    $('#picker-back').addEventListener('click', closePicker);
    $('#picker-search-icon').appendChild(icon('search'));
    $('#picker-search-clear').appendChild(icon('close'));
    $('#picker-search').addEventListener('input', onSearchInput);
    $('#picker-search').addEventListener('keydown', function (e) { if (e.key === 'Enter') e.target.blur(); });
    $('#picker-search-clear').addEventListener('click', function () {
      clearSearch();
      renderList();
      $('#picker-search').focus();
    });
    $('#picker-ok').addEventListener('click', function () {
      var chosen = picker.mode === 'files'
        ? Object.keys(picker.picked).map(function (key) { return picker.picked[key]; })
        : [{ name: picker.path.split('/').pop() || picker.path, path: picker.path, dir: true, size: 0 }];
      var done = picker.onDone;
      closePicker();
      if (done) done(chosen);
    });
    $('#tab-share').addEventListener('click', function () { showTab('share'); });
    $('#tab-download').addEventListener('click', function () { showTab('download'); });
    LS.screens.share.init();
    LS.screens.download.init();
    showTab('share');
    LS.resync();
  }
  LS.boot = boot;
  document.addEventListener('DOMContentLoaded', function () { boot(); });
})();
