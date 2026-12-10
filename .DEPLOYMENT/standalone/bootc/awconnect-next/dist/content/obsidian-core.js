/* global document, ShadowRoot, CSSStyleSheet, setTimeout, clearTimeout, module */
// Aitherium Obsidian shared overlay core for awconnect-next content modules.
// Isolated-world dual export: globalThis.__awcObsidian (browser) + module.exports (Node tests).
// Trusted-Types safe (zero innerHTML) and CSP style-src safe (adoptedStyleSheets first).
;(function (root) {
  'use strict'

  if (root.__awcObsidian) {
    if (typeof module === 'object' && module && module.exports) module.exports = root.__awcObsidian
    return
  }

  const TOKENS = Object.freeze({
    bg: '#07080B',
    surface: '#0C0E13',
    surface2: '#12151C',
    border: 'rgba(255,255,255,0.10)',
    borderStrong: 'rgba(255,255,255,0.18)',
    text: '#EDEFF5',
    muted: 'rgba(237,239,245,0.62)',
    accent: '#00E5FF',
    accentDim: 'rgba(0,229,255,0.14)',
    danger: '#FF6B6B',
    ok: '#4ADE80',
    fontSans: "'Inter Variable', 'Inter', system-ui, -apple-system, sans-serif",
    fontMono: "'JetBrains Mono Variable', 'JetBrains Mono', ui-monospace, monospace",
    zIndex: 2147483647,
  })

  const BASE_CSS = `
:host {
  --awc-obs-bg: ${TOKENS.bg};
  --awc-obs-surface: ${TOKENS.surface};
  --awc-obs-surface-2: ${TOKENS.surface2};
  --awc-obs-border: ${TOKENS.border};
  --awc-obs-border-strong: ${TOKENS.borderStrong};
  --awc-obs-text: ${TOKENS.text};
  --awc-obs-muted: ${TOKENS.muted};
  --awc-obs-accent: ${TOKENS.accent};
  --awc-obs-accent-dim: ${TOKENS.accentDim};
  --awc-obs-danger: ${TOKENS.danger};
  --awc-obs-ok: ${TOKENS.ok};
  --awc-obs-font-sans: ${TOKENS.fontSans};
  --awc-obs-font-mono: ${TOKENS.fontMono};
  all: initial;
  font-family: var(--awc-obs-font-sans);
  color: var(--awc-obs-text);
  color-scheme: dark;
}
*, *::before, *::after {
  box-sizing: border-box;
}
.awc-obs-panel {
  background: var(--awc-obs-surface);
  color: var(--awc-obs-text);
  border: 1px solid var(--awc-obs-border);
  border-radius: 8px;
  font-family: var(--awc-obs-font-sans);
  font-size: 12px;
  line-height: 1.45;
  box-shadow: 0 12px 32px rgba(0, 0, 0, 0.55);
}
.awc-obs-mono {
  font-family: var(--awc-obs-font-mono);
}
.awc-obs-kbd {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--awc-obs-bg);
  border: 1px solid var(--awc-obs-border-strong);
  color: var(--awc-obs-accent);
  font-family: var(--awc-obs-font-mono);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.04em;
  line-height: 1.3;
}
.awc-obs-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 10px;
  border-radius: 5px;
  background: var(--awc-obs-surface-2);
  border: 1px solid var(--awc-obs-border);
  color: var(--awc-obs-text);
  font-family: var(--awc-obs-font-sans);
  font-size: 12px;
  cursor: pointer;
}
.awc-obs-btn:hover {
  border-color: var(--awc-obs-accent);
  background: var(--awc-obs-accent-dim);
}
.awc-obs-toast {
  position: fixed;
  right: 16px;
  bottom: 64px;
  max-width: min(360px, calc(100vw - 32px));
  padding: 10px 14px;
  background: var(--awc-obs-surface);
  color: var(--awc-obs-text);
  border: 1px solid var(--awc-obs-border-strong);
  border-left: 2px solid var(--awc-obs-accent);
  border-radius: 6px;
  font-family: var(--awc-obs-font-sans);
  font-size: 12px;
  line-height: 1.4;
  pointer-events: auto;
  box-shadow: 0 10px 28px rgba(0, 0, 0, 0.6);
}
@media (max-width: 640px) {
  .awc-obs-toast {
    right: 16px;
    bottom: 116px;
  }
}
::-webkit-scrollbar {
  width: 6px;
  height: 6px;
}
::-webkit-scrollbar-track {
  background: var(--awc-obs-bg);
}
::-webkit-scrollbar-thumb {
  background: rgba(255, 255, 255, 0.16);
  border-radius: 3px;
}
`

  const NON_TEXT_INPUT_TYPES = new Set([
    'button',
    'submit',
    'reset',
    'checkbox',
    'radio',
    'file',
    'image',
    'range',
    'color',
    'hidden',
  ])

  const hosts = new Map()
  let toastTimer = null

  function clear(node) {
    if (!node) return
    while (node.firstChild) node.removeChild(node.firstChild)
  }

  function applyStyles(shadowRoot, cssList, doc = document) {
    const parts = (Array.isArray(cssList) ? cssList : [cssList])
      .map((s) => (typeof s === 'string' ? s.trim() : ''))
      .filter(Boolean)

    if (!shadowRoot) return false

    if (typeof CSSStyleSheet === 'function' && 'adoptedStyleSheets' in shadowRoot) {
      try {
        const sheets = parts.map((css) => {
          const sheet = new CSSStyleSheet()
          sheet.replaceSync(css)
          return sheet
        })
        shadowRoot.adoptedStyleSheets = sheets
        if (typeof shadowRoot.querySelectorAll === 'function') {
          for (const node of shadowRoot.querySelectorAll('style[data-awc-obs-style]')) {
            if (node.parentNode) node.parentNode.removeChild(node)
          }
        }
        return true
      } catch {
        /* fallback to <style> below */
      }
    }

    if (typeof shadowRoot.querySelectorAll === 'function') {
      for (const node of shadowRoot.querySelectorAll('style[data-awc-obs-style]')) {
        if (node.parentNode) node.parentNode.removeChild(node)
      }
    }
    const style = doc.createElement('style')
    style.setAttribute('data-awc-obs-style', '1')
    style.textContent = parts.join('\n')
    shadowRoot.appendChild(style)
    return false
  }

  function createOverlayHost(id, cssText = '', opts = {}) {
    const doc = opts.document || document
    const existing = hosts.get(id)
    if (existing && opts.reuse && existing.host && existing.host.isConnected !== false) {
      if (cssText !== undefined) existing.updateStyles(cssText)
      return existing
    }
    if (existing) existing.dispose()
    if (typeof doc.getElementById === 'function') {
      const stale = doc.getElementById(id)
      if (stale && stale.parentNode) stale.parentNode.removeChild(stale)
    }

    const host = doc.createElement('div')
    host.id = id
    if (typeof host.setAttribute === 'function') host.setAttribute('data-awc-obsidian', id)
    if (host.style) {
      host.style.cssText =
        opts.hostStyle ||
        `all:initial;position:fixed;inset:0;z-index:${TOKENS.zIndex};pointer-events:none;`
    }

    const shadow = host.attachShadow({ mode: 'closed' })
    applyStyles(shadow, cssText ? [BASE_CSS, cssText] : [BASE_CSS], doc)

    if (opts.mount !== false) {
      const parent = opts.parent || doc.documentElement || doc.body
      if (parent && typeof parent.appendChild === 'function') parent.appendChild(host)
    }

    const handle = {
      id,
      host,
      root: shadow,
      updateStyles(nextCss) {
        applyStyles(shadow, nextCss ? [BASE_CSS, nextCss] : [BASE_CSS], doc)
      },
      dispose() {
        clear(shadow)
        if (host.parentNode) host.parentNode.removeChild(host)
        if (hosts.get(id) === handle) hosts.delete(id)
      },
    }
    hosts.set(id, handle)
    return handle
  }

  function appendChild(parent, child, doc) {
    if (child === null || child === undefined || child === false || child === true) return
    if (Array.isArray(child)) {
      for (const item of child) appendChild(parent, item, doc)
      return
    }
    if (typeof child === 'string' || typeof child === 'number') {
      parent.appendChild(doc.createTextNode(String(child)))
      return
    }
    parent.appendChild(child)
  }

  function el(tag, attrs, ...children) {
    const doc = document
    const node = doc.createElement(tag)
    if (attrs && typeof attrs === 'object') {
      for (const [key, val] of Object.entries(attrs)) {
        if (val === undefined || val === null || val === false) continue
        if (key === 'class' || key === 'className') {
          node.setAttribute('class', String(val))
        } else if (key === 'style') {
          if (typeof val === 'string') {
            if (node.style) node.style.cssText = val
            else node.setAttribute('style', val)
          } else if (typeof val === 'object' && node.style) {
            Object.assign(node.style, val)
          }
        } else if (key === 'dataset' && typeof val === 'object') {
          for (const [dk, dv] of Object.entries(val)) {
            if (dv === undefined || dv === null) continue
            if (node.dataset) node.dataset[dk] = String(dv)
            else node.setAttribute(`data-${dk.replace(/[A-Z]/g, (m) => `-${m.toLowerCase()}`)}`, String(dv))
          }
        } else if (key.startsWith('on') && typeof val === 'function') {
          node.addEventListener(key.slice(2).toLowerCase(), val)
        } else if (key === 'text' || key === 'textContent') {
          node.textContent = String(val)
        } else if (key === 'hidden' || key === 'disabled' || key === 'checked' || key === 'readOnly') {
          node[key] = Boolean(val)
          if (val) node.setAttribute(key.toLowerCase(), '')
        } else if (val === true) {
          node.setAttribute(key, '')
        } else {
          node.setAttribute(key, String(val))
        }
      }
    }
    for (const child of children) appendChild(node, child, doc)
    return node
  }

  function deepActiveElement(doc = document) {
    if (!doc) return null
    let cur = doc.activeElement || null
    let depth = 0
    while (cur && cur.shadowRoot && cur.shadowRoot.activeElement && depth < 16) {
      cur = cur.shadowRoot.activeElement
      depth++
    }
    return cur
  }

  function isShadowRootNode(node) {
    if (!node) return false
    if (typeof ShadowRoot !== 'undefined' && node instanceof ShadowRoot) return true
    return node.nodeType === 11 && 'host' in node
  }

  function isNodeEditable(raw) {
    let node = raw
    if (!node || typeof node !== 'object') return false
    if (node.nodeType === 3) node = node.parentElement
    if (!node || typeof node !== 'object') return false

    const tag = String(node.tagName || '').toUpperCase()
    if (tag === 'TEXTAREA' || tag === 'SELECT') return true
    if (tag === 'INPUT') {
      const rawType = node.type || (typeof node.getAttribute === 'function' ? node.getAttribute('type') : '') || 'text'
      return !NON_TEXT_INPUT_TYPES.has(String(rawType).toLowerCase())
    }
    if (node.isContentEditable === true) return true

    const role = typeof node.getAttribute === 'function' ? String(node.getAttribute('role') || '').toLowerCase() : ''
    if (role === 'textbox' || role === 'searchbox' || role === 'combobox') return true

    let cur = node
    let hops = 0
    while (cur && !isShadowRootNode(cur) && hops < 32) {
      if (typeof cur.getAttribute === 'function') {
        const ce = cur.getAttribute('contenteditable')
        if (ce !== null && ce !== undefined) {
          const norm = String(ce).toLowerCase()
          if (norm === 'false') return false
          if (norm === '' || norm === 'true' || norm === 'plaintext-only') return true
        }
      }
      if (cur.isContentEditable === true) return true
      cur = cur.parentElement || null
      hops++
    }
    return false
  }

  function isAssistOverlayHost(node) {
    if (!node || typeof node !== 'object') return false
    if (node.id === 'awc-assist-host') return true
    if (typeof node.getAttribute === 'function' && node.getAttribute('data-awc-assist') !== null) return true
    return false
  }

  function isEditableTarget(eventOrEl, doc = document) {
    let candidate = eventOrEl
    if (eventOrEl && typeof eventOrEl === 'object' && !('nodeType' in eventOrEl)) {
      if (typeof eventOrEl.composedPath === 'function') {
        const path = eventOrEl.composedPath()
        if (Array.isArray(path) && path.length > 0) {
          for (const entry of path) {
            if (isAssistOverlayHost(entry)) return true
          }
          candidate = path[0]
        }
      } else if ('target' in eventOrEl && eventOrEl.target !== undefined) {
        candidate = eventOrEl.target
      }
    }
    if (isAssistOverlayHost(candidate)) return true
    if (
      candidate &&
      typeof candidate === 'object' &&
      typeof candidate.closest === 'function' &&
      candidate.closest('#awc-assist-host, [data-awc-assist]')
    ) {
      return true
    }
    if (isNodeEditable(candidate)) return true

    const tag = candidate && typeof candidate === 'object' ? String(candidate.tagName || '').toUpperCase() : ''
    if (!candidate || candidate === doc || tag === 'BODY' || tag === 'HTML') {
      const active = deepActiveElement(doc)
      return isAssistOverlayHost(active) || isNodeEditable(active)
    }
    return false
  }

  function showToast(message, opts = {}) {
    const id = opts.id || 'awc-obs-toast'
    const durationMs = typeof opts.durationMs === 'number' ? opts.durationMs : 2400
    if (toastTimer !== null) {
      clearTimeout(toastTimer)
      toastTimer = null
    }
    const handle = createOverlayHost(id, opts.cssText || '', { document: opts.document })
    clear(handle.root)
    const toast = el(
      'div',
      { class: 'awc-obs-toast', role: 'status', 'aria-live': 'polite' },
      String(message || ''),
    )
    handle.root.appendChild(toast)
    if (root.__awcSemanticGrab && typeof root.__awcSemanticGrab.reposition === 'function') {
      root.__awcSemanticGrab.reposition()
    }
    if (durationMs > 0) {
      toastTimer = setTimeout(() => {
        toastTimer = null
        handle.dispose()
        if (root.__awcSemanticGrab && typeof root.__awcSemanticGrab.reposition === 'function') {
          root.__awcSemanticGrab.reposition()
        }
      }, durationMs)
    }
    return handle
  }

  const api = {
    TOKENS,
    BASE_CSS,
    applyStyles,
    createOverlayHost,
    el,
    clear,
    deepActiveElement,
    isEditableTarget,
    showToast,
  }

  root.__awcObsidian = api
  if (typeof module === 'object' && module && module.exports) module.exports = api
})(typeof globalThis !== 'undefined' ? globalThis : this)
