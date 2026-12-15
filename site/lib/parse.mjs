// Turns one briefing script (Markdown text) into a structured briefing: a date, an intro,
// and sections by area, each split into stories at its ### headings.
import { plain, slugify, wordCount, isStageDirection, cleanLine } from './markdown.mjs';

/** The site's areas, in reading order. `match` is tested against a ## heading. */
export const AREAS = [
  { slug: 'focus', name: 'Where to focus', short: 'Focus', match: /where to focus|matters? most|focus|key takeaways?/i },
  { slug: 'geopolitics', name: 'Geopolitics', short: 'Geopolitics', match: /geopolit|world affairs|global politics|international|diplomacy|conflict/i },
  { slug: 'ai', name: 'AI', short: 'AI', match: /\bAI\b|artificial intelligence|machine learning|\bLLMs?\b/i },
  { slug: 'research', name: 'Research and medical advances', short: 'Research', match: /research|medic|health|science|scientific|discover/i },
  { slug: 'space', name: 'Space', short: 'Space', match: /\bspace\b|astronom|cosmos|nasa|isro|launch/i },
  { slug: 'economy', name: 'World economy', short: 'Economy', match: /econom|market|financ|business|trade|money/i },
  { slug: 'albums', name: 'Albums to listen to', short: 'Albums', match: /album|music|listen/i },
  { slug: 'knowledge', name: 'Special knowledge', short: 'Knowledge', match: /special knowledge|knowledge|concept|idea of the day|deep dive|explainer/i },
];
export const OTHER = { slug: 'more', name: 'More', short: 'More' };

// Checked in this order, so "World economy" isn't taken for geopolitics and
// "Two albums to listen to" isn't taken for anything else.
const OPENING = /^(?:intro|introduction|opening|welcome|cold open|headlines?)\b/i;
const CLOSING = /^(?:closing|close|outro|sign[- ]?off|wrap[- ]?up|conclusion|goodbye|until tomorrow)\b/i;

const MATCH_ORDER = ['albums', 'knowledge', 'focus', 'economy', 'space', 'research', 'ai', 'geopolitics'];

export function areaFor(heading) {
  const h = plain(heading).replace(/^(?:part|section|chapter|segment)\s*\d+\s*[:.\-–—]\s*/i, '').replace(/^\d+[.)]\s*/, '');
  for (const slug of MATCH_ORDER) {
    const area = AREAS.find((a) => a.slug === slug);
    if (area.match.test(h)) return area;
  }
  return null;
}

const MONTHS = ['january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october', 'november', 'december'];

function monthIndex(word) {
  const w = word.toLowerCase().replace(/\.$/, '');
  if (w.length < 3) return -1;
  return MONTHS.findIndex((m) => m.startsWith(w) || (w === 'sept' && m === 'september'));
}

function iso(y, m, d) {
  const date = new Date(Date.UTC(y, m, d));
  if (date.getUTCFullYear() !== y || date.getUTCMonth() !== m || date.getUTCDate() !== d) return null;
  return date.toISOString().slice(0, 10);
}

/** Finds a date in text like "2026-12-16", "16 December 2026", "16 Dec 2026" or "December 16, 2026". */
export function findDate(text) {
  const t = String(text ?? '');
  let m = t.match(/(\d{4})-(\d{2})-(\d{2})/);
  if (m) { const v = iso(+m[1], +m[2] - 1, +m[3]); if (v) return v; }
  m = t.match(/\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9}\.?),?\s+(\d{4})\b/);
  if (m && monthIndex(m[2]) >= 0) { const v = iso(+m[3], monthIndex(m[2]), +m[1]); if (v) return v; }
  m = t.match(/\b([A-Za-z]{3,9}\.?)\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b/);
  if (m && monthIndex(m[1]) >= 0) { const v = iso(+m[3], monthIndex(m[1]), +m[2]); if (v) return v; }
  return null;
}

/** Splits Markdown into chunks at headings of exactly `level` (1 = #, 2 = ##, ...). */
function splitAt(lines, level) {
  const re = new RegExp(`^\\s{0,3}#{${level}}\\s+(.*?)\\s*#*\\s*$`);
  const chunks = [{ heading: null, lines: [] }];
  let fenced = false;
  for (const line of lines) {
    if (/^\s*```/.test(line)) fenced = !fenced;
    const m = !fenced && line.match(re);
    if (m) chunks.push({ heading: m[1], lines: [] });
    else chunks[chunks.length - 1].lines.push(line);
  }
  return chunks;
}

const hasText = (lines) => lines.some((l) => l.trim() && !isStageDirection(l) && !/^\s*([-*_]\s*){3,}$/.test(l) && cleanLine(l).trim());

function topLevel(lines) {
  // The script's own top level: ## when there is a # title, else the smallest heading used.
  let min = 7;
  let fenced = false;
  const counts = {};
  for (const l of lines) {
    if (/^\s*```/.test(l)) fenced = !fenced;
    const m = !fenced && l.match(/^\s{0,3}(#{1,6})\s+\S/);
    if (m) { counts[m[1].length] = (counts[m[1].length] || 0) + 1; min = Math.min(min, m[1].length); }
  }
  if (min === 1 && counts[1] === 1 && counts[2]) return { title: 1, section: 2 };
  if (min === 7) return { title: 0, section: 0 };
  return { title: 0, section: min };
}

function firstSentences(md, words = 40) {
  const text = plain(md.split('\n').filter((l) => !/^\s*#/.test(l) && !isStageDirection(l)).map(cleanLine).join(' '));
  const parts = text.split(/\s+/);
  return parts.length <= words ? text : parts.slice(0, words).join(' ').replace(/[,;:]$/, '') + '…';
}

/** A short sign-off after the last horizontal rule ("---") isn't part of the last article. */
function trimOutro(chunks) {
  const last = chunks[chunks.length - 1];
  if (!last || last.heading === null) return;
  let hr = -1;
  last.lines.forEach((l, i) => { if (/^\s*([-*_]\s*){3,}$/.test(l)) hr = i; });
  if (hr < 0) return;
  const tail = last.lines.slice(hr + 1).join('\n');
  if (wordCount(tail) <= 80) last.lines = last.lines.slice(0, hr);
}

/**
 * Parses one script. `name` is its file name. Returns null when no date can be found.
 * { date, title, intro, sections: [{ area, heading, intro, stories: [{ title, id, md, words }] , words }], words }
 */
export function parseBriefing(text, name = '') {
  const src = String(text ?? '').replace(/^﻿/, '').replace(/\r\n?/g, '\n');
  const lines = src.split('\n');
  const levels = topLevel(lines);
  let title = '';
  let body = lines;
  if (levels.title) {
    const chunks = splitAt(lines, 1);
    const t = chunks.find((c) => c.heading !== null);
    title = plain(t.heading);
    body = chunks[0].lines.concat(t.lines);
  }
  if (!levels.title) {
    // A plain first line like "World briefing, 15 Dec 2026" is the title, not part of the intro.
    const i = body.findIndex((l) => l.trim());
    if (i >= 0 && !/^\s*#/.test(body[i]) && body[i].length < 120 && findDate(body[i]) && /briefing|news|digest|edition/i.test(body[i])) {
      title = plain(body[i]);
      body = body.slice(i + 1);
    }
  }
  const date = findDate(name) || findDate(title) || findDate(lines.slice(0, 5).join(' '));
  if (!date) return null;
  if (!title) title = `World briefing, ${formatDate(date)}`;

  const chunks = levels.section ? splitAt(body, levels.section) : [{ heading: null, lines: body }];
  const introLines = chunks[0].heading === null ? chunks.shift().lines : [];
  const sections = [];
  const seen = new Map();
  trimOutro(chunks);
  for (const c of chunks) {
    const bare = plain(c.heading).replace(/^(?:part|section|segment)\s*\d+\s*[:.\-–—]\s*/i, '');
    if (OPENING.test(bare)) { introLines.push('', ...c.lines); continue; }
    if (CLOSING.test(bare)) continue; // sign-offs aren't articles
    const area = areaFor(c.heading) || { ...OTHER, name: plain(c.heading) || OTHER.name };
    if (!hasText(c.lines)) continue;
    const storyLevel = levels.section + 1;
    const parts = splitAt(c.lines, storyLevel);
    const lead = parts[0].heading === null ? parts.shift().lines : [];
    const stories = [];
    if (parts.length === 0) {
      stories.push({ title: bare || area.name, md: lead.join('\n').trim() });
    } else {
      for (const p of parts) {
        if (hasText(p.lines)) stories.push({ title: plain(p.heading), md: p.lines.join('\n').trim() });
      }
      if (hasText(lead)) {
        if (stories.length === 0) stories.push({ title: bare || area.name, md: lead.join('\n').trim() });
        else c.lead = lead.join('\n').trim();
      }
    }
    // Two sections of the same area on one day are merged.
    const key = area.slug === OTHER.slug ? `more-${slugify(area.name)}` : area.slug;
    let section = seen.get(key);
    if (!section) {
      section = { area, key, heading: bare, lead: '', stories: [] };
      seen.set(key, section);
      sections.push(section);
    }
    if (c.lead) section.lead = section.lead ? `${section.lead}\n\n${c.lead}` : c.lead;
    section.stories.push(...stories);
  }
  for (const s of sections) {
    const ids = new Set();
    for (const st of s.stories) {
      let id = slugify(st.title);
      for (let n = 2; ids.has(id); n++) id = `${slugify(st.title)}-${n}`;
      ids.add(id);
      st.id = id;
      st.words = wordCount(st.md);
      st.snippet = firstSentences(st.md);
    }
    s.words = wordCount(s.lead) + s.stories.reduce((a, st) => a + st.words, 0);
  }
  const order = (s) => { const i = AREAS.findIndex((a) => a.slug === s.area.slug); return i < 0 ? 99 : i; };
  sections.sort((a, b) => order(a) - order(b));
  const intro = introLines.join('\n').trim();
  return {
    date,
    title,
    source: name,
    intro: hasText(introLines) ? intro : '',
    introSnippet: hasText(introLines) ? firstSentences(intro, 50) : '',
    sections,
    words: wordCount(intro) + sections.reduce((a, s) => a + s.words, 0),
  };
}

export function formatDate(isoDate, { weekday = false } = {}) {
  const d = new Date(`${isoDate}T00:00:00Z`);
  return d.toLocaleDateString('en-GB', { timeZone: 'UTC', day: 'numeric', month: 'long', year: 'numeric', ...(weekday ? { weekday: 'long' } : {}) });
}

export function readingMinutes(words) {
  return Math.max(1, Math.round(words / 220));
}
