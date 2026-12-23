/**
 * FarmPulse Malawi — Interactive Sidebar Shell & Quick-Jump Command Palette
 * Powers: collapse/expand rail, drag-to-resize edge, Left/Right dock swap,
 * animated accordions, mobile swipe-to-close, unclipped rail tooltips,
 * scroll progress hairline, and Ctrl+K Command Palette.
 */
(function () {
  'use strict';

  const KEY_COLLAPSED = 'fp-sb-collapsed';
  const KEY_WIDTH = 'fp-sb-width';
  const KEY_SIDE = 'fp-sb-side';
  const DEFAULT_WIDTH = 256;
  const MIN_WIDTH = 216;
  const MAX_WIDTH = 340;
  const SNAP_COLLAPSE_PX = 140;

  const root = document.documentElement;

  function playClick() {
    if (window.FarmPulseSound && typeof window.FarmPulseSound.playClick === 'function') {
      window.FarmPulseSound.playClick();
    }
  }

  function applyWidth(px) {
    const clamped = Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, Math.round(px)));
    root.style.setProperty('--sb-width', clamped + 'px');
    localStorage.setItem(KEY_WIDTH, String(clamped));
  }

  function setCollapsed(collapsed) {
    root.classList.toggle('sb-collapsed', collapsed);
    localStorage.setItem(KEY_COLLAPSED, collapsed ? '1' : '0');
    if (collapsed) {
      root.style.removeProperty('--sb-width');
      const d = document.getElementById('sidebar-farm-drawer');
      if (d) d.classList.add('hidden');
    } else {
      const saved = parseInt(localStorage.getItem(KEY_WIDTH) || String(DEFAULT_WIDTH), 10);
      root.style.setProperty('--sb-width', (isNaN(saved) ? DEFAULT_WIDTH : saved) + 'px');
    }
    const btn = document.getElementById('sb-collapse-btn');
    if (btn) {
      btn.setAttribute('aria-label', collapsed ? 'Expand sidebar (Ctrl+B)' : 'Collapse sidebar (Ctrl+B)');
      btn.setAttribute('title', collapsed ? 'Expand sidebar (Ctrl+B)' : 'Collapse sidebar (Ctrl+B)');
    }
    // Let Chart.js / Leaflet reflow smoothly after sidebar animation finishes
    setTimeout(function () {
      window.dispatchEvent(new Event('resize'));
    }, 300);
  }

  function toggleSidebarCollapse() {
    if (window.innerWidth < 1024) {
      const sidebar = document.getElementById('sidebar');
      if (sidebar && sidebar.classList.contains('-translate-x-full')) {
        if (typeof window.openSidebar === 'function') window.openSidebar();
      } else {
        if (typeof window.closeSidebar === 'function') window.closeSidebar();
      }
      return;
    }
    playClick();
    setCollapsed(!root.classList.contains('sb-collapsed'));
  }

  function toggleSidebarSide() {
    playClick();
    const isRight = !root.classList.contains('sb-right');
    root.classList.toggle('sb-right', isRight);
    localStorage.setItem(KEY_SIDE, isRight ? 'right' : 'left');
    // Flip mobile slide direction classes so mobile drawer slides from the active side
    const sidebar = document.getElementById('sidebar');
    if (sidebar && sidebar.classList.contains('-translate-x-full')) {
      sidebar.classList.remove('-translate-x-full');
      sidebar.classList.add('translate-x-full');
    } else if (sidebar && sidebar.classList.contains('translate-x-full')) {
      sidebar.classList.remove('translate-x-full');
      sidebar.classList.add('-translate-x-full');
    }
    const btn = document.getElementById('sb-dock-flip-btn');
    if (btn) {
      btn.setAttribute('title', isRight ? 'Move sidebar to left side' : 'Move sidebar to right side');
    }
    setTimeout(function () {
      window.dispatchEvent(new Event('resize'));
    }, 300);
  }

  // Expose globally for buttons
  window.toggleSidebarCollapse = toggleSidebarCollapse;
  window.toggleSidebarSide = toggleSidebarSide;

  window.toggleFarmDrawer = function () {
    playClick();
    const d = document.getElementById('sidebar-farm-drawer');
    if (d) d.classList.toggle('hidden');
  };

  window.toggleNavGroup = function (id, triggerBtn) {
    playClick();
    // If collapsed on desktop, expand first so user sees the submenu!
    if (window.innerWidth >= 1024 && root.classList.contains('sb-collapsed')) {
      setCollapsed(false);
    }
    const panel = document.getElementById(id);
    if (!panel) return;
    const isOpen = panel.classList.toggle('is-open');
    const btn = triggerBtn || document.querySelector('[aria-controls="' + id + '"]');
    if (btn) {
      btn.classList.toggle('is-open', isOpen);
      btn.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
    }
  };

  // Override mobile open/close to respect Left/Right side dock
  window.openSidebar = function () {
    const sidebar = document.getElementById('sidebar');
    const backdrop = document.getElementById('sidebar-backdrop');
    if (!sidebar || !backdrop) return;
    sidebar.classList.remove('-translate-x-full', 'translate-x-full');
    backdrop.classList.remove('hidden');
  };

  window.closeSidebar = function () {
    const sidebar = document.getElementById('sidebar');
    const backdrop = document.getElementById('sidebar-backdrop');
    if (!sidebar || !backdrop) return;
    sidebar.classList.add(root.classList.contains('sb-right') ? 'translate-x-full' : '-translate-x-full');
    backdrop.classList.add('hidden');
  };

  // ── Drag-to-Resize Edge Rail ─────────────────────────────────────────────
  function initResizer() {
    const resizer = document.getElementById('sb-resizer');
    if (!resizer) return;

    let dragging = false;

    resizer.addEventListener('pointerdown', function (e) {
      if (window.innerWidth < 1024) return;
      dragging = true;
      root.classList.add('sb-resizing');
      resizer.setPointerCapture(e.pointerId);
      e.preventDefault();
    });

    resizer.addEventListener('pointermove', function (e) {
      if (!dragging) return;
      const isRight = root.classList.contains('sb-right');
      const rawWidth = isRight ? window.innerWidth - e.clientX : e.clientX;
      if (rawWidth < SNAP_COLLAPSE_PX) {
        root.classList.add('sb-collapsed');
        root.style.removeProperty('--sb-width');
      } else {
        root.classList.remove('sb-collapsed');
        const clamped = Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, Math.round(rawWidth)));
        root.style.setProperty('--sb-width', clamped + 'px');
      }
    });

    function endDrag(e) {
      if (!dragging) return;
      dragging = false;
      root.classList.remove('sb-resizing');
      try { resizer.releasePointerCapture(e.pointerId); } catch (_) {}
      const isCollapsed = root.classList.contains('sb-collapsed');
      localStorage.setItem(KEY_COLLAPSED, isCollapsed ? '1' : '0');
      if (!isCollapsed) {
        const cur = parseInt(getComputedStyle(root).getPropertyValue('--sb-width'), 10);
        if (!isNaN(cur)) applyWidth(cur);
      }
      window.dispatchEvent(new Event('resize'));
    }

    resizer.addEventListener('pointerup', endDrag);
    resizer.addEventListener('pointercancel', endDrag);

    // Double-click edge resets width smoothly
    resizer.addEventListener('dblclick', function () {
      if (window.innerWidth < 1024) return;
      playClick();
      root.classList.remove('sb-collapsed');
      localStorage.setItem(KEY_COLLAPSED, '0');
      applyWidth(DEFAULT_WIDTH);
      setTimeout(function () { window.dispatchEvent(new Event('resize')); }, 300);
    });
  }

  // ── Mobile Swipe-to-Close Gesture ────────────────────────────────────────
  function initMobileSwipe() {
    const sidebar = document.getElementById('sidebar');
    if (!sidebar) return;
    let startX = 0;
    let startY = 0;
    sidebar.addEventListener('touchstart', function (e) {
      startX = e.touches[0].clientX;
      startY = e.touches[0].clientY;
    }, { passive: true });
    sidebar.addEventListener('touchend', function (e) {
      if (window.innerWidth >= 1024) return;
      const dx = e.changedTouches[0].clientX - startX;
      const dy = Math.abs(e.changedTouches[0].clientY - startY);
      if (dy > 60) return;
      const isRight = root.classList.contains('sb-right');
      if ((!isRight && dx < -55) || (isRight && dx > 55)) {
        window.closeSidebar();
      }
    }, { passive: true });
  }

  // ── Floating Unclipped Tooltips in Collapsed Rail Mode ───────────────────
  function initRailTooltips() {
    let tip = document.getElementById('sb-rail-tooltip');
    if (!tip) {
      tip = document.createElement('div');
      tip.id = 'sb-rail-tooltip';
      document.body.appendChild(tip);
    }

    const sidebar = document.getElementById('sidebar');
    if (!sidebar) return;

    function showTip(el) {
      if (window.innerWidth < 1024 || !root.classList.contains('sb-collapsed')) return;
      const label = el.getAttribute('data-sb-tip');
      if (!label) return;
      const rect = el.getBoundingClientRect();
      tip.textContent = label;
      tip.style.top = (rect.top + rect.height / 2) + 'px';
      if (root.classList.contains('sb-right')) {
        tip.style.left = 'auto';
        tip.style.right = (window.innerWidth - rect.left + 12) + 'px';
      } else {
        tip.style.right = 'auto';
        tip.style.left = (rect.right + 12) + 'px';
      }
      tip.classList.add('is-visible');
    }

    function hideTip() {
      tip.classList.remove('is-visible');
    }

    sidebar.querySelectorAll('[data-sb-tip]').forEach(function (el) {
      el.addEventListener('mouseenter', function () { showTip(el); });
      el.addEventListener('focus', function () { showTip(el); });
      el.addEventListener('mouseleave', hideTip);
      el.addEventListener('blur', hideTip);
    });
  }

  // ── Top Scroll Progress Hairline ─────────────────────────────────────────
  function initScrollProgress() {
    let bar = document.getElementById('fp-scroll-progress');
    if (!bar) {
      bar = document.createElement('div');
      bar.id = 'fp-scroll-progress';
      document.body.appendChild(bar);
    }
    let ticking = false;
    window.addEventListener('scroll', function () {
      if (ticking) return;
      ticking = true;
      requestAnimationFrame(function () {
        const doc = document.documentElement;
        const max = doc.scrollHeight - doc.clientHeight;
        const pct = max > 0 ? Math.min(100, Math.max(0, (doc.scrollTop / max) * 100)) : 0;
        bar.style.width = pct.toFixed(1) + '%';
        ticking = false;
      });
    }, { passive: true });
  }

  // ── Ctrl+K Quick-Jump Command Palette ────────────────────────────────────
  function collectCommands() {
    const items = [];
    const seen = new Set();
    const sidebar = document.getElementById('sidebar');
    if (sidebar) {
      sidebar.querySelectorAll('a[href]').forEach(function (a) {
        const href = a.getAttribute('href');
        if (!href || href === '#' || href.startsWith('javascript:')) return;
        const raw = (a.getAttribute('data-sb-tip') || a.textContent || '').replace(/\s+/g, ' ').trim();
        if (!raw || seen.has(href + '|' + raw)) return;
        seen.add(href + '|' + raw);
        const group = href.includes('switch') ? 'Switch Farm' :
                      href.includes('innovation') || href.includes('satellite') || href.includes('ussd') || href.includes('insurance') || href.includes('mlimi') ? 'Smart Ag' :
                      href.includes('admin') ? 'Governance' : 'Navigate';
        items.push({ label: raw, group: group, href: href });
      });
    }
    items.push({
      label: 'Toggle Sidebar Collapse (Ctrl+B)',
      group: 'Action',
      action: toggleSidebarCollapse
    });
    items.push({
      label: 'Swap Sidebar Side (Left / Right)',
      group: 'Action',
      action: toggleSidebarSide
    });
    items.push({
      label: 'Toggle Sunlight / Forest Theme',
      group: 'Action',
      action: function () {
        const tbtn = document.getElementById('theme-toggle-btn');
        if (tbtn) tbtn.click();
      }
    });
    return items;
  }

  function initCommandPalette() {
    const backdrop = document.createElement('div');
    backdrop.id = 'fp-cmd-backdrop';
    backdrop.innerHTML =
      '<div id="fp-cmd-dialog" role="dialog" aria-modal="true" aria-label="Quick Jump Palette">' +
        '<div class="fp-cmd-input-row">' +
          '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" style="color:#8FCB62;flex-shrink:0"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>' +
          '<input id="fp-cmd-input" type="text" placeholder="Jump to page, switch farm, or run an action…" autocomplete="off" />' +
          '<span class="sb-kbd">ESC</span>' +
        '</div>' +
        '<div id="fp-cmd-list"></div>' +
        '<div class="fp-cmd-footer">' +
          '<span>↑↓ Navigate &nbsp;·&nbsp; ↵ Open</span>' +
          '<span>FarmPulse Quick-Jump</span>' +
        '</div>' +
      '</div>';
    document.body.appendChild(backdrop);

    const input = document.getElementById('fp-cmd-input');
    const list = document.getElementById('fp-cmd-list');
    let allItems = [];
    let filtered = [];
    let selectedIdx = 0;

    function render() {
      list.innerHTML = '';
      if (!filtered.length) {
        const empty = document.createElement('div');
        empty.className = 'fp-cmd-item';
        empty.style.justifyContent = 'center';
        empty.style.opacity = '0.6';
        empty.textContent = 'No matching pages or actions.';
        list.appendChild(empty);
        return;
      }
      filtered.forEach(function (item, idx) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'fp-cmd-item' + (idx === selectedIdx ? ' is-selected' : '');
        const labelSpan = document.createElement('span');
        labelSpan.textContent = item.label;
        const grpSpan = document.createElement('span');
        grpSpan.className = 'fp-cmd-item-group';
        grpSpan.textContent = item.group;
        btn.appendChild(labelSpan);
        btn.appendChild(grpSpan);
        btn.addEventListener('click', function () { execute(item); });
        list.appendChild(btn);
      });
    }

    function execute(item) {
      closePalette();
      playClick();
      if (item.action) {
        item.action();
      } else if (item.href) {
        window.location.href = item.href;
      }
    }

    function filter() {
      const q = (input.value || '').trim().toLowerCase();
      filtered = q
        ? allItems.filter(function (it) {
            return it.label.toLowerCase().includes(q) || it.group.toLowerCase().includes(q);
          })
        : allItems;
      selectedIdx = 0;
      render();
    }

    function openPalette() {
      playClick();
      allItems = collectCommands();
      input.value = '';
      filter();
      backdrop.classList.add('is-open');
      setTimeout(function () { input.focus(); }, 30);
    }

    function closePalette() {
      backdrop.classList.remove('is-open');
    }

    window.openCommandPalette = openPalette;
    window.closeCommandPalette = closePalette;

    backdrop.addEventListener('click', function (e) {
      if (e.target === backdrop) closePalette();
    });
    input.addEventListener('input', filter);
    input.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        if (filtered.length) { selectedIdx = (selectedIdx + 1) % filtered.length; render(); }
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        if (filtered.length) { selectedIdx = (selectedIdx - 1 + filtered.length) % filtered.length; render(); }
      } else if (e.key === 'Enter' && filtered[selectedIdx]) {
        e.preventDefault();
        execute(filtered[selectedIdx]);
      } else if (e.key === 'Escape') {
        closePalette();
      }
    });

    // Global keyboard shortcuts
    document.addEventListener('keydown', function (e) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        if (backdrop.classList.contains('is-open')) closePalette();
        else openPalette();
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'b') {
        const tag = (document.activeElement && document.activeElement.tagName) || '';
        if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
        e.preventDefault();
        toggleSidebarCollapse();
      } else if (e.key === 'Escape') {
        closePalette();
      }
    });
  }

  // Close farm drawer on outside click
  document.addEventListener('click', function (e) {
    const drawer = document.getElementById('sidebar-farm-drawer');
    const wrap = document.getElementById('sidebar-farm-switcher');
    if (drawer && wrap && !wrap.contains(e.target)) {
      drawer.classList.add('hidden');
    }
  });

  document.addEventListener('DOMContentLoaded', function () {
    // Sync mobile transform direction if docked right
    if (root.classList.contains('sb-right')) {
      const sb = document.getElementById('sidebar');
      if (sb && sb.classList.contains('-translate-x-full')) {
        sb.classList.remove('-translate-x-full');
        sb.classList.add('translate-x-full');
      }
    }
    initResizer();
    initMobileSwipe();
    initRailTooltips();
    initScrollProgress();
    initCommandPalette();
  });
})();
