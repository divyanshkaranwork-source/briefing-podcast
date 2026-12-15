#!/usr/bin/env python3
"""Cloud steps for the briefing podcast, run by .github/workflows/podcast.yml.

  plan     pick the script that was just added and split it into parts
  speak    turn one part into an MP3 with Kokoro
  join     join the part MP3s into one episode
  send     send the episode to Telegram
  notify   send a short Telegram message (used when a run fails)
  chat-id  print the chats that have messaged the bot, to find your chat id
  video    turn the episode into an MP4 with a still picture, for YouTube
  youtube  upload that MP4 to your YouTube channel

Only `speak` needs Kokoro; the other steps use the standard library.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import briefing_podcast as bp  # noqa: E402

SCRIPT_EXTS = (".txt", ".md", ".text")
TELEGRAM_LIMIT = 49 * 1024 * 1024  # bots may send audio up to 50 MB
SAMPLE_RATE = 24000


# ---------------------------------------------------------------------------
# plan
# ---------------------------------------------------------------------------

def is_script(path: str) -> bool:
    p = Path(path)
    return (len(p.parts) >= 2 and p.parts[0] == "scripts" and p.suffix.lower() in SCRIPT_EXTS
            and not p.name.startswith("."))


def added_scripts(before: str, after: str, repo: Path = Path(".")) -> list[str]:
    """Scripts added between two commits, oldest name first."""
    if not before or set(before) == {"0"}:
        base = subprocess.run(["git", "hash-object", "-t", "tree", "/dev/null"], cwd=repo,
                              capture_output=True, text=True, check=True).stdout.strip()
    else:
        base = before
    out = subprocess.run(["git", "-c", "core.quotepath=off", "diff", "--name-only", "--diff-filter=A",
                          "-z", base, after, "--", "scripts"],
                         cwd=repo, capture_output=True, text=True, check=True).stdout
    return sorted(p for p in out.split("\0") if p and is_script(p))


def newest_script(repo: Path = Path(".")) -> str | None:
    files = [str(p.relative_to(repo)) for p in (repo / "scripts").glob("*") if p.is_file()]
    files = [f for f in files if is_script(f)]
    return sorted(files)[-1] if files else None


def split_parts(paras: list[str], parts: int) -> list[list[str]]:
    """Split paragraphs into at most `parts` runs in order, with about the same length each."""
    parts = max(1, min(parts, len(paras)))
    total = sum(len(p) for p in paras)
    groups: list[list[str]] = [[]]
    done = 0
    for i, p in enumerate(paras):
        left_paras = len(paras) - i
        left_groups = parts - len(groups)
        target = total * len(groups) / parts
        if groups[-1] and left_groups > 0 and (done + len(p) / 2 > target or left_paras <= left_groups):
            groups.append([])
        groups[-1].append(p)
        done += len(p)
    return groups


def title_for(script: str) -> str:
    return re.sub(r"\.(txt|md|text)$", "", Path(script).name, flags=re.I)


def cmd_plan(a) -> int:
    script = (os.environ.get("SCRIPT") or "").strip()
    if script:
        if not is_script(script) or not Path(script).is_file():
            print(f"No script at {script!r}. Give a path under scripts/.", file=sys.stderr)
            return 1
    elif os.environ.get("AFTER"):
        found = added_scripts(os.environ.get("BEFORE", ""), os.environ["AFTER"])
        script = found[-1] if found else ""
        if len(found) > 1:
            print(f"{len(found)} scripts were added; making only the newest, {script}.", file=sys.stderr)
    else:
        script = newest_script() or ""
    if not script:
        print("No new script, so nothing to do.", file=sys.stderr)
        print("script=")
        print("parts=[]")
        return 0
    text = bp.clean_script(Path(script).read_text(encoding="utf-8", errors="replace"))
    if len(text) < 200:
        print(f"{script} is too short to be a briefing ({len(text)} characters).", file=sys.stderr)
        return 1
    if len(text) > a.max_chars:
        print(f"{script} has {len(text)} characters, over the {a.max_chars} limit.", file=sys.stderr)
        return 1
    n = len(split_parts(bp.paragraphs(text), a.parts))
    print(f"script={script}")
    print(f"title={title_for(script)}")
    print(f"parts={json.dumps(list(range(n)))}")
    print(f"count={n}")
    print(f"{script}: {len(text)} characters in {n} parts.", file=sys.stderr)
    return 0


# ---------------------------------------------------------------------------
# speak
# ---------------------------------------------------------------------------

def cmd_speak(a, synth=None) -> int:
    text = bp.clean_script(Path(a.script).read_text(encoding="utf-8", errors="replace"))
    groups = split_parts(bp.paragraphs(text), a.parts)
    if a.part >= len(groups):
        print(f"Part {a.part} is empty; the script only fills {len(groups)} parts.", file=sys.stderr)
        return 1
    mine = groups[a.part]
    cfg = bp.Config(scripts_dir=Path("."), episodes_dir=Path("."), voice=a.voice or "am_michael",
                    speed=float(a.speed or 1.0), bitrate_kbps=a.bitrate,
                    model_dir=Path(os.environ.get("KOKORO_MODEL_DIR", bp.CACHE_DIR / "models")))
    if synth is None:
        print(f"CPUs: {bp.usable_cpus()}", file=sys.stderr)
        synth = bp.KokoroSynth(cfg)
    start = time.time()

    def pieces():
        for i, para in enumerate(mine, 1):
            yield synth.speak(para)
            if i % 10 == 0:
                print(f"  {i}/{len(mine)} paragraphs, {time.time() - start:.0f}s", file=sys.stderr)

    out = Path(a.out)
    # Every part after the first opens with the same pause that sits between paragraphs
    # (the encoder adds it before the first paragraph), so the joins land in silence.
    lead = [_silence(0.01, synth)] if a.part > 0 else []
    samples = bp._encode(_chain(lead, pieces()), out, lambda: synth.sample_rate, cfg.bitrate_kbps,
                         cfg.paragraph_pause)
    seconds = samples / synth.sample_rate
    out.with_suffix(".json").write_text(json.dumps({"part": a.part, "seconds": seconds}), encoding="utf-8")
    print(f"Part {a.part}: {len(mine)} paragraphs, {seconds / 60:.1f} min of audio in "
          f"{(time.time() - start) / 60:.1f} min.", file=sys.stderr)
    return 0


def _chain(*its):
    for it in its:
        yield from it


def _silence(seconds: float, synth):
    import numpy as np
    return np.zeros(int(seconds * synth.sample_rate), dtype=np.float32)


# ---------------------------------------------------------------------------
# join
# ---------------------------------------------------------------------------

_BITRATES = {  # kbps, by version index then bitrate index (Layer III)
    3: [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320],    # MPEG-1
    2: [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],        # MPEG-2
    0: [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],        # MPEG-2.5
}
_RATES = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}


def frame_len(b: bytes, i: int) -> int:
    """Length of the Layer III frame at b[i], or 0 if there isn't one."""
    if i + 4 > len(b) or b[i] != 0xFF or (b[i + 1] & 0xE0) != 0xE0:
        return 0
    ver, layer = (b[i + 1] >> 3) & 3, (b[i + 1] >> 1) & 3
    br_i, sr_i, pad = b[i + 2] >> 4, (b[i + 2] >> 2) & 3, (b[i + 2] >> 1) & 1
    if ver == 1 or layer != 1 or br_i in (0, 15) or sr_i == 3:
        return 0
    br, sr = _BITRATES[ver][br_i] * 1000, _RATES[ver][sr_i]
    return (144 if ver == 3 else 72) * br // sr + pad


def audio_frames(b: bytes) -> bytes:
    """The MP3 frames of a file: no ID3 tags and no Xing/Info header frame."""
    i = 0
    if b[:3] == b"ID3" and len(b) >= 10:
        i = 10 + ((b[6] & 0x7F) << 21 | (b[7] & 0x7F) << 14 | (b[8] & 0x7F) << 7 | (b[9] & 0x7F))
    end = len(b) - 128 if b[-128:-125] == b"TAG" else len(b)
    while i < end and not frame_len(b, i):
        i += 1
    n = frame_len(b, i)
    if n and (b"Xing" in b[i:i + n] or b"Info" in b[i:i + n] or b"VBRI" in b[i:i + n]):
        i += n
    return b[i:end]


def cmd_join(a) -> int:
    parts = sorted((Path(p) for p in a.parts), key=lambda p: int(re.findall(r"\d+", p.stem)[-1]))
    if not parts:
        print("No parts to join.", file=sys.stderr)
        return 1
    out = Path(a.out)
    with open(out, "wb") as f:
        for p in parts:
            f.write(audio_frames(p.read_bytes()))
    seconds = sum(json.loads(p.with_suffix(".json").read_text())["seconds"]
                  for p in parts if p.with_suffix(".json").exists())
    Path(str(out) + ".json").write_text(json.dumps({"seconds": seconds}), encoding="utf-8")
    print(f"Joined {len(parts)} parts into {out} ({out.stat().st_size / 1e6:.1f} MB, "
          f"{seconds / 60:.1f} min).", file=sys.stderr)
    return 0


# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------

def _telegram(method: str, fields: dict, files: dict | None = None, tries: int = 3) -> dict:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("The TELEGRAM_BOT_TOKEN secret isn't set in this repository.")
    base = os.environ.get("TELEGRAM_API", "https://api.telegram.org").rstrip("/")
    url = f"{base}/bot{token}/{method}"
    boundary = uuid.uuid4().hex
    body = bytearray()
    for k, v in fields.items():
        if v is None:
            continue
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n").encode()
    for k, (name, data) in (files or {}).items():
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        safe = name.replace('"', "'").replace("\r", " ").replace("\n", " ")
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"; filename=\"{safe}\"\r\n"
                 f"Content-Type: {ctype}\r\n\r\n").encode()
        body += data + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    last = ""
    for attempt in range(1, tries + 1):
        req = urllib.request.Request(url, data=bytes(body), method="POST",
                                     headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            info = _safe_json(e.read())
            last = f"HTTP {e.code}: {info.get('description', '')}"
            if e.code in (400, 401, 403, 404):  # a wrong token or chat id won't fix itself
                break
            wait = int(info.get("parameters", {}).get("retry_after", 5 * attempt))
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = str(getattr(e, "reason", e))
            wait = 5 * attempt
        if attempt < tries:
            time.sleep(min(wait, 60))
    raise RuntimeError(f"Telegram {method} failed: {last}")


def _safe_json(b: bytes) -> dict:
    try:
        return json.loads(b.decode())
    except Exception:
        return {}


def _chat_id() -> str:
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not chat:
        raise SystemExit("The TELEGRAM_CHAT_ID secret isn't set. Run the 'Find my Telegram chat' workflow.")
    return chat


def cmd_send(a) -> int:
    audio = Path(a.audio)
    size = audio.stat().st_size
    if size > TELEGRAM_LIMIT:
        print(f"{audio.name} is {size / 1e6:.0f} MB, over Telegram's 50 MB limit for bots. "
              "Lower the bitrate.", file=sys.stderr)
        return 1
    meta = Path(str(audio) + ".json")
    seconds = json.loads(meta.read_text())["seconds"] if meta.exists() else 0
    title = a.title or audio.stem
    caption = f"{title} · {round(seconds / 60)} min" if seconds else title
    res = _telegram("sendAudio", {
        "chat_id": _chat_id(), "title": title, "performer": "Claude", "caption": caption,
        "duration": int(seconds) if seconds else None,
    }, files={"audio": (f"{title}.mp3", audio.read_bytes())})
    if not res.get("ok"):
        print(f"Telegram said no: {res.get('description', res)}", file=sys.stderr)
        return 1
    print(f"Sent {title} to Telegram ({size / 1e6:.1f} MB).", file=sys.stderr)
    return 0


def cmd_notify(a) -> int:
    res = _telegram("sendMessage", {"chat_id": _chat_id(), "text": a.text, "disable_web_page_preview": "true"})
    return 0 if res.get("ok") else 1


def cmd_chat_id(a) -> int:
    res = _telegram("getUpdates", {"timeout": 0})
    chats = {}
    for u in res.get("result", []):
        msg = u.get("message") or u.get("edited_message") or u.get("channel_post") or {}
        c = msg.get("chat")
        if c:
            chats[c["id"]] = c.get("title") or " ".join(x for x in (c.get("first_name"), c.get("last_name")) if x)
    if not chats:
        print("No messages yet. Open your bot in Telegram, press Start or send it 'hi', then run this again "
              "within a day.")
        return 1
    for cid, name in chats.items():
        print(f"Chat id {cid}: {name}")
    print("Save the number as the TELEGRAM_CHAT_ID secret.")
    return 0


# ---------------------------------------------------------------------------
# YouTube
# ---------------------------------------------------------------------------

FONT_DIRS = ["/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu", "/Library/Fonts"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def nice_title(title: str) -> str:
    """'World briefing, 2026-12-15' becomes 'World briefing, 15 Dec 2026'."""
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", title)
    if not m:
        return title
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not 1 <= mo <= 12:
        return title
    return title[:m.start()] + f"{d} {MONTHS[mo - 1]} {y}" + title[m.end():]


def _font(bold: bool) -> str | None:
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    for d in FONT_DIRS:
        if (Path(d) / name).exists():
            return str(Path(d) / name)
    return None


def cmd_video(a) -> int:
    audio, out = Path(a.audio), Path(a.out)
    title = nice_title(a.title or audio.stem)
    cover = Path(a.cover) if a.cover else None
    if cover and cover.exists():
        picture = ["-loop", "1", "-framerate", "1", "-i", str(cover)]
        vf = "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2,format=yuv420p"
    else:
        picture = ["-f", "lavfi", "-i", "color=c=0x101827:s=1280x720:r=1"]
        bold, regular = _font(True), _font(False)
        parts = []
        if bold:
            # Text goes through files, so no title can break the filter's quoting.
            head, _, date = title.partition(", ")
            texts = Path(tempfile.mkdtemp(prefix="cover"))  # a plain path, safe inside a filter
            lines = [(head, bold, "white", 72, "(h/2)-90"), (date, regular or bold, "0xCBD5E1", 48, "(h/2)+10"),
                     ("Read by an AI voice", regular or bold, "0x94A3B8", 30, "h-90")]
            for i, (text, font, color, size, y) in enumerate(lines):
                if not text:
                    continue
                tf = texts / f"{i}.txt"
                tf.write_text(text, encoding="utf-8")
                parts.append(f"drawtext=fontfile={font}:textfile={tf}:fontcolor={color}:fontsize={size}"
                             f":x=(w-text_w)/2:y={y}")
        vf = ",".join(parts + ["format=yuv420p"])
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *picture, "-i", str(audio),
           "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-r", "1",
           "-c:a", "aac", "-b:a", "96k", "-shortest", "-movflags", "+faststart", str(out)]
    start = time.time()
    subprocess.run(cmd, check=True)
    print(f"Made {out.name} ({out.stat().st_size / 1e6:.1f} MB) in {time.time() - start:.0f}s.", file=sys.stderr)
    return 0


def _post_form(url: str, data: dict) -> dict:
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        info = _safe_json(e.read())
        if info.get("error") == "invalid_grant":
            raise SystemExit("Google turned down the YouTube sign-in (invalid_grant). The link has expired or was "
                             "removed. Make a new refresh token and update the YOUTUBE_REFRESH_TOKEN secret.")
        raise SystemExit(f"Google's sign-in answered HTTP {e.code}: {info.get('error_description') or info.get('error', '')}")


def youtube_access_token() -> str:
    cid = os.environ.get("YOUTUBE_CLIENT_ID", "").strip()
    secret = os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip()
    refresh = os.environ.get("YOUTUBE_REFRESH_TOKEN", "").strip()
    missing = [n for n, v in (("YOUTUBE_CLIENT_ID", cid), ("YOUTUBE_CLIENT_SECRET", secret),
                              ("YOUTUBE_REFRESH_TOKEN", refresh)) if not v]
    if missing:
        raise SystemExit("These secrets aren't set: " + ", ".join(missing))
    res = _post_form(os.environ.get("YOUTUBE_TOKEN_URL", "https://oauth2.googleapis.com/token"),
                     {"client_id": cid, "client_secret": secret, "refresh_token": refresh,
                      "grant_type": "refresh_token"})
    if not res.get("access_token"):
        raise SystemExit("Google's sign-in gave no access token.")
    return res["access_token"]


def youtube_description(script: Path | None) -> str:
    """The briefing's opening paragraph, plus a line on how it was made. YouTube allows 5,000 bytes."""
    lines = []
    if script and script.exists():
        paras = bp.paragraphs(bp.clean_script(script.read_text(encoding="utf-8", errors="replace")))
        opening = next((p for p in paras if len(p) > 120), "")
        lines.append(opening)
    lines.append("Written with Claude and read by Kokoro, an open-source AI voice.")
    text = "\n\n".join(x for x in lines if x).replace("<", "").replace(">", "")
    while len(text.encode()) > 4900:
        text = text[: int(len(text) * 0.9)].rsplit(" ", 1)[0] + "..."
    return text


CHUNK = 8 * 1024 * 1024  # a multiple of 256 KB, as resumable uploads require


class YouTubeLimit(SystemExit):
    """YouTube's daily upload limit for the channel, or the project's daily quota, was reached."""


def youtube_upload(video: Path, meta: dict, token: str) -> dict:
    """Resumable upload of one MP4 with its snippet and status. Returns YouTube's video resource."""
    total = video.stat().st_size
    base = os.environ.get("YOUTUBE_UPLOAD_URL", "https://www.googleapis.com/upload/youtube/v3/videos")
    req = urllib.request.Request(f"{base}?uploadType=resumable&part=snippet,status",
                                 data=json.dumps(meta).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {token}",
                                          "Content-Type": "application/json; charset=UTF-8",
                                          "X-Upload-Content-Type": "video/mp4",
                                          "X-Upload-Content-Length": str(total)})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            session = r.headers["Location"]
    except urllib.error.HTTPError as e:
        info = _safe_json(e.read()).get("error", {})
        reasons = {x.get("reason") for x in info.get("errors", []) if isinstance(x, dict)}
        if reasons & {"uploadLimitExceeded", "quotaExceeded", "rateLimitExceeded"}:
            raise YouTubeLimit(f"YouTube's daily limit was reached ({', '.join(sorted(reasons))}).")
        raise SystemExit(f"YouTube refused the upload (HTTP {e.code}): {info.get('message', '')}")
    if not session:
        raise SystemExit("YouTube gave no upload address.")
    return _upload_chunks(session, video, total, token)


def cmd_youtube(a) -> int:
    if not os.environ.get("YOUTUBE_REFRESH_TOKEN", "").strip():
        print("YouTube isn't set up (no YOUTUBE_REFRESH_TOKEN secret), so this step does nothing.", file=sys.stderr)
        return 0
    video = Path(a.video)
    privacy = (os.environ.get("YOUTUBE_PRIVACY") or a.privacy or "unlisted").strip().lower()
    if privacy not in ("private", "unlisted", "public"):
        raise SystemExit(f"YOUTUBE_PRIVACY must be private, unlisted or public, not {privacy!r}.")
    title = nice_title(a.title or video.stem)[:100].replace("<", "").replace(">", "")
    meta = {
        "snippet": {"title": title, "description": youtube_description(Path(a.script) if a.script else None),
                    "categoryId": "25", "tags": ["world news", "daily briefing", "podcast"]},
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True},
    }
    result = youtube_upload(video, meta, youtube_access_token())
    vid = result.get("id")
    status = result.get("status", {}).get("privacyStatus", privacy)
    print(f"Uploaded {title} to YouTube as {status}: https://youtu.be/{vid}", file=sys.stderr)
    if a.link_file:
        Path(a.link_file).write_text(f"https://youtu.be/{vid}\n", encoding="utf-8")
    return 0


def _upload_chunks(session: str, video: Path, total: int, token: str) -> dict:
    start, errors = 0, 0
    with open(video, "rb") as f:
        while True:
            f.seek(start)
            data = f.read(CHUNK)
            end = start + len(data) - 1
            req = urllib.request.Request(session, data=data, method="PUT", headers={
                "Authorization": f"Bearer {token}", "Content-Type": "video/mp4",
                "Content-Range": f"bytes {start}-{end}/{total}"})
            try:
                with urllib.request.urlopen(req, timeout=300) as r:
                    return json.loads(r.read().decode())  # 200 or 201: done
            except urllib.error.HTTPError as e:
                if e.code == 308:  # more to send
                    rng = e.headers.get("Range")
                    start = int(rng.rsplit("-", 1)[1]) + 1 if rng else 0
                    errors = 0
                    continue
                if e.code in (500, 502, 503, 504) and errors < 5:
                    errors += 1
                    time.sleep(min(60, 2 ** errors))
                    start = _uploaded_so_far(session, total, token)
                    continue
                info = _safe_json(e.read()).get("error", {})
                raise SystemExit(f"YouTube stopped the upload (HTTP {e.code}): {info.get('message', '')}")
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                if errors >= 5:
                    raise
                errors += 1
                time.sleep(min(60, 2 ** errors))
                start = _uploaded_so_far(session, total, token)


def _uploaded_so_far(session: str, total: int, token: str) -> int:
    req = urllib.request.Request(session, data=b"", method="PUT", headers={
        "Authorization": f"Bearer {token}", "Content-Range": f"bytes */{total}"})
    try:
        with urllib.request.urlopen(req, timeout=60):
            return total
    except urllib.error.HTTPError as e:
        if e.code == 308:
            rng = e.headers.get("Range")
            return int(rng.rsplit("-", 1)[1]) + 1 if rng else 0
        raise


# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--parts", type=int, default=3)
    p.add_argument("--max-chars", type=int, default=120_000)
    p = sub.add_parser("speak")
    p.add_argument("--script", required=True)
    p.add_argument("--part", type=int, required=True)
    p.add_argument("--parts", type=int, required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--voice", default=os.environ.get("VOICE") or "am_michael")
    p.add_argument("--speed", default=os.environ.get("SPEED") or "1.0")
    p.add_argument("--bitrate", type=int, default=48)
    p = sub.add_parser("join")
    p.add_argument("--out", required=True)
    p.add_argument("parts", nargs="+")
    p = sub.add_parser("send")
    p.add_argument("--audio", required=True)
    p.add_argument("--title", default="")
    p = sub.add_parser("notify")
    p.add_argument("--text", required=True)
    sub.add_parser("chat-id")
    p = sub.add_parser("video")
    p.add_argument("--audio", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--title", default="")
    p.add_argument("--cover", default="assets/cover.png")
    p = sub.add_parser("youtube")
    p.add_argument("--video", required=True)
    p.add_argument("--title", default="")
    p.add_argument("--script", default="")
    p.add_argument("--privacy", default="unlisted")
    p.add_argument("--link-file", default="")
    a = ap.parse_args(argv)
    return {"plan": cmd_plan, "speak": cmd_speak, "join": cmd_join, "send": cmd_send,
            "notify": cmd_notify, "chat-id": cmd_chat_id, "video": cmd_video, "youtube": cmd_youtube}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
