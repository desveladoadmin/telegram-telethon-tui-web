/* zpl_tabs.js — universal tab state + cache + prefetch v2.0 (2026-04-01) */
(function(w){
'use strict';

/* ═══ Cache ═══ */
const _c = new Map();
const _inf = new Map();
const DEFAULT_TTL = 30000;

const Cache = {
  get(key, ttl) {
    const e = _c.get(key);
    if (!e) return null;
    if (Date.now() - e.ts > (ttl || DEFAULT_TTL)) { _c.delete(key); return null; }
    return e.data;
  },
  set(key, data) { _c.set(key, { data, ts: Date.now() }); },
  del(key) { _c.delete(key); _inf.delete(key); },
  invalidate(pattern) {
    _c.forEach((_, k) => { if (k.includes(pattern)) _c.delete(k); });
  },
  async fetch(key, fetchFn, ttl) {
    const cached = this.get(key, ttl);
    if (cached !== null) return { data: cached, fresh: false };
    if (_inf.has(key)) return _inf.get(key).then(data => ({ data, fresh: false }));
    const p = fetchFn()
      .then(data => { this.set(key, data); _inf.delete(key); return data; })
      .catch(e  => { _inf.delete(key); throw e; });
    _inf.set(key, p);
    return p.then(data => ({ data, fresh: true }));
  },
  prefetch(key, fetchFn, ttl) {
    if (this.get(key, ttl) !== null || _inf.has(key)) return;
    this.fetch(key, fetchFn, ttl).catch(() => {});
  }
};

/* ═══ Unified Tab State API ═══
 *
 * Usage patterns:
 *   ZplTabs.save('master_main_tab', '#admin-settings')  — store tab
 *   ZplTabs.restore('master_main_tab')                   — get stored tab
 *   ZplTabs.wire('adminTabs', 'master_main_tab')         — auto-save on shown.bs.tab
 *   ZplTabs.activate('adminTabs', '#admin-settings')     — programmatically show tab
 *
 * This replaces ad-hoc localStorage calls scattered across templates.
 */
const Tabs = {
  save(key, value) {
    try { localStorage.setItem(key, value); } catch(e) {}
  },
  restore(key) {
    try { return localStorage.getItem(key) || ''; } catch(e) { return ''; }
  },
  clear(key) {
    try { localStorage.removeItem(key); } catch(e) {}
  },

  /* Wire a Bootstrap nav so it auto-saves active tab on switch */
  wire(navId, storageKey) {
    const nav = document.getElementById(navId);
    if (!nav) return;
    nav.querySelectorAll('[data-bs-toggle="tab"]').forEach(function(btn) {
      btn.addEventListener('shown.bs.tab', function() {
        const t = btn.getAttribute('data-bs-target') || '';
        if (t) Tabs.save(storageKey, t);
      });
    });
  },

  /* Activate a tab by hash, with optional fallback to stored value */
  activate(navId, hash) {
    const nav = document.getElementById(navId);
    if (!nav || !w.bootstrap || !w.bootstrap.Tab) return false;
    if (!hash) return false;
    const btn = nav.querySelector('[data-bs-target="' + hash + '"]');
    if (!btn) return false;
    bootstrap.Tab.getOrCreateInstance(btn).show();
    return true;
  },

  /* Restore tab from hash or localStorage */
  restoreOrHash(navId, storageKey, hashOverride) {
    const target = hashOverride || Tabs.restore(storageKey);
    return Tabs.activate(navId, target);
  }
};

/* ═══ Scoped href tab interceptor ═══
 * Only intercepts links inside containers with data-zpl-tab-intercept,
 * or links with data-zpl-tab attribute. Does NOT mutate history. */
function interceptHrefTabs() {
  document.addEventListener('click', function(e) {
    const a = e.target.closest('a[href]');
    if (!a) return;
    if (!a.hasAttribute('data-zpl-tab') && !a.closest('[data-zpl-tab-intercept]')) return;

    const href = a.getAttribute('href') || '';
    if (!href.startsWith('?') && !href.startsWith('#')) return;

    const url = new URL(href, location.href);
    const tabParam = url.searchParams.get('tab') || url.searchParams.get('tt') ||
                     url.searchParams.get('mt') || url.searchParams.get('st');
    if (!tabParam) return;

    const pane = document.getElementById('tp-' + tabParam) ||
                 document.getElementById('thin-' + tabParam) ||
                 document.getElementById('tab-' + tabParam) ||
                 document.getElementById(tabParam);
    if (!pane) return;

    e.preventDefault();
    const nav = a.closest('nav, ul, .tk-tabbar, [role=tablist]');
    if (nav) {
      nav.querySelectorAll('a, button').forEach(b => b.classList.remove('active','act'));
      a.classList.add('active');
    }
    const container = pane.parentElement;
    if (container) {
      container.querySelectorAll('.tab-pane, .tk-pane').forEach(p => {
        p.classList.remove('show','active','act');
      });
    }
    pane.classList.add('show','active','act');
    pane.dispatchEvent(new CustomEvent('zpl:tab:shown', { bubbles: true, detail: { tab: tabParam } }));
  });
}

/* ═══ Bootstrap tab cache wrapper ═══ */
function patchBootstrapTabs() {
  document.addEventListener('show.bs.tab', function(e) {
    const btn = e.target;
    const targetId = (btn.dataset.bsTarget || '').replace('#','') || (btn.getAttribute('href') || '').replace('#','');
    const pane = targetId ? document.getElementById(targetId) : null;
    if (!pane) return;
    const apiUrl = pane.dataset.apiUrl || btn.dataset.apiUrl;
    if (!apiUrl) return;
    Cache.prefetch(apiUrl, () => fetch(apiUrl, {credentials:'same-origin'}).then(r=>r.json()));
  });
}

/* ═══ Hover pre-fetch ═══ */
function setupHoverPrefetch() {
  let hoverTimer = null;
  document.addEventListener('mouseover', function(e) {
    const btn = e.target.closest('[data-prefetch-url]');
    if (!btn) return;
    clearTimeout(hoverTimer);
    hoverTimer = setTimeout(() => {
      const url = btn.dataset.prefetchUrl;
      if (url) Cache.prefetch(url, () => fetch(url,{credentials:'same-origin'}).then(r=>r.json()));
    }, 180);
  });
  document.addEventListener('mouseout', () => clearTimeout(hoverTimer));
}

/* ═══ Init ═══ */
function init() {
  interceptHrefTabs();
  patchBootstrapTabs();
  setupHoverPrefetch();
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init);
} else {
  init();
}

/* Public API */
w.ZplTabCache = Cache;
w.ZplTabs = Tabs;
})(window);


/* ═══ FAST TAB PRELOAD ═══ */
/* Preload tab pane content on mousedown (before click fires) for perceived instant switching */
(function() {
  document.addEventListener('mousedown', function(e) {
    var btn = e.target.closest('[data-bs-toggle="tab"], .tt[data-tab]');
    if (!btn) return;

    /* For Bootstrap tabs: trigger show immediately on mousedown */
    if (btn.hasAttribute('data-bs-toggle') && window.bootstrap && window.bootstrap.Tab) {
      e.preventDefault();
      bootstrap.Tab.getOrCreateInstance(btn).show();
    }

    /* For custom .tt tabs: activate immediately */
    if (btn.classList.contains('tt') && btn.dataset.tab) {
      var paneId = 'ap-' + btn.dataset.tab;
      var pane = document.getElementById(paneId);
      if (!pane) return;
      e.preventDefault();
      /* Deactivate siblings */
      var bar = btn.closest('.tk-tabbar');
      if (bar) bar.querySelectorAll('.tt').forEach(function(b) { b.classList.remove('act'); });
      btn.classList.add('act');
      /* Switch pane */
      var container = pane.parentElement;
      if (container) {
        container.querySelectorAll('.tk-pane').forEach(function(p) { p.classList.remove('act'); });
      }
      pane.classList.add('act');
    }
  }, true);
})();


/* ═══ TABLE PAGINATION ═══
 * Auto-paginate tables with class "zpl-paginate" or >50 rows
 * Usage: <table class="zpl-paginate" data-page-size="50">
 *   or: ZplPaginate.init(tableElement, pageSize)
 */
(function(w) {
  var Paginate = {
    init: function(table, pageSize) {
      pageSize = pageSize || 50;
      var tbody = table.querySelector('tbody');
      if (!tbody) return;
      var rows = Array.from(tbody.querySelectorAll('tr'));
      if (rows.length <= pageSize) return; // No pagination needed

      var shown = pageSize;
      var total = rows.length;

      // Hide excess rows
      for (var i = pageSize; i < total; i++) {
        rows[i].style.display = 'none';
      }

      // Add "Load More" button
      var wrapper = table.parentElement;
      var btn = document.createElement('button');
      btn.textContent = 'Load ' + Math.min(pageSize, total - shown) + ' more (' + shown + '/' + total + ')';
      btn.style.cssText = 'display:block;margin:6px auto;height:24px;padding:0 14px;border:1px solid #ddd;border-radius:3px;font-size:10.5px;font-weight:600;color:#387ed1;background:#fff;cursor:pointer';
      btn.addEventListener('click', function() {
        var end = Math.min(shown + pageSize, total);
        for (var i = shown; i < end; i++) {
          rows[i].style.display = '';
        }
        shown = end;
        if (shown >= total) {
          btn.remove();
        } else {
          btn.textContent = 'Load ' + Math.min(pageSize, total - shown) + ' more (' + shown + '/' + total + ')';
        }
      });
      if (wrapper) wrapper.appendChild(btn);
      else table.parentNode.insertBefore(btn, table.nextSibling);
    },

    autoInit: function() {
      // Auto-paginate tables with class or large row count
      document.querySelectorAll('table.zpl-paginate, .zpl-page table').forEach(function(t) {
        var size = parseInt(t.getAttribute('data-page-size') || '50', 10);
        var tbody = t.querySelector('tbody');
        if (tbody && tbody.querySelectorAll('tr').length > size) {
          Paginate.init(t, size);
        }
      });
    }
  };

  // Auto-init after DOM ready
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function() { Paginate.autoInit(); });
  } else {
    Paginate.autoInit();
  }

  // Re-init when Bootstrap tabs are shown (for tables in hidden panes)
  document.addEventListener('shown.bs.tab', function() {
    setTimeout(function() { Paginate.autoInit(); }, 100);
  });

  w.ZplPaginate = Paginate;
})(window);


/* === SEARCHABLE SELECT ===
 * Auto-enhances <select> with >8 options.
 * Adds type-to-filter dropdown. */
(function(w) {
  var _done = new WeakSet();
  function enhance(sel) {
    if (_done.has(sel) || sel.options.length <= 20 || sel.closest('[data-no-search]')) return;
    _done.add(sel);
    var wrap = document.createElement('div');
    wrap.style.cssText = 'position:relative;display:inline-block;width:100%';
    sel.parentNode.insertBefore(wrap, sel);
    wrap.appendChild(sel);
    var h = sel.offsetHeight || 26;
    var search = document.createElement('input');
    search.type = 'text';
    search.placeholder = 'Type to filter...';
    search.style.cssText = 'display:none;position:absolute;top:0;left:0;right:0;height:'+h+'px;padding:0 7px;border:1px solid #387ed1;border-radius:3px;font-size:11px;color:#303030;background:#fff;outline:none;z-index:10;box-sizing:border-box';
    wrap.appendChild(search);
    var opts = [];
    for (var i = 0; i < sel.options.length; i++) opts.push({v: sel.options[i].value, t: sel.options[i].textContent});
    var listDiv = null;
    function render(q) {
      if (!listDiv) return;
      listDiv.innerHTML = '';
      var ql = q.toLowerCase(), n = 0;
      for (var i = 0; i < opts.length; i++) {
        if (ql && opts[i].t.toLowerCase().indexOf(ql) === -1 && opts[i].v.toLowerCase().indexOf(ql) === -1) continue;
        if (++n > 80) { listDiv.innerHTML += '<div style="padding:4px 8px;font-size:10px;color:#999;text-align:center">...type more</div>'; break; }
        var d = document.createElement('div');
        d.style.cssText = 'padding:3px 8px;font-size:11px;color:#303030;cursor:pointer;white-space:nowrap;overflow:hidden;text-overflow:ellipsis';
        d.textContent = opts[i].t;
        d.dataset.v = opts[i].v;
        d.onmouseenter = function(){this.style.background='#f0f6ff'};
        d.onmouseleave = function(){this.style.background=''};
        d.onmousedown = function(e){e.preventDefault();sel.value=this.dataset.v;sel.dispatchEvent(new Event('change',{bubbles:true}));close()};
        listDiv.appendChild(d);
      }
      if (n === 0) listDiv.innerHTML = '<div style="padding:6px 8px;font-size:10px;color:#999;text-align:center">No matches</div>';
    }
    function open() {
      if (listDiv) listDiv.remove();
      listDiv = document.createElement('div');
      listDiv.style.cssText = 'position:absolute;top:'+(h+1)+'px;left:0;right:0;max-height:200px;overflow-y:auto;background:#fff;border:1px solid #ddd;border-top:none;border-radius:0 0 3px 3px;box-shadow:0 4px 12px rgba(0,0,0,.1);z-index:11;scrollbar-width:thin';
      wrap.appendChild(listDiv);
      render('');
    }
    function close() { search.style.display='none'; if(listDiv){listDiv.remove();listDiv=null;} }
    sel.addEventListener('mousedown', function(e) { e.preventDefault(); search.style.display='block'; search.value=''; search.focus(); open(); });
    search.addEventListener('input', function() { render(search.value); });
    search.addEventListener('keydown', function(e) {
      if (e.key==='Escape') close();
      else if (e.key==='Enter') { e.preventDefault(); if(listDiv){var f=listDiv.querySelector('div[data-v]');if(f){sel.value=f.dataset.v;sel.dispatchEvent(new Event('change',{bubbles:true}));}} close(); }
    });
    search.addEventListener('blur', function() { setTimeout(close, 150); });
  }
  function autoInit() { document.querySelectorAll('.zpl-page select, .tk select, .zterm-page select').forEach(enhance); }
  if (document.readyState==='loading') document.addEventListener('DOMContentLoaded', autoInit);
  else autoInit();
  document.addEventListener('shown.bs.tab', function(){setTimeout(autoInit,200)});
  w.ZplSearchSelect = {enhance:enhance, autoInit:autoInit};
})(window);
