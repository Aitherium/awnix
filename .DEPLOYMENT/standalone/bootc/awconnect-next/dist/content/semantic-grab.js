/* global chrome, window, document, location, navigator, getComputedStyle, requestAnimationFrame, cancelAnimationFrame, setTimeout */
// Semantic Block Grab (R3: `y`) for awconnect-next.
// Uses globalThis.__awcObsidian (obsidian-core.js) closed Shadow DOM, adoptedStyleSheets,
// and el()/textContent (Trusted Types safe, zero innerHTML).
;(function () {
  'use strict'

  const obsidian = globalThis.__awcObsidian
  if (!obsidian) return
  if (globalThis.__awcSemanticGrabInit) return
  globalThis.__awcSemanticGrabInit = true

  const HOST_ID = 'awc-semantic-grab-host'
  const NOISE_TAGS = new Set(['NAV', 'ASIDE', 'FOOTER', 'SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'SVG'])
  const NOISE_ROLES = new Set(['banner', 'navigation', 'complementary', 'contentinfo', 'search', 'dialog'])
  const NOISE_CLASS_TOKENS = new Set([
    'ad',
    'ads',
    'ad-slot',
    'ad_slot',
    'advert',
    'advertisement',
    'sponsored',
    'cookie-banner',
    'newsletter',
    'sidebar',
    'promo',
  ])
  const CODE_GUTTER_SELECTORS = [
    '.gutter',
    '.line-numbers-rows',
    '.hljs-ln-numbers',
    'td.blob-num',
    'td.linenos',
    'button',
    '.copy-button',
    '[role="button"]',
    '[aria-hidden="true"]',
  ]
  const CODE_CONTAINER_TOKENS = new Set(['line', 'code', 'blob-code', 'token', 'hljs', 'shiki'])
  const GUTTER_TOKENS = new Set(['gutter', 'line-number', 'line-num', 'linenos'])
  const THREAD_BLOCK_TAGS = new Set([
    'P',
    'DIV',
    'LI',
    'BLOCKQUOTE',
    'PRE',
    'H1',
    'H2',
    'H3',
    'H4',
    'H5',
    'H6',
    'ARTICLE',
    'SECTION',
    'TR',
  ])
  const BLOCK_CONTAINER_TAGS = new Set([
    ...THREAD_BLOCK_TAGS,
    'UL',
    'OL',
    'TABLE',
    'MAIN',
    'HEADER',
    'FOOTER',
    'NAV',
    'ASIDE',
    'FIGURE',
    'FIGCAPTION',
    'DETAILS',
    'SUMMARY',
  ])
  const THREAD_CHROME = /^(reply|share|like|repost|retweet|copy link|edit|delete|\d+\s*(replies|likes|reposts)?)$/i

  const GRAB_CSS = `
.awc-sg-box {
  position: fixed;
  border: 1px solid var(--awc-obs-accent);
  background: rgba(0, 229, 255, 0.06);
  border-radius: 5px;
  pointer-events: none;
}
.awc-sg-hud {
  position: fixed;
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  max-width: min(560px, calc(100vw - 24px));
  padding: 6px 10px;
  border-radius: 7px;
  background: rgba(12, 14, 19, 0.94);
  border: 1px solid var(--awc-obs-border-strong);
  backdrop-filter: blur(12px);
  font-family: var(--awc-obs-font-sans);
  font-size: 11px;
  color: var(--awc-obs-text);
  box-shadow: 0 12px 30px rgba(0, 0, 0, 0.62);
  pointer-events: auto;
}
.awc-sg-tag {
  font-family: var(--awc-obs-font-mono);
  font-size: 11px;
  font-weight: 600;
  color: var(--awc-obs-accent);
}
.awc-sg-meta {
  font-family: var(--awc-obs-font-mono);
  font-size: 10px;
  color: var(--awc-obs-muted);
}
.awc-sg-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 7px;
  border-radius: 4px;
  background: var(--awc-obs-surface-2);
  border: 1px solid var(--awc-obs-border);
  color: var(--awc-obs-text);
  font-family: var(--awc-obs-font-sans);
  font-size: 11px;
  cursor: pointer;
}
.awc-sg-btn:hover {
  border-color: var(--awc-obs-accent);
  background: var(--awc-obs-accent-dim);
}
@media (max-width: 640px) {
  .awc-sg-hud {
    gap: 4px;
    padding: 4px 7px;
    font-size: 10px;
  }
  .awc-sg-btn {
    padding: 2px 5px;
    font-size: 10px;
  }
}
`

  let active = false
  let overlay = null
  let boxEl = null
  let hudEl = null
  let currentCandidate = null
  let currentFormat = 'markdown'
  let candidates = []
  let candidateIndex = 0
  let lastMouseX = 0
  let lastMouseY = 0
  let hasMousePos = false
  let repositionRaf = 0
  let repositionListenersAttached = false

  function isNoiseElement(node) {
    if (!node || typeof node !== 'object') return true
    if (node.id === HOST_ID) return true
    const tag = String(node.tagName || '').toUpperCase()
    if (NOISE_TAGS.has(tag)) return true
    if (node.hidden === true) return true
    if (typeof node.getAttribute === 'function') {
      if (node.getAttribute('hidden') !== null) return true
      if (String(node.getAttribute('aria-hidden') || '').toLowerCase() === 'true') return true
      if (node.getAttribute('data-ad') !== null) return true
      const role = String(node.getAttribute('role') || '').toLowerCase().trim()
      if (NOISE_ROLES.has(role)) return true
    }
    if (node.classList && typeof node.classList[Symbol.iterator] === 'function') {
      for (const tok of node.classList) {
        if (NOISE_CLASS_TOKENS.has(String(tok).toLowerCase())) return true
      }
    } else if (typeof node.className === 'string' && node.className.trim()) {
      for (const tok of node.className.trim().split(/\s+/)) {
        if (NOISE_CLASS_TOKENS.has(tok.toLowerCase())) return true
      }
    }
    if (typeof getComputedStyle === 'function') {
      try {
        const st = getComputedStyle(node)
        if (st && (st.display === 'none' || st.visibility === 'hidden')) return true
      } catch {
        /* ignore */
      }
    }
    return false
  }

  function getParentForAncestor(cur) {
    if (!cur || typeof cur !== 'object') return null
    if (cur.parentElement) return cur.parentElement
    if (typeof cur.getRootNode === 'function') {
      try {
        const root = cur.getRootNode()
        if (root && root !== document && root.host && root.host.nodeType === 1) {
          return root.host
        }
      } catch {
        /* ignore */
      }
    }
    if (cur.parentNode && cur.parentNode !== document) {
      if (cur.parentNode.host && cur.parentNode.host.nodeType === 1) {
        return cur.parentNode.host
      }
      if (cur.parentNode.nodeType === 1) {
        return cur.parentNode
      }
    }
    return null
  }

  function hasNoiseAncestor(node) {
    let cur = getParentForAncestor(node)
    let hops = 0
    while (cur && hops < 32) {
      if (typeof document !== 'undefined' && (cur === document.body || cur === document.documentElement)) {
        break
      }
      if (isNoiseElement(cur)) return true
      cur = getParentForAncestor(cur)
      hops++
    }
    return false
  }

  function cleanCell(raw) {
    return String(raw || '').replace(/[\r\n\t]+/g, ' ').replace(/\s{2,}/g, ' ').trim()
  }

  function collectCleanInlineText(el) {
    if (!el || typeof el !== 'object') return ''
    if (el.nodeType === 3) return String(el.nodeValue ?? el.textContent ?? '')
    if (el.nodeType !== 1 || isNoiseElement(el)) return ''
    const elTag = String(el.tagName || '').toUpperCase()
    if (elTag === 'BR') return ' '
    const kids = el.childNodes && el.childNodes.length > 0 ? el.childNodes : el.children
    if (kids && kids.length > 0) {
      let s = ''
      for (const c of kids) {
        if (!c) continue
        if (c.nodeType === 3) {
          s += String(c.nodeValue ?? c.textContent ?? '')
          continue
        }
        if (c.nodeType !== 1 || isNoiseElement(c)) continue
        const cTag = String(c.tagName || '').toUpperCase()
        const inner = collectCleanInlineText(c)
        if (!inner) continue
        s += BLOCK_CONTAINER_TAGS.has(cTag) ? ` ${inner} ` : inner
      }
      return s
    }
    return String(el.textContent || '')
  }

  function extractTableMatrix(tableEl) {
    if (!tableEl || typeof tableEl.querySelectorAll !== 'function') return { headers: [], rows: [] }
    const trNodes = tableEl.querySelectorAll('tr')
    const rawRows = []
    let firstRowHasTh = false
    for (let r = 0; r < trNodes.length; r++) {
      const tr = trNodes[r]
      if (!tr || isNoiseElement(tr)) continue
      const cells = tr.querySelectorAll ? tr.querySelectorAll('th, td') : []
      const rowVals = []
      for (let c = 0; c < cells.length; c++) {
        const cell = cells[c]
        if (r === 0 && String(cell.tagName || '').toUpperCase() === 'TH') firstRowHasTh = true
        rowVals.push(isNoiseElement(cell) ? '' : cleanCell(collectCleanInlineText(cell)))
      }
      if (rowVals.some((v) => v.length > 0)) rawRows.push(rowVals)
    }
    if (rawRows.length === 0) return { headers: [], rows: [] }
    const maxCols = rawRows.reduce((m, row) => Math.max(m, row.length), 0)
    const padded = rawRows.map((row) =>
      row.length === maxCols ? row : [...row, ...Array(maxCols - row.length).fill('')],
    )
    const thead = typeof tableEl.querySelector === 'function' ? tableEl.querySelector('thead') : null
    if (thead || firstRowHasTh) {
      return { headers: padded[0], rows: padded.slice(1) }
    }
    return { headers: [], rows: padded }
  }

  function formatTableMarkdown(matrix) {
    const headers = matrix.headers.length > 0 ? matrix.headers : matrix.rows[0] || []
    const rows = matrix.headers.length > 0 ? matrix.rows : matrix.rows.slice(1)
    if (headers.length === 0) return ''
    const cols = Math.max(headers.length, rows.reduce((m, r) => Math.max(m, r.length), 0))
    const esc = (v) => cleanCell(v).replace(/\|/g, '\\|')
    const pad = (row) => Array.from({ length: cols }, (_, i) => esc(row[i] || ''))
    const lines = [
      `| ${pad(headers).join(' | ')} |`,
      `| ${Array.from({ length: cols }, () => '---').join(' | ')} |`,
      ...rows.map((row) => `| ${pad(row).join(' | ')} |`),
    ]
    return lines.join('\n')
  }

  function formatTableCsv(matrix) {
    const all = []
    if (matrix.headers.length > 0) all.push(matrix.headers)
    for (const r of matrix.rows) all.push(r)
    if (all.length === 0) return ''
    const cols = all.reduce((m, r) => Math.max(m, r.length), 0)
    const esc = (v) => {
      const s = String(v || '')
      return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
    }
    return all.map((r) => Array.from({ length: cols }, (_, i) => esc(r[i] || '')).join(',')).join('\n')
  }

  function detectCodeLanguage(preEl) {
    const targets = [preEl]
    if (typeof preEl.querySelector === 'function') {
      const code = preEl.querySelector('code')
      if (code) targets.unshift(code)
    }
    for (const n of targets) {
      const cls = typeof n.className === 'string' ? n.className : ''
      const m = /(?:language-|lang-)([a-zA-Z0-9_+-]+)/.exec(cls)
      if (m) return m[1]
    }
    return ''
  }

  function hasClassToken(el, tokens) {
    if (!el) return false
    if (el.classList && typeof el.classList[Symbol.iterator] === 'function') {
      for (const tok of el.classList) {
        if (tokens.has(String(tok).toLowerCase())) return true
      }
    } else if (typeof el.className === 'string' && el.className.trim()) {
      for (const tok of el.className.trim().split(/\s+/)) {
        if (tokens.has(tok.toLowerCase())) return true
      }
    }
    return false
  }

  function isPureLineNumberGutter(el) {
    if (!el) return false
    const tag = String(el.tagName || '').toUpperCase()
    if (tag === 'CODE' || tag === 'TR' || hasClassToken(el, CODE_CONTAINER_TOKENS)) return false
    const text = String(el.textContent || '').trim()
    if (/\D/.test(text)) return false
    const children = el.children ? Array.from(el.children) : []
    for (const child of children) {
      const cTag = String(child.tagName || '').toUpperCase()
      if (cTag === 'CODE' || hasClassToken(child, CODE_CONTAINER_TOKENS)) return false
      const cText = String(child.textContent || '').trim()
      if (cText && /\D/.test(cText)) return false
      const childIsGutter =
        (typeof child.getAttribute === 'function' && child.getAttribute('data-line-number') !== null) ||
        hasClassToken(child, GUTTER_TOKENS)
      if (cText && !childIsGutter) return false
    }
    return true
  }

  function extractCodeContent(preEl) {
    const lang = detectCodeLanguage(preEl)
    let source = preEl
    if (typeof preEl.cloneNode === 'function') {
      const clone = preEl.cloneNode(true)
      if (typeof clone.querySelectorAll === 'function') {
        for (const sel of CODE_GUTTER_SELECTORS) {
          try {
            for (const junk of clone.querySelectorAll(sel)) {
              if (junk.parentNode) junk.parentNode.removeChild(junk)
            }
          } catch {
            /* ignore */
          }
        }
        try {
          for (const lineEl of clone.querySelectorAll('[data-line-number]')) {
            if (lineEl.parentNode && isPureLineNumberGutter(lineEl)) {
              lineEl.parentNode.removeChild(lineEl)
            }
          }
        } catch {
          /* ignore */
        }
      }
      source = clone
    }
    const rawLines = String(source.textContent || '')
      .replace(/\r\n?/g, '\n')
      .split('\n')
      .map((l) => l.replace(/[ \t]+$/g, ''))
    while (rawLines.length > 0 && rawLines[0].trim() === '') rawLines.shift()
    while (rawLines.length > 0 && rawLines[rawLines.length - 1].trim() === '') rawLines.pop()
    const raw = rawLines.join('\n')
    const fence = raw.includes('```') ? '````' : '```'
    return {
      language: lang,
      raw,
      markdown: `${fence}${lang}\n${raw}\n${fence}`,
    }
  }

  function extractThreadBodyLines(root, authorEl, timeEl) {
    const out = []
    let inlineBuf = ''

    const pushTextLines = (raw) => {
      for (const piece of String(raw || '').replace(/\r\n?/g, '\n').split('\n')) {
        const trimmed = piece.trim()
        if (trimmed) out.push(trimmed)
      }
    }

    const flushInline = () => {
      if (!inlineBuf) return
      pushTextLines(inlineBuf)
      inlineBuf = ''
    }

    const hasNestedBlocksOrMeta = (el) => {
      const list = el.children ? Array.from(el.children) : []
      for (const c of list) {
        if (c === authorEl || c === timeEl) return true
        const tag = String(c.tagName || '').toUpperCase()
        if (THREAD_BLOCK_TAGS.has(tag) || hasNestedBlocksOrMeta(c)) return true
      }
      return false
    }

    const collectInline = (el) => {
      if (!el || el === authorEl || el === timeEl || isNoiseElement(el)) return ''
      if (el.nodeType === 3) return String(el.nodeValue ?? el.textContent ?? '')
      const tag = String(el.tagName || '').toUpperCase()
      if (tag === 'BR') return '\n'
      const kids = el.childNodes && el.childNodes.length > 0 ? el.childNodes : el.children
      if (kids && kids.length > 0) {
        let s = ''
        for (const c of kids) s += collectInline(c)
        return s
      }
      return String(el.textContent || '')
    }

    const walkChildren = (parent) => {
      const nodes =
        parent.childNodes && parent.childNodes.length > 0
          ? Array.from(parent.childNodes)
          : parent.children
            ? Array.from(parent.children)
            : []
      if (nodes.length === 0) {
        pushTextLines(parent.textContent || '')
        return
      }
      for (const child of nodes) {
        if (!child || child === authorEl || child === timeEl) continue
        if (child.nodeType === 3) {
          inlineBuf += String(child.nodeValue ?? child.textContent ?? '')
          continue
        }
        if (child.nodeType !== 1 || isNoiseElement(child)) continue
        const tag = String(child.tagName || '').toUpperCase()
        if (tag === 'BR') {
          inlineBuf += '\n'
          continue
        }
        if (THREAD_BLOCK_TAGS.has(tag)) {
          flushInline()
          if (hasNestedBlocksOrMeta(child)) {
            walkChildren(child)
          } else {
            pushTextLines(collectInline(child))
          }
        } else if (hasNestedBlocksOrMeta(child)) {
          flushInline()
          walkChildren(child)
        } else {
          inlineBuf += collectInline(child)
        }
      }
    }

    walkChildren(root)
    flushInline()
    return out
  }

  function extractThreadContent(threadEl) {
    const rawItems =
      typeof threadEl.querySelectorAll === 'function'
        ? Array.from(
            threadEl.querySelectorAll('[data-message-id], [role="article"], article, .message, .comment, li'),
          )
        : []
    const itemSet = new Set(rawItems)
    const items = rawItems.filter((item) => {
      let cur = getParentForAncestor(item)
      let hops = 0
      while (cur && cur !== threadEl && hops < 32) {
        if (itemSet.has(cur)) return false
        cur = getParentForAncestor(cur)
        hops++
      }
      return true
    })
    const turns = []
    let lastAuthor = 'Participant'

    const list = items.length > 0 ? items : [threadEl]
    for (const item of list) {
      if (!item || isNoiseElement(item)) continue
      let author = ''
      let timestamp = ''
      let authorEl = null
      let timeEl = null
      if (typeof item.querySelector === 'function') {
        authorEl = item.querySelector('[data-author], .author, .username, [class*="author"], [class*="username"]')
        if (authorEl && !isNoiseElement(authorEl)) author = cleanCell(collectCleanInlineText(authorEl))
        timeEl = item.querySelector('time, [datetime], .timestamp')
        if (timeEl && !isNoiseElement(timeEl)) timestamp = cleanCell(collectCleanInlineText(timeEl))
      }
      if (author) lastAuthor = author
      else author = lastAuthor

      let bodyNode = item
      if (typeof item.querySelector === 'function') {
        const msgBody = item.querySelector('[data-message-content], .message-content, .comment-body')
        if (msgBody && !isNoiseElement(msgBody)) bodyNode = msgBody
      }
      const lines = extractThreadBodyLines(bodyNode, authorEl, timeEl).filter(
        (l) => l.length > 0 && !THREAD_CHROME.test(l) && l !== author && l !== timestamp,
      )
      if (lines.length === 0) continue
      const head = timestamp ? `**${author}** (${timestamp})` : `**${author}**`
      turns.push(`${head}\n${lines.join('\n')}`)
    }

    const markdown = turns.join('\n\n')
    const text = turns.map((t) => t.replace(/\*\*/g, '')).join('\n\n')
    return { markdown, text, messageCount: turns.length }
  }

  function extractArticleContent(rootEl) {
    const parts = []
    const plainParts = []

    const hasBlockElement = (el) => {
      if (!el || !el.children) return false
      for (const c of el.children) {
        const cTag = String(c.tagName || '').toUpperCase()
        if (BLOCK_CONTAINER_TAGS.has(cTag) || hasBlockElement(c)) return true
      }
      return false
    }

    function walk(node) {
      if (!node || isNoiseElement(node)) return
      const tag = String(node.tagName || '').toUpperCase()
      if (/^H[1-6]$/.test(tag)) {
        const t = cleanCell(collectCleanInlineText(node))
        if (t) {
          parts.push(`${'#'.repeat(Number(tag[1]))} ${t}`)
          plainParts.push(t)
        }
        return
      }
      if (tag === 'PRE') {
        const c = extractCodeContent(node)
        if (c.raw) {
          parts.push(c.markdown)
          plainParts.push(c.raw)
        }
        return
      }
      if (tag === 'TABLE') {
        const m = extractTableMatrix(node)
        const md = formatTableMarkdown(m)
        if (md) {
          parts.push(md)
          plainParts.push(formatTableCsv(m))
        }
        return
      }
      if (tag === 'BLOCKQUOTE') {
        const t = cleanCell(collectCleanInlineText(node))
        if (t) {
          parts.push(
            t
              .split('\n')
              .map((l) => `> ${l.trim()}`)
              .join('\n'),
          )
          plainParts.push(t)
        }
        return
      }
      if (tag === 'UL' || tag === 'OL') {
        const lis = node.children ? Array.from(node.children).filter((c) => String(c.tagName || '').toUpperCase() === 'LI') : []
        const lines = []
        let olIndex = 0
        for (let i = 0; i < lis.length; i++) {
          if (isNoiseElement(lis[i])) continue
          const t = cleanCell(collectCleanInlineText(lis[i]))
          if (t) {
            olIndex++
            lines.push(tag === 'OL' ? `${olIndex}. ${t}` : `- ${t}`)
            plainParts.push(t)
          }
        }
        if (lines.length > 0) parts.push(lines.join('\n'))
        return
      }
      if (tag === 'P') {
        const t = cleanCell(collectCleanInlineText(node))
        if (t) {
          parts.push(t)
          plainParts.push(t)
        }
        return
      }

      const childNodes = node.childNodes ? Array.from(node.childNodes) : null
      if (childNodes && childNodes.length > 0) {
        let inlineBuf = ''
        const flushInline = () => {
          const t = cleanCell(inlineBuf)
          inlineBuf = ''
          if (t) {
            parts.push(t)
            plainParts.push(t)
          }
        }
        for (const child of childNodes) {
          if (!child) continue
          if (child.nodeType === 3) {
            inlineBuf += String(child.nodeValue ?? child.textContent ?? '')
            continue
          }
          if (child.nodeType !== 1 || isNoiseElement(child)) continue
          const cTag = String(child.tagName || '').toUpperCase()
          if (cTag === 'BR') {
            inlineBuf += ' '
            continue
          }
          if (BLOCK_CONTAINER_TAGS.has(cTag) || hasBlockElement(child)) {
            flushInline()
            walk(child)
          } else {
            inlineBuf += collectCleanInlineText(child)
          }
        }
        flushInline()
        return
      }

      const kids = node.children ? Array.from(node.children) : []
      if (kids.length === 0) {
        const t = cleanCell(node.textContent || '')
        if (t) {
          parts.push(t)
          plainParts.push(t)
        }
        return
      }
      for (const child of kids) walk(child)
    }

    walk(rootEl)
    if (parts.length === 0) {
      const fallback = cleanCell(collectCleanInlineText(rootEl))
      return { markdown: fallback, text: fallback }
    }
    return { markdown: parts.join('\n\n'), text: plainParts.join('\n\n') }
  }

  function classifyElement(node) {
    if (!node || isNoiseElement(node) || hasNoiseAncestor(node)) return null
    const tag = String(node.tagName || '').toUpperCase()
    const role = typeof node.getAttribute === 'function' ? String(node.getAttribute('role') || '').toLowerCase() : ''

    if (tag === 'TABLE') {
      if (role === 'presentation' || role === 'none') return null
      const cells = typeof node.querySelectorAll === 'function' ? node.querySelectorAll('th, td').length : 0
      const hasTh = typeof node.querySelector === 'function' && Boolean(node.querySelector('th'))
      if (cells >= 2 || hasTh) return 'table'
      return null
    }
    if (tag === 'PRE') {
      return String(node.textContent || '').trim() ? 'code' : null
    }
    const cls = typeof node.className === 'string' ? node.className : ''
    const hasThreadAttr = typeof node.getAttribute === 'function' && node.getAttribute('data-thread') !== null
    if (role === 'feed' || hasThreadAttr || /\bthread\b/i.test(cls)) {
      return 'thread'
    }
    if (
      tag === 'ARTICLE' ||
      tag === 'MAIN' ||
      role === 'main' ||
      /\b(markdown-body|post-content|article-body)\b/i.test(cls) ||
      (tag === 'SECTION' && String(node.textContent || '').trim().length >= 120)
    ) {
      return 'article'
    }
    return null
  }

  function findBestCandidateFromPoint(x, y) {
    if (typeof document.elementFromPoint !== 'function') return null
    let elNode = null
    try {
      elNode = document.elementFromPoint(x, y)
    } catch {
      elNode = null
    }
    let depth = 0
    while (elNode && elNode.shadowRoot && typeof elNode.shadowRoot.elementFromPoint === 'function' && depth < 16) {
      let inner = null
      try {
        inner = elNode.shadowRoot.elementFromPoint(x, y)
      } catch {
        inner = null
      }
      if (!inner || inner === elNode) break
      elNode = inner
      depth++
    }
    let cur = elNode
    let threadMatch = null
    let articleMatch = null
    let hops = 0
    while (cur && hops < 32) {
      const kind = classifyElement(cur)
      if (kind === 'table' || kind === 'code') return { el: cur, kind }
      if (kind === 'thread' && !threadMatch) threadMatch = { el: cur, kind }
      else if (kind === 'article' && !articleMatch) articleMatch = { el: cur, kind }
      if (cur.parentElement) {
        cur = cur.parentElement
      } else if (typeof cur.getRootNode === 'function') {
        const root = cur.getRootNode()
        cur = root && root !== document && root.host && root.host.nodeType === 1 ? root.host : null
      } else if (cur.parentNode && cur.parentNode !== document && cur.parentNode.host && cur.parentNode.host.nodeType === 1) {
        cur = cur.parentNode.host
      } else {
        cur = null
      }
      hops++
    }
    return threadMatch || articleMatch
  }

  const CANDIDATE_SELECTOR =
    'table, pre, [role="feed"], [data-thread], .thread, article, main, [role="main"], .markdown-body, .post-content, .article-body, section'
  const MAX_SHADOW_DEPTH = 16

  function collectCandidates() {
    if (typeof document.querySelectorAll !== 'function') return []
    const found = []
    const seen = new Set()
    const visitedRoots = new Set()

    function maybeAdd(node) {
      if (!node || seen.has(node)) return
      const kind = classifyElement(node)
      if (!kind) return
      if (typeof node.getBoundingClientRect === 'function') {
        const r = node.getBoundingClientRect()
        if (!r || r.width <= 0 || r.height <= 0) return
      }
      seen.add(node)
      found.push({ el: node, kind })
    }

    function walkSubtreeForShadow(root, depth) {
      if (!root || depth > MAX_SHADOW_DEPTH || visitedRoots.has(root)) return
      visitedRoots.add(root)

      let directMatches = []
      if (typeof root.querySelectorAll === 'function') {
        try {
          directMatches = root.querySelectorAll(CANDIDATE_SELECTOR)
        } catch {
          directMatches = []
        }
      }
      for (const node of directMatches) {
        maybeAdd(node)
      }

      let allEls = []
      if (typeof root.querySelectorAll === 'function') {
        try {
          allEls = root.querySelectorAll('*')
        } catch {
          allEls = []
        }
      }
      if (allEls && allEls.length > 0) {
        for (const el of allEls) {
          if (el && el.shadowRoot) {
            walkSubtreeForShadow(el.shadowRoot, depth + 1)
          }
        }
        return
      }

      const seenWalk = new Set()
      const stack = []
      const initialKids = root.children
        ? Array.from(root.children)
        : root === document && document.body
          ? [document.body]
          : []
      for (let i = initialKids.length - 1; i >= 0; i--) stack.push(initialKids[i])
      while (stack.length > 0) {
        const cur = stack.pop()
        if (!cur || seenWalk.has(cur)) continue
        seenWalk.add(cur)
        maybeAdd(cur)
        if (cur.shadowRoot) {
          walkSubtreeForShadow(cur.shadowRoot, depth + 1)
        }
        const kids = cur.children ? Array.from(cur.children) : []
        for (let i = kids.length - 1; i >= 0; i--) stack.push(kids[i])
      }
    }

    walkSubtreeForShadow(document, 0)
    return found
  }

  function extractCandidatePayload(candidate, format) {
    if (!candidate || !candidate.el) return { content: '', format: 'markdown', label: 'BLOCK', meta: {} }
    const { el: node, kind } = candidate

    if (kind === 'table') {
      const matrix = extractTableMatrix(node)
      const activeFormat = format === 'csv' ? 'csv' : 'markdown'
      const content = activeFormat === 'csv' ? formatTableCsv(matrix) : formatTableMarkdown(matrix)
      const rowCount = (matrix.headers.length > 0 ? 1 : 0) + matrix.rows.length
      const colCount = matrix.headers.length || (matrix.rows[0] ? matrix.rows[0].length : 0)
      return {
        content,
        format: activeFormat,
        label: activeFormat === 'csv' ? 'TABLE · CSV' : 'TABLE · MD',
        summary: `${rowCount}×${colCount}`,
        meta: { rows: rowCount, cols: colCount },
      }
    }

    if (kind === 'code') {
      const code = extractCodeContent(node)
      const activeFormat = format === 'text' ? 'text' : 'markdown'
      const content = activeFormat === 'text' ? code.raw : code.markdown
      const langTag = code.language ? ` · ${code.language.toUpperCase()}` : ''
      return {
        content,
        format: activeFormat,
        label: activeFormat === 'text' ? `CODE · RAW${langTag}` : `CODE${langTag}`,
        summary: `${content.length} chars`,
        meta: { language: code.language || undefined, charCount: content.length },
      }
    }

    if (kind === 'thread') {
      const th = extractThreadContent(node)
      const activeFormat = format === 'text' ? 'text' : 'markdown'
      const content = activeFormat === 'text' ? th.text : th.markdown
      return {
        content,
        format: activeFormat,
        label: activeFormat === 'text' ? 'THREAD · TEXT' : 'THREAD',
        summary: `${th.messageCount} turns`,
        meta: { messageCount: th.messageCount, charCount: content.length },
      }
    }

    const art = extractArticleContent(node)
    const activeFormat = format === 'text' ? 'text' : 'markdown'
    const content = activeFormat === 'text' ? art.text : art.markdown
    return {
      content,
      format: activeFormat,
      label: activeFormat === 'text' ? 'ARTICLE · TEXT' : 'ARTICLE',
      summary: `${content.length} chars`,
      meta: { charCount: content.length },
    }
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

  function getCandidateRect(candidate) {
    if (candidate && candidate.el && typeof candidate.el.getBoundingClientRect === 'function') {
      return candidate.el.getBoundingClientRect()
    }
    return { left: 16, top: 16, width: 320, height: 180, right: 336, bottom: 196 }
  }

  function positionHudAndRing(hud, ring, rect) {
    if (ring && ring.style) {
      ring.style.left = `${Math.max(0, Math.round(rect.left))}px`
      ring.style.top = `${Math.max(0, Math.round(rect.top))}px`
      ring.style.width = `${Math.max(24, Math.round(rect.width))}px`
      ring.style.height = `${Math.max(20, Math.round(rect.height))}px`
    }
    if (!hud) return

    const vw = Number(window.innerWidth) || 1280
    const vh = Number(window.innerHeight) || 720
    const getById =
      typeof document !== 'undefined' && typeof document.getElementById === 'function'
        ? (id) => document.getElementById(id)
        : () => null
    const mmHost = getById('awc-minimap-host')
    const mmVisible = Boolean(mmHost && mmHost.isConnected !== false)
    const recHost = getById('awc-recipe-hud')
    const recVisible = Boolean(recHost && recHost.isConnected !== false)
    const vhHost = getById('awc-vim-hints-host')
    const vhVisible = Boolean(vhHost && vhHost.isConnected !== false)
    const toastHost = getById('awc-obs-toast')
    const toastVisible = Boolean(toastHost && toastHost.isConnected !== false)

    const maxAllowedW = mmVisible ? Math.min(560, Math.max(180, vw - 260)) : Math.min(560, Math.max(180, vw - 24))
    if (hud.style) {
      hud.style.left = '8px'
      hud.style.top = '8px'
      hud.style.maxWidth = `${maxAllowedW}px`
    }

    const hudRect = typeof hud.getBoundingClientRect === 'function' ? hud.getBoundingClientRect() : null
    const hudW = hudRect && hudRect.width > 0 ? Math.min(maxAllowedW, Math.ceil(hudRect.width)) : Math.min(440, maxAllowedW)
    const hudH = hudRect && hudRect.height > 0 ? Math.ceil(hudRect.height) : 44
    const maxLeft = mmVisible ? Math.max(8, vw - 252 - hudW) : Math.max(8, vw - 12 - hudW)
    const hudLeft = Math.min(Math.max(8, Math.round(rect.left)), maxLeft)

    let bottomClearance = 12
    if (vhVisible) bottomClearance = Math.max(bottomClearance, 64)
    if (recVisible) bottomClearance = Math.max(bottomClearance, vw <= 640 ? 116 : 68)
    if (toastVisible) bottomClearance = Math.max(bottomClearance, vw <= 640 ? 184 : 124)

    const rawTop = rect.top > 48 ? Math.round(rect.top - 40) : Math.max(8, Math.round(rect.top + 8))
    const maxTop = Math.max(8, vh - hudH - bottomClearance)
    const hudTop = Math.min(Math.max(8, rawTop), maxTop)
    if (hud.style) {
      hud.style.left = `${hudLeft}px`
      hud.style.top = `${hudTop}px`
    }
  }

  function render() {
    if (!overlay || !currentCandidate) return
    obsidian.clear(overlay.root)

    const rect = getCandidateRect(currentCandidate)
    const box = obsidian.el('div', {
      class: 'awc-sg-box',
      style: {
        left: `${Math.max(0, Math.round(rect.left))}px`,
        top: `${Math.max(0, Math.round(rect.top))}px`,
        width: `${Math.max(24, Math.round(rect.width))}px`,
        height: `${Math.max(20, Math.round(rect.height))}px`,
      },
    })

    const extracted = extractCandidatePayload(currentCandidate, currentFormat)
    const toggleLabel = currentCandidate.kind === 'table' ? (extracted.format === 'csv' ? 'MD' : 'CSV') : extracted.format === 'text' ? 'MD' : 'Raw'

    const hud = obsidian.el(
      'div',
      {
        class: 'awc-sg-hud',
        role: 'toolbar',
        style: { left: '8px', top: '8px' },
      },
      obsidian.el('span', { class: 'awc-sg-tag', text: extracted.label }),
      obsidian.el('span', { class: 'awc-sg-meta', text: extracted.summary }),
      obsidian.el(
        'button',
        {
          type: 'button',
          class: 'awc-sg-btn',
          'aria-label': 'Copy',
          dataset: { grabAction: 'copy' },
          onClick: () => void copyCurrent(),
        },
        obsidian.el('span', { class: 'awc-obs-kbd', text: 'y' }),
        ' Copy',
      ),
      obsidian.el(
        'button',
        {
          type: 'button',
          class: 'awc-sg-btn',
          'aria-label': 'Toggle CSV / Markdown',
          dataset: { grabAction: 'toggle-format' },
          onClick: () => toggleFormat(),
        },
        obsidian.el('span', { class: 'awc-obs-kbd', text: 'M' }),
        ` ${toggleLabel}`,
      ),
      obsidian.el(
        'button',
        {
          type: 'button',
          class: 'awc-sg-btn',
          'aria-label': 'Send to Agent',
          dataset: { grabAction: 'dispatch' },
          onClick: () => void dispatchCurrent(),
        },
        obsidian.el('span', { class: 'awc-obs-kbd', text: 'A' }),
        ' Send to Agent',
      ),
      obsidian.el(
        'button',
        {
          type: 'button',
          class: 'awc-sg-btn',
          dataset: { grabAction: 'cycle' },
          onClick: () => cycleCandidate(1),
        },
        '↓',
      ),
      obsidian.el(
        'button',
        {
          type: 'button',
          class: 'awc-sg-btn',
          dataset: { grabAction: 'dismiss' },
          onClick: () => deactivate(),
        },
        'Esc',
      ),
    )

    overlay.root.appendChild(box)
    overlay.root.appendChild(hud)
    boxEl = box
    hudEl = hud
    positionHudAndRing(hudEl, boxEl, rect)
  }

  function reposition() {
    if (!active || !overlay || !currentCandidate) return
    if (!hudEl || !boxEl || hudEl.parentNode !== overlay.root || boxEl.parentNode !== overlay.root) {
      render()
      return
    }
    positionHudAndRing(hudEl, boxEl, getCandidateRect(currentCandidate))
  }

  async function copyCurrent() {
    if (!currentCandidate) return false
    const extracted = extractCandidatePayload(currentCandidate, currentFormat)
    if (!extracted.content) {
      obsidian.showToast('Selected block is empty', { durationMs: 1800 })
      return false
    }
    const ok = await copyWithFallback(extracted.content)
    obsidian.showToast(ok ? `Copied ${extracted.label}` : 'Copy failed', { durationMs: 2200 })
    deactivate()
    return ok
  }

  async function dispatchCurrent() {
    if (!currentCandidate) return false
    const extracted = extractCandidatePayload(currentCandidate, currentFormat)
    if (!extracted.content) {
      obsidian.showToast('Selected block is empty', { durationMs: 1800 })
      return false
    }
    const res = await sendSwMessage({
      type: 'ux:grab:dispatch',
      kind: currentCandidate.kind,
      format: extracted.format,
      title: String(document.title || ''),
      url: typeof location !== 'undefined' && location.href ? location.href : '',
      content: extracted.content,
      meta: extracted.meta,
    })
    if (res && res.ok) {
      obsidian.showToast(res.queued ? 'Queued semantic block (offline)' : `Sent ${extracted.label} to ${res.target || 'agent'}`)
    } else {
      obsidian.showToast((res && res.error) || 'Failed to dispatch block')
    }
    deactivate()
    return Boolean(res && res.ok)
  }

  function toggleFormat() {
    if (!currentCandidate) return
    if (currentCandidate.kind === 'table') {
      currentFormat = currentFormat === 'csv' ? 'markdown' : 'csv'
    } else {
      currentFormat = currentFormat === 'text' ? 'markdown' : 'text'
    }
    render()
  }

  function cycleCandidate(delta) {
    if (candidates.length === 0) candidates = collectCandidates()
    if (candidates.length === 0) return
    candidateIndex = (candidateIndex + delta + candidates.length) % candidates.length
    currentCandidate = candidates[candidateIndex]
    currentFormat = 'markdown'
    if (currentCandidate.el && typeof currentCandidate.el.scrollIntoView === 'function') {
      try {
        currentCandidate.el.scrollIntoView({ block: 'nearest', behavior: 'auto' })
      } catch {
        /* ignore */
      }
    }
    render()
  }

  function scheduleReposition() {
    if (!active || repositionRaf) return
    if (typeof requestAnimationFrame === 'function') {
      repositionRaf = requestAnimationFrame(() => {
        repositionRaf = 0
        if (active) reposition()
      })
    } else if (typeof setTimeout === 'function') {
      repositionRaf = setTimeout(() => {
        repositionRaf = 0
        if (active) reposition()
      }, 16)
    } else {
      reposition()
    }
  }

  function attachRepositionListeners() {
    if (repositionListenersAttached || typeof window === 'undefined' || typeof window.addEventListener !== 'function') return
    repositionListenersAttached = true
    window.addEventListener('resize', scheduleReposition)
    window.addEventListener('scroll', scheduleReposition, true)
  }

  function detachRepositionListeners() {
    if (!repositionListenersAttached || typeof window === 'undefined' || typeof window.removeEventListener !== 'function') return
    repositionListenersAttached = false
    window.removeEventListener('resize', scheduleReposition)
    window.removeEventListener('scroll', scheduleReposition, true)
  }

  function deactivate() {
    active = false
    currentCandidate = null
    boxEl = null
    hudEl = null
    if (repositionRaf) {
      if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(repositionRaf)
      repositionRaf = 0
    }
    detachRepositionListeners()
    if (overlay) {
      overlay.dispose()
      overlay = null
    }
  }

  function activate() {
    candidates = collectCandidates()
    let initial = hasMousePos ? findBestCandidateFromPoint(lastMouseX, lastMouseY) : null
    if (!initial && candidates.length > 0) {
      initial = candidates[0]
      candidateIndex = 0
    } else if (initial) {
      const idx = candidates.findIndex((c) => c.el === initial.el)
      if (idx >= 0) candidateIndex = idx
      else {
        candidates.unshift(initial)
        candidateIndex = 0
      }
    }
    if (!initial) {
      obsidian.showToast('No semantic article, table, code, or thread found on this page', { durationMs: 2200 })
      return false
    }
    active = true
    currentCandidate = initial
    currentFormat = 'markdown'
    overlay = obsidian.createOverlayHost(HOST_ID, GRAB_CSS, { reuse: true })
    attachRepositionListeners()
    render()
    return true
  }

  function isEventInsideHost(e) {
    if (!e || !overlay || !overlay.host) return false
    if (e.target === overlay.host) return true
    if (typeof e.composedPath === 'function') {
      const path = e.composedPath()
      if (Array.isArray(path) && path.includes(overlay.host)) return true
    }
    return false
  }

  function onMouseMove(e) {
    if (!e || isEventInsideHost(e)) return
    lastMouseX = Number(e.clientX) || 0
    lastMouseY = Number(e.clientY) || 0
    hasMousePos = true
    if (!active) return
    const hovered = findBestCandidateFromPoint(lastMouseX, lastMouseY)
    if (hovered && (!currentCandidate || hovered.el !== currentCandidate.el)) {
      currentCandidate = hovered
      currentFormat = 'markdown'
      const idx = candidates.findIndex((c) => c.el === hovered.el)
      if (idx >= 0) candidateIndex = idx
      render()
    }
  }

  function onKeyDown(e) {
    if (!e || e.defaultPrevented) return
    if (obsidian.isEditableTarget(e, document)) return
    if (
      globalThis.__awcVimHints &&
      typeof globalThis.__awcVimHints.isActive === 'function' &&
      globalThis.__awcVimHints.isActive()
    ) {
      return
    }
    if (!active) {
      if (e.ctrlKey || e.metaKey || e.altKey || e.repeat) return
      if (e.key === 'y') {
        e.preventDefault()
        if (typeof e.stopPropagation === 'function') e.stopPropagation()
        activate()
      }
      return
    }

    if (e.key === 'Escape') {
      e.preventDefault()
      if (typeof e.stopPropagation === 'function') e.stopPropagation()
      deactivate()
      return
    }
    if (e.ctrlKey || e.metaKey || e.altKey || e.repeat) return

    if (e.key === 'y' || e.key === 'Y' || e.key === 'Enter' || e.key === 'c' || e.key === 'C') {
      e.preventDefault()
      if (typeof e.stopPropagation === 'function') e.stopPropagation()
      void copyCurrent()
      return
    }
    if (e.key === 'm' || e.key === 'M' || e.key === 'v' || e.key === 'V') {
      e.preventDefault()
      if (typeof e.stopPropagation === 'function') e.stopPropagation()
      toggleFormat()
      return
    }
    if (e.key === 'a' || e.key === 'A' || e.key === 'h' || e.key === 'H') {
      e.preventDefault()
      if (typeof e.stopPropagation === 'function') e.stopPropagation()
      void dispatchCurrent()
      return
    }
    if (e.key === 'ArrowDown' || e.key === 'j') {
      e.preventDefault()
      if (typeof e.stopPropagation === 'function') e.stopPropagation()
      cycleCandidate(1)
      return
    }
    if (e.key === 'ArrowUp' || e.key === 'k') {
      e.preventDefault()
      if (typeof e.stopPropagation === 'function') e.stopPropagation()
      cycleCandidate(-1)
    }
  }

  document.addEventListener('mousemove', onMouseMove, true)
  document.addEventListener('keydown', onKeyDown, true)

  if (typeof chrome !== 'undefined' && chrome.runtime && chrome.runtime.onMessage && typeof chrome.runtime.onMessage.addListener === 'function') {
    chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
      if (!msg || msg.type !== 'ux:grab:activate') return false
      const ok = activate()
      if (typeof sendResponse === 'function') sendResponse({ ok })
      return false
    })
  }

  globalThis.__awcSemanticGrab = {
    activate,
    deactivate,
    reposition,
    isActive: () => active,
    toggleFormat,
    cycleCandidate,
    copyCurrent,
    dispatchCurrent,
    getCurrentPayload: () => (currentCandidate ? extractCandidatePayload(currentCandidate, currentFormat) : null),
  }
})()
