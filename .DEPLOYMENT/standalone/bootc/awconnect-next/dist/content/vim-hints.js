/* global chrome, window, document, location, getComputedStyle, requestAnimationFrame, cancelAnimationFrame, setTimeout, URL */
// Vim Link-Hint Mode (R1: `f` current tab, `F` new tab) for awconnect-next.
// Uses globalThis.__awcObsidian (obsidian-core.js) closed Shadow DOM, adoptedStyleSheets,
// and el()/textContent (Trusted Types safe, zero innerHTML).
;(function () {
  'use strict'

  const obsidian = globalThis.__awcObsidian
  if (!obsidian) return
  if (globalThis.__awcVimHintsInit) return
  globalThis.__awcVimHintsInit = true

  const DEFAULT_HINT_ALPHABET = 'ASDFJKLGHQWERTYUIOPZXCVBNM'
  const PRIORITY_PAIRS = [
    'AS', 'DF', 'JK', 'SA', 'FD', 'KJ',
    'SD', 'FJ', 'KL', 'DS', 'JF', 'LK',
    'AF', 'AJ', 'AK', 'AL', 'SL', 'DL', 'FL',
    'JA', 'JS', 'JD', 'KA', 'KS', 'KD', 'KF',
    'LA', 'LS', 'LD', 'LF',
  ]
  const HOST_ID = 'awc-vim-hints-host'
  const TARGET_SELECTOR = [
    'a[href]',
    'button',
    'input:not([type="hidden"])',
    'select',
    'textarea',
    'summary',
    '[role="button"]',
    '[role="link"]',
    '[role="menuitem"]',
    '[role="tab"]',
    '[role="checkbox"]',
    '[role="switch"]',
    '[role="radio"]',
    '[role="option"]',
    '[tabindex]:not([tabindex="-1"])',
    '[contenteditable="true"]',
    '[contenteditable=""]',
    'label[for]',
    '[onclick]',
  ].join(',')

  const NON_CLICK_TEXT_INPUTS = new Set(['', 'text', 'search', 'email', 'url', 'tel', 'number', 'password'])

  const HINT_CSS = `
.awc-vh-layer {
  position: fixed;
  inset: 0;
  pointer-events: none;
}
.awc-vh-badge {
  position: fixed;
  display: inline-flex;
  align-items: center;
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--awc-obs-surface);
  border: 1px solid var(--awc-obs-border-strong);
  font-family: var(--awc-obs-font-mono);
  font-size: 11px;
  font-weight: 700;
  line-height: 1.35;
  letter-spacing: 0.05em;
  color: var(--awc-obs-text);
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.58);
  pointer-events: none;
}
.awc-vh-badge.is-match {
  border-color: var(--awc-obs-accent);
  background: var(--awc-obs-bg);
}
.awc-vh-badge-typed {
  color: rgba(237, 239, 245, 0.42);
}
.awc-vh-badge-rest {
  color: var(--awc-obs-accent);
}
.awc-vh-ring {
  position: fixed;
  border: 1px solid var(--awc-obs-accent);
  background: var(--awc-obs-accent-dim);
  border-radius: 3px;
  pointer-events: none;
}
.awc-vh-hud {
  position: fixed;
  right: 16px;
  bottom: 16px;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 7px 11px;
  border-radius: 7px;
  background: rgba(12, 14, 19, 0.94);
  border: 1px solid var(--awc-obs-border-strong);
  backdrop-filter: blur(12px);
  font-family: var(--awc-obs-font-sans);
  font-size: 12px;
  color: var(--awc-obs-text);
  box-shadow: 0 10px 28px rgba(0, 0, 0, 0.6);
  pointer-events: auto;
}
.awc-vh-mode {
  font-family: var(--awc-obs-font-mono);
  font-size: 11px;
  font-weight: 600;
  color: var(--awc-obs-accent);
}
.awc-vh-count {
  font-family: var(--awc-obs-font-mono);
  font-size: 11px;
  color: var(--awc-obs-muted);
}
.awc-vh-buf {
  font-family: var(--awc-obs-font-mono);
  font-size: 11px;
  font-weight: 600;
  color: var(--awc-obs-text);
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--awc-obs-bg);
  border: 1px solid var(--awc-obs-border);
}
.awc-vh-cancel {
  cursor: pointer;
  padding: 2px 7px;
  border-radius: 4px;
  background: var(--awc-obs-surface-2);
  border: 1px solid var(--awc-obs-border);
  color: var(--awc-obs-muted);
  font-family: var(--awc-obs-font-mono);
  font-size: 11px;
}
.awc-vh-cancel:hover {
  border-color: var(--awc-obs-accent);
  color: var(--awc-obs-text);
}
`

  let active = false
  let modeNewTab = false
  let buffer = ''
  let hints = []
  let overlay = null
  let rafId = 0

  function generateHintCodes(count) {
    if (!Number.isFinite(count) || count <= 0) return []
    const chars = DEFAULT_HINT_ALPHABET.split('')
    const pairs = []
    const seen = new Set()
    for (const pair of PRIORITY_PAIRS) {
      if (!seen.has(pair)) {
        seen.add(pair)
        pairs.push(pair)
      }
    }
    for (const c1 of chars) {
      for (const c2 of chars) {
        const code = c1 + c2
        if (!seen.has(code)) {
          seen.add(code)
          pairs.push(code)
        }
      }
    }
    const shortQueue = pairs.slice()
    const expandedQueue = []
    while (shortQueue.length + expandedQueue.length < count) {
      const prefix = shortQueue.length > 0 ? shortQueue.pop() : expandedQueue.shift()
      for (const ch of chars) expandedQueue.push(prefix + ch)
    }
    return [...shortQueue, ...expandedQueue].slice(0, count)
  }

  function styleOf(node) {
    try {
      return typeof getComputedStyle === 'function' ? getComputedStyle(node) : null
    } catch {
      return null
    }
  }

  function isHiddenOrDisabled(node) {
    if (!node || typeof node !== 'object') return true
    if (node.disabled === true || node.inert === true) return true
    if (typeof node.getAttribute === 'function') {
      if (node.getAttribute('disabled') !== null) return true
      if (node.getAttribute('hidden') !== null) return true
      if (node.getAttribute('inert') !== null) return true
      if (String(node.getAttribute('aria-disabled') || '').toLowerCase() === 'true') return true
      if (String(node.getAttribute('aria-hidden') || '').toLowerCase() === 'true') return true
    }
    return false
  }

  function isElementVisible(node, vw, vh) {
    let cur = node
    let hops = 0
    while (cur && hops < 32) {
      if (cur.id === HOST_ID) return false
      if (isHiddenOrDisabled(cur)) return false
      const st = styleOf(cur)
      if (st) {
        if (st.display === 'none' || st.visibility === 'hidden' || st.visibility === 'collapse') return false
        if (st.opacity !== '' && Number(st.opacity) <= 0) return false
      }
      if (cur.parentElement) {
        cur = cur.parentElement
      } else if (typeof cur.getRootNode === 'function') {
        const root = cur.getRootNode()
        cur = root && root.host ? root.host : null
      } else {
        cur = null
      }
      hops++
    }

    if (typeof node.getClientRects === 'function') {
      const rects = node.getClientRects()
      if (!rects || rects.length === 0) return false
    }
    if (typeof node.getBoundingClientRect !== 'function') return false
    const rect = node.getBoundingClientRect()
    if (!rect || rect.width <= 0 || rect.height <= 0) return false
    if (rect.bottom <= 0 || rect.top >= vh || rect.right <= 0 || rect.left >= vw) return false
    return rect
  }

  function collectClickable(root, out, seen, depth) {
    if (!root || depth > 8 || typeof root.querySelectorAll !== 'function') return
    let matches = []
    try {
      matches = root.querySelectorAll(TARGET_SELECTOR)
    } catch {
      matches = []
    }
    for (const node of matches) {
      if (!node || seen.has(node)) continue
      seen.add(node)
      out.push(node)
    }
    let all = []
    try {
      all = root.querySelectorAll('*')
    } catch {
      all = []
    }
    for (const node of all) {
      if (node && node.shadowRoot && node.id !== HOST_ID) {
        collectClickable(node.shadowRoot, out, seen, depth + 1)
      }
    }
  }

  function gatherTargets() {
    const vw = Number(window.innerWidth) || 1280
    const vh = Number(window.innerHeight) || 720
    const raw = []
    collectClickable(document, raw, new Set(), 0)
    const visible = []
    for (let i = 0; i < raw.length; i++) {
      const elNode = raw[i]
      const rect = isElementVisible(elNode, vw, vh)
      if (!rect) continue
      visible.push({ el: elNode, rect, index: i })
    }
    visible.sort((a, b) => {
      const rowDiff = Math.round(a.rect.top / 8) - Math.round(b.rect.top / 8)
      if (rowDiff !== 0) return rowDiff
      const leftDiff = a.rect.left - b.rect.left
      return leftDiff !== 0 ? leftDiff : a.index - b.index
    })
    const codes = generateHintCodes(visible.length)
    return visible.map((item, idx) => ({
      el: item.el,
      rect: item.rect,
      code: codes[idx],
    }))
  }

  function resolveHttpUrl(rawHref) {
    if (typeof rawHref !== 'string' || !rawHref.trim()) return null
    try {
      const base = typeof location !== 'undefined' && location.href ? location.href : undefined
      const parsed = base ? new URL(rawHref.trim(), base) : new URL(rawHref.trim())
      if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null
      return parsed.href
    } catch {
      return null
    }
  }

  function findLinkHref(node) {
    if (!node) return null
    if (typeof node.getAttribute === 'function') {
      const own = resolveHttpUrl(node.getAttribute('href'))
      if (own) return own
    }
    if (typeof node.closest === 'function') {
      const anchor = node.closest('a[href]')
      if (anchor && typeof anchor.getAttribute === 'function') {
        return resolveHttpUrl(anchor.getAttribute('href'))
      }
    }
    return null
  }

  function activateCurrentTab(node) {
    if (!node || node.isConnected === false) return
    const tag = String(node.tagName || '').toUpperCase()
    if (tag === 'TEXTAREA' || (node.isContentEditable === true)) {
      if (typeof node.focus === 'function') node.focus()
      return
    }
    if (tag === 'INPUT') {
      const inputType = String(node.type || (node.getAttribute && node.getAttribute('type')) || '').toLowerCase()
      if (NON_CLICK_TEXT_INPUTS.has(inputType)) {
        if (typeof node.focus === 'function') node.focus()
        return
      }
    }
    try {
      if (typeof node.focus === 'function') node.focus({ preventScroll: true })
    } catch {
      /* unfocusable target */
    }
    if (typeof node.click === 'function') node.click()
  }

  function openNewTab(url, fallbackNode) {
    if (typeof chrome !== 'undefined' && chrome.runtime && typeof chrome.runtime.sendMessage === 'function') {
      try {
        chrome.runtime.sendMessage({ type: 'ux:hints:open-tab', url, active: true }, (res) => {
          const err = chrome.runtime.lastError
          if (err || !res || res.ok !== true) {
            if (typeof window.open === 'function') {
              const opened = window.open(url, '_blank', 'noopener,noreferrer')
              if (!opened && fallbackNode) activateCurrentTab(fallbackNode)
            }
          }
        })
        return
      } catch {
        /* fall through to window.open */
      }
    }
    if (typeof window.open === 'function') {
      window.open(url, '_blank', 'noopener,noreferrer')
    }
  }

  function activateTarget(node, newTab) {
    if (!node || node.isConnected === false) return
    if (newTab) {
      const url = findLinkHref(node)
      if (url) {
        openNewTab(url, node)
        return
      }
    }
    activateCurrentTab(node)
  }

  function render() {
    if (!overlay) return
    obsidian.clear(overlay.root)

    const vw = Number(window.innerWidth) || 1280
    const vh = Number(window.innerHeight) || 720
    const layer = obsidian.el('div', { class: 'awc-vh-layer' })
    const matches = buffer ? hints.filter((h) => h.code.startsWith(buffer)) : hints

    for (const h of matches) {
      const rect = h.el.getBoundingClientRect ? h.el.getBoundingClientRect() : h.rect
      if (!rect || rect.width <= 0 || rect.height <= 0) continue
      if (rect.bottom <= 0 || rect.top >= vh || rect.right <= 0 || rect.left >= vw) continue

      const left = Math.min(Math.max(4, Math.round(rect.left)), Math.max(4, vw - 34))
      const top = Math.min(Math.max(4, Math.round(rect.top - 2)), Math.max(4, vh - 24))

      if (buffer && matches.length <= 6) {
        layer.appendChild(
          obsidian.el('div', {
            class: 'awc-vh-ring',
            style: {
              left: `${Math.round(rect.left)}px`,
              top: `${Math.round(rect.top)}px`,
              width: `${Math.round(rect.width)}px`,
              height: `${Math.round(rect.height)}px`,
            },
          }),
        )
      }

      const typed = buffer ? h.code.slice(0, buffer.length) : ''
      const rest = buffer ? h.code.slice(buffer.length) : h.code
      const badge = obsidian.el(
        'div',
        {
          class: buffer ? 'awc-vh-badge is-match' : 'awc-vh-badge',
          dataset: { hintCode: h.code },
          style: { left: `${left}px`, top: `${top}px` },
        },
        typed ? obsidian.el('span', { class: 'awc-vh-badge-typed', text: typed }) : null,
        obsidian.el('span', { class: 'awc-vh-badge-rest', text: rest }),
      )
      layer.appendChild(badge)
    }

    const hud = obsidian.el(
      'div',
      { class: 'awc-vh-hud', role: 'status' },
      obsidian.el('span', { class: 'awc-vh-mode', text: modeNewTab ? 'HINTS · NEW TAB' : 'HINTS · CURRENT TAB' }),
      obsidian.el('span', { class: 'awc-vh-count', text: `${matches.length}` }),
      buffer ? obsidian.el('span', { class: 'awc-vh-buf', text: buffer }) : null,
      obsidian.el('button', {
        type: 'button',
        class: 'awc-vh-cancel',
        text: 'ESC',
        onClick: () => deactivate(),
      }),
    )

    overlay.root.appendChild(layer)
    overlay.root.appendChild(hud)
  }

  function scheduleReposition() {
    if (!active || rafId) return
    const raf = typeof requestAnimationFrame === 'function' ? requestAnimationFrame : (fn) => setTimeout(fn, 16)
    rafId = raf(() => {
      rafId = 0
      if (active) render()
    })
  }

  function deactivate() {
    active = false
    buffer = ''
    hints = []
    if (rafId) {
      if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(rafId)
      rafId = 0
    }
    window.removeEventListener('scroll', scheduleReposition, true)
    window.removeEventListener('resize', scheduleReposition)
    if (overlay) {
      overlay.dispose()
      overlay = null
    }
    if (globalThis.__awcSemanticGrab && typeof globalThis.__awcSemanticGrab.reposition === 'function') {
      globalThis.__awcSemanticGrab.reposition()
    }
  }

  function activate(newTab) {
    deactivate()
    modeNewTab = Boolean(newTab)
    hints = gatherTargets()
    if (hints.length === 0) {
      obsidian.showToast('No visible clickable targets on this viewport', { durationMs: 1800 })
      return 0
    }
    active = true
    buffer = ''
    overlay = obsidian.createOverlayHost(HOST_ID, HINT_CSS)
    window.addEventListener('scroll', scheduleReposition, true)
    window.addEventListener('resize', scheduleReposition)
    render()
    if (globalThis.__awcSemanticGrab && typeof globalThis.__awcSemanticGrab.reposition === 'function') {
      globalThis.__awcSemanticGrab.reposition()
    }
    return hints.length
  }

  function onKeyDown(e) {
    if (!e || e.defaultPrevented) return
    if (obsidian.isEditableTarget(e, document)) return
    if (!active) {
      if (e.ctrlKey || e.metaKey || e.altKey || e.repeat) return
      if (e.key === 'f' || e.key === 'F') {
        e.preventDefault()
        if (typeof e.stopPropagation === 'function') e.stopPropagation()
        activate(e.key === 'F')
      }
      return
    }

    if (e.key === 'Escape') {
      e.preventDefault()
      if (typeof e.stopPropagation === 'function') e.stopPropagation()
      deactivate()
      return
    }
    if (e.key === 'Backspace') {
      e.preventDefault()
      if (typeof e.stopPropagation === 'function') e.stopPropagation()
      if (buffer.length > 0) {
        buffer = buffer.slice(0, -1)
        render()
      } else {
        deactivate()
      }
      return
    }
    if (e.ctrlKey || e.metaKey || e.altKey) return

    if (e.key === 'Enter') {
      const matches = buffer ? hints.filter((h) => h.code.startsWith(buffer)) : hints
      if (matches.length === 1) {
        e.preventDefault()
        if (typeof e.stopPropagation === 'function') e.stopPropagation()
        const target = matches[0]
        const useNewTab = modeNewTab
        deactivate()
        activateTarget(target.el, useNewTab)
      }
      return
    }

    if (/^[a-zA-Z]$/.test(e.key)) {
      e.preventDefault()
      if (typeof e.stopPropagation === 'function') e.stopPropagation()
      const next = buffer + e.key.toUpperCase()
      const matches = hints.filter((h) => h.code.startsWith(next))
      if (matches.length === 0) return
      if (matches.length === 1 && matches[0].code === next) {
        const target = matches[0]
        const useNewTab = modeNewTab
        deactivate()
        activateTarget(target.el, useNewTab)
        return
      }
      buffer = next
      render()
    }
  }

  document.addEventListener('keydown', onKeyDown, true)

  if (typeof chrome !== 'undefined' && chrome.runtime && chrome.runtime.onMessage && typeof chrome.runtime.onMessage.addListener === 'function') {
    chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
      if (!msg || msg.type !== 'ux:hints:activate') return false
      const count = activate(Boolean(msg.newTab))
      if (typeof sendResponse === 'function') sendResponse({ ok: true, count })
      return false
    })
  }

  globalThis.__awcVimHints = {
    activate,
    deactivate,
    isActive: () => active,
    getHints: () => hints.map((h) => h.code),
    getBuffer: () => buffer,
  }
})()
