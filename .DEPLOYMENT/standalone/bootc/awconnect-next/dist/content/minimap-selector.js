/* global chrome, window, document, location, navigator, getComputedStyle, NodeFilter, requestAnimationFrame, cancelAnimationFrame, setTimeout, clearTimeout */
// Glass Minimap Text-Selector (R2) for awconnect-next.
// Uses globalThis.__awcObsidian (obsidian-core.js) closed Shadow DOM, adoptedStyleSheets,
// and el()/textContent (Trusted Types safe, zero innerHTML).
;(function () {
  'use strict'

  const obsidian = globalThis.__awcObsidian
  if (!obsidian) return
  if (globalThis.__awcMinimapInit) return
  globalThis.__awcMinimapInit = true

  const HOST_ID = 'awc-minimap-host'
  const LONG_PAGE_FACTOR = 1.5
  const IDLE_HIDE_MS = 4000

  const MINIMAP_CSS = `
.awc-mm-pane {
  position: fixed;
  top: 16px;
  right: 16px;
  width: 224px;
  max-height: calc(100vh - 32px);
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px;
  border-radius: 10px;
  background: rgba(12, 14, 19, 0.88);
  border: 1px solid var(--awc-obs-border-strong);
  backdrop-filter: blur(12px);
  font-family: var(--awc-obs-font-sans);
  color: var(--awc-obs-text);
  box-shadow: 0 14px 36px rgba(0, 0, 0, 0.62);
  pointer-events: auto;
  user-select: none;
}
.awc-mm-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.awc-mm-title {
  font-family: var(--awc-obs-font-mono);
  font-size: 10px;
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--awc-obs-muted);
}
.awc-mm-meta {
  font-family: var(--awc-obs-font-mono);
  font-size: 10px;
  color: var(--awc-obs-accent);
}
.awc-mm-close {
  cursor: pointer;
  width: 20px;
  height: 20px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 4px;
  background: var(--awc-obs-bg);
  border: 1px solid var(--awc-obs-border);
  color: var(--awc-obs-muted);
  font-family: var(--awc-obs-font-mono);
  font-size: 11px;
}
.awc-mm-close:hover {
  border-color: var(--awc-obs-accent);
  color: var(--awc-obs-text);
}
.awc-mm-track {
  position: relative;
  width: 100%;
  height: 260px;
  border-radius: 6px;
  background: var(--awc-obs-bg);
  border: 1px solid var(--awc-obs-border);
  overflow: hidden;
  cursor: crosshair;
  touch-action: none;
}
.awc-mm-block {
  position: absolute;
  left: 8px;
  right: 8px;
  border-radius: 2px;
  background: rgba(237, 239, 245, 0.10);
  pointer-events: none;
}
.awc-mm-block.is-heading {
  left: 8px;
  right: 28px;
  background: rgba(237, 239, 245, 0.24);
}
.awc-mm-block.is-code {
  background: rgba(0, 229, 255, 0.14);
}
.awc-mm-block.is-table {
  background: rgba(94, 201, 204, 0.18);
}
.awc-mm-viewport {
  position: absolute;
  left: 2px;
  right: 2px;
  border-radius: 4px;
  background: rgba(255, 255, 255, 0.05);
  border: 1px solid rgba(255, 255, 255, 0.16);
  pointer-events: none;
}
.awc-mm-selband {
  position: absolute;
  left: 0;
  right: 0;
  background: rgba(0, 229, 255, 0.20);
  border-top: 1px solid var(--awc-obs-accent);
  border-bottom: 1px solid var(--awc-obs-accent);
  pointer-events: none;
}
.awc-mm-actions {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 5px;
}
.awc-mm-act {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 7px;
  border-radius: 5px;
  background: var(--awc-obs-surface-2);
  border: 1px solid var(--awc-obs-border);
  color: var(--awc-obs-text);
  font-family: var(--awc-obs-font-sans);
  font-size: 11px;
  cursor: pointer;
  text-align: left;
}
.awc-mm-act:hover:not(:disabled) {
  border-color: var(--awc-obs-accent);
  background: var(--awc-obs-accent-dim);
}
.awc-mm-act:disabled {
  opacity: 0.42;
  cursor: default;
}
.awc-mm-hint {
  font-size: 10px;
  color: var(--awc-obs-muted);
  line-height: 1.35;
}
`

  let visible = false
  let pinned = false
  let dragging = false
  let hovered = false
  let pageMouseDown = false
  let pageDragMoved = false
  let pageDownX = 0
  let pageDownY = 0
  let overlay = null
  let trackEl = null
  let viewportEl = null
  let selBandEl = null
  let metaEl = null
  let actionButtons = []
  let idleTimer = null
  let scrollRaf = 0
  let anchorDocY = 0
  let focusDocY = 0
  let anchorCaret = null
  let cachedSelectionText = ''
  let hostPointerActive = false
  let activePointer = null
  let dragListenersAttached = false

  function clamp(value, min, max) {
    if (!Number.isFinite(value)) return min
    if (max < min) return min
    return Math.min(max, Math.max(min, value))
  }

  function docHeight() {
    const de = document.documentElement
    const body = document.body
    return Math.max(
      de ? Number(de.scrollHeight) || 0 : 0,
      body ? Number(body.scrollHeight) || 0 : 0,
      Number(window.innerHeight) || 720,
    )
  }

  function viewportHeight() {
    return Number(window.innerHeight) || 720
  }

  function viewportWidth() {
    return Number(window.innerWidth) || 1280
  }

  function isLongPage() {
    const vh = viewportHeight()
    const dh = docHeight()
    return vh > 0 && dh > LONG_PAGE_FACTOR * vh
  }

  function measureStickyHeaderOffset() {
    if (typeof document.elementFromPoint !== 'function' || typeof getComputedStyle !== 'function') return 0
    const vw = viewportWidth()
    const vh = viewportHeight()
    let maxBottom = 0
    for (const y of [4, 24, 48]) {
      let node = null
      try {
        node = document.elementFromPoint(vw * 0.5, y)
      } catch {
        node = null
      }
      let hops = 0
      while (node && hops < 12) {
        if (node.id === HOST_ID) break
        const st = getComputedStyle(node)
        if (st && (st.position === 'fixed' || st.position === 'sticky') && typeof node.getBoundingClientRect === 'function') {
          const rect = node.getBoundingClientRect()
          if (rect.top <= 4 && rect.height > 0 && rect.height <= vh * 0.35 && rect.width >= vw * 0.4) {
            maxBottom = Math.max(maxBottom, rect.bottom)
          }
        }
        node = node.parentElement
        hops++
      }
    }
    return Math.min(240, maxBottom)
  }

  function minimapYToDocY(localY, trackHeight, totalDocHeight, headerOffset) {
    if (!totalDocHeight) return 0
    const ratio = trackHeight > 0 ? clamp(localY / trackHeight, 0, 1) : 0
    const safeHeader = clamp(headerOffset, 0, Math.max(0, totalDocHeight * 0.4))
    return safeHeader + ratio * Math.max(0, totalDocHeight - safeHeader)
  }

  function scrollTopForDocY(docY, vh, totalDocHeight, headerOffset) {
    const maxScroll = Math.max(0, totalDocHeight - vh)
    if (maxScroll === 0) return 0
    const safeHeader = clamp(headerOffset, 0, Math.max(0, vh * 0.45))
    const usable = Math.max(0, vh - safeHeader)
    return clamp(docY - safeHeader - usable * 0.25, 0, maxScroll)
  }

  function docRangeToBand(docTop, docBottom, totalDocHeight, trackHeight) {
    if (!totalDocHeight || !trackHeight) return { topPx: 0, heightPx: 0 }
    const start = clamp(Math.min(docTop, docBottom), 0, totalDocHeight)
    const end = clamp(Math.max(docTop, docBottom), 0, totalDocHeight)
    const topPx = (start / totalDocHeight) * trackHeight
    const rawHeight = ((end - start) / totalDocHeight) * trackHeight
    const heightPx = Math.min(trackHeight - topPx, Math.max(2, rawHeight))
    return { topPx, heightPx }
  }

  function getSelectionText() {
    const sel = typeof window.getSelection === 'function' ? window.getSelection() : null
    const live = sel ? String(sel.toString() || '').trim() : ''
    if (live) {
      cachedSelectionText = live
      return live
    }
    if (dragging || hostPointerActive) {
      return cachedSelectionText
    }
    cachedSelectionText = ''
    return ''
  }

  function resolveCaretAtDocY(docY, headerOffset) {
    const vw = viewportWidth()
    const vh = viewportHeight()
    const scrollY = Number(window.scrollY) || 0
    const vy = clamp(docY - scrollY, headerOffset + 4, Math.max(8, vh - 8))
    const xs = [vw * 0.5, vw * 0.4, vw * 0.6, vw * 0.25, vw * 0.75]

    for (const vx of xs) {
      if (typeof document.caretRangeFromPoint === 'function') {
        try {
          const r = document.caretRangeFromPoint(vx, vy)
          if (r && r.startContainer && !(overlay && overlay.host && overlay.host.contains && overlay.host.contains(r.startContainer))) {
            return { node: r.startContainer, offset: r.startOffset }
          }
        } catch {
          /* try next x */
        }
      }
      if (typeof document.caretPositionFromPoint === 'function') {
        try {
          const pos = document.caretPositionFromPoint(vx, vy)
          if (pos && pos.offsetNode && !(overlay && overlay.host && overlay.host.contains && overlay.host.contains(pos.offsetNode))) {
            return { node: pos.offsetNode, offset: pos.offset }
          }
        } catch {
          /* try next x */
        }
      }
    }

    if (typeof document.createTreeWalker === 'function' && typeof document.createRange === 'function' && document.body) {
      try {
        const walker = document.createTreeWalker(document.body, NodeFilter ? NodeFilter.SHOW_TEXT : 4)
        let bestNode = null
        let bestDist = Infinity
        let bestEnd = false
        let node = walker.nextNode()
        let count = 0
        while (node && count < 1500) {
          count++
          const txt = String(node.nodeValue || '')
          if (txt.trim()) {
            const parent = node.parentElement
            if (parent && parent.id !== HOST_ID) {
              const range = document.createRange()
              range.selectNodeContents(node)
              const rect = range.getBoundingClientRect()
              if (rect && rect.height > 0 && rect.width > 0) {
                const topDoc = rect.top + scrollY
                const bottomDoc = rect.bottom + scrollY
                const dist = docY < topDoc ? topDoc - docY : docY > bottomDoc ? docY - bottomDoc : 0
                if (dist < bestDist) {
                  bestDist = dist
                  bestNode = node
                  bestEnd = docY >= (topDoc + bottomDoc) / 2
                  if (dist === 0) break
                }
              }
            }
          }
          node = walker.nextNode()
        }
        if (bestNode) {
          return { node: bestNode, offset: bestEnd ? String(bestNode.nodeValue || '').length : 0 }
        }
      } catch {
        /* fallback failed */
      }
    }
    return null
  }

  function applySelectionRange(anchor, focus) {
    if (!anchor || !focus || typeof window.getSelection !== 'function') return
    const sel = window.getSelection()
    if (!sel) return
    try {
      if (typeof sel.setBaseAndExtent === 'function') {
        sel.setBaseAndExtent(anchor.node, anchor.offset, focus.node, focus.offset)
        return
      }
      if (typeof document.createRange === 'function' && typeof anchor.node.compareDocumentPosition === 'function') {
        const pos = anchor.node.compareDocumentPosition(focus.node)
        const forward = pos === 0 ? anchor.offset <= focus.offset : Boolean(pos & 4)
        const start = forward ? anchor : focus
        const end = forward ? focus : anchor
        const range = document.createRange()
        range.setStart(start.node, start.offset)
        range.setEnd(end.node, end.offset)
        sel.removeAllRanges()
        sel.addRange(range)
      }
    } catch {
      /* ignore invalid DOM offsets */
    }
  }

  function collectPreviewBlocks() {
    if (typeof document.querySelectorAll !== 'function') return []
    const dh = docHeight()
    const scrollY = Number(window.scrollY) || 0
    const blocks = []
    let nodes = []
    try {
      nodes = document.querySelectorAll('h1, h2, h3, pre, table, article, section, p')
    } catch {
      return []
    }
    for (let i = 0; i < nodes.length && blocks.length < 48; i++) {
      const n = nodes[i]
      if (!n || n.id === HOST_ID || typeof n.getBoundingClientRect !== 'function') continue
      const r = n.getBoundingClientRect()
      if (!r || r.height < 8) continue
      const tag = String(n.tagName || '').toUpperCase()
      const kind = tag.startsWith('H')
        ? 'heading'
        : tag === 'PRE'
          ? 'code'
          : tag === 'TABLE'
            ? 'table'
            : 'text'
      blocks.push({ top: r.top + scrollY, height: r.height, kind })
    }
    return blocks.map((b) => ({ ...b, band: docRangeToBand(b.top, b.top + b.height, dh, 260) }))
  }

  function updateIndicators() {
    if (!visible || !trackEl || !viewportEl || !selBandEl || !metaEl) return
    const dh = docHeight()
    const vh = viewportHeight()
    const trackH = (trackEl.getBoundingClientRect ? trackEl.getBoundingClientRect().height : 0) || 260
    const scrollY = Number(window.scrollY) || 0
    const vp = docRangeToBand(scrollY, scrollY + vh, dh, trackH)
    viewportEl.style.top = `${Math.round(vp.topPx)}px`
    viewportEl.style.height = `${Math.max(12, Math.round(vp.heightPx))}px`

    const text = getSelectionText()
    const hasText = text.length > 0
    for (const btn of actionButtons) {
      btn.disabled = !hasText
    }
    metaEl.textContent = hasText ? `${text.length} chars` : `${Math.round((scrollY / Math.max(1, dh - vh)) * 100)}%`

    if (dragging) {
      const sb = docRangeToBand(anchorDocY, focusDocY, dh, trackH)
      selBandEl.style.display = 'block'
      selBandEl.style.top = `${Math.round(sb.topPx)}px`
      selBandEl.style.height = `${Math.max(2, Math.round(sb.heightPx))}px`
      return
    }

    const sel = typeof window.getSelection === 'function' ? window.getSelection() : null
    if (sel && sel.rangeCount > 0 && hasText) {
      try {
        const rect = sel.getRangeAt(0).getBoundingClientRect()
        if (rect && (rect.height > 0 || rect.width > 0)) {
          const sb = docRangeToBand(rect.top + scrollY, rect.bottom + scrollY, dh, trackH)
          selBandEl.style.display = 'block'
          selBandEl.style.top = `${Math.round(sb.topPx)}px`
          selBandEl.style.height = `${Math.max(2, Math.round(sb.heightPx))}px`
          return
        }
      } catch {
        /* ignore */
      }
    }
    selBandEl.style.display = 'none'
  }

  function clearIdleTimer() {
    if (idleTimer !== null) {
      clearTimeout(idleTimer)
      idleTimer = null
    }
  }

  function scheduleIdleHide() {
    clearIdleTimer()
    if (pinned || dragging || hovered || getSelectionText().length > 0) return
    idleTimer = setTimeout(() => {
      idleTimer = null
      if (!pinned && !dragging && !hovered && getSelectionText().length === 0) {
        dismiss()
      }
    }, IDLE_HIDE_MS)
  }

  function copyWithFallback(text) {
    if (typeof navigator !== 'undefined' && navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      return navigator.clipboard.writeText(text).then(
        () => true,
        () => execCommandCopy(text),
      )
    }
    return Promise.resolve(execCommandCopy(text))
  }

  function execCommandCopy(text) {
    try {
      const ta = document.createElement('textarea')
      ta.value = text
      ta.setAttribute('readonly', '')
      if (ta.style) {
        ta.style.position = 'fixed'
        ta.style.left = '-9999px'
        ta.style.top = '0'
      }
      const parent = document.body || document.documentElement
      if (!parent) return false
      parent.appendChild(ta)
      if (typeof ta.select === 'function') ta.select()
      const ok = typeof document.execCommand === 'function' ? document.execCommand('copy') : false
      parent.removeChild(ta)
      return Boolean(ok)
    } catch {
      return false
    }
  }

  function sendSwMessage(payload) {
    if (typeof chrome === 'undefined' || !chrome.runtime || typeof chrome.runtime.sendMessage !== 'function') {
      return Promise.resolve({ ok: false, error: 'runtime unavailable' })
    }
    return new Promise((resolve) => {
      try {
        chrome.runtime.sendMessage(payload, (res) => {
          const err = chrome.runtime.lastError
          if (err) resolve({ ok: false, error: err.message || 'sendMessage failed' })
          else resolve(res || { ok: false, error: 'no response' })
        })
      } catch (e) {
        resolve({ ok: false, error: e instanceof Error ? e.message : String(e) })
      }
    })
  }

  async function runAction(action) {
    if (action === 'dismiss') {
      dismiss()
      return true
    }
    const text = getSelectionText()
    hostPointerActive = false
    if (!text) {
      obsidian.showToast('Sweep or select text on the page first', { durationMs: 1800 })
      return false
    }

    if (action === 'copy') {
      const copied = await copyWithFallback(text)
      obsidian.showToast(copied ? `Copied ${text.length} chars` : 'Copy failed', { durationMs: 2200 })
      return copied
    }

    const basePayload = {
      text,
      title: String(document.title || ''),
      url: typeof location !== 'undefined' && location.href ? location.href : '',
    }

    if (action === 'ask') {
      const res = await sendSwMessage({ type: 'ux:minimap:ask', ...basePayload, send: true })
      if (res && res.ok) {
        obsidian.showToast(res.queued ? 'Queued for Aither (offline)' : `Sent to Aither (${res.target || 'agent'})`)
      } else {
        obsidian.showToast((res && res.error) || 'Could not reach Aither')
      }
      return Boolean(res && res.ok)
    }

    if (action === 'scratchpad') {
      const res = await sendSwMessage({ type: 'ux:minimap:scratchpad', ...basePayload })
      if (res && res.ok) {
        obsidian.showToast(res.synced ? 'Saved to Scratchpad (cloud+local)' : 'Saved to Scratchpad (local)')
      } else {
        obsidian.showToast((res && res.error) || 'Scratchpad save failed')
      }
      return Boolean(res && res.ok)
    }

    if (action === 'memory') {
      const res = await sendSwMessage({ type: 'ux:minimap:memory', ...basePayload })
      if (res && res.ok) {
        obsidian.showToast(res.queued ? 'Saved to awm memory (offline queued)' : `Saved to awm memory (${res.target || 'ok'})`)
      } else {
        obsidian.showToast((res && res.error) || 'Memory save failed')
      }
      return Boolean(res && res.ok)
    }

    return false
  }

  function startTrackDrag(clientY) {
    if (!trackEl) return
    const rect = trackEl.getBoundingClientRect ? trackEl.getBoundingClientRect() : { top: 0, height: 260 }
    const trackH = rect.height || 260
    const localY = clamp(clientY - rect.top, 0, trackH)
    const headerOffset = measureStickyHeaderOffset()
    const dh = docHeight()
    const vh = viewportHeight()

    dragging = true
    pinned = true
    cachedSelectionText = ''
    clearIdleTimer()
    anchorDocY = minimapYToDocY(localY, trackH, dh, headerOffset)
    focusDocY = anchorDocY

    const nextScroll = scrollTopForDocY(anchorDocY, vh, dh, headerOffset)
    if (typeof window.scrollTo === 'function') window.scrollTo({ top: nextScroll, behavior: 'auto' })
    anchorCaret = resolveCaretAtDocY(anchorDocY, headerOffset)
    if (anchorCaret) applySelectionRange(anchorCaret, anchorCaret)
    updateIndicators()
  }

  function moveTrackDrag(clientY) {
    if (!dragging || !trackEl) return
    const rect = trackEl.getBoundingClientRect ? trackEl.getBoundingClientRect() : { top: 0, height: 260 }
    const trackH = rect.height || 260
    const localY = clamp(clientY - rect.top, 0, trackH)
    const headerOffset = measureStickyHeaderOffset()
    const dh = docHeight()
    const vh = viewportHeight()

    focusDocY = minimapYToDocY(localY, trackH, dh, headerOffset)
    const nextScroll = scrollTopForDocY(focusDocY, vh, dh, headerOffset)
    if (typeof window.scrollTo === 'function') window.scrollTo({ top: nextScroll, behavior: 'auto' })
    const focusCaret = resolveCaretAtDocY(focusDocY, headerOffset)
    if (!anchorCaret) anchorCaret = focusCaret
    if (anchorCaret && focusCaret) applySelectionRange(anchorCaret, focusCaret)
    updateIndicators()
  }

  function endTrackDrag() {
    if (!dragging) return
    dragging = false
    pinned = true
    updateIndicators()
  }

  function onWindowDragMove(e) {
    if (!dragging) return
    moveTrackDrag(e.clientY || 0)
  }

  function onWindowDragUp() {
    if (hostPointerActive) {
      setTimeout(() => {
        hostPointerActive = false
      }, 0)
    }
    if (!dragging) return
    activePointer = null
    endTrackDrag()
  }

  function onWindowDragCancel() {
    hostPointerActive = false
    activePointer = null
    if (dragging) endTrackDrag()
  }

  function attachDragListeners() {
    if (dragListenersAttached) return
    dragListenersAttached = true
    window.addEventListener('pointermove', onWindowDragMove)
    window.addEventListener('mousemove', onWindowDragMove)
    window.addEventListener('pointerup', onWindowDragUp)
    window.addEventListener('mouseup', onWindowDragUp)
    window.addEventListener('pointercancel', onWindowDragCancel)
    window.addEventListener('blur', onWindowDragCancel)
  }

  function detachDragListeners() {
    if (!dragListenersAttached) return
    dragListenersAttached = false
    if (typeof window.removeEventListener === 'function') {
      window.removeEventListener('pointermove', onWindowDragMove)
      window.removeEventListener('mousemove', onWindowDragMove)
      window.removeEventListener('pointerup', onWindowDragUp)
      window.removeEventListener('mouseup', onWindowDragUp)
      window.removeEventListener('pointercancel', onWindowDragCancel)
      window.removeEventListener('blur', onWindowDragCancel)
    }
  }

  function buildUi() {
    overlay = obsidian.createOverlayHost(HOST_ID, MINIMAP_CSS, { reuse: true })
    obsidian.clear(overlay.root)
    actionButtons = []

    const closeBtn = obsidian.el('button', {
      type: 'button',
      class: 'awc-mm-close',
      'aria-label': 'Close minimap',
      text: '×',
      onClick: () => dismiss(),
    })

    metaEl = obsidian.el('span', { class: 'awc-mm-meta', text: '0%' })
    const head = obsidian.el(
      'div',
      { class: 'awc-mm-head' },
      obsidian.el('span', { class: 'awc-mm-title', text: 'GLASS MINIMAP' }),
      metaEl,
      closeBtn,
    )

    trackEl = obsidian.el('div', {
      class: 'awc-mm-track',
      dataset: { role: 'minimap-track' },
    })

    for (const b of collectPreviewBlocks()) {
      trackEl.appendChild(
        obsidian.el('div', {
          class: b.kind === 'text' ? 'awc-mm-block' : `awc-mm-block is-${b.kind}`,
          style: {
            top: `${Math.round(b.band.topPx)}px`,
            height: `${Math.max(2, Math.round(b.band.heightPx))}px`,
          },
        }),
      )
    }

    selBandEl = obsidian.el('div', { class: 'awc-mm-selband', style: { display: 'none' } })
    viewportEl = obsidian.el('div', { class: 'awc-mm-viewport' })
    trackEl.appendChild(selBandEl)
    trackEl.appendChild(viewportEl)

    activePointer = null
    trackEl.addEventListener('pointerdown', (e) => {
      if (e.button !== undefined && e.button !== 0) return
      e.preventDefault()
      if (typeof e.stopPropagation === 'function') e.stopPropagation()
      activePointer = 'pointer'
      startTrackDrag(e.clientY || 0)
    })
    trackEl.addEventListener('mousedown', (e) => {
      if (activePointer === 'pointer') return
      if (e.button !== undefined && e.button !== 0) return
      e.preventDefault()
      if (typeof e.stopPropagation === 'function') e.stopPropagation()
      activePointer = 'mouse'
      startTrackDrag(e.clientY || 0)
    })

    attachDragListeners()

    const actions = obsidian.el('div', { class: 'awc-mm-actions' })
    const defs = [
      ['C', 'Copy', 'copy'],
      ['A', 'Ask Aither', 'ask'],
      ['S', 'Scratchpad', 'scratchpad'],
      ['M', 'awm Memory', 'memory'],
    ]
    for (const [key, label, action] of defs) {
      const btn = obsidian.el(
        'button',
        {
          type: 'button',
          class: 'awc-mm-act',
          dataset: { minimapAction: action },
          onClick: () => void runAction(action),
        },
        obsidian.el('span', { class: 'awc-obs-kbd', text: key }),
        label,
      )
      actionButtons.push(btn)
      actions.appendChild(btn)
    }

    const pane = obsidian.el(
      'div',
      {
        class: 'awc-mm-pane',
        onPointerdown: () => {
          hostPointerActive = true
        },
        onMousedown: () => {
          hostPointerActive = true
        },
        onMouseenter: () => {
          hovered = true
          clearIdleTimer()
        },
        onMouseleave: () => {
          hovered = false
          scheduleIdleHide()
        },
      },
      head,
      trackEl,
      actions,
      obsidian.el('div', { class: 'awc-mm-hint', text: 'Drag track to sweep-select · C/A/S/M · Esc' }),
    )

    overlay.root.appendChild(pane)
  }

  function show(opts = {}) {
    if (opts.pin) pinned = true
    if (!visible) {
      visible = true
      buildUi()
    }
    updateIndicators()
    scheduleIdleHide()
    if (globalThis.__awcSemanticGrab && typeof globalThis.__awcSemanticGrab.reposition === 'function') {
      globalThis.__awcSemanticGrab.reposition()
    }
  }

  function dismiss() {
    visible = false
    pinned = false
    dragging = false
    hovered = false
    hostPointerActive = false
    cachedSelectionText = ''
    activePointer = null
    detachDragListeners()
    clearIdleTimer()
    if (scrollRaf && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(scrollRaf)
      scrollRaf = 0
    }
    if (overlay) {
      overlay.dispose()
      overlay = null
    }
    trackEl = null
    viewportEl = null
    selBandEl = null
    metaEl = null
    actionButtons = []
    if (globalThis.__awcSemanticGrab && typeof globalThis.__awcSemanticGrab.reposition === 'function') {
      globalThis.__awcSemanticGrab.reposition()
    }
  }

  function toggle() {
    if (visible) dismiss()
    else show({ pin: true })
  }

  function isEventInsideHost(e) {
    if (!overlay || !overlay.host) return false
    if (e.target === overlay.host) return true
    if (typeof e.composedPath === 'function') {
      const path = e.composedPath()
      if (Array.isArray(path) && path.includes(overlay.host)) return true
    }
    return false
  }

  function isEventInsideExtensionOverlay(e) {
    if (!e) return false
    const isOverlayHost = (node) => {
      if (!node || typeof node !== 'object') return false
      if (node.id === 'awc-assist-host') return true
      if (typeof node.getAttribute === 'function') {
        if (node.getAttribute('data-awc-obsidian') !== null || node.getAttribute('data-awc-assist') !== null) {
          return true
        }
      }
      return false
    }
    if (isOverlayHost(e.target)) return true
    if (typeof e.composedPath === 'function') {
      const path = e.composedPath()
      if (Array.isArray(path) && path.some(isOverlayHost)) return true
    }
    return false
  }

  function onPagePointerDown(e) {
    if (e.button !== undefined && e.button !== 0) return
    if (isEventInsideHost(e) || isEventInsideExtensionOverlay(e)) return
    hostPointerActive = false
    cachedSelectionText = ''
    if (obsidian.isEditableTarget(e, document)) return
    pageMouseDown = true
    pageDragMoved = false
    pageDownX = Number(e.clientX) || 0
    pageDownY = Number(e.clientY) || 0
    if (visible && !dragging) {
      // Allow immediate new selection sweep without dismissing prematurely; outside click dismisses on pointerup.
    }
  }

  function onPagePointerMove(e) {
    if (!pageMouseDown || dragging) return
    const dx = Math.abs((Number(e.clientX) || 0) - pageDownX)
    const dy = Math.abs((Number(e.clientY) || 0) - pageDownY)
    if (dx >= 10 || dy >= 10) {
      pageDragMoved = true
      if (isLongPage() && getSelectionText().length > 0) {
        show({ pin: true })
      }
    }
  }

  function onPagePointerUp(e) {
    if (!pageMouseDown) return
    pageMouseDown = false
    if (isEventInsideHost(e) || isEventInsideExtensionOverlay(e)) return
    const selText = getSelectionText()
    if (pageDragMoved && selText.length > 0 && isLongPage()) {
      show({ pin: true })
      return
    }
    if (visible && !dragging && !pageDragMoved) {
      dismiss()
    }
  }

  function onScroll() {
    if (!isLongPage() && !visible) return
    if (!visible) {
      show({ pin: false })
      return
    }
    if (scrollRaf) return
    const raf = typeof requestAnimationFrame === 'function' ? requestAnimationFrame : (fn) => setTimeout(fn, 16)
    scrollRaf = raf(() => {
      scrollRaf = 0
      if (visible) {
        updateIndicators()
        scheduleIdleHide()
      }
    })
  }

  function onKeyDown(e) {
    if (!visible || !e || e.defaultPrevented) return
    if (obsidian.isEditableTarget(e, document)) return
    if (
      (globalThis.__awcVimHints &&
        typeof globalThis.__awcVimHints.isActive === 'function' &&
        globalThis.__awcVimHints.isActive()) ||
      (globalThis.__awcSemanticGrab &&
        typeof globalThis.__awcSemanticGrab.isActive === 'function' &&
        globalThis.__awcSemanticGrab.isActive())
    ) {
      return
    }
    if (e.key === 'Escape') {
      e.preventDefault()
      if (typeof e.stopPropagation === 'function') e.stopPropagation()
      dismiss()
      return
    }
    if (e.ctrlKey || e.metaKey || e.altKey || e.repeat) return

    let action = null
    if (e.key === 'c' || e.key === 'C') action = 'copy'
    else if (e.key === 'a' || e.key === 'A') action = 'ask'
    else if (e.key === 's' || e.key === 'S') action = 'scratchpad'
    else if (e.key === 'm' || e.key === 'M') action = 'memory'
    if (!action) return

    if (!getSelectionText()) return
    e.preventDefault()
    if (typeof e.stopPropagation === 'function') e.stopPropagation()
    void runAction(action)
  }

  function onSelectionChange() {
    if (dragging || hostPointerActive) return
    const sel = typeof window.getSelection === 'function' ? window.getSelection() : null
    const live = sel ? String(sel.toString() || '').trim() : ''
    cachedSelectionText = live
    if (visible) {
      updateIndicators()
      scheduleIdleHide()
    }
  }

  document.addEventListener('mousedown', onPagePointerDown, true)
  document.addEventListener('mousemove', onPagePointerMove, true)
  document.addEventListener('mouseup', onPagePointerUp, true)
  document.addEventListener('keydown', onKeyDown, true)
  document.addEventListener('selectionchange', onSelectionChange, true)
  window.addEventListener('scroll', onScroll, { passive: true })

  if (typeof chrome !== 'undefined' && chrome.runtime && chrome.runtime.onMessage && typeof chrome.runtime.onMessage.addListener === 'function') {
    chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
      if (!msg) return false
      if (msg.type === 'ux:minimap:toggle') {
        toggle()
        if (typeof sendResponse === 'function') sendResponse({ ok: true, visible })
        return false
      }
      if (msg.type === 'ux:minimap:activate') {
        show({ pin: true })
        if (typeof sendResponse === 'function') sendResponse({ ok: true, visible })
        return false
      }
      return false
    })
  }

  globalThis.__awcMinimap = {
    show,
    dismiss,
    toggle,
    isVisible: () => visible,
    isLongPage,
    runAction,
    startTrackDrag,
    moveTrackDrag,
    endTrackDrag,
  }
})()
