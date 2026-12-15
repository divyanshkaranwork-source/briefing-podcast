#!/usr/bin/env node
// Builds the briefing website from the scripts folder into site/dist. No packages needed.
//   node site/build.mjs [--scripts scripts] [--out site/dist]
import { readdirSync, readFileSync, writeFileSync, mkdirSync, rmSync, copyFileSync, statSync } from 'node:fs';
import { join, dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseBriefing } from './lib/parse.mjs';
import { AREAS } from './lib/parse.mjs';
import * as pages from './lib/pages.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const SCRIPT_EXTS = /\.(txt|md|text)$/i;

export function loadBriefings(dir, log = console) {
  let names = [];
  try {
    names = readdirSync(dir).filter((n) => SCRIPT_EXTS.test(n) && !n.startsWith('.') && statSync(join(dir, n)).isFile());
  } catch (err) {
    if (err.code !== 'ENOENT') throw err;
    log.warn(`No ${dir} folder yet, so the site will say there are no briefings.`);
  }
  const byDate = new Map();
  for (const name of names.sort()) {
    const b = parseBriefing(readFileSync(join(dir, name), 'utf8'), name);
    if (!b) { log.warn(`Skipped ${name}: no date in its name or title.`); continue; }
    if (!b.sections.length && !b.intro) { log.warn(`Skipped ${name}: it has no text.`); continue; }
    if (byDate.has(b.date)) log.warn(`Two scripts for ${b.date}; using ${name}, the later name.`);
    byDate.set(b.date, b);
  }
  return [...byDate.values()].sort((a, b) => (a.date < b.date ? 1 : -1));
}

/** Area pages' data: every area with stories, in the site's area order, then the rest by name. */
export function areaIndex(briefings) {
  const map = new Map();
  for (const b of briefings) {
    for (const s of b.sections) {
      if (!map.has(s.key)) map.set(s.key, { key: s.key, name: s.area.slug === 'more' ? s.area.name : s.area.name, slug: s.area.slug, days: [], count: 0 });
      const a = map.get(s.key);
      a.days.push({ b, s });
      a.count += s.stories.length;
    }
  }
  const rank = (a) => { const i = AREAS.findIndex((x) => x.slug === a.slug); return i < 0 ? 99 : i; };
  return [...map.values()].sort((x, y) => rank(x) - rank(y) || x.name.localeCompare(y.name));
}

function write(out, path, content) {
  const file = join(out, path);
  mkdirSync(dirname(file), { recursive: true });
  writeFileSync(file, content);
}

export function build({ scripts, out, log = console } = {}) {
  const root = resolve(HERE, '..');
  scripts = resolve(scripts || process.env.BRIEFING_SCRIPTS || join(root, 'scripts'));
  out = resolve(out || join(HERE, 'dist'));
  const briefings = loadBriefings(scripts, log);
  rmSync(out, { recursive: true, force: true });
  mkdirSync(out, { recursive: true });

  write(out, 'index.html', pages.homePage(briefings));
  briefings.forEach((b, i) => {
    const newer = briefings[i - 1];
    const older = briefings[i + 1];
    write(out, `${b.date}/index.html`, pages.dayPage(b, older, newer));
    for (const s of b.sections) {
      const olderSame = briefings.slice(i + 1).find((x) => x.sections.some((y) => y.key === s.key));
      const newerSame = briefings.slice(0, i).reverse().find((x) => x.sections.some((y) => y.key === s.key));
      write(out, `${b.date}/${s.key}/index.html`, pages.sectionPage(b, s, olderSame, newerSame));
    }
  });
  const areas = areaIndex(briefings);
  write(out, 'areas/index.html', pages.areasPage(areas));
  for (const a of areas) write(out, `areas/${a.key}/index.html`, pages.areaPage(a));
  write(out, 'archive/index.html', pages.archivePage(briefings));
  write(out, 'search/index.html', pages.searchPage());
  const shards = pages.searchShards(briefings);
  const months = Object.keys(shards).sort().reverse();
  for (const m of months) write(out, `search/${m}.json`, JSON.stringify(shards[m]));
  write(out, 'search/index.json', JSON.stringify({ months }));
  write(out, '404.html', pages.notFoundPage());
  write(out, 'robots.txt', 'User-agent: *\nDisallow: /\n');
  write(out, 'manifest.webmanifest', JSON.stringify({
    name: 'World briefing', short_name: 'Briefing', start_url: '/', display: 'standalone',
    background_color: '#f7f5f0', theme_color: '#1f5fbf',
    icons: [{ src: '/assets/icon.svg', sizes: 'any', type: 'image/svg+xml' }],
  }, null, 2));
  mkdirSync(join(out, 'assets'), { recursive: true });
  for (const f of ['style.css', 'search.js', 'icon.svg']) copyFileSync(join(HERE, 'assets', f), join(out, 'assets', f));

  const stories = briefings.reduce((n, b) => n + b.sections.reduce((m, s) => m + s.stories.length, 0), 0);
  log.log(`Built ${briefings.length} ${briefings.length === 1 ? 'briefing' : 'briefings'}, ${stories} stories, ${areas.length} areas into ${out}`);
  return { briefings, areas, out };
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2);
  const opt = (k) => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : undefined; };
  build({ scripts: opt('--scripts'), out: opt('--out') });
}
