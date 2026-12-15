# Briefing website

A small website with the written version of every daily world briefing, split into articles by area, easy to read on a phone. It lives in the same private GitHub repository as the briefing podcast and is published by Vercel.

## How a briefing gets here

```
3:47 PM  The daily briefing saves "World briefing, YYYY-MM-DD.txt" in Drive (Briefing podcast/Scripts)
  ↓      the podcast's Apps Script bridge copies it into scripts/ in the private repo (within 5 minutes)
  ↓      the push starts two things at once:
         GitHub Actions makes the MP3 for Telegram
         Vercel rebuilds this site (about 30 seconds)
```

## What's on the site

- **Today:** the newest briefing, with "Where to focus" first and a card for each area.
- **A day's page:** the whole briefing on one page, with area buttons that stay at the top while you scroll.
- **An area of a day:** a short read, like just today's AI stories, with buttons to the next area.
- **Areas:** every story in one area across all days. The Albums page becomes a list of every album suggested.
- **Archive:** every day, by month.
- **Search:** searches every story in the browser, newest months first.
- Light and dark follow your phone's setting. It can be added to the home screen.
- Search engines are told not to list it (noindex headers and robots.txt).

## How it's built

- Plain Node.js (version 18 or newer), no packages, no framework. `site/build.mjs` reads `scripts/` and writes static HTML to `site/dist/`. There's nothing to update or patch later.
- Each `## heading` in a script is an area. Each `### heading` under it is one article. Scripts without `###` headings still work: each area becomes one article.
- Headings are matched to areas by their words, so "Part 2: Artificial intelligence" lands in AI.
- Everything from a script is HTML-escaped. Only http and https links are kept. A strict Content Security Policy is set in `vercel.json`.
- `vercel.json` tells Vercel to skip a rebuild when a push doesn't touch `scripts/`, `site/` or `vercel.json`.

## Files to add to the repository

```
vercel.json          (at the top level of the repository)
site/                (the whole folder)
```

## Try it on a computer

```
node site/build.mjs --scripts site/tests/fixtures/scripts
python3 -m http.server -d site/dist 8080      # then open http://localhost:8080
node --test site/tests/*.test.mjs             # 13 tests
```
