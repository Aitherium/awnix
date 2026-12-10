/* global chrome, window, document, location, setTimeout, clearTimeout, setInterval, clearInterval, getComputedStyle, KeyboardEvent, Event */
// awconnect -- AitherOS Online: the Living OS over any page.
// =============================================================================
// Ported from awconnect/content/aither-overlay-bridge.js. Injects aitherium.com's
// REAL Living OS as a TRANSPARENT iframe over the page: the page stays usable
// underneath, the OS floats on top. This is not a hand-rolled taskbar, it IS
// aitherium.com (same dock, apps, brain bar, sign-in), so it is always in sync.
// The OS drives the page underneath through a postMessage bridge (os->page /
// page->os) using the page-automation primitives below.
//
// Needs living-os-core.js first (the pure geometry + routing; unit-tested).
//
// aitherium.com must allow being framed: no X-Frame-Options and a frame-ancestors
// that admits the page (AitherVeil next.config.ts, the '/' headers entry). If the
// OS does not answer os-ready within the budget, the overlay removes itself and
// says so in a one-line hint.
//
// How it gets here (src/background/livingOs.ts):
//   Alt+O / "Show AitherOS here"   activeTab + scripting, the ACTIVE tab only
//   "AitherOS dock on every page"  a dynamic content script, registered only after
//                                  the user grants the optional <all_urls> host
//                                  permission from that toggle
;(() => {
  'use strict'
  const core = window.__awcLivingOsCore
  if (!core) return
  if (window.__aitherOverlay) return
  // Never over the OS itself, never on the social surfaces (repeated here because the
  // activeTab path reaches pages the registered script's excludeMatches never sees).
  if (core.guardedHost(location.hostname)) return
  if (window.top !== window) return

  window.__aitherOverlay = true
  const { OS_ORIGIN, OS_URL } = core
  const Z = 2147483600
  const LIVING_OS_MESSAGE = 'awconnect:living-os'
  const CONTROL_MESSAGE = 'awconnect:living-os-control'
  const AUTH_KEY = 'awc_auth'

  // ── Page-automation primitives the OS drives ────────────────────────────────
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
  async function waitFor(sel, ms = 6000) {
    const end = Date.now() + ms
    while (Date.now() < end) {
      const el = document.querySelector(sel)
      if (el) return el
      await sleep(120)
    }
    return null
  }
  const pageBridge = {
    async click(sel) {
      const el = await waitFor(sel)
      if (!el) return { ok: false, error: 'not found: ' + sel }
      el.scrollIntoView({ block: 'center' })
      el.click()
      return { ok: true }
    },
    async type(sel, text) {
      const el = await waitFor(sel)
      if (!el) return { ok: false, error: 'not found: ' + sel }
      el.focus()
      // execCommand works on plain inputs and rich (Draft.js/contenteditable) editors.
      try {
        document.execCommand('selectAll', false, null)
        document.execCommand('insertText', false, String(text))
      } catch {
        el.value = String(text)
        el.dispatchEvent(new Event('input', { bubbles: true }))
      }
      return { ok: true }
    },
    async read(sel) {
      const el = sel ? document.querySelector(sel) : document.body
      return { ok: true, text: (el ? el.innerText : '').slice(0, 8000) }
    },
    async scroll(sel) {
      if (sel) {
        const el = document.querySelector(sel)
        if (el) el.scrollIntoView({ block: 'center' })
      } else {
        window.scrollBy(0, window.innerHeight * 0.8)
      }
      return { ok: true }
    },
    async key(sel, key) {
      const el = sel ? await waitFor(sel) : document.activeElement
      if (!el) return { ok: false, error: 'not found: ' + sel }
      el.focus()
      // A real sequence: rich editors (Slate, Draft.js) listen on keypress/keyup too.
      const opts = { key, code: key === 'Enter' ? 'Enter' : undefined, bubbles: true, cancelable: true }
      for (const type of ['keydown', 'keypress', 'keyup']) el.dispatchEvent(new KeyboardEvent(type, opts))
      return { ok: true }
    },
    async info() {
      return { ok: true, url: location.href, title: document.title }
    },
  }
  async function runPageAction(m) {
    try {
      switch (m.action) {
        case 'click':
          return await pageBridge.click(m.selector)
        case 'type':
          return await pageBridge.type(m.selector, m.text)
        case 'read':
          return await pageBridge.read(m.selector)
        case 'scroll':
          return await pageBridge.scroll(m.selector)
        case 'info':
          return await pageBridge.info()
        case 'key':
          return await pageBridge.key(m.selector, m.key || 'Enter')
        default:
          return { ok: false, error: 'unknown action: ' + m.action }
      }
    } catch (e) {
      return { ok: false, error: String((e && e.message) || e) }
    }
  }

  // ── Ambient page context (pushed to the OS, only to OS_ORIGIN, capped) ──────
  const CONTEXT_TEXT_CAP = 4000
  function collectPageContext() {
    let selection = ''
    try {
      selection = String(window.getSelection() || '').slice(0, 1000)
    } catch {
      /* denied */
    }
    const meta = (name) => {
      const el = document.querySelector(`meta[name="${name}"], meta[property="og:${name}"]`)
      return el ? String(el.getAttribute('content') || '').slice(0, 400) : ''
    }
    const root = document.querySelector('main, article, [role=main]') || document.body
    let text = ''
    try {
      text = String((root && root.innerText) || '')
        .replace(/\n{3,}/g, '\n\n')
        .slice(0, CONTEXT_TEXT_CAP)
    } catch {
      /* detached */
    }
    const headings = []
    try {
      document.querySelectorAll('h1, h2').forEach((h) => {
        if (headings.length < 20) {
          const t = String(h.innerText || '').trim().slice(0, 120)
          if (t) headings.push(t)
        }
      })
    } catch {
      /* detached */
    }
    return {
      url: location.href,
      host: location.hostname,
      title: document.title,
      description: meta('description'),
      selection,
      headings,
      text,
      truncated: text.length >= CONTEXT_TEXT_CAP,
      at: Date.now(),
    }
  }

  let lastContextSig = ''
  function publishPageContext(force) {
    if (!ready) return
    const ctx = collectPageContext()
    // The signature excludes `at` and the body: a quiet page posts nothing.
    const sig = ctx.url + '|' + ctx.title + '|' + ctx.selection + '|' + ctx.text.length
    if (!force && sig === lastContextSig) return
    lastContextSig = sig
    postToOs({ __aither: 'os-page-context', context: ctx })
  }

  /** Ask the service worker (the one context that can reach loopback and the sign-in). */
  function relayToSW(op, payload, reply) {
    try {
      chrome.runtime.sendMessage({ type: LIVING_OS_MESSAGE, op, ...(payload || {}) }, (res) => {
        // Report a sleeping/gone worker instead of dropping the callback: a silent
        // drop leaves the OS spinning.
        if (chrome.runtime.lastError) {
          reply({ ok: false, error: String(chrome.runtime.lastError.message || 'extension unavailable') })
          return
        }
        reply(res || { ok: false, error: 'no response from extension' })
      })
    } catch (e) {
      reply({ ok: false, error: String((e && e.message) || e) })
    }
  }

  /** ONE THREAD: tell the OS which shared conversation the side panel is in. */
  function publishThread() {
    relayToSW('thread-get', {}, (res) => {
      if (res && typeof res.threadId === 'string' && res.threadId) {
        postToOs({ __aither: 'os-thread', threadId: res.threadId, source: 'awconnect' })
      }
    })
  }
  // ...and again whenever the panel moves it (a new or resumed Cloud chat). The OS's own
  // move comes back stamped source 'os' and is not echoed to it.
  try {
    chrome.storage.onChanged.addListener((changes, areaName) => {
      const c = areaName === 'local' && changes && changes.awc_os_thread
      const v = c && c.newValue
      if (torn || !ready || !v || v.source === 'os' || typeof v.threadId !== 'string') return
      postToOs({ __aither: 'os-thread', threadId: v.threadId, source: 'awconnect' })
    })
  } catch {
    /* no chrome.storage here (the desk's shim): publishThread on ready still runs */
  }

  // targetOrigin is ALWAYS OS_ORIGIN, never '*': page text and the bearer go only
  // to aitherium.com, never to whatever the host page might frame.
  function postToOs(payload) {
    try {
      frame.contentWindow.postMessage(payload, OS_ORIGIN)
    } catch {
      /* frame gone */
    }
  }

  let lastAdapterUrl = ''
  // True while the current page has a site adapter (Discord, …): see publishSiteAdapter.
  let siteAdapterLive = false

  function publishSiteAdapter(force) {
    if (!ready) return
    if (!force && location.href === lastAdapterUrl) return
    lastAdapterUrl = location.href
    relayToSW('site-adapter', { host: location.hostname, url: location.href }, (res) => {
      // Remembered so the right-click below only takes over on adapter pages.
      siteAdapterLive = !!(res && res.ok && res.adapter)
      // adapter:null is a normal answer; posted so the OS clears stale actions.
      postToOs({
        __aither: 'os-site-adapter',
        adapter: res && res.ok ? res.adapter : null,
        error: res && !res.ok ? res.error : undefined,
      })
    })
  }

  function publishLocalNode() {
    relayToSW('probe-node', null, (res) => {
      postToOs({ __aither: 'os-local-node', node: res && res.online ? { online: true, baseUrl: res.baseUrl } : { online: false } })
    })
  }

  // `signOut`: the auth record changed (side panel sign-in/out). An explicit empty
  // answer then posts identity:null / token:null so the OS clears its host session
  // and bearer (contract C2) instead of keeping a signed-out user signed in.
  function publishIdentity(signOut) {
    relayToSW('identity', null, (res) => {
      const m = core.authHandoff('identity', res, !!signOut)
      if (m) postToOs(m)
    })
  }
  function publishToken(signOut) {
    relayToSW('token', null, (res) => {
      const m = core.authHandoff('token', res, !!signOut)
      if (m) postToOs(m)
    })
  }

  // ── Overlay container + transparent OS iframe ───────────────────────────────
  const host = document.createElement('div')
  host.id = 'aither-os-overlay'
  // opacity:0 until os-ready: no flash of a "refused to connect" frame.
  host.style.cssText = `position:fixed;inset:0;z-index:${Z};pointer-events:none;background:transparent;opacity:0;transition:opacity .25s ease;`
  const frame = document.createElement('iframe')
  frame.id = 'aither-os-frame'
  frame.src = OS_URL
  frame.allow = 'clipboard-write; microphone; camera; fullscreen; autoplay'
  frame.setAttribute('allowtransparency', 'true')
  frame.style.cssText = 'width:100%;height:100%;border:0;background:transparent;color-scheme:normal;pointer-events:none;'
  host.appendChild(frame)

  const hint = document.createElement('div')
  hint.id = 'aither-os-hint'
  hint.textContent = 'AitherOS overlay (Alt+` to interact)'
  hint.style.cssText = `position:fixed;left:12px;bottom:12px;z-index:${Z + 1};pointer-events:none;
    background:rgba(14,16,20,.9);color:#8a99a8;font:11px ui-monospace,Menlo,monospace;
    padding:5px 9px;border:1px solid #333a44;border-radius:8px;opacity:0;transition:opacity .4s ease;`

  // Visible minimize / close. A keyboard toggle is not enough: keys stop reaching
  // this page the moment the cross-origin OS frame has focus.
  const btnCss = `position:fixed;left:12px;bottom:10px;z-index:${Z + 1};display:none;
    width:26px;height:26px;border-radius:7px;background:rgba(14,16,20,.9);color:#8a99a8;
    border:1px solid #333a44;cursor:pointer;line-height:1;padding:0;`
  const minBtn = document.createElement('button')
  minBtn.id = 'aither-os-min'
  minBtn.textContent = '▾'
  minBtn.title = 'Minimize the AitherOS toolbar'
  minBtn.style.cssText = btnCss + 'font-size:13px;'
  const closeBtn = document.createElement('button')
  closeBtn.id = 'aither-os-close'
  closeBtn.textContent = '×'
  closeBtn.title = 'Close AitherOS on this tab (Alt+O to reopen)'
  closeBtn.style.cssText = btnCss + 'font-size:15px;'
  // The minimized handle is a thin edge tab, draggable up/down, dimmed until hovered.
  // Resting size/opacity raised 2026-10-06: at 14px and .45 the owner could not FIND
  // the tab after minimizing ("i minimise the awconnect taskbar but now i cant bring
  // it back") — a restore control nobody can see is a one-way door.
  const restoreBtn = document.createElement('button')
  restoreBtn.id = 'aither-os-restore'
  restoreBtn.textContent = '⚡'
  restoreBtn.title = 'Show the AitherOS toolbar (drag to move)'
  restoreBtn.style.cssText = `position:fixed;left:0;top:60%;z-index:${Z + 1};display:none;
    width:18px;height:48px;padding:0;border-radius:0 10px 10px 0;background:rgba(14,16,20,.92);color:#22d3ee;
    border:1px solid rgba(34,211,238,.65);border-left:0;cursor:pointer;font-size:13px;line-height:1;
    opacity:.75;transition:opacity .15s ease,width .15s ease;touch-action:none;`
  restoreBtn.addEventListener('mouseenter', () => {
    restoreBtn.style.opacity = '1'
    restoreBtn.style.width = '26px'
  })
  restoreBtn.addEventListener('mouseleave', () => {
    restoreBtn.style.opacity = '.75'
    restoreBtn.style.width = '18px'
  })

  const UI_KEY = 'aither-overlay-ui'
  let handleTopPct = 60
  function saveUi() {
    try {
      chrome.storage.local.set({ [UI_KEY]: { minimized, handleTopPct } })
    } catch {
      /* not in extension context */
    }
  }
  function placeHandle() {
    restoreBtn.style.top = `calc(${handleTopPct}% - 22px)`
  }

  let drag = null
  restoreBtn.addEventListener('pointerdown', (e) => {
    drag = { y0: e.clientY, moved: false }
    try {
      restoreBtn.setPointerCapture(e.pointerId)
    } catch {
      /* old engine */
    }
  })
  restoreBtn.addEventListener('pointermove', (e) => {
    if (!drag) return
    if (Math.abs(e.clientY - drag.y0) > 4) drag.moved = true
    if (!drag.moved) return
    handleTopPct = Math.min(95, Math.max(5, (e.clientY / Math.max(1, window.innerHeight)) * 100))
    placeHandle()
  })
  restoreBtn.addEventListener('pointerup', () => {
    const moved = drag && drag.moved
    drag = null
    if (moved) {
      saveUi()
      return
    }
    minimized = false
    saveUi()
    renderMode()
  })

  // ── State + rendering (the decisions live in living-os-core.js) ─────────────
  let ready = false
  let interactive = false
  let minimized = false
  let regions = []
  let dockHint = { ...core.DEFAULT_DOCK }
  let hintTimer = null
  let lastMode = null

  function showHint(text, ms = 5000) {
    hint.textContent = text
    hint.style.opacity = '1'
    clearTimeout(hintTimer)
    hintTimer = setTimeout(() => {
      hint.style.opacity = '0'
    }, ms)
  }

  const viewState = () => ({
    ready,
    interactive,
    minimized,
    regions,
    dock: dockHint,
    vw: window.innerWidth,
    vh: window.innerHeight,
  })

  function placeControls() {
    const p = core.controlsPlacement(dockHint, ready && !minimized)
    minBtn.style.left = p.left + 'px'
    minBtn.style.bottom = p.bottom + 'px'
    closeBtn.style.left = p.left + 30 + 'px'
    closeBtn.style.bottom = p.bottom + 'px'
    placeHandle()
    hint.style.left = p.left + 'px'
    hint.style.bottom = p.bottom + 36 + 'px'
  }

  // Push the page's content clear of the dock (owner: "push the page up, not float
  // over it"). Handles BOTH normal scrolling documents AND full-viewport 100vh SPAs
  // (Antigravity, Discord, Gmail, Slack) plus position:fixed edge-anchored bars.
  const EDGE_PAD_PROP = { bottom: 'paddingBottom', top: 'paddingTop', left: 'paddingLeft', right: 'paddingRight' }
  const RESERVE_STYLE_ID = 'aither-os-viewport-reserve'
  const OWN_ELS = new Set([host, hint, minBtn, closeBtn, restoreBtn])
  const savedStyles = new Map() // el -> Map<prop, { val, prio }>
  let padObserver = null
  let padDebounce = null

  function setTrackedStyle(el, prop, val, priority = '') {
    if (!el || !el.style) return
    let map = savedStyles.get(el)
    if (!map) {
      map = new Map()
      savedStyles.set(el, map)
    }
    if (!map.has(prop)) {
      map.set(prop, {
        val: el.style.getPropertyValue(prop),
        prio: el.style.getPropertyPriority(prop),
      })
    }
    el.style.setProperty(prop, val, priority)
  }

  function clearPagePad() {
    if (padDebounce) {
      clearTimeout(padDebounce)
      padDebounce = null
    }
    if (padObserver) {
      try {
        padObserver.disconnect()
      } catch {
        /* noop */
      }
      padObserver = null
    }
    for (const [el, map] of savedStyles) {
      for (const [prop, prev] of map) {
        try {
          if (prev.val) el.style.setProperty(prop, prev.val, prev.prio)
          else el.style.removeProperty(prop)
        } catch {
          /* gone */
        }
      }
    }
    savedStyles.clear()
    try {
      const st = document.getElementById(RESERVE_STYLE_ID)
      if (st) st.remove()
      document.documentElement.removeAttribute('data-aither-dock-edge')
      document.documentElement.style.removeProperty('--aither-dock-pad')
    } catch {
      /* noop */
    }
  }

  function isOwnNode(el) {
    if (!el) return true
    if (OWN_ELS.has(el)) return true
    if (el.id && (el.id.startsWith('aither-os-') || el.id.startsWith('awconnect-'))) return true
    return false
  }

  function applyPagePad() {
    const edge = dockHint.edge || 'bottom'
    const prop = EDGE_PAD_PROP[edge] || 'paddingBottom'
    const cssPadProp = prop.replace(/[A-Z]/g, (m) => '-' + m.toLowerCase())
    const horizontal = edge === 'left' || edge === 'right'
    const pad = core.pagePad(viewState())
    clearPagePad()
    if (!pad) return

    const px = pad + 'px'
    const vw = window.innerWidth
    const vh = window.innerHeight
    const root = document.documentElement
    const body = document.body

    // 1. Reversible viewport-reserve stylesheet + CSS custom property for pages/SPAs.
    try {
      root.setAttribute('data-aither-dock-edge', edge)
      root.style.setProperty('--aither-dock-pad', px)
      const styleEl = document.createElement('style')
      styleEl.id = RESERVE_STYLE_ID
      styleEl.textContent = horizontal
        ? `html[data-aither-dock-edge="${edge}"] { scroll-padding-${edge}: ${px} !important; }`
        : `html[data-aither-dock-edge="${edge}"] { scroll-padding-${edge}: ${px} !important; }`
      ;(document.head || root).appendChild(styleEl)
    } catch {
      /* noop */
    }

    // 2. Detect full-viewport 100vh / overflow-hidden SPA shells (Antigravity, Discord, Gmail, Slack)
    //    vs normal scrolling documents.
    const rootCS = root ? getComputedStyle(root) : null
    const bodyCS = body ? getComputedStyle(body) : null
    const isViewportLockedSpa =
      !horizontal &&
      !!body &&
      ((bodyCS && (bodyCS.overflowY === 'hidden' || bodyCS.overflow === 'hidden')) ||
        (rootCS && (rootCS.overflowY === 'hidden' || rootCS.overflow === 'hidden')) ||
        (Math.abs(body.scrollHeight - vh) <= 12 && Math.abs(body.getBoundingClientRect().height - vh) <= 12))

    if (isViewportLockedSpa) {
      // Clamp root + body height so 100%/100vh flex-column SPA shells shrink cleanly above the taskbar.
      const hCalc = `calc(100vh - ${px})`
      for (const el of [root, body]) {
        if (!el) continue
        setTrackedStyle(el, 'box-sizing', 'border-box', 'important')
        setTrackedStyle(el, 'height', hCalc, 'important')
        setTrackedStyle(el, 'max-height', hCalc, 'important')
        if (edge === 'top') setTrackedStyle(el, 'margin-top', px, 'important')
      }
      // Also clamp direct SPA mount roots (e.g. #root, #app, #__next, [data-reactroot]) that hardcode 100vh/100dvh.
      let clamped = 0
      for (const child of body.children) {
        if (isOwnNode(child)) continue
        const r = child.getBoundingClientRect()
        if (r.height >= vh - 12 && r.width >= vw * 0.5) {
          setTrackedStyle(child, 'box-sizing', 'border-box', 'important')
          setTrackedStyle(child, 'height', hCalc, 'important')
          setTrackedStyle(child, 'max-height', hCalc, 'important')
          if (++clamped >= 6) break
        }
      }
    } else {
      for (const el of [root, body]) {
        if (!el) continue
        setTrackedStyle(el, cssPadProp, px)
      }
    }

    // 3. Pad internal scroll containers AND lift position:fixed edge-anchored bars (composers, footers, toolbars).
    let paddedScrollers = 0
    let liftedFixed = 0
    const nodes = document.querySelectorAll('div, main, section, footer, header, nav, aside, form')
    for (const el of nodes) {
      if (isOwnNode(el)) continue
      const cs = getComputedStyle(el)

      // 3a. Lift fixed edge-anchored bars (not full-screen backdrops).
      if (cs.position === 'fixed' && liftedFixed < 24) {
        const rect = el.getBoundingClientRect()
        if (rect.width > 0 && rect.height > 0) {
          const isBackdrop = rect.width >= vw - 8 && rect.height >= vh - 8
          if (!isBackdrop) {
            if (edge === 'bottom' && rect.bottom >= vh - pad - 4 && rect.top > vh * 0.35 && rect.height < vh * 0.6) {
              const curBot = parseFloat(cs.bottom)
              if (Number.isFinite(curBot)) {
                setTrackedStyle(el, 'bottom', Math.round(curBot + pad) + 'px', 'important')
                liftedFixed++
              } else {
                setTrackedStyle(el, 'margin-bottom', px, 'important')
                liftedFixed++
              }
            } else if (edge === 'top' && rect.top <= pad + 4 && rect.bottom < vh * 0.6) {
              const curTop = parseFloat(cs.top)
              if (Number.isFinite(curTop)) {
                setTrackedStyle(el, 'top', Math.round(curTop + pad) + 'px', 'important')
                liftedFixed++
              }
            } else if (edge === 'left' && rect.left <= pad + 4 && rect.right < vw * 0.6) {
              const curLeft = parseFloat(cs.left)
              if (Number.isFinite(curLeft)) {
                setTrackedStyle(el, 'left', Math.round(curLeft + pad) + 'px', 'important')
                liftedFixed++
              }
            } else if (edge === 'right' && rect.right >= vw - pad - 4 && rect.left > vw * 0.4) {
              const curRight = parseFloat(cs.right)
              if (Number.isFinite(curRight)) {
                setTrackedStyle(el, 'right', Math.round(curRight + pad) + 'px', 'important')
                liftedFixed++
              }
            }
          }
        }
        continue
      }

      // 3b. Clamp inner 100vh wrappers inside SPAs & pad overflowing scroll containers.
      if (!horizontal && isViewportLockedSpa && paddedScrollers < 24) {
        const rect = el.getBoundingClientRect()
        if (rect.height >= vh - 8 && rect.top <= 4 && (cs.overflowY === 'hidden' || cs.display === 'flex' || cs.display === 'grid')) {
          setTrackedStyle(el, 'max-height', `calc(100vh - ${px})`, 'important')
        }
      }
      if (paddedScrollers < 24) {
        const o = cs[horizontal ? 'overflowX' : 'overflowY']
        const overflows = horizontal ? el.scrollWidth > el.clientWidth + 10 : el.scrollHeight > el.clientHeight + 10
        if ((o === 'auto' || o === 'scroll') && overflows) {
          setTrackedStyle(el, cssPadProp, px)
          paddedScrollers++
        }
      }
    }

    // 4. Keep SPA route transitions / newly mounted bottom composers lifted automatically.
    const MO = typeof window !== 'undefined' ? window.MutationObserver : undefined
    if (body && typeof MO === 'function') {
      padObserver = new MO(() => {
        if (torn || padDebounce) return
        padDebounce = setTimeout(() => {
          padDebounce = null
          if (!torn && core.pagePad(viewState()) > 0) applyPagePad()
        }, 250)
      })
      try {
        padObserver.observe(body, { childList: true, subtree: true })
      } catch {
        /* noop */
      }
    }
  }

  const MODE_TEXT = {
    loading: 'AitherOS overlay (Alt+` to interact)',
    minimized: 'AitherOS toolbar minimized (⚡ to restore)',
    interactive: 'AitherOS: interacting (Alt+` or Alt+O to use the page)',
    clipped: 'AitherOS: dock live, page pass-through (Alt+` to switch)',
    waiting: 'AitherOS overlay (Alt+` to interact)',
  }

  function renderMode() {
    if (torn) return
    host.style.pointerEvents = 'none'
    const plan = core.renderPlan(viewState())
    frame.style.clipPath = plan.clip
    frame.style.pointerEvents = plan.pointer
    host.dataset.mode = plan.mode
    if (plan.mode !== lastMode) {
      lastMode = plan.mode
      showHint(MODE_TEXT[plan.mode])
    }
    minBtn.style.display = ready && !minimized ? 'block' : 'none'
    closeBtn.style.display = ready && !minimized ? 'block' : 'none'
    restoreBtn.style.display = ready && minimized ? 'block' : 'none'
    placeControls()
    applyPagePad()
  }

  minBtn.addEventListener('click', () => {
    minimized = true
    saveUi()
    renderMode()
  })
  closeBtn.addEventListener('click', () => teardown())

  // Leave the page as we found it; release the latch so Alt+O can summon a fresh one.
  let torn = false
  let contextTimer = null
  let readyTimeout = null
  function teardown() {
    if (torn) return
    ready = false
    try {
      applyPagePad()
    } catch {
      /* page gone */
    }
    torn = true
    clearTimeout(readyTimeout)
    clearTimeout(hintTimer)
    clearInterval(contextTimer)
    for (const el of [host, hint, minBtn, closeBtn, restoreBtn]) el.remove()
    window.__aitherOverlay = false
  }

  function setInteractive(on) {
    interactive = on
    renderMode()
  }

  // The worker's control plane: Alt+O on a tab that already has the overlay flips
  // interact/pass-through (a browser shortcut works even while the OS frame has
  // focus, unlike the page's Alt+`); "Show AitherOS here" dismisses.
  try {
    chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
      if (torn || !msg || msg.type !== CONTROL_MESSAGE) return
      if (msg.op === 'ping') sendResponse({ ok: true, ready, interactive, mode: lastMode })
      else if (msg.op === 'os-command') {
        // awsh from anywhere: "Open awsh" from the worker's menu. Only the fixed ids the OS
        // accepts (Veil os-command.ts); anything else is not forwarded.
        if (!ready || msg.id !== 'awsh.open') return sendResponse({ ok: false })
        postToOs({ __aither: 'os-command', id: msg.id, args: {}, source: 'awconnect' })
        sendResponse({ ok: true })
      }
      else if (msg.op === 'toggle-interactive') {
        setInteractive(!interactive)
        sendResponse({ ok: true, interactive })
      } else if (msg.op === 'dismiss') {
        /* SUMMON SEMANTICS (owner report 2026-10-06: "i minimise the awconnect
         * taskbar but now i cant bring it back"). Alt+O and the menu both land
         * HERE, and pressing them on a MINIMIZED overlay means "give me the
         * toolbar back" — never "destroy this". Blind teardown was a do-nothing
         * loop: the minimized flag is PERSISTED (chrome.storage aither-overlay-ui),
         * so the reinjected overlay came back minimized and the summon appeared
         * to do nothing, twice in a row. Restore in place; the worker maps
         * `restored` to state:'shown' (livingOs.ts showOrHide). */
        if (minimized) {
          minimized = false
          saveUi()
          renderMode()
          showHint('AitherOS toolbar restored')
          sendResponse({ ok: true, restored: true })
        } else {
          teardown()
          sendResponse({ ok: true, dismissed: true })
        }
      }
      return false
    })
  } catch {
    /* not in extension context */
  }
  try {
    chrome.storage.local.get(UI_KEY, (got) => {
      const ui = got && got[UI_KEY]
      if (!ui || torn) return
      if (typeof ui.handleTopPct === 'number') handleTopPct = ui.handleTopPct
      minimized = !!ui.minimized
      renderMode()
    })
    // Signed in or out from the side panel: hand the OS the new identity + bearer,
    // or the nulls that sign it out.
    chrome.storage.onChanged.addListener((changes, area) => {
      if (torn || !ready || area !== 'local' || !(AUTH_KEY in changes)) return
      publishIdentity(true)
      publishToken(true)
    })
  } catch {
    /* not in extension context */
  }

  window.addEventListener(
    'keydown',
    (e) => {
      if (torn) return
      // Alt+` toggles interact/pass-through (NOT Alt+Space: Windows eats it).
      if (e.altKey && (e.code === 'Backquote' || e.key === '`')) {
        e.preventDefault()
        setInteractive(!interactive)
      }
      // Alt+Shift+H hides the overlay entirely.
      if (e.altKey && e.shiftKey && (e.key === 'H' || e.key === 'h')) teardown()
    },
    true,
  )

  /* ── Stage Manager: a click on the PAGE is a focus change ──────────────────
   * The frame is clipped to the OS's own chrome rects (os-regions), so any
   * pointerdown that reaches THIS document missed every piece of OS chrome —
   * dock, windows, menus. That is the background click, and macOS Stage Manager
   * answers exactly this gesture: the moment attention leaves, the windows
   * sweep aside. The OS (veil desktop.tsx) collapses its window layer into the
   * stage strip on `os-host-focus`; clicking the dock or a strip chip brings it
   * back, and transient menus (the site chip's action panel) close on the same
   * signal. Our own controls are exempt — they are OS chrome too.
   *
   * Capture phase: ahead of the page's own listeners so a handler that stops
   * propagation cannot eat the signal. Only posted once the OS is live. */
  window.addEventListener(
    'pointerdown',
    (e) => {
      if (torn || !ready) return
      for (const el of [host, hint, minBtn, closeBtn, restoreBtn]) {
        if (el === e.target || el.contains(e.target)) return
      }
      postToOs({ __aither: 'os-host-focus', focused: false })
    },
    true,
  )

  /* ── Right-click = this page's actions ──────────────────────────────────────
   * Owner, 2026-10-07: "the 'Discord' context menu should appear when right
   * clicking anywhere in Discord, same for other websites" — not a chip that
   * floats over the page forever. On a page with a site adapter, a right-click
   * asks the OS to open that page's action menu at the pointer. The browser's
   * own menu is kept wherever it does a job ours does not: shift+right-click
   * (the escape hatch), an editable field (paste/spellcheck) and a text
   * selection (copy). Pages with no adapter are never touched. */
  function isEditable(el) {
    for (let n = el; n && n !== document; n = n.parentNode) {
      if (n.nodeType !== 1) continue
      const tag = n.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true
      if (n.isContentEditable) return true
    }
    return false
  }
  window.addEventListener(
    'contextmenu',
    (e) => {
      const sel = window.getSelection && window.getSelection()
      const take = core.takesContextMenu({
        ready,
        torn,
        adapterLive: siteAdapterLive,
        shiftKey: e.shiftKey,
        editable: isEditable(e.target),
        hasSelection: !!(sel && !sel.isCollapsed && String(sel).trim()),
        onOwnControl: [host, hint, minBtn, closeBtn, restoreBtn].some(
          (el) => el && (el === e.target || el.contains(e.target))),
      })
      if (!take) return
      e.preventDefault()
      postToOs({ __aither: 'os-host-contextmenu', x: e.clientX, y: e.clientY })
    },
    true,
  )

  // ── The bridge: OS (iframe) <-> this page ───────────────────────────────────
  let sawOs = false
  // os-ready is posted after aitherium.com hydrates inside the frame; on a cold
  // cache that is well past 5 s, so the budget is generous and re-arms on load.
  const READY_BUDGET_MS = 20000
  function startReadyTimeout() {
    clearTimeout(readyTimeout)
    readyTimeout = setTimeout(() => {
      if (sawOs || torn) return
      // aitherium.com did not frame (refused by frame-ancestors / X-Frame-Options,
      // offline, or not deployed). Say so once, then leave the page alone.
      showHint('AitherOS could not load over this page (aitherium.com did not answer)', 6000)
      host.remove()
      setTimeout(() => teardown(), 6500)
    }, READY_BUDGET_MS)
  }
  frame.addEventListener('load', () => {
    if (!sawOs) startReadyTimeout()
  })

  window.addEventListener('message', async (e) => {
    if (torn || e.source !== frame.contentWindow) return
    const r = core.routeOsMessage(e.origin, e.data)
    if (!r) return
    switch (r.kind) {
      case 'ready':
        // aither-host/1: a new OS says os-hello and learns our planes from host-hello;
        // an old OS only says os-ready and never asks (it assumes the overlay planes).
        if (r.hello) {
          let version = ''
          try { version = chrome.runtime.getManifest().version } catch { /* desk shim: no manifest */ }
          postToOs(core.hostHello(version))
        }
        clearTimeout(readyTimeout)
        sawOs = true
        ready = true
        window.__aitherOverlayLive = true
        host.style.opacity = '1'
        renderMode()
        // Pushed without being asked: what page it floats over, what runs locally,
        // who is signed in.
        publishPageContext(true)
        publishLocalNode()
        publishSiteAdapter(true)
        startContextWatch()
        publishThread()
        return
      case 'thread':
        relayToSW('thread-set', { threadId: r.threadId }, () => {})
        return
      case 'regions':
        regions = r.regions
        if (r.dock) dockHint = r.dock
        renderMode()
        return
      case 'page-action': {
        const result = await runPageAction(r)
        postToOs({ __aither: 'page→os', reqId: r.reqId, ...result })
        return
      }
      case 'page-context':
        publishPageContext(true)
        return
      case 'site-adapter':
        publishSiteAdapter(true)
        return
      case 'relay':
        if (r.op === 'probe-node') {
          publishLocalNode()
          return
        }
        relayToSW(r.op, r.payload, (res) => postToOs({ __aither: r.reply, reqId: r.reqId, ...(res || {}) }))
        return
      case 'interactive':
        setInteractive(r.on)
        return
      case 'identity':
        publishIdentity()
        return
      case 'token':
        publishToken()
        return
    }
  })

  // Keep the ambient context current: selection, SPA route changes (pushState fires
  // no event, so the URL is polled), and late-hydrating content.
  let contextWatchStarted = false
  function startContextWatch() {
    if (contextWatchStarted) return
    contextWatchStarted = true
    let lastUrl = location.href
    let selTimer = null
    document.addEventListener(
      'selectionchange',
      () => {
        clearTimeout(selTimer)
        selTimer = setTimeout(() => publishPageContext(false), 400)
      },
      { passive: true },
    )
    contextTimer = setInterval(() => {
      if (torn) return
      if (location.href !== lastUrl) {
        lastUrl = location.href
        publishPageContext(true)
        publishSiteAdapter(false)
        return
      }
      publishPageContext(false)
    }, 3000)
  }

  startReadyTimeout()

  function mount() {
    if (torn) return
    ;(document.body || document.documentElement).appendChild(host)
    for (const el of [hint, minBtn, closeBtn, restoreBtn]) document.documentElement.appendChild(el)
    renderMode()
    showHint('AitherOS overlay (Alt+` to interact)', 8000)
  }
  if (document.body) mount()
  else document.addEventListener('DOMContentLoaded', mount, { once: true })
})()
