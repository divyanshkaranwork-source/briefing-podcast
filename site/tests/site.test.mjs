import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, readFileSync, existsSync, writeFileSync, mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { render, inline, escapeHtml, slugify } from '../lib/markdown.mjs';
import { parseBriefing, findDate, areaFor } from '../lib/parse.mjs';
import { build } from '../build.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const FIX = join(HERE, 'fixtures', 'scripts');
const quiet = { log() {}, warn() {} };
const read = (name) => readFileSync(join(FIX, name), 'utf8');

test('finds dates in the usual shapes', () => {
  assert.equal(findDate('World briefing, 2026-12-16.txt'), '2026-12-16');
  assert.equal(findDate('World briefing, 16 December 2026'), '2026-12-16');
  assert.equal(findDate('World briefing, 5 Sept 2026'), '2026-09-05');
  assert.equal(findDate('World briefing, December 16, 2026'), '2026-12-16');
  assert.equal(findDate('World briefing, 1st Jan 2027'), '2027-01-01');
  assert.equal(findDate('2026-02-30'), null);
  assert.equal(findDate('no date here'), null);
});

test('maps headings to areas', () => {
  const cases = {
    'Geopolitics': 'geopolitics', 'Part 2: Artificial intelligence': 'ai', 'AI': 'ai',
    'Research and medical advances': 'research', 'Space': 'space', 'Space news': 'space',
    'World economy': 'economy', 'World economics and markets': 'economy',
    'Two albums to listen to today': 'albums', 'Special knowledge': 'knowledge',
    'Where to focus': 'focus', '3. Where to focus': 'focus',
  };
  for (const [h, slug] of Object.entries(cases)) assert.equal(areaFor(h)?.slug, slug, h);
  assert.equal(areaFor('Sport'), null);
  assert.equal(areaFor('Said the AIM'), null, 'AI only as a word');
});

test('splits a briefing into areas and stories', () => {
  const b = parseBriefing(read('World briefing, 2026-12-16.txt'), 'World briefing, 2026-12-16.txt');
  assert.equal(b.date, '2026-12-16');
  assert.equal(b.title, 'World briefing, 16 December 2026');
  assert.deepEqual(b.sections.map((s) => s.key), ['focus', 'geopolitics', 'ai', 'research', 'space', 'economy', 'albums', 'knowledge']);
  const geo = b.sections.find((s) => s.key === 'geopolitics');
  assert.deepEqual(geo.stories.map((s) => s.title), ['Ceasefire talks resume in Geneva', 'Elections in the Pacific']);
  assert.match(b.intro, /Good afternoon/);
  const last = b.sections.at(-1).stories.at(-1);
  assert.doesNotMatch(last.md, /See you tomorrow/, 'sign-off after --- is dropped');
});

test('reads an older script with Part headings and no story headings', () => {
  const b = parseBriefing(read('World briefing, 2026-12-15.txt'), 'World briefing, 2026-12-15.txt');
  assert.equal(b.title, 'World briefing, 15 Dec 2026');
  assert.doesNotMatch(b.intro, /World briefing/);
  assert.equal(b.sections.length, 7, 'the Closing section is not an article');
  const focus = b.sections.find((s) => s.key === 'focus');
  assert.equal(focus.stories[0].title, 'Where to focus');
});

test('merges two sections of the same area and keeps unknown sections', () => {
  const b = parseBriefing('# World briefing, 2026-12-17\n\n## AI\n\n### One\n\nText one.\n\n## Sport\n\nA match.\n\n## AI policy\n\n### One\n\nText two.\n', 'x.txt');
  const ai = b.sections.find((s) => s.key === 'ai');
  assert.deepEqual(ai.stories.map((s) => s.id), ['one', 'one-2']);
  const more = b.sections.find((s) => s.area.slug === 'more');
  assert.equal(more.area.name, 'Sport');
  assert.equal(more.key, 'more-sport');
});

test('returns null without a date', () => {
  assert.equal(parseBriefing('## Geopolitics\nText', 'notes.txt'), null);
});

test('escapes HTML and keeps only http links', () => {
  const html = render('Hello <script>alert(1)</script> [x](javascript:alert(1)) [ok](https://example.com/a?b=1&c=2) <img src=x onerror=alert(1)>').html;
  assert.doesNotMatch(html, /<script|<img|javascript:/i);
  assert.match(html, /&lt;script&gt;/);
  assert.match(html, /<a href="https:\/\/example.com\/a\?b=1&amp;c=2" rel="noopener noreferrer" target="_blank">ok<\/a>/);
  assert.equal(inline('"quoted" & \'single\''), '&quot;quoted&quot; &amp; &#39;single&#39;');
  assert.doesNotMatch(render('### Title" onmouseover="x').html, /" onmouseover/);
  assert.equal(escapeHtml('<a>'), '&lt;a&gt;');
});

test('renders inline Markdown and drops stage directions and speaker labels', () => {
  const html = render('[Intro music]\n\n**Host:** This is **bold**, *italic* and `code`. [MUSIC] More.\n\n- one\n- two\n\n1. first\n2. second\n\n> quoted').html;
  assert.doesNotMatch(html, /Intro music|MUSIC|Host:/);
  assert.match(html, /<strong>bold<\/strong>, <em>italic<\/em> and <code>code<\/code>/);
  assert.match(html, /<ul><li>one<\/li><li>two<\/li><\/ul>/);
  assert.match(html, /<ol><li>first<\/li><li>second<\/li><\/ol>/);
  assert.match(html, /<blockquote>/);
});

test('slugs are short and safe', () => {
  assert.equal(slugify("India's retail inflation eases!"), 'india-s-retail-inflation-eases');
  assert.equal(slugify('Café & crème'), 'cafe-and-creme');
  assert.equal(slugify('***'), 'section');
});

test('builds every page, area and search shard', () => {
  const out = mkdtempSync(join(tmpdir(), 'site-'));
  const warnings = [];
  const r = build({ scripts: FIX, out, log: { log() {}, warn: (m) => warnings.push(m) } });
  assert.equal(r.briefings.length, 2);
  assert.ok(warnings.some((w) => /notes without a date/.test(w)));
  for (const p of ['index.html', '2026-12-16/index.html', '2026-12-16/geopolitics/index.html', '2026-12-15/albums/index.html',
    'areas/index.html', 'areas/albums/index.html', 'archive/index.html', 'search/index.html', 'search/index.json',
    'search/2026-12.json', '404.html', 'robots.txt', 'assets/style.css', 'assets/search.js', 'manifest.webmanifest']) {
    assert.ok(existsSync(join(out, p)), p);
  }
  const home = readFileSync(join(out, 'index.html'), 'utf8');
  assert.match(home, /World briefing, 16 December 2026/, 'newest briefing first');
  assert.match(home, /noindex/);
  const albums = readFileSync(join(out, 'areas/albums/index.html'), 'utf8');
  assert.match(albums, /Kind of Blue/);
  assert.match(albums, /Joni Mitchell/);
  const shard = JSON.parse(readFileSync(join(out, 'search/2026-12.json'), 'utf8'));
  const hit = shard.find((x) => x.t === 'Malaria vaccine trial shows strong protection');
  assert.equal(hit.u, '/2026-12-16/research/#malaria-vaccine-trial-shows-strong-protection');
  assert.match(hit.w, /\blancet\b/);
  assert.deepEqual(JSON.parse(readFileSync(join(out, 'search/index.json'), 'utf8')), { months: ['2026-12'] });
});

test('every internal link points at a page that exists', () => {
  const out = mkdtempSync(join(tmpdir(), 'site-'));
  build({ scripts: FIX, out, log: quiet });
  const pages = [];
  const walk = (dir) => {
    for (const ent of readdirSyncSafe(dir)) {
      const p = join(dir, ent.name);
      if (ent.isDirectory()) walk(p); else if (p.endsWith('.html')) pages.push(p);
    }
  };
  walk(out);
  let checked = 0;
  for (const page of pages) {
    const html = readFileSync(page, 'utf8');
    for (const [, href] of html.matchAll(/href="(\/[^"#?]*)(?:#[^"]*)?"/g)) {
      const target = href.endsWith('/') ? join(out, href, 'index.html') : join(out, href);
      assert.ok(existsSync(target), `${page} links to ${href}`);
      checked++;
    }
  }
  assert.ok(checked > 100);
});

test('an empty or missing scripts folder still builds', () => {
  const out = mkdtempSync(join(tmpdir(), 'site-'));
  const r = build({ scripts: join(out, 'nope'), out: join(out, 'dist'), log: quiet });
  assert.equal(r.briefings.length, 0);
  assert.match(readFileSync(join(out, 'dist', 'index.html'), 'utf8'), /No briefings yet/);
});

test('a full-length script builds quickly', () => {
  const dir = mkdtempSync(join(tmpdir(), 'scripts-'));
  const para = 'Officials said on 15 December 2026 that talks would resume, according to Reuters. Analysts expect a small effect on markets in India and beyond. '.repeat(4);
  const areas = ['Where to focus', 'Geopolitics', 'AI', 'Research and medical advances', 'Space', 'World economy', 'Two albums to listen to today', 'Special knowledge'];
  for (let day = 1; day <= 60; day++) {
    const date = new Date(Date.UTC(2026, 9, day)).toISOString().slice(0, 10);
    const body = areas.map((a) => `## ${a}\n\n` + Array.from({ length: 5 }, (_, i) => `### Story ${i + 1} about ${a}\n\n${para}\n\n${para}\n`).join('\n')).join('\n');
    writeFileSync(join(dir, `World briefing, ${date}.txt`), `# World briefing, ${date}\n\n${body}`);
  }
  const t0 = Date.now();
  const r = build({ scripts: dir, out: join(dir, 'dist'), log: quiet });
  const ms = Date.now() - t0;
  assert.equal(r.briefings.length, 60);
  assert.ok(ms < 20000, `took ${ms} ms`);
  const shards = JSON.parse(readFileSync(join(dir, 'dist', 'search', 'index.json'), 'utf8')).months;
  assert.deepEqual(shards, ['2026-11', '2026-10']);
});

import { readdirSync } from 'node:fs';
function readdirSyncSafe(dir) { return readdirSync(dir, { withFileTypes: true }); }
void mkdirSync;
