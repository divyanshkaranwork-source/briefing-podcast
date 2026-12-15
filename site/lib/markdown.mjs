// A small, safe Markdown renderer for briefing scripts.
// Everything is HTML-escaped first; only http(s) links become <a>. No raw HTML passes through.

export function escapeHtml(s) {
  return String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

const SPEAKER = /^\s*(?:\*\*|__)?\s*(?:host|co-?host|narrator|speaker|anchor|presenter|announcer)(?:\s*\d+)?\s*(?:\([^)]*\))?\s*:\s*(?:\*\*|__)?\s*/i;

/** Lines that are only a stage direction, like "[Intro music]" or "*(pause)*". */
export function isStageDirection(line) {
  const t = line.trim().replace(/^[*_]+|[*_]+$/g, '').trim();
  return /^\[[^\]]{0,120}\]$/.test(t) || /^\((?:pause|beat|music|sound|sfx|intro|outro|transition)[^)]{0,80}\)$/i.test(t);
}

/** Removes speaker labels and inline stage directions, keeping Markdown links. */
export function cleanLine(line) {
  let l = line.replace(SPEAKER, '');
  l = l.replace(/\[(?:[^\]\n]{0,80})\](?!\()/g, (m) => (/^\[(?:x| )\]$/i.test(m) ? m : ''));
  return l.replace(/[ \t]{2,}/g, ' ').trimEnd();
}

function safeUrl(url) {
  const u = String(url).trim();
  if (!/^https?:\/\/[^\s"'<>]+$/i.test(u)) return null;
  try {
    const parsed = new URL(u);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:' ? parsed.href : null;
  } catch {
    return null;
  }
}

/** Inline Markdown: code, links, bold, italic, bare URLs. Input is raw text. */
export function inline(text) {
  const tokens = [];
  const keep = (html) => `\u0000${tokens.push(html) - 1}\u0000`;
  let t = String(text);
  t = t.replace(/`([^`]+)`/g, (_, c) => keep(`<code>${escapeHtml(c)}</code>`));
  t = t.replace(/!\[([^\]]*)\]\(([^)]*)\)/g, (_, alt) => escapeHtml(alt));
  t = t.replace(/\[([^\]]+)\]\(([^)\s]+)(?:\s+"[^"]*")?\)/g, (m, label, url) => {
    const href = safeUrl(url);
    return href ? keep(`<a href="${escapeHtml(href)}" rel="noopener noreferrer" target="_blank">${inlineNoLinks(label)}</a>`) : escapeHtml(label);
  });
  t = t.replace(/<(https?:\/\/[^>\s]+)>/g, (m, url) => {
    const href = safeUrl(url);
    return href ? keep(`<a href="${escapeHtml(href)}" rel="noopener noreferrer" target="_blank">${escapeHtml(url)}</a>`) : escapeHtml(m);
  });
  t = t.replace(/https?:\/\/[^\s<>()\u0000]+[^\s<>().,;:!?'"\u0000]/g, (url) => {
    const href = safeUrl(url);
    return href ? keep(`<a href="${escapeHtml(href)}" rel="noopener noreferrer" target="_blank">${escapeHtml(url)}</a>`) : url;
  });
  return restore(inlineNoLinks(t), tokens);
}

function inlineNoLinks(text) {
  let t = escapeHtml(text);
  t = t.replace(/(\*\*|__)(?=\S)([\s\S]*?\S)\1/g, '<strong>$2</strong>');
  t = t.replace(/(^|[^\w*])\*(?=\S)([^*\n]*?\S)\*(?!\*)/g, '$1<em>$2</em>');
  t = t.replace(/(^|[^\w_])_(?=\S)([^_\n]*?\S)_(?!\w)/g, '$1<em>$2</em>');
  t = t.replace(/~~(?=\S)([\s\S]*?\S)~~/g, '<del>$1</del>');
  return t;
}

function restore(t, tokens) {
  return t.replace(/\u0000(\d+)\u0000/g, (_, i) => tokens[Number(i)]);
}

/** Plain text of inline Markdown, for titles, snippets and search. */
export function plain(text) {
  return String(text ?? '')
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/<https?:\/\/[^>]+>/g, '')
    .replace(/(\*\*|__|~~|`)/g, '')
    .replace(/(^|\W)[*_](\S[^*_]*?)[*_](?=\W|$)/g, '$1$2')
    .replace(/\s+/g, ' ')
    .trim();
}

/**
 * Block Markdown to HTML. Headings are shifted so the smallest level becomes `baseLevel`.
 * Returns { html, headings: [{level, text, id}] }.
 */
export function render(md, { baseLevel = 3, idPrefix = '' } = {}) {
  const lines = String(md ?? '').replace(/\r\n?/g, '\n').split('\n');
  const out = [];
  const headings = [];
  let para = [];
  let list = null; // { type: 'ul'|'ol', items: [] }
  let quote = [];
  let fence = null;

  const flushPara = () => {
    if (para.length) out.push(`<p>${inline(para.join(' '))}</p>`);
    para = [];
  };
  const flushList = () => {
    if (list) out.push(`<${list.type}>${list.items.map((i) => `<li>${inline(i)}</li>`).join('')}</${list.type}>`);
    list = null;
  };
  const flushQuote = () => {
    if (quote.length) out.push(`<blockquote><p>${inline(quote.join(' '))}</p></blockquote>`);
    quote = [];
  };
  const flushAll = () => { flushPara(); flushList(); flushQuote(); };

  for (const raw of lines) {
    if (fence !== null) {
      if (/^\s*```/.test(raw)) { out.push(`<pre><code>${escapeHtml(fence.join('\n'))}</code></pre>`); fence = null; }
      else fence.push(raw);
      continue;
    }
    if (/^\s*```/.test(raw)) { flushAll(); fence = []; continue; }
    if (isStageDirection(raw)) { flushAll(); continue; }
    const line = cleanLine(raw);
    if (!line.trim()) { flushAll(); continue; }
    if (/^\s*([-*_]\s*){3,}$/.test(line)) { flushAll(); continue; }
    if (/^\s*\|?(\s*:?-+:?\s*\|)+\s*:?-*:?\s*$/.test(line)) continue; // table divider
    const h = line.match(/^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/);
    if (h) {
      flushAll();
      const level = Math.min(6, Math.max(baseLevel, baseLevel + h[1].length - 1));
      const text = plain(h[2]);
      const id = idPrefix + slugify(text);
      headings.push({ level, text, id });
      out.push(`<h${level} id="${escapeHtml(id)}">${inline(h[2])}</h${level}>`);
      continue;
    }
    const li = line.match(/^\s*(?:([-*+•])|(\d+)[.)])\s+(.*)$/);
    if (li) {
      flushPara(); flushQuote();
      const type = li[1] ? 'ul' : 'ol';
      if (!list || list.type !== type) { flushList(); list = { type, items: [] }; }
      list.items.push(li[3]);
      continue;
    }
    const q = line.match(/^\s{0,3}>\s?(.*)$/);
    if (q) { flushPara(); flushList(); quote.push(q[1]); continue; }
    if (list && /^\s{2,}\S/.test(raw)) { list.items[list.items.length - 1] += ' ' + line.trim(); continue; }
    flushList(); flushQuote();
    const row = line.trim();
    if (/^\|.*\|$/.test(row)) { // a table row reads as one line of cells
      flushPara();
      out.push(`<p class="row">${row.slice(1, -1).split('|').map((c) => inline(c.trim())).join(' · ')}</p>`);
      continue;
    }
    para.push(row);
  }
  if (fence !== null) out.push(`<pre><code>${escapeHtml(fence.join('\n'))}</code></pre>`);
  flushAll();
  return { html: out.join('\n'), headings };
}

export function slugify(text) {
  const s = String(text ?? '')
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/&/g, ' and ')
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 80)
    .replace(/-+$/g, '');
  return s || 'section';
}

export function wordCount(md) {
  return plain(String(md ?? '').replace(/^\s*#+\s+/gm, '')).split(/\s+/).filter(Boolean).length;
}
