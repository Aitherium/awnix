/* global chrome, window, document, location, history, CSS, Event, InputEvent, MutationObserver, URL, setTimeout, clearTimeout, setInterval, clearInterval, module */
// Watch-Me-Once Recipe Recorder & Replayer (R5 / M4) for awconnect-next.
// Uses globalThis.__awcObsidian (obsidian-core.js): closed Shadow DOM, adoptedStyleSheets,
// zero DOM HTML-string injection (Trusted Types safe), and Aitherium Obsidian tokens.
;(function (root) {
  'use strict'

  if (root.__awcRecipeRecorderApi) {
    if (typeof module === 'object' && module && module.exports) {
      module.exports = root.__awcRecipeRecorderApi
    }
    return
  }

  const obs = root.__awcObsidian
  if (!obs) return

  const HOST_ID = 'awc-recipe-hud'
  const REDACTED_MARKER = '[REDACTED]'
  const SENSITIVE_AUTOCOMPLETE_RE = /(^|\s)(one-time-code|current-password|new-password|cc-csc|cc-[a-z-]+)(\s|$)/i
  const SENSITIVE_NAME_RE =
    /pass(word|wd|code)?|pwd|(?:auth|access|refresh)[-_ ]?token|token|secret(?:[-_ ]?key)?|api[-_ ]?key|apikey|private[-_ ]?key|one[-_ ]?time[-_ ]?code|otp|2fa|mfa|cvv|cvc|csc|bearer|card.?number|ssn|(?:^|[^a-z])pin(?:[^a-z]|$)/i
  const NON_CLICK_TEXT_INPUTS = new Set(['', 'text', 'search', 'email', 'url', 'tel', 'number', 'password'])
  const NON_RECORDABLE_INPUT_TYPES = new Set(['button', 'submit', 'reset', 'checkbox', 'radio', 'file', 'image'])
  const BARE_TAG_SELECTOR_RE = /^[a-z][a-z0-9-]*$/i
  const SAFE_SHADOW_PIERCE_RE = /(?:#[A-Za-z0-9_\\:-]|\[(?:data-testid|data-test|data-cy|name|aria-label|href)\s*=)/i

  const T = obs.TOKENS || {}
  const HUD_CSS = `
.awc-rec-hud {
  position: fixed;
  left: 16px;
  right: auto;
  bottom: 16px;
  z-index: ${T.zIndex || 2147483647};
  pointer-events: auto;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 12px;
  border-radius: 8px;
  background: ${T.surface || '#0C0E13'};
  color: ${T.text || '#EDEFF5'};
  border: 1px solid ${T.borderStrong || 'rgba(255,255,255,0.18)'};
  font-family: ${T.fontSans || "'Inter', system-ui, sans-serif"};
  font-size: 12px;
  line-height: 1.35;
  box-shadow: 0 12px 32px rgba(0, 0, 0, 0.62);
  backdrop-filter: blur(12px);
}
.awc-rec-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 2px 7px;
  border-radius: 5px;
  background: ${T.bg || '#07080B'};
  border: 1px solid ${T.border || 'rgba(255,255,255,0.10)'};
  font-family: ${T.fontMono || "'JetBrains Mono', monospace"};
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.05em;
  color: ${T.accent || '#00E5FF'};
}
.awc-rec-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: ${T.accent || '#00E5FF'};
  display: inline-block;
}
.awc-rec-count {
  font-family: ${T.fontMono || "'JetBrains Mono', monospace"};
  font-size: 11px;
  color: ${T.muted || 'rgba(237,239,245,0.62)'};
}
.awc-rec-btn {
  display: inline-flex;
  align-items: center;
  padding: 4px 9px;
  border-radius: 5px;
  border: 1px solid ${T.border || 'rgba(255,255,255,0.10)'};
  background: ${T.surface2 || '#12151C'};
  color: ${T.text || '#EDEFF5'};
  font-family: ${T.fontSans || "'Inter', system-ui, sans-serif"};
  font-size: 11.5px;
  font-weight: 500;
  cursor: pointer;
}
.awc-rec-btn:hover {
  border-color: ${T.accent || '#00E5FF'};
  background: ${T.accentDim || 'rgba(0,229,255,0.14)'};
}
.awc-rec-btn-save {
  border-color: ${T.accent || '#00E5FF'};
  background: ${T.accentDim || 'rgba(0,229,255,0.14)'};
  color: ${T.accent || '#00E5FF'};
}
.awc-rec-btn-cancel {
  color: ${T.danger || '#FF6B6B'};
}
@media (max-width: 640px) {
  .awc-rec-hud {
    bottom: 64px;
    left: 16px;
    right: auto;
  }
}
`

  const EARLY_BUFFER_TIMEOUT_MS = 2000

  const state = {
    recording: false,
    buffering: false,
    earlyBuffer: [],
    stepCount: 0,
    recipeName: '',
    hud: null,
    countNode: null,
    pendingInput: null,
    cancelling: false,
    lastUrl: typeof location !== 'undefined' && location ? location.href : '',
    listenersAttached: false,
    historyWrapped: false,
    hudReadyListenerAttached: false,
  }

  let earlyBufferTimer = null
  const earlyBufferHandlers = {}
  const pendingStepSends = new Set()

  function getDoc() {
    return typeof document !== 'undefined' ? document : null
  }

  function getAttr(el, name) {
    if (!el || typeof el.getAttribute !== 'function') return ''
    const v = el.getAttribute(name)
    return v === null || v === undefined ? '' : String(v)
  }

  function escapeAttr(val) {
    return String(val).replace(/\\/g, '\\\\').replace(/"/g, '\\"')
  }

  function escapeCssId(id) {
    const s = String(id)
    if (typeof CSS !== 'undefined' && typeof CSS.escape === 'function') {
      return CSS.escape(s)
    }
    return s.replace(/[^A-Za-z0-9_-]/g, (ch) => `\\${ch}`)
  }

  function isUniqueSelector(sel, doc) {
    if (!sel || !doc || typeof doc.querySelectorAll !== 'function') return true
    try {
      return doc.querySelectorAll(sel).length === 1
    } catch {
      return false
    }
  }

  function isBareTagSelector(sel) {
    return typeof sel === 'string' && BARE_TAG_SELECTOR_RE.test(sel.trim())
  }

  function getEnclosingRoot(el) {
    if (!el) return getDoc()
    if (typeof el.getRootNode === 'function') {
      const r = el.getRootNode()
      if (r) return r
    }
    let cur = el
    while (cur && cur.parentNode) {
      cur = cur.parentNode
    }
    if (cur && (cur.nodeType === 11 || cur.host)) return cur
    return getDoc()
  }

  function isShadowRootNode(node) {
    return Boolean(node && node.host && node.host.nodeType === 1)
  }

  function getShadowHostChain(el) {
    const hosts = []
    const seen = new Set()
    let cur = el
    while (cur && hosts.length < 16) {
      const rootNode = getEnclosingRoot(cur)
      if (!isShadowRootNode(rootNode)) break
      const host = rootNode.host
      if (!host || seen.has(host)) break
      seen.add(host)
      hosts.unshift(host)
      cur = host
    }
    return hosts
  }

  function nthPathSelector(el) {
    const parts = []
    let cur = el
    let depth = 0
    while (cur && cur.nodeType === 1 && depth < 6) {
      const tag = String(cur.tagName || 'div').toLowerCase()
      if (tag === 'html' || (tag === 'body' && parts.length > 0)) break
      const parent =
        cur.parentElement ||
        (cur.parentNode && (cur.parentNode.nodeType === 11 || cur.parentNode.host) ? cur.parentNode : null)
      const isShadowParent = Boolean(parent && !cur.parentElement)
      let idx = 1
      if (parent && parent.children) {
        const siblings = parent.children
        let sameTagCount = 0
        for (let i = 0; i < siblings.length; i++) {
          const sib = siblings[i]
          if (String(sib.tagName || '').toLowerCase() === tag) {
            sameTagCount++
            if (sib === cur) idx = sameTagCount
          }
        }
        parts.unshift(sameTagCount > 1 ? `${tag}:nth-of-type(${idx})` : tag)
      } else {
        parts.unshift(tag)
      }
      if (isShadowParent) break
      cur = cur.parentElement
      depth++
    }
    return parts.join(' > ')
  }

  function buildSelectorInfo(el, doc, opts) {
    if (!el || el.nodeType !== 1) {
      return { selector: '', fallbackSelectors: [], shadowHostSelectors: [], fallbackText: '', label: '' }
    }
    const enclosingRoot = getEnclosingRoot(el)
    const queryRoot =
      doc ||
      (enclosingRoot && typeof enclosingRoot.querySelectorAll === 'function' ? enclosingRoot : getDoc())
    const inShadowRoot = isShadowRootNode(enclosingRoot) || isShadowRootNode(queryRoot)
    const includeShadowHosts = opts?.includeShadowHosts !== false
    const shadowHosts = includeShadowHosts ? getShadowHostChain(el) : []
    const shadowHostSelectors = []
    for (const host of shadowHosts) {
      const hostRoot = getEnclosingRoot(host)
      const hostInfo = buildSelectorInfo(host, hostRoot, { includeShadowHosts: false })
      const hostSel = hostInfo.selector || String(host.tagName || '').toLowerCase()
      if (hostSel) shadowHostSelectors.push(hostSel)
    }

    const tag = String(el.tagName || 'div').toLowerCase()
    const candidates = []

    const testId = getAttr(el, 'data-testid').trim()
    if (testId) candidates.push(`[data-testid="${escapeAttr(testId)}"]`)

    const dataTest = getAttr(el, 'data-test').trim()
    if (dataTest) candidates.push(`[data-test="${escapeAttr(dataTest)}"]`)

    const dataCy = getAttr(el, 'data-cy').trim()
    if (dataCy) candidates.push(`[data-cy="${escapeAttr(dataCy)}"]`)

    const id = String(el.id || getAttr(el, 'id')).trim()
    if (id) candidates.push(`#${escapeCssId(id)}`)

    const ariaLabel = getAttr(el, 'aria-label').trim()
    if (ariaLabel && ariaLabel.length <= 120) {
      candidates.push(`${tag}[aria-label="${escapeAttr(ariaLabel)}"]`)
    }

    const nameAttr = getAttr(el, 'name').trim()
    if (nameAttr) candidates.push(`${tag}[name="${escapeAttr(nameAttr)}"]`)

    if (tag === 'a') {
      const href = getAttr(el, 'href').trim()
      if (href && href.length <= 120 && !href.startsWith('javascript:')) {
        candidates.push(`a[href="${escapeAttr(href)}"]`)
      }
    }

    const pathSel = nthPathSelector(el)
    if (pathSel) candidates.push(pathSel)

    const deduped = []
    for (const c of candidates) {
      if (c && !deduped.includes(c)) deduped.push(c)
    }

    let primary = deduped[0] || ''
    for (const c of deduped) {
      if (isUniqueSelector(c, queryRoot)) {
        primary = c
        break
      }
    }

    const fallbacks = deduped
      .filter((c) => c !== primary && !(isBareTagSelector(c) && (inShadowRoot || !isUniqueSelector(c, queryRoot) || deduped.length > 1)))
      .slice(0, 4)
    const label = String(
      ariaLabel ||
        getAttr(el, 'placeholder') ||
        nameAttr ||
        (el.textContent || ''),
    )
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, 80)

    const fallbackText = String(el.textContent || '')
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, 80)

    return {
      selector: primary,
      fallbackSelectors: fallbacks,
      shadowHostSelectors,
      fallbackText,
      label,
    }
  }

  function isSensitiveField(el) {
    if (!el) return false
    const type = String(el.type || getAttr(el, 'type')).trim().toLowerCase()
    if (type === 'password') return true

    const ac = String(getAttr(el, 'autocomplete') || el.autocomplete || '').trim().toLowerCase()
    if (ac && SENSITIVE_AUTOCOMPLETE_RE.test(ac)) return true

    const meta = [
      getAttr(el, 'name') || el.name || '',
      getAttr(el, 'id') || el.id || '',
      getAttr(el, 'aria-label'),
      getAttr(el, 'placeholder'),
      getAttr(el, 'data-testid'),
    ]
      .filter(Boolean)
      .join(' ')
      .replace(/([a-z])([A-Z])/g, '$1 $2')
      .replace(/([A-Z]+)([A-Z][a-z])/g, '$1 $2')
    return Boolean(meta && SENSITIVE_NAME_RE.test(meta))
  }

  function readInputValue(el) {
    if (!el) return ''
    if (typeof el.value === 'string') return el.value
    return String(el.textContent || '')
  }

  function captureInputValue(el) {
    if (isSensitiveField(el)) {
      return { sensitive: true, redacted: true, value: REDACTED_MARKER }
    }
    return { sensitive: false, redacted: false, value: readInputValue(el) }
  }

  function isExtensionOverlayNode(node) {
    if (!node || typeof node !== 'object') return false
    if (state.hud && state.hud.host && node === state.hud.host) return true
    let el = node
    if (el.nodeType === 3) el = el.parentElement || el.parentNode || null
    if (!el || el.nodeType !== 1) return false
    if (el.id === HOST_ID || el.id === 'awc-assist-host') return true
    if (typeof el.getAttribute === 'function') {
      if (el.getAttribute('data-awc-obsidian') !== null || el.getAttribute('data-awc-assist') !== null) {
        return true
      }
    }
    if (typeof el.closest === 'function') {
      if (el.closest(`#${HOST_ID}, #awc-assist-host, [data-awc-obsidian], [data-awc-assist]`)) {
        return true
      }
    }
    return false
  }

  function isOwnHudEvent(ev) {
    if (!ev) return false
    if (isExtensionOverlayNode(ev.target)) return true
    if (typeof ev.composedPath === 'function') {
      const path = ev.composedPath()
      if (Array.isArray(path) && path.some((node) => isExtensionOverlayNode(node))) return true
    }
    return false
  }

  function updateHudCount() {
    if (!state.countNode) return
    const n = state.stepCount
    state.countNode.textContent = `${n} ${n === 1 ? 'step' : 'steps'}`
  }

  function sendSwMessage(msg, onSettled) {
    if (typeof chrome === 'undefined' || !chrome.runtime || typeof chrome.runtime.sendMessage !== 'function') {
      if (typeof onSettled === 'function') onSettled()
      return Promise.resolve({ ok: false, error: 'runtime unavailable' })
    }
    return new Promise((resolve) => {
      try {
        chrome.runtime.sendMessage(msg, (res) => {
          if (typeof onSettled === 'function') onSettled()
          if (chrome.runtime.lastError) {
            resolve({ ok: false, error: chrome.runtime.lastError.message })
          } else {
            resolve(res || { ok: true })
          }
        })
      } catch (e) {
        if (typeof onSettled === 'function') onSettled()
        resolve({ ok: false, error: e instanceof Error ? e.message : String(e) })
      }
    })
  }

  function drainPendingStepSends(timeoutMs = 1500) {
    if (pendingStepSends.size === 0) return Promise.resolve()
    const inFlight = Promise.allSettled([...pendingStepSends])
    let timer = null
    const timeout = new Promise((resolve) => {
      timer = setTimeout(resolve, timeoutMs)
    })
    return Promise.race([inFlight, timeout]).then(() => {
      if (timer !== null) clearTimeout(timer)
    })
  }

  function scheduleHudMountOnReady(doc) {
    if (!doc || state.hudReadyListenerAttached || typeof doc.addEventListener !== 'function') return
    state.hudReadyListenerAttached = true
    const onReady = () => {
      state.hudReadyListenerAttached = false
      if (typeof doc.removeEventListener === 'function') {
        doc.removeEventListener('DOMContentLoaded', onReady)
      }
      if (state.recording && !state.hud) {
        mountHud()
      }
    }
    doc.addEventListener('DOMContentLoaded', onReady)
  }

  function mountHud() {
    const doc = getDoc()
    if (!doc) return null
    if (!doc.documentElement && !doc.body) {
      scheduleHudMountOnReady(doc)
      return null
    }
    const handle = obs.createOverlayHost(HOST_ID, HUD_CSS, { reuse: true, document: doc })
    obs.clear(handle.root)

    const countNode = obs.el('span', { class: 'awc-rec-count', 'data-testid': 'awc-rec-count' }, '')
    const saveBtn = obs.el(
      'button',
      {
        type: 'button',
        class: 'awc-rec-btn awc-rec-btn-save',
        'data-testid': 'awc-rec-stop-save',
        onClick: () => {
          flushPendingInput()
          state.cancelling = false
          state.recording = false
          state.stepCount = 0
          disposeHud()
          if (pendingStepSends.size === 0) {
            void sendSwMessage({ type: 'ux:recipes:stop', save: true })
          } else {
            void drainPendingStepSends(1500).then(() => {
              void sendSwMessage({ type: 'ux:recipes:stop', save: true })
            })
          }
        },
      },
      'Stop & Save',
    )
    const markCancelling = (ev) => {
      state.cancelling = true
      if (ev && typeof ev.preventDefault === 'function') ev.preventDefault()
    }
    const cancelBtn = obs.el(
      'button',
      {
        type: 'button',
        class: 'awc-rec-btn awc-rec-btn-cancel',
        'data-testid': 'awc-rec-cancel',
        onPointerDown: markCancelling,
        onMouseDown: markCancelling,
        onClick: () => {
          state.cancelling = false
          state.pendingInput = null
          state.recording = false
          state.stepCount = 0
          disposeHud()
          void sendSwMessage({ type: 'ux:recipes:stop', discard: true })
        },
      },
      'Cancel',
    )

    const bar = obs.el(
      'div',
      { class: 'awc-rec-hud', role: 'region', 'aria-label': 'Watch-Me-Once Recipe Recorder' },
      obs.el(
        'span',
        { class: 'awc-rec-badge' },
        obs.el('span', { class: 'awc-rec-dot', 'aria-hidden': 'true' }),
        'REC',
      ),
      countNode,
      saveBtn,
      cancelBtn,
    )

    handle.root.appendChild(bar)
    state.hud = handle
    state.countNode = countNode
    updateHudCount()
    if (root.__awcSemanticGrab && typeof root.__awcSemanticGrab.reposition === 'function') {
      root.__awcSemanticGrab.reposition()
    }
    return handle
  }

  function disposeHud() {
    state.cancelling = false
    if (state.hud) {
      state.hud.dispose()
      state.hud = null
      state.countNode = null
    }
    if (root.__awcSemanticGrab && typeof root.__awcSemanticGrab.reposition === 'function') {
      root.__awcSemanticGrab.reposition()
    }
  }

  function emitRecordedStep(step) {
    state.stepCount += 1
    updateHudCount()
    const pageUrl = typeof location !== 'undefined' && location ? String(location.href || '') : ''
    let settled = false
    const p = sendSwMessage(
      { type: 'ux:recipes:record-step', step, ...(pageUrl ? { pageUrl } : {}) },
      () => {
        settled = true
      },
    ).finally(() => {
      pendingStepSends.delete(p)
    })
    if (!settled) {
      pendingStepSends.add(p)
    }
  }

  function sameStepTarget(pending, info, el) {
    if (!pending || !info) return false
    if (el && pending.el && pending.el === el) return true
    if (pending.selector !== info.selector) return false
    const a = Array.isArray(pending.shadowHostSelectors) ? pending.shadowHostSelectors : []
    const b = Array.isArray(info.shadowHostSelectors) ? info.shadowHostSelectors : []
    if (a.length !== b.length) return false
    for (let i = 0; i < a.length; i++) {
      if (a[i] !== b[i]) return false
    }
    return true
  }

  function flushPendingInput(emit = true) {
    const pending = state.pendingInput
    if (!pending) return null
    state.pendingInput = null
    const step = {
      kind: 'input',
      selector: pending.selector,
      ...(pending.fallbackSelectors.length > 0 ? { fallbackSelectors: pending.fallbackSelectors } : {}),
      ...(Array.isArray(pending.shadowHostSelectors) && pending.shadowHostSelectors.length > 0
        ? { shadowHostSelectors: pending.shadowHostSelectors }
        : {}),
      ...(pending.label ? { label: pending.label } : {}),
      value: pending.value,
      ...(pending.sensitive ? { sensitive: true, redacted: true } : {}),
      timestamp: pending.timestamp,
    }
    if (emit) emitRecordedStep(step)
    return step
  }

  function resolveClickTarget(raw) {
    if (!raw || raw.nodeType !== 1) return raw
    if (typeof raw.closest === 'function') {
      const match = raw.closest(
        'a,button,input,select,textarea,summary,[role="button"],[role="link"],[role="menuitem"],[role="tab"],[role="checkbox"],[role="radio"],[role="switch"],[tabindex]:not([tabindex="-1"]),label',
      )
      if (match) return match
    }
    return raw
  }

  function isTextEntryElement(el) {
    if (!el || el.nodeType !== 1) return false
    const tag = String(el.tagName || '').toUpperCase()
    if (tag === 'TEXTAREA' || tag === 'SELECT') return true
    if (tag === 'INPUT') {
      const t = String(el.type || getAttr(el, 'type')).trim().toLowerCase()
      return NON_CLICK_TEXT_INPUTS.has(t)
    }
    return Boolean(el.isContentEditable)
  }

  function getEventTarget(ev) {
    if (!ev) return null
    let raw = ev.target || null
    if (typeof ev.composedPath === 'function') {
      const path = ev.composedPath()
      if (Array.isArray(path) && path.length > 0 && path[0]) {
        raw = path[0]
      }
    }
    if (raw && raw.nodeType === 3) {
      raw = raw.parentElement || raw.parentNode || null
    }
    return raw
  }

  function onClick(ev) {
    if (!state.recording) return
    if (isOwnHudEvent(ev)) return
    if (typeof ev.button === 'number' && ev.button !== 0) return

    const target = resolveClickTarget(getEventTarget(ev))
    if (!target || target.nodeType !== 1) return
    const info = buildSelectorInfo(target)
    if (!info.selector) return

    if (state.pendingInput && !sameStepTarget(state.pendingInput, info, target)) {
      flushPendingInput()
    }

    const tag = String(target.tagName || '').toUpperCase()
    if (tag === 'SELECT') return
    if (isTextEntryElement(target)) return

    emitRecordedStep({
      kind: 'click',
      selector: info.selector,
      ...(info.fallbackSelectors.length > 0 ? { fallbackSelectors: info.fallbackSelectors } : {}),
      ...(info.shadowHostSelectors.length > 0 ? { shadowHostSelectors: info.shadowHostSelectors } : {}),
      ...(info.fallbackText ? { fallbackText: info.fallbackText } : {}),
      ...(info.label ? { label: info.label } : {}),
      timestamp: Date.now(),
    })
  }

  function onInput(ev) {
    if (!state.recording) return
    if (isOwnHudEvent(ev)) return
    const el = getEventTarget(ev)
    if (!el || el.nodeType !== 1) return
    const tag = String(el.tagName || '').toUpperCase()
    if (tag === 'SELECT') return
    if (tag === 'INPUT') {
      const t = String(el.type || getAttr(el, 'type')).trim().toLowerCase()
      if (NON_RECORDABLE_INPUT_TYPES.has(t)) return
    }
    if (tag !== 'INPUT' && tag !== 'TEXTAREA' && !el.isContentEditable) return

    const info = buildSelectorInfo(el)
    if (!info.selector) return

    if (state.pendingInput && !sameStepTarget(state.pendingInput, info, el)) {
      flushPendingInput()
    }

    const captured = captureInputValue(el)
    state.pendingInput = {
      el,
      selector: info.selector,
      fallbackSelectors: info.fallbackSelectors,
      shadowHostSelectors: info.shadowHostSelectors,
      label: info.label,
      value: captured.value,
      sensitive: captured.sensitive,
      redacted: captured.redacted,
      timestamp: Date.now(),
    }
  }

  function onChange(ev) {
    if (!state.recording) return
    if (isOwnHudEvent(ev)) return
    const el = getEventTarget(ev)
    if (!el || el.nodeType !== 1) return
    const tag = String(el.tagName || '').toUpperCase()

    if (tag === 'SELECT') {
      flushPendingInput()
      const info = buildSelectorInfo(el)
      if (!info.selector) return
      const sensitive = isSensitiveField(el)
      emitRecordedStep({
        kind: 'select',
        selector: info.selector,
        ...(info.fallbackSelectors.length > 0 ? { fallbackSelectors: info.fallbackSelectors } : {}),
        ...(info.shadowHostSelectors.length > 0 ? { shadowHostSelectors: info.shadowHostSelectors } : {}),
        ...(info.label ? { label: info.label } : {}),
        value: sensitive ? REDACTED_MARKER : String(el.value || ''),
        ...(sensitive ? { sensitive: true, redacted: true } : {}),
        timestamp: Date.now(),
      })
      return
    }

    if (state.pendingInput && state.pendingInput.el === el) {
      const captured = captureInputValue(el)
      state.pendingInput.value = captured.value
      state.pendingInput.sensitive = captured.sensitive
      state.pendingInput.redacted = captured.redacted
      flushPendingInput()
    }
  }

  function onBlur(ev) {
    if (!state.recording || !state.pendingInput || state.cancelling) return
    if (isOwnHudEvent(ev)) return
    if (getEventTarget(ev) === state.pendingInput.el) {
      flushPendingInput()
    }
  }

  function onPointerRelease() {
    if (!state.cancelling) return
    setTimeout(() => {
      state.cancelling = false
    }, 0)
  }

  function onKeydown(ev) {
    if (!state.recording || !state.pendingInput) return
    if (isOwnHudEvent(ev)) return
    if (ev.key === 'Enter' && getEventTarget(ev) === state.pendingInput.el) {
      flushPendingInput()
    }
  }

  function onPageHide() {
    if (!state.recording) return
    flushPendingInput()
  }

  function maybeRecordSpaNavigate() {
    if (!state.recording || typeof location === 'undefined' || !location) return
    const nextUrl = String(location.href || '')
    if (!nextUrl || nextUrl === state.lastUrl) return
    state.lastUrl = nextUrl
    flushPendingInput()
    emitRecordedStep({
      kind: 'navigate',
      url: nextUrl,
      timestamp: Date.now(),
    })
  }

  function attachListeners() {
    const doc = getDoc()
    if (state.listenersAttached || !doc) return
    state.listenersAttached = true

    doc.addEventListener('click', onClick, true)
    doc.addEventListener('input', onInput, true)
    doc.addEventListener('change', onChange, true)
    doc.addEventListener('blur', onBlur, true)
    doc.addEventListener('focusout', onBlur, true)
    doc.addEventListener('keydown', onKeydown, true)
    doc.addEventListener('mouseup', onPointerRelease, true)
    doc.addEventListener('pointerup', onPointerRelease, true)
    doc.addEventListener('pointercancel', onPointerRelease, true)

    if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
      window.addEventListener('pagehide', onPageHide, true)
      window.addEventListener('popstate', maybeRecordSpaNavigate, true)
    }

    if (!state.historyWrapped && typeof history !== 'undefined' && history) {
      state.historyWrapped = true
      for (const method of ['pushState', 'replaceState']) {
        const orig = history[method]
        if (typeof orig === 'function') {
          history[method] = function wrappedHistory(...args) {
            const ret = orig.apply(this, args)
            maybeRecordSpaNavigate()
            return ret
          }
        }
      }
    }
  }

  function parsePiercingSelector(sel) {
    if (typeof sel !== 'string' || !sel.includes('>>>')) return null
    const parts = sel
      .split('>>>')
      .map((p) => p.trim())
      .filter(Boolean)
    if (parts.length <= 1) return null
    return {
      hostSelectors: parts.slice(0, -1),
      targetSelector: parts[parts.length - 1],
    }
  }

  function resolveShadowRootFromChain(hostSelectors, rootStart) {
    let rootNode = rootStart
    for (const hostSel of hostSelectors) {
      if (!rootNode || typeof rootNode.querySelector !== 'function') return null
      if (!hostSel || typeof hostSel !== 'string') return null
      let hostEl = null
      try {
        hostEl = rootNode.querySelector(hostSel)
      } catch {
        return null
      }
      if (!hostEl || !hostEl.shadowRoot) return null
      rootNode = hostEl.shadowRoot
    }
    return rootNode
  }

  function collectOpenShadowRoots(rootNode, out = [], seen = new Set()) {
    if (!rootNode || typeof rootNode.querySelectorAll !== 'function') return out
    let all = []
    try {
      all = rootNode.querySelectorAll('*')
    } catch {
      return out
    }
    for (let i = 0; i < all.length && out.length < 200; i++) {
      const el = all[i]
      if (el && el.shadowRoot && !seen.has(el.shadowRoot)) {
        seen.add(el.shadowRoot)
        out.push(el.shadowRoot)
        collectOpenShadowRoots(el.shadowRoot, out, seen)
      }
    }
    return out
  }

  function queryOpenShadowRoots(sel, doc) {
    if (!sel || !doc || typeof doc.querySelectorAll !== 'function') return null
    const roots = collectOpenShadowRoots(doc)
    const matches = []
    for (const sr of roots) {
      if (!sr || typeof sr.querySelectorAll !== 'function') continue
      try {
        const found = sr.querySelectorAll(sel)
        for (let i = 0; i < found.length; i++) {
          matches.push(found[i])
          if (matches.length > 1) return null
        }
      } catch {
        /* ignore invalid selector */
      }
    }
    return matches.length === 1 ? matches[0] : null
  }

  function queryFirstMatch(selectors, doc = getDoc(), opts = undefined) {
    if (!doc || typeof doc.querySelector !== 'function') return null
    const clean = (Array.isArray(selectors) ? selectors : []).filter(
      (s) => typeof s === 'string' && s.trim().length > 0,
    )
    if (clean.length === 0) return null

    const hostChain = Array.isArray(opts?.shadowHostSelectors)
      ? opts.shadowHostSelectors.filter((s) => typeof s === 'string' && s.trim().length > 0)
      : []

    if (hostChain.length > 0) {
      const shadowRoot = resolveShadowRootFromChain(hostChain, doc)
      if (!shadowRoot || typeof shadowRoot.querySelector !== 'function') return null
      for (const sel of clean) {
        const piercing = parsePiercingSelector(sel)
        if (piercing) {
          const nestedRoot = resolveShadowRootFromChain(piercing.hostSelectors, shadowRoot)
          if (nestedRoot && typeof nestedRoot.querySelector === 'function') {
            try {
              const hit = nestedRoot.querySelector(piercing.targetSelector)
              if (hit) return hit
            } catch {
              /* ignore invalid selector */
            }
          }
          continue
        }
        try {
          const found = shadowRoot.querySelector(sel)
          if (found) return found
        } catch {
          /* ignore invalid selector */
        }
      }
      return null
    }

    const hasStrongSelector = clean.some((s) => !isBareTagSelector(s))
    for (const sel of clean) {
      const piercing = parsePiercingSelector(sel)
      if (piercing) {
        const shadowRoot = resolveShadowRootFromChain(piercing.hostSelectors, doc)
        if (shadowRoot && typeof shadowRoot.querySelector === 'function') {
          try {
            const hit = shadowRoot.querySelector(piercing.targetSelector)
            if (hit) return hit
          } catch {
            /* ignore invalid selector */
          }
        }
        continue
      }
      if (hasStrongSelector && isBareTagSelector(sel)) continue
      try {
        const found = doc.querySelector(sel)
        if (found) return found
      } catch {
        /* ignore invalid selector */
      }
    }

    for (const sel of clean) {
      if (!SAFE_SHADOW_PIERCE_RE.test(sel)) continue
      const hit = queryOpenShadowRoots(sel, doc)
      if (hit) return hit
    }

    return null
  }

  function waitForElement(selectors, timeoutMs, doc = getDoc(), opts = undefined) {
    const clean = selectors.filter((s) => typeof s === 'string' && s.trim().length > 0)
    if (clean.length === 0) return Promise.resolve(null)
    const immediate = queryFirstMatch(clean, doc, opts)
    if (immediate) return Promise.resolve(immediate)

    const cap = Math.max(0, Math.min(Number(timeoutMs) || 5000, 30_000))
    if (cap === 0) return Promise.resolve(null)

    return new Promise((resolve) => {
      let settled = false
      let observer = null
      let pollTimer = null
      let endTimer = null

      function finish(found) {
        if (settled) return
        settled = true
        if (observer && typeof observer.disconnect === 'function') observer.disconnect()
        if (pollTimer !== null) clearInterval(pollTimer)
        if (endTimer !== null) clearTimeout(endTimer)
        resolve(found)
      }

      if (typeof MutationObserver === 'function' && doc && (doc.documentElement || doc.body)) {
        try {
          observer = new MutationObserver(() => {
            const hit = queryFirstMatch(clean, doc, opts)
            if (hit) finish(hit)
          })
          observer.observe(doc.documentElement || doc.body, {
            childList: true,
            subtree: true,
            attributes: true,
          })
        } catch {
          observer = null
        }
      }

      pollTimer = setInterval(() => {
        const hit = queryFirstMatch(clean, doc, opts)
        if (hit) finish(hit)
      }, 60)

      endTimer = setTimeout(() => {
        finish(queryFirstMatch(clean, doc, opts))
      }, cap)
    })
  }

  function dispatchReactEvents(el) {
    if (!el || typeof el.dispatchEvent !== 'function') return
    try {
      if (typeof InputEvent === 'function') {
        el.dispatchEvent(new InputEvent('input', { bubbles: true }))
      } else if (typeof Event === 'function') {
        el.dispatchEvent(new Event('input', { bubbles: true }))
      }
    } catch {
      if (typeof Event === 'function') el.dispatchEvent(new Event('input', { bubbles: true }))
    }
    if (typeof Event === 'function') {
      el.dispatchEvent(new Event('change', { bubbles: true }))
    }
  }

  function setNativeInputValue(el, value) {
    const proto = Object.getPrototypeOf(el)
    const desc = proto && Object.getOwnPropertyDescriptor(proto, 'value')
    if (desc && typeof desc.set === 'function') {
      desc.set.call(el, value)
    } else if ('value' in el) {
      el.value = value
    } else {
      el.textContent = value
    }
  }

  function applySelectOption(el, targetVal) {
    const str = String(targetVal ?? '')
    const options = Array.from(el.options || [])
    if (options.length === 0) {
      el.value = str
      dispatchReactEvents(el)
      return true
    }

    const trimmedLower = str.trim().toLowerCase()
    const matched =
      options.find((o) => String(o.value ?? '') === str) ||
      options.find(
        (o) =>
          String(o.textContent || '').trim() === str ||
          (typeof o.label === 'string' && o.label.trim() === str),
      ) ||
      (trimmedLower.length > 0
        ? options.find((o) => String(o.textContent || '').trim().toLowerCase().includes(trimmedLower))
        : undefined)

    if (!matched) return false
    for (const o of options) o.selected = o === matched
    el.value = matched.value
    dispatchReactEvents(el)
    return true
  }

  async function replayStep(step, opts = {}) {
    const stepIndex = typeof opts.stepIndex === 'number' ? opts.stepIndex : 0
    if (!step || typeof step !== 'object') {
      return { ok: false, failedStepIndex: stepIndex, error: 'Invalid recipe step.' }
    }

    const rawKind = String(step.kind || '').trim().toLowerCase()
    const kind = rawKind === 'fill' ? 'input' : rawKind

    if (kind === 'wait') {
      const waitMs = Math.max(0, Math.min(Number(step.ms ?? step.timeoutMs ?? 500), 30_000))
      await new Promise((r) => setTimeout(r, waitMs))
      return { ok: true }
    }

    if (kind === 'navigate') {
      const url = typeof step.url === 'string' ? step.url.trim() : ''
      if (!url) {
        return { ok: false, failedStepIndex: stepIndex, error: 'Navigate step missing URL.' }
      }
      try {
        const parsed = new URL(url)
        if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
          return { ok: false, failedStepIndex: stepIndex, error: `Unsupported protocol: ${parsed.protocol}` }
        }
        if (typeof location !== 'undefined' && location) {
          location.href = parsed.href
        }
        return { ok: true, navigated: true }
      } catch {
        return { ok: false, failedStepIndex: stepIndex, error: 'Invalid navigation URL.' }
      }
    }

    if ((kind === 'input' || kind === 'select') && (step.redacted || step.sensitive || step.value === REDACTED_MARKER)) {
      if (typeof opts.runtimeValue !== 'string' || opts.runtimeValue.length === 0) {
        return {
          ok: false,
          failedStepIndex: stepIndex,
          selector: step.selector,
          error: 'Sensitive field is redacted; provide a runtime value override to replay.',
        }
      }
    }

    const selectors = [step.selector, ...(Array.isArray(step.fallbackSelectors) ? step.fallbackSelectors : [])]
    const timeoutMs = Number(opts.timeoutMs ?? step.timeoutMs ?? 5000)
    const shadowHostSelectors = Array.isArray(step.shadowHostSelectors) ? step.shadowHostSelectors : undefined
    const target = await waitForElement(selectors, timeoutMs, getDoc(), { shadowHostSelectors })
    if (!target) {
      return {
        ok: false,
        failedStepIndex: stepIndex,
        selector: step.selector,
        error: `Element not found for selector: ${step.selector || '(none)'}`,
      }
    }

    try {
      if (typeof target.scrollIntoView === 'function') {
        target.scrollIntoView({ block: 'center', inline: 'center' })
      }
    } catch {
      /* ignore scrollIntoView errors in minimal environments */
    }

    if (kind === 'click') {
      try {
        if (typeof target.focus === 'function') target.focus()
        if (typeof target.click === 'function') {
          target.click()
        } else if (typeof target.dispatchEvent === 'function' && typeof Event === 'function') {
          target.dispatchEvent(new Event('click', { bubbles: true, cancelable: true }))
        }
        return { ok: true }
      } catch (e) {
        return {
          ok: false,
          failedStepIndex: stepIndex,
          selector: step.selector,
          error: e instanceof Error ? e.message : String(e),
        }
      }
    }

    if (kind === 'input') {
      const value = typeof opts.runtimeValue === 'string' ? opts.runtimeValue : String(step.value ?? '')
      try {
        if (typeof target.focus === 'function') target.focus()
        setNativeInputValue(target, value)
        dispatchReactEvents(target)
        return { ok: true }
      } catch (e) {
        return {
          ok: false,
          failedStepIndex: stepIndex,
          selector: step.selector,
          error: e instanceof Error ? e.message : String(e),
        }
      }
    }

    if (kind === 'select') {
      const value = typeof opts.runtimeValue === 'string' ? opts.runtimeValue : String(step.value ?? '')
      if (!applySelectOption(target, value)) {
        return {
          ok: false,
          failedStepIndex: stepIndex,
          selector: step.selector,
          error: `Select option not found: ${value}`,
        }
      }
      return { ok: true }
    }

    return { ok: false, failedStepIndex: stepIndex, error: `Unsupported step kind: ${kind}` }
  }

  function stopEarlyBuffer(discard = true) {
    if (earlyBufferTimer !== null) {
      clearTimeout(earlyBufferTimer)
      earlyBufferTimer = null
    }
    state.buffering = false
    const doc = getDoc()
    if (doc && typeof doc.removeEventListener === 'function') {
      for (const [evName, fn] of Object.entries(earlyBufferHandlers)) {
        doc.removeEventListener(evName, fn, true)
      }
    }
    for (const key of Object.keys(earlyBufferHandlers)) {
      delete earlyBufferHandlers[key]
    }
    if (discard) {
      state.earlyBuffer.length = 0
      return []
    }
    return state.earlyBuffer.splice(0, state.earlyBuffer.length)
  }

  function startEarlyBuffer() {
    const doc = getDoc()
    if (!doc || typeof doc.addEventListener !== 'function' || state.buffering || state.recording) return
    state.buffering = true
    state.earlyBuffer.length = 0

    const onEarlyClick = (ev) => {
      if (!state.buffering || state.recording) return
      if (isOwnHudEvent(ev)) return
      if (typeof ev.button === 'number' && ev.button !== 0) return
      const target = resolveClickTarget(getEventTarget(ev))
      if (!target || target.nodeType !== 1) return
      const info = buildSelectorInfo(target)
      if (!info.selector) return
      const tag = String(target.tagName || '').toUpperCase()
      if (tag === 'SELECT' || isTextEntryElement(target)) return
      state.earlyBuffer.push({ kind: 'click', info, timestamp: Date.now() })
    }

    const onEarlyInput = (ev) => {
      if (!state.buffering || state.recording) return
      if (isOwnHudEvent(ev)) return
      const el = getEventTarget(ev)
      if (!el || el.nodeType !== 1) return
      const tag = String(el.tagName || '').toUpperCase()
      if (tag === 'SELECT') return
      if (tag === 'INPUT') {
        const t = String(el.type || getAttr(el, 'type')).trim().toLowerCase()
        if (NON_RECORDABLE_INPUT_TYPES.has(t)) return
      }
      if (tag !== 'INPUT' && tag !== 'TEXTAREA' && !el.isContentEditable) return
      const info = buildSelectorInfo(el)
      if (!info.selector) return
      state.earlyBuffer.push({
        kind: 'input',
        el,
        info,
        captured: captureInputValue(el),
        timestamp: Date.now(),
      })
    }

    const onEarlyChange = (ev) => {
      if (!state.buffering || state.recording) return
      if (isOwnHudEvent(ev)) return
      const el = getEventTarget(ev)
      if (!el || el.nodeType !== 1) return
      const tag = String(el.tagName || '').toUpperCase()
      if (tag === 'SELECT') {
        const info = buildSelectorInfo(el)
        if (!info.selector) return
        const sensitive = isSensitiveField(el)
        state.earlyBuffer.push({
          kind: 'select',
          info,
          value: sensitive ? REDACTED_MARKER : String(el.value || ''),
          sensitive,
          timestamp: Date.now(),
        })
        return
      }
      state.earlyBuffer.push({
        kind: 'change-input',
        el,
        captured: captureInputValue(el),
        timestamp: Date.now(),
      })
    }

    const onEarlyBlur = (ev) => {
      if (!state.buffering || state.recording) return
      if (isOwnHudEvent(ev)) return
      state.earlyBuffer.push({ kind: 'blur', el: getEventTarget(ev), timestamp: Date.now() })
    }

    const onEarlyKeydown = (ev) => {
      if (!state.buffering || state.recording) return
      if (isOwnHudEvent(ev)) return
      if (ev && ev.key === 'Enter') {
        state.earlyBuffer.push({ kind: 'enter', el: getEventTarget(ev), timestamp: Date.now() })
      }
    }

    const onEarlySubmit = (ev) => {
      if (!state.buffering || state.recording) return
      if (isOwnHudEvent(ev)) return
      state.earlyBuffer.push({ kind: 'submit', timestamp: Date.now() })
    }

    earlyBufferHandlers.click = onEarlyClick
    earlyBufferHandlers.input = onEarlyInput
    earlyBufferHandlers.change = onEarlyChange
    earlyBufferHandlers.blur = onEarlyBlur
    earlyBufferHandlers.focusout = onEarlyBlur
    earlyBufferHandlers.keydown = onEarlyKeydown
    earlyBufferHandlers.submit = onEarlySubmit

    for (const [evName, fn] of Object.entries(earlyBufferHandlers)) {
      doc.addEventListener(evName, fn, true)
    }

    earlyBufferTimer = setTimeout(() => {
      stopEarlyBuffer(true)
    }, EARLY_BUFFER_TIMEOUT_MS)
  }

  function flushEarlyBuffer(entries) {
    for (const entry of entries) {
      if (!state.recording) break
      if (entry.kind === 'input') {
        if (state.pendingInput && !sameStepTarget(state.pendingInput, entry.info, entry.el)) {
          flushPendingInput()
        }
        state.pendingInput = {
          el: entry.el,
          selector: entry.info.selector,
          fallbackSelectors: entry.info.fallbackSelectors,
          shadowHostSelectors: entry.info.shadowHostSelectors,
          label: entry.info.label,
          value: entry.captured.value,
          sensitive: entry.captured.sensitive,
          redacted: entry.captured.redacted,
          timestamp: entry.timestamp,
        }
      } else if (entry.kind === 'change-input') {
        if (state.pendingInput && state.pendingInput.el === entry.el) {
          state.pendingInput.value = entry.captured.value
          state.pendingInput.sensitive = entry.captured.sensitive
          state.pendingInput.redacted = entry.captured.redacted
          flushPendingInput()
        }
      } else if (entry.kind === 'select') {
        flushPendingInput()
        emitRecordedStep({
          kind: 'select',
          selector: entry.info.selector,
          ...(entry.info.fallbackSelectors.length > 0 ? { fallbackSelectors: entry.info.fallbackSelectors } : {}),
          ...(entry.info.shadowHostSelectors?.length > 0 ? { shadowHostSelectors: entry.info.shadowHostSelectors } : {}),
          ...(entry.info.label ? { label: entry.info.label } : {}),
          value: entry.value,
          ...(entry.sensitive ? { sensitive: true, redacted: true } : {}),
          timestamp: entry.timestamp,
        })
      } else if (entry.kind === 'click') {
        if (state.pendingInput && !sameStepTarget(state.pendingInput, entry.info)) {
          flushPendingInput()
        }
        emitRecordedStep({
          kind: 'click',
          selector: entry.info.selector,
          ...(entry.info.fallbackSelectors.length > 0 ? { fallbackSelectors: entry.info.fallbackSelectors } : {}),
          ...(entry.info.shadowHostSelectors?.length > 0 ? { shadowHostSelectors: entry.info.shadowHostSelectors } : {}),
          ...(entry.info.fallbackText ? { fallbackText: entry.info.fallbackText } : {}),
          ...(entry.info.label ? { label: entry.info.label } : {}),
          timestamp: entry.timestamp,
        })
      } else if (entry.kind === 'blur' || entry.kind === 'enter') {
        if (state.pendingInput && entry.el === state.pendingInput.el) {
          flushPendingInput()
        }
      } else if (entry.kind === 'submit') {
        if (state.pendingInput) {
          flushPendingInput()
        }
      }
    }
  }

  function applyStartState(opts) {
    const buffered = stopEarlyBuffer(false)
    const isResume = Boolean(opts && opts.resume && state.recording)
    state.recording = true
    state.cancelling = false
    if (!isResume) {
      state.pendingInput = null
      state.stepCount =
        typeof opts?.stepCount === 'number' && Number.isFinite(opts.stepCount) ? opts.stepCount : 0
    } else if (typeof opts?.stepCount === 'number' && Number.isFinite(opts.stepCount)) {
      state.stepCount = Math.max(state.stepCount, opts.stepCount)
    }
    state.recipeName = typeof opts?.name === 'string' ? opts.name : isResume ? state.recipeName : ''
    state.lastUrl = typeof location !== 'undefined' && location ? String(location.href || '') : ''
    attachListeners()
    mountHud()
    if (buffered.length > 0) {
      flushEarlyBuffer(buffered)
    }
  }

  function handleMessage(msg, _sender, sendResponse) {
    if (!msg || typeof msg !== 'object') return false

    if (msg.type === 'ux:recipes:recorder-control') {
      const cmd = msg.command
      if (cmd === 'start') {
        applyStartState(msg)
        sendResponse?.({ ok: true, recording: true, stepCount: state.stepCount })
        return false
      }
      if (cmd === 'stop') {
        stopEarlyBuffer(true)
        const flushed = msg.discard ? null : flushPendingInput()
        state.cancelling = false
        state.pendingInput = null
        state.recording = false
        state.stepCount = 0
        disposeHud()
        sendResponse?.({ ok: true, recording: false, flushed })
        return false
      }
      if (cmd === 'update-count') {
        if (typeof msg.stepCount === 'number' && Number.isFinite(msg.stepCount)) {
          state.stepCount = msg.stepCount
          updateHudCount()
        }
        sendResponse?.({ ok: true, stepCount: state.stepCount })
        return false
      }
      if (cmd === 'status' || cmd === 'ping') {
        sendResponse?.({ ok: true, recording: state.recording, stepCount: state.stepCount })
        return false
      }
      sendResponse?.({ ok: false, error: `Unknown recorder command: ${String(cmd)}` })
      return false
    }

    if (msg.type === 'ux:recipes:recorder-flush') {
      const flushed = flushPendingInput(false)
      if (pendingStepSends.size === 0) {
        sendResponse?.({ ok: true, step: flushed })
        return false
      }
      void drainPendingStepSends(1500).then(() => {
        sendResponse?.({ ok: true, step: flushed })
      })
      return true
    }

    if (msg.type === 'ux:recipes:replay-step') {
      void replayStep(msg.step, {
        stepIndex: msg.stepIndex,
        runtimeValue: msg.runtimeValue,
        timeoutMs: msg.timeoutMs,
      }).then((res) => sendResponse?.(res))
      return true
    }

    return false
  }

  if (typeof chrome !== 'undefined' && chrome.runtime && chrome.runtime.onMessage) {
    chrome.runtime.onMessage.addListener(handleMessage)
  }

  if (typeof chrome !== 'undefined' && chrome.runtime && typeof chrome.runtime.sendMessage === 'function') {
    const resumeUrl = typeof location !== 'undefined' && location ? String(location.href || '') : ''
    startEarlyBuffer()
    void sendSwMessage({ type: 'ux:recipes:recorder-resume', url: resumeUrl }).then((res) => {
      if (res && res.ok && res.recording === true) {
        if (!state.recording) {
          applyStartState({
            stepCount: res.stepCount,
            name: res.name,
            resume: true,
          })
        } else {
          stopEarlyBuffer(true)
          if (typeof res.stepCount === 'number' && Number.isFinite(res.stepCount)) {
            state.stepCount = Math.max(state.stepCount, res.stepCount)
            updateHudCount()
          }
        }
      } else {
        stopEarlyBuffer(true)
      }
    })
  }

  const api = {
    HOST_ID,
    HUD_CSS,
    isSensitiveField,
    buildSelectorInfo,
    mountHud,
    disposeHud,
    flushPendingInput,
    replayStep,
    handleMessage,
    isBuffering: () => state.buffering,
    getState: () => ({
      recording: state.recording,
      stepCount: state.stepCount,
      hasHud: Boolean(state.hud),
    }),
  }

  root.__awcRecipeRecorderApi = api
  if (typeof module === 'object' && module && module.exports) {
    module.exports = api
  }
})(typeof globalThis !== 'undefined' ? globalThis : this)
