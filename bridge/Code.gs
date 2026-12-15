/**
 * Briefing podcast bridge (Google Apps Script, runs in your own Google account).
 *
 * Every 5 minutes it looks in the Drive folder "Briefing podcast/Scripts" for new
 * briefing scripts, copies each one into the scripts/ folder of your private GitHub
 * repository, and moves the Drive file into "Scripts/Sent". The push starts the
 * GitHub workflow that makes the MP3 and sends it to Telegram.
 *
 * Script properties you set yourself (Project Settings > Script properties):
 *   GITHUB_REPO   your-name/briefing-podcast
 *   GITHUB_TOKEN  a fine-grained token for that one repository, Contents: Read and write
 *   GITHUB_BRANCH optional, default main
 *
 * Run setup() once, then testGitHub() to check the token.
 */

var ROOT_NAME = 'Briefing podcast';
var SCRIPTS_NAME = 'Scripts';
var SENT_NAME = 'Sent';
var MIN_AGE_MS = 60 * 1000;          // leave a file alone for a minute after it is written
var WARN_AFTER_MS = 30 * 60 * 1000;  // email you if a script still hasn't gone after 30 minutes
var MIN_CHARS = 200;

function setup() {
  var props = PropertiesService.getScriptProperties();
  var folders = folders_();
  props.setProperty('SCRIPTS_FOLDER_ID', folders.scripts.getId());
  props.setProperty('SENT_FOLDER_ID', folders.sent.getId());
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'forward') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('forward').timeBased().everyMinutes(5).create();
  Logger.log('Ready. New scripts in "%s/%s" go to GitHub within 5 minutes.', ROOT_NAME, SCRIPTS_NAME);
  if (!props.getProperty('GITHUB_REPO') || !props.getProperty('GITHUB_TOKEN')) {
    Logger.log('Still to do: add the GITHUB_REPO and GITHUB_TOKEN script properties, then run testGitHub.');
  }
}

/** Checks that the token can see the repository and write to it. Prints nothing secret. */
function testGitHub() {
  var cfg = config_();
  var res = github_('get', '/repos/' + cfg.repo, null, cfg);
  if (res.code !== 200) throw new Error('GitHub answered ' + res.code + ' for ' + cfg.repo + ': ' + res.message);
  var r = res.body;
  Logger.log('Found %s (%s). Can write: %s.', r.full_name, r.private ? 'private' : 'PUBLIC', !!(r.permissions && r.permissions.push));
  if (!r.private) Logger.log('This repository is public, so your scripts would be public. Make it private in its Settings.');
}

/** Runs every 5 minutes. */
function forward() {
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(1000)) return;
  try {
    var cfg = config_();
    var scripts = DriveApp.getFolderById(cfg.scriptsFolderId);
    var sent = DriveApp.getFolderById(cfg.sentFolderId);
    var now = Date.now();
    var files = [];
    var it = scripts.getFiles();
    while (it.hasNext()) files.push(it.next());
    files.sort(function (a, b) { return a.getDateCreated() - b.getDateCreated(); });
    files.forEach(function (file) {
      if (now - file.getLastUpdated().getTime() < MIN_AGE_MS) return;
      var text = readText_(file);
      if (text === null) return;  // not a text file or Google Doc; leave it alone
      if (text.length < MIN_CHARS) return;
      var path = folderFor_(file.getName()) + '/' + repoName_(file.getName()) + '.txt';
      try {
        putFile_(path, text, 'Add ' + path, cfg);
        file.moveTo(sent);
        Logger.log('Sent %s to GitHub.', path);
      } catch (e) {
        Logger.log('Could not send %s: %s', path, e.message);
        warnOnce_(file, now, e.message);
      }
    });
  } finally {
    lock.releaseLock();
  }
}

// ---------------------------------------------------------------------------

function readText_(file) {
  var mime = file.getMimeType();
  if (mime === MimeType.GOOGLE_DOCS) return DocumentApp.openById(file.getId()).getBody().getText();
  if (/^text\//.test(mime) || /\.(txt|md|text)$/i.test(file.getName())) {
    return file.getBlob().getDataAsString('UTF-8');
  }
  return null;
}

/** A file name that is safe in a repository path: letters, digits, spaces, commas, dots and dashes. */
/** Shorts files ("Shorts, 2026-12-16") go to shorts/, everything else to scripts/. */
function folderFor_(name) {
  return /^\s*shorts\b/i.test(String(name)) ? 'shorts' : 'scripts';
}

function repoName_(name) {
  var base = String(name).replace(/\.(txt|md|text)$/i, '');
  base = base.replace(/[^A-Za-z0-9 ,.\-]+/g, '-').replace(/\s+/g, ' ').replace(/^[ .\-]+|[ .\-]+$/g, '');
  return base || ('briefing ' + Utilities.formatDate(new Date(), 'Asia/Kolkata', 'yyyy-MM-dd HHmm'));
}

function putFile_(path, text, message, cfg) {
  var url = '/repos/' + cfg.repo + '/contents/' + path.split('/').map(encodeURIComponent).join('/');
  var existing = github_('get', url + '?ref=' + encodeURIComponent(cfg.branch), null, cfg);
  var body = {
    message: message,
    content: Utilities.base64Encode(text, Utilities.Charset.UTF_8),
    branch: cfg.branch
  };
  if (existing.code === 200 && existing.body && existing.body.sha) body.sha = existing.body.sha;
  else if (existing.code !== 404) throw new Error('GitHub answered ' + existing.code + ': ' + existing.message);
  var res = github_('put', url, body, cfg);
  if (res.code !== 200 && res.code !== 201) throw new Error('GitHub answered ' + res.code + ': ' + res.message);
}

function github_(method, path, body, cfg) {
  var opts = {
    method: method,
    muteHttpExceptions: true,
    headers: {
      Authorization: 'Bearer ' + cfg.token,
      Accept: 'application/vnd.github+json',
      'X-GitHub-Api-Version': '2022-11-28'
    }
  };
  if (body) {
    opts.contentType = 'application/json';
    opts.payload = JSON.stringify(body);
  }
  var res = UrlFetchApp.fetch('https://api.github.com' + path, opts);
  var parsed = null;
  try { parsed = JSON.parse(res.getContentText()); } catch (e) {}
  return { code: res.getResponseCode(), body: parsed, message: (parsed && parsed.message) || '' };
}

function warnOnce_(file, now, why) {
  var props = PropertiesService.getScriptProperties();
  var key = 'WARNED_' + file.getId();
  if (props.getProperty(key) || now - file.getDateCreated().getTime() < WARN_AFTER_MS) return;
  props.setProperty(key, String(now));
  MailApp.sendEmail(Session.getEffectiveUser().getEmail(),
    'Briefing podcast: a script did not reach GitHub',
    'The script "' + file.getName() + '" has been in Drive for over 30 minutes and could not be sent to GitHub.\n\n' +
    'GitHub said: ' + why + '\n\nIf the token has expired, make a new one and update the GITHUB_TOKEN script property.');
}

function config_() {
  var p = PropertiesService.getScriptProperties();
  var cfg = {
    repo: (p.getProperty('GITHUB_REPO') || '').trim().replace(/^https:\/\/github\.com\//, '').replace(/\/+$/, ''),
    token: (p.getProperty('GITHUB_TOKEN') || '').trim(),
    branch: (p.getProperty('GITHUB_BRANCH') || 'main').trim(),
    scriptsFolderId: p.getProperty('SCRIPTS_FOLDER_ID'),
    sentFolderId: p.getProperty('SENT_FOLDER_ID')
  };
  if (!/^[\w.-]+\/[\w.-]+$/.test(cfg.repo)) throw new Error('Set the GITHUB_REPO script property, like your-name/briefing-podcast.');
  if (!cfg.token) throw new Error('Set the GITHUB_TOKEN script property.');
  if (!cfg.scriptsFolderId || !cfg.sentFolderId) throw new Error('Run setup first.');
  return cfg;
}

function folders_() {
  var root = childFolder_(DriveApp.getRootFolder(), ROOT_NAME);
  var scripts = childFolder_(root, SCRIPTS_NAME);
  return { root: root, scripts: scripts, sent: childFolder_(scripts, SENT_NAME) };
}

function childFolder_(parent, name) {
  var it = parent.getFoldersByName(name);
  return it.hasNext() ? it.next() : parent.createFolder(name);
}
