// Tests for bridge/Code.gs with fake Apps Script services. Run: node --test tests/
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const SRC = fs.readFileSync(path.join(__dirname, '..', 'bridge', 'Code.gs'), 'utf8');
const MIN = 60 * 1000;

class Iter { constructor(a) { this.a = a.slice(); } hasNext() { return this.a.length > 0; } next() { return this.a.shift(); } }

function env({ props = {}, github, now = Date.now() } = {}) {
  const registry = {};
  class Folder {
    constructor(name) { this.name = name; this.files = []; this.folders = []; this.id = 'fo_' + name + Object.keys(registry).length; registry[this.id] = this; }
    getId() { return this.id; }
    getFiles() { return new Iter(this.files); }
    getFoldersByName(n) { return new Iter(this.folders.filter((f) => f.name === n)); }
    createFolder(n) { const f = new Folder(n); this.folders.push(f); return f; }
  }
  class File {
    constructor(name, mime, text, ageMs) {
      this.name = name; this.mime = mime; this.text = text; this.id = 'fi_' + name;
      this.created = new Date(now - ageMs); this.updated = new Date(now - ageMs); this.parent = null;
    }
    getName() { return this.name; } getId() { return this.id; } getMimeType() { return this.mime; }
    getDateCreated() { return this.created; } getLastUpdated() { return this.updated; }
    getBlob() { return { getDataAsString: (cs) => { assert.strictEqual(cs, 'UTF-8'); return this.text; } }; }
    moveTo(folder) { this.parent.files = this.parent.files.filter((f) => f !== this); folder.files.push(this); this.parent = folder; }
  }
  const root = new Folder('root');
  const store = Object.assign({}, props);
  const triggers = [];
  const calls = [];
  const mails = [];
  const logs = [];
  const docs = {};
  const ctx = {
    Date: { now: () => now },
    Logger: { log: (...a) => logs.push(a.join(' ')) },
    MimeType: { GOOGLE_DOCS: 'application/vnd.google-apps.document' },
    PropertiesService: { getScriptProperties: () => ({ getProperty: (k) => (k in store ? store[k] : null), setProperty: (k, v) => { store[k] = v; } }) },
    DriveApp: { getRootFolder: () => root, getFolderById: (id) => registry[id] },
    DocumentApp: { openById: (id) => ({ getBody: () => ({ getText: () => docs[id] }) }) },
    LockService: { getScriptLock: () => ({ tryLock: () => true, releaseLock: () => {} }) },
    ScriptApp: {
      getProjectTriggers: () => triggers.slice(),
      deleteTrigger: (t) => triggers.splice(triggers.indexOf(t), 1),
      newTrigger: (fn) => ({ timeBased: () => ({ everyMinutes: (m) => ({ create: () => triggers.push({ fn, m, getHandlerFunction: () => fn }) }) }) }),
    },
    Utilities: {
      Charset: { UTF_8: 'UTF-8' },
      base64Encode: (s, cs) => { assert.strictEqual(cs, 'UTF-8'); return Buffer.from(s, 'utf8').toString('base64'); },
      formatDate: () => '2026-12-16 0800',
    },
    UrlFetchApp: {
      fetch: (url, opts) => {
        calls.push({ url, opts });
        const r = github(url, opts, calls.length);
        return { getResponseCode: () => r.code, getContentText: () => JSON.stringify(r.body || {}) };
      },
    },
    MailApp: { sendEmail: (...a) => mails.push(a) },
    Session: { getEffectiveUser: () => ({ getEmail: () => 'me@example.com' }) },
  };
  // Date objects for files still need the real constructor.
  ctx.Date = Object.assign(function (...a) { return new Date(...a); }, { now: () => now });
  vm.createContext(ctx);
  vm.runInContext(SRC, ctx, { filename: 'Code.gs' });
  const addFile = (name, mime, text, ageMs) => {
    const scripts = registry[store.SCRIPTS_FOLDER_ID];
    const f = new File(name, mime, text, ageMs); f.parent = scripts; scripts.files.push(f); return f;
  };
  return { ctx, store, triggers, calls, mails, logs, docs, root, registry, addFile, setNow: (t) => { now = t; } };
}

const okGitHub = (url, opts) => (opts.method === 'get' ? { code: 404, body: { message: 'Not Found' } } : { code: 201, body: { content: {} } });
const PROPS = { GITHUB_REPO: 'me/briefing-podcast', GITHUB_TOKEN: 'tok123' };
const LONG = 'Good morning. ' + 'The world moved again overnight, and here is what changed. '.repeat(10) + 'नमस्ते and café.';

test('setup makes the folders and one 5-minute trigger, and a second setup replaces it', () => {
  const e = env({ props: PROPS, github: okGitHub });
  e.ctx.setup(); e.ctx.setup();
  assert.strictEqual(e.triggers.length, 1);
  assert.deepStrictEqual([e.triggers[0].fn, e.triggers[0].m], ['forward', 5]);
  const root = e.root.folders.find((f) => f.name === 'Briefing podcast');
  const scripts = root.folders.find((f) => f.name === 'Scripts');
  assert.ok(scripts.folders.find((f) => f.name === 'Sent'));
  assert.strictEqual(root.folders.length, 1);
});

test('forward copies a text script to GitHub, UTF-8 intact, and moves it to Sent', () => {
  const e = env({ props: PROPS, github: okGitHub });
  e.ctx.setup();
  const f = e.addFile('World briefing, 2026-12-16.txt', 'text/plain', LONG, 5 * MIN);
  e.ctx.forward();
  const put = e.calls.find((c) => c.opts.method === 'put');
  assert.strictEqual(put.url, 'https://api.github.com/repos/me/briefing-podcast/contents/scripts/World%20briefing%2C%202026-12-16.txt');
  assert.strictEqual(put.opts.headers.Authorization, 'Bearer tok123');
  const body = JSON.parse(put.opts.payload);
  assert.strictEqual(Buffer.from(body.content, 'base64').toString('utf8'), LONG);
  assert.strictEqual(body.branch, 'main');
  assert.strictEqual(body.sha, undefined);
  assert.strictEqual(f.parent.name, 'Sent');
  e.calls.length = 0;
  e.ctx.forward();
  assert.strictEqual(e.calls.length, 0, 'a sent file is not sent again');
});

test('forward reads a Google Doc and updates a file that already exists', () => {
  const e = env({ props: PROPS, github: (url, opts) => (opts.method === 'get' ? { code: 200, body: { sha: 'abc' } } : { code: 200 }) });
  e.ctx.setup();
  const f = e.addFile('World briefing, 2026-12-17', 'application/vnd.google-apps.document', null, 5 * MIN);
  e.docs[f.id] = LONG;
  e.ctx.forward();
  const put = e.calls.find((c) => c.opts.method === 'put');
  assert.ok(put.url.endsWith('/scripts/World%20briefing%2C%202026-12-17.txt'));
  assert.strictEqual(JSON.parse(put.opts.payload).sha, 'abc');
  assert.strictEqual(f.parent.name, 'Sent');
});

test('forward leaves new, short and non-text files alone', () => {
  const e = env({ props: PROPS, github: okGitHub });
  e.ctx.setup();
  const fresh = e.addFile('fresh.txt', 'text/plain', LONG, 10 * 1000);
  const short = e.addFile('short.txt', 'text/plain', 'hi', 5 * MIN);
  const pic = e.addFile('photo.jpg', 'image/jpeg', 'xx', 5 * MIN);
  e.ctx.forward();
  assert.strictEqual(e.calls.length, 0);
  for (const f of [fresh, short, pic]) assert.strictEqual(f.parent.name, 'Scripts');
});

test('a GitHub error keeps the file and emails once after 30 minutes', () => {
  const e = env({ props: PROPS, github: () => ({ code: 401, body: { message: 'Bad credentials' } }) });
  e.ctx.setup();
  const f = e.addFile('World briefing, 2026-12-18.txt', 'text/plain', LONG, 5 * MIN);
  e.ctx.forward();
  assert.strictEqual(f.parent.name, 'Scripts');
  assert.strictEqual(e.mails.length, 0);
  e.setNow(Date.now() + 40 * MIN);
  e.ctx.forward(); e.ctx.forward();
  assert.strictEqual(e.mails.length, 1);
  assert.match(e.mails[0][2], /Bad credentials/);
  assert.doesNotMatch(e.mails[0][2], /tok123/);
});

test('file names are made safe for the repository', () => {
  const e = env({ props: PROPS, github: okGitHub });
  assert.strictEqual(e.ctx.repoName_('World briefing, 2026-12-16.txt'), 'World briefing, 2026-12-16');
  assert.strictEqual(e.ctx.repoName_('../../etc/passwd'), 'etc-passwd');
  assert.strictEqual(e.ctx.repoName_('a/b:c?.md'), 'a-b-c');
  assert.strictEqual(e.ctx.repoName_('///'), 'briefing 2026-12-16 0800');
});

test('testGitHub warns about a public repository and says nothing secret', () => {
  const e = env({ props: PROPS, github: () => ({ code: 200, body: { full_name: 'me/briefing-podcast', private: false, permissions: { push: true } } }) });
  e.ctx.setup();
  e.ctx.testGitHub();
  assert.ok(e.logs.some((l) => /public/i.test(l)));
  assert.ok(!e.logs.join('\n').includes('tok123'));
});

test('forward without a token says what to set', () => {
  const e = env({ props: { GITHUB_REPO: 'me/x' }, github: okGitHub });
  e.ctx.setup();
  assert.throws(() => e.ctx.forward(), /GITHUB_TOKEN/);
});

test('a shorts file goes to the shorts folder, not scripts', () => {
  const e = env({ props: PROPS, github: okGitHub });
  e.ctx.setup();
  const f = e.addFile('Shorts, 2026-12-16.txt', 'text/plain', LONG, 5 * MIN);
  e.ctx.forward();
  const put = e.calls.find((c) => c.opts.method === 'put');
  assert.strictEqual(put.url, 'https://api.github.com/repos/me/briefing-podcast/contents/shorts/Shorts%2C%202026-12-16.txt');
  assert.strictEqual(f.parent.name, 'Sent');
  assert.strictEqual(e.ctx.folderFor_('World briefing, 2026-12-16'), 'scripts');
  assert.strictEqual(e.ctx.folderFor_('Shortsighted notes'), 'scripts');
});
