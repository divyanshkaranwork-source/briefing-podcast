// HTML pages. Every value from a script goes through escapeHtml() or the Markdown renderer.
import { escapeHtml as e, render, plain } from './markdown.mjs';
import { AREAS, formatDate, readingMinutes } from './parse.mjs';

export const SITE_NAME = 'World briefing';

export const url = {
  home: () => '/',
  day: (date) => `/${date}/`,
  section: (date, key) => `/${date}/${key}/`,
  story: (date, key, id) => `/${date}/${key}/#${id}`,
  area: (key) => `/areas/${key}/`,
  areas: () => '/areas/',
  archive: () => '/archive/',
  search: () => '/search/',
};

const mins = (w) => `${readingMinutes(w)} min read`;

function layout({ title, body, crumbs = [], active = '' }) {
  const nav = [
    ['Today', url.home(), 'home'],
    ['Areas', url.areas(), 'areas'],
    ['Archive', url.archive(), 'archive'],
    ['Search', url.search(), 'search'],
  ].map(([label, href, key]) => `<a href="${href}"${key === active ? ' aria-current="page"' : ''}>${label}</a>`).join('');
  const trail = crumbs.length
    ? `<nav class="crumbs" aria-label="Breadcrumb">${crumbs.map(([label, href]) => (href ? `<a href="${href}">${e(label)}</a>` : `<span>${e(label)}</span>`)).join('<span aria-hidden="true">›</span>')}</nav>`
    : '';
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="robots" content="noindex, nofollow">
<meta name="referrer" content="no-referrer">
<meta name="theme-color" content="#f7f5f0" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#141517" media="(prefers-color-scheme: dark)">
<title>${e(title)}</title>
<link rel="stylesheet" href="/assets/style.css">
<link rel="icon" href="/assets/icon.svg" type="image/svg+xml">
<link rel="manifest" href="/manifest.webmanifest">
</head>
<body>
<a class="skip" href="#main">Skip to the briefing</a>
<header class="top"><a class="brand" href="/">${SITE_NAME}</a><nav class="nav" aria-label="Site">${nav}</nav></header>
<main id="main">
${trail}
${body}
</main>
<footer class="foot"><p>Written each afternoon from the day's news. Sources are named in the text.</p></footer>
</body>
</html>
`;
}

function areaChips(b, current = '') {
  return `<nav class="chips" aria-label="Areas">${b.sections.map((s) => `<a href="${url.section(b.date, s.key)}"${s.key === current ? ' aria-current="page"' : ''}>${e(s.area.short || s.area.name)}</a>`).join('')}</nav>`;
}

function dayNav(b, prev, next, suffix = (d) => url.day(d)) {
  const p = prev ? `<a class="prev" href="${suffix(prev.date)}">← ${e(formatDate(prev.date))}</a>` : '<span></span>';
  const n = next ? `<a class="next" href="${suffix(next.date)}">${e(formatDate(next.date))} →</a>` : '<span></span>';
  return `<nav class="pager" aria-label="Other days">${p}${n}</nav>`;
}

function storyList(b, s, { snippets = true } = {}) {
  return `<ol class="stories">${s.stories.map((st) => `<li><a href="${url.story(b.date, s.key, st.id)}">${e(st.title)}</a>${snippets && st.snippet ? `<p>${e(st.snippet)}</p>` : ''}</li>`).join('')}</ol>`;
}

function sectionCard(b, s) {
  return `<section class="card area-${e(s.area.slug)}">
<h3><a href="${url.section(b.date, s.key)}">${e(s.area.name)}</a> <small>${mins(s.words)}</small></h3>
${storyList(b, s, { snippets: false })}
</section>`;
}

/** The newest briefing, as the front page. */
export function homePage(briefings) {
  if (!briefings.length) {
    return layout({ title: SITE_NAME, active: 'home', body: '<h1>No briefings yet</h1><p>The first one appears here after the next afternoon run.</p>' });
  }
  const b = briefings[0];
  const focus = b.sections.find((s) => s.area.slug === 'focus');
  const rest = b.sections.filter((s) => s !== focus);
  const recent = briefings.slice(1, 8);
  const body = `<p class="kicker">${e(formatDate(b.date, { weekday: true }))} · ${mins(b.words)}</p>
<h1>${e(b.title)}</h1>
${b.introSnippet ? `<p class="lede">${e(b.introSnippet)}</p>` : ''}
<p><a class="button" href="${url.day(b.date)}">Read the whole briefing</a></p>
${focus ? `<section class="focus"><h2><a href="${url.section(b.date, focus.key)}">${e(focus.area.name)}</a></h2>${storyList(b, focus)}</section>` : ''}
<h2>By area</h2>
<div class="grid">${rest.map((s) => sectionCard(b, s)).join('\n')}</div>
${recent.length ? `<h2>Earlier briefings</h2><ul class="days">${recent.map((r) => `<li><a href="${url.day(r.date)}">${e(formatDate(r.date, { weekday: true }))}</a> <small>${mins(r.words)}</small></li>`).join('')}</ul><p><a href="${url.archive()}">All briefings</a></p>` : ''}`;
  return layout({ title: SITE_NAME, active: 'home', body });
}

function sectionBody(b, s, headingLevel) {
  const h = `h${headingLevel}`;
  const parts = [];
  if (s.lead) parts.push(render(s.lead, { baseLevel: headingLevel + 1 }).html);
  const single = s.stories.length === 1 && s.stories[0].title === s.heading;
  for (const st of s.stories) {
    const inner = render(st.md, { baseLevel: headingLevel + 1, idPrefix: `${st.id}-` }).html;
    parts.push(single
      ? `<div id="${e(st.id)}">${inner}</div>`
      : `<article class="story" id="${e(st.id)}"><${h}><a class="anchor" href="#${e(st.id)}">${e(st.title)}</a></${h}>${inner}</article>`);
  }
  return parts.join('\n');
}

/** A whole day on one page. */
export function dayPage(b, prev, next) {
  const toc = `<details class="toc" open><summary>In this briefing</summary><ol>${b.sections.map((s) => `<li><a href="#${e(s.key)}">${e(s.area.name)}</a> <small>${mins(s.words)}</small></li>`).join('')}</ol></details>`;
  const body = `<p class="kicker">${e(formatDate(b.date, { weekday: true }))} · ${mins(b.words)}</p>
<h1>${e(b.title)}</h1>
${areaChips(b)}
${toc}
${b.intro ? `<div class="intro">${render(b.intro, { baseLevel: 3 }).html}</div>` : ''}
${b.sections.map((s) => `<section class="area area-${e(s.area.slug)}" id="${e(s.key)}"><h2><a href="${url.section(b.date, s.key)}">${e(s.area.name)}</a></h2>${sectionBody(b, s, 3)}</section>`).join('\n')}
${dayNav(b, prev, next)}`;
  return layout({ title: `${b.title} · ${SITE_NAME}`, crumbs: [['Archive', url.archive()], [formatDate(b.date), null]], body });
}

/** One area of one day, for a short read. */
export function sectionPage(b, s, prevDay, nextDay) {
  const i = b.sections.indexOf(s);
  const before = b.sections[i - 1];
  const after = b.sections[i + 1];
  const body = `<p class="kicker">${e(formatDate(b.date, { weekday: true }))} · ${mins(s.words)}</p>
<h1>${e(s.area.name)}</h1>
${areaChips(b, s.key)}
${s.stories.length > 1 ? `<details class="toc"><summary>${s.stories.length} stories</summary><ol>${s.stories.map((st) => `<li><a href="#${e(st.id)}">${e(st.title)}</a></li>`).join('')}</ol></details>` : ''}
${sectionBody(b, s, 2)}
<nav class="pager" aria-label="Other areas">${before ? `<a class="prev" href="${url.section(b.date, before.key)}">← ${e(before.area.short)}</a>` : `<a class="prev" href="${url.day(b.date)}">← Whole briefing</a>`}${after ? `<a class="next" href="${url.section(b.date, after.key)}">${e(after.area.short)} →</a>` : `<a class="next" href="${url.day(b.date)}">Whole briefing →</a>`}</nav>
<p class="more"><a href="${url.area(s.key)}">Every ${e(s.area.name)} story</a>${prevDay || nextDay ? ` · ${[prevDay && `<a href="${url.section(prevDay.date, s.key)}">${e(formatDate(prevDay.date))}</a>`, nextDay && `<a href="${url.section(nextDay.date, s.key)}">${e(formatDate(nextDay.date))}</a>`].filter(Boolean).join(' · ')}` : ''}</p>`;
  return layout({ title: `${s.area.name}, ${formatDate(b.date)} · ${SITE_NAME}`, crumbs: [['Archive', url.archive()], [formatDate(b.date), url.day(b.date)], [s.area.short, null]], body });
}

/** Every area that has stories, with counts. */
export function areasPage(index) {
  const body = `<h1>Areas</h1><ul class="area-list">${index.map((a) => `<li><a href="${url.area(a.key)}">${e(a.name)}</a> <small>${a.count} ${a.count === 1 ? 'story' : 'stories'}</small></li>`).join('')}</ul>`;
  return layout({ title: `Areas · ${SITE_NAME}`, active: 'areas', body });
}

/** All stories in one area, newest first, grouped by day. */
export function areaPage(a) {
  const body = `<h1>${e(a.name)}</h1><p class="kicker">${a.count} ${a.count === 1 ? 'story' : 'stories'} from ${a.days.length} ${a.days.length === 1 ? 'day' : 'days'}</p>
${a.days.map(({ b, s }) => `<section class="day"><h2><a href="${url.section(b.date, s.key)}">${e(formatDate(b.date, { weekday: true }))}</a></h2>${storyList(b, s)}</section>`).join('\n')}`;
  return layout({ title: `${a.name} · ${SITE_NAME}`, active: 'areas', crumbs: [['Areas', url.areas()], [a.name, null]], body });
}

export function archivePage(briefings) {
  const months = new Map();
  for (const b of briefings) {
    const key = b.date.slice(0, 7);
    if (!months.has(key)) months.set(key, []);
    months.get(key).push(b);
  }
  const monthName = (k) => new Date(`${k}-01T00:00:00Z`).toLocaleDateString('en-GB', { timeZone: 'UTC', month: 'long', year: 'numeric' });
  const body = `<h1>Archive</h1>${briefings.length ? '' : '<p>No briefings yet.</p>'}
${[...months].map(([k, list]) => `<section><h2>${e(monthName(k))}</h2><ul class="days">${list.map((b) => `<li><a href="${url.day(b.date)}">${e(formatDate(b.date, { weekday: true }))}</a> <small>${mins(b.words)}</small><p>${e(b.sections.filter((s) => s.area.slug !== 'focus').map((s) => s.stories[0]?.title).filter(Boolean).slice(0, 3).join(' · '))}</p></li>`).join('')}</ul></section>`).join('\n')}`;
  return layout({ title: `Archive · ${SITE_NAME}`, active: 'archive', body });
}

export function searchPage() {
  const body = `<h1>Search</h1>
<form class="search" role="search" action="/search/" method="get"><label for="q" class="visually-hidden">Search all briefings</label><input id="q" name="q" type="search" placeholder="Try: India, vaccine, Mars" autocomplete="off" enterkeyhint="search"><button type="submit">Search</button></form>
<p id="status" class="kicker" aria-live="polite"></p>
<ol id="results" class="stories"></ol>
<noscript><p>Search needs JavaScript. The <a href="/archive/">archive</a> and <a href="/areas/">areas</a> work without it.</p></noscript>
<script src="/assets/search.js" defer></script>`;
  return layout({ title: `Search · ${SITE_NAME}`, active: 'search', body });
}

export function notFoundPage() {
  return layout({ title: `Not found · ${SITE_NAME}`, body: '<h1>That page isn\'t here</h1><p><a href="/">Go to today\'s briefing</a> or the <a href="/archive/">archive</a>.</p>' });
}

const STOP = new Set('about after again also and are because been before being between both but can could did does doing down during each few for from further had has have having her here hers him his how into its itself just more most much not now off once only other our ours out over own same she should some such than that the their theirs them then there these they this those through too under until very was were what when where which while who whom why will with would you your yours said says year years week today'.split(' '));

/** Distinct search words of a text, lower case, without very common words. */
export function searchWords(text) {
  const words = new Set();
  for (const w of plain(text).toLowerCase().normalize('NFKD').replace(/[\u0300-\u036f]/g, '').split(/[^a-z0-9]+/)) {
    if ((w.length >= 3 || /^\d+$/.test(w) || w === 'ai' || w === 'uk' || w === 'us' || w === 'eu') && !STOP.has(w)) words.add(w);
  }
  return [...words].join(' ');
}

/** Search records, one per story, in shards by month: { 'YYYY-MM': [records] }. */
export function searchShards(briefings) {
  const shards = {};
  for (const b of briefings) {
    const month = b.date.slice(0, 7);
    for (const s of b.sections) {
      for (const st of s.stories) {
        (shards[month] ||= []).push({ d: b.date, a: s.area.short, t: st.title, u: url.story(b.date, s.key, st.id), s: st.snippet, w: searchWords(`${st.title} ${s.area.name} ${st.md.replace(/^\s*#+\s+/gm, '')}`) });
      }
    }
  }
  return shards;
}

export { AREAS };
