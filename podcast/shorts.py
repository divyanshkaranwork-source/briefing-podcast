#!/usr/bin/env python3
"""YouTube Shorts from the daily briefing, run by .github/workflows/shorts.yml.

  plan    pick the shorts file that was just added and split its stories into batches
  render  make the vertical videos for one batch: Kokoro voice, captions, cards and music
  upload  upload the videos to YouTube in story order and send the links to Telegram
  sample  make one short from a shorts file on this computer, to look at

The shorts file is plain text that the daily briefing writes, one block per story:

    === 1
    Headline: Oil jumps as Red Sea shipping stalls
    Area: World economy
    Keywords: oil tanker at sea
    Points:
    - Brent up 6% in two days
    - Insurers pause Red Sea cover
    - Asia's refiners feel it first
    Script:
    Oil just had its biggest two-day jump since spring...

Headline and Script are needed; the rest is optional.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cloud  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FONTS = ROOT / "assets" / "fonts"
W, H, FPS = 1080, 1920, 30
SAMPLE_RATE = 24000
MAX_SECONDS = 170          # YouTube treats vertical videos up to 3 minutes as Shorts
LEAD_IN, TAIL = 0.45, 1.8  # seconds before the voice starts and after it ends
SHORTS_DIR = "shorts"

AREA_COLOURS = [  # (words in the area name, accent colour)
    (("geopolit", "politic", "war", "diplom", "conflict", "election"), (239, 68, 68)),
    (("ai", "artificial", "tech"), (168, 85, 247)),
    (("medic", "health", "research", "science"), (20, 184, 166)),
    (("space", "astro", "nasa"), (99, 102, 241)),
    (("econom", "market", "business", "money", "trade", "finance"), (245, 158, 11)),
    (("music", "album", "culture", "film", "art"), (236, 72, 153)),
    (("knowledge", "history", "idea", "explain"), (249, 115, 22)),
    (("climate", "environment", "energy"), (34, 197, 94)),
]
DEFAULT_COLOUR = (56, 189, 248)


# ---------------------------------------------------------------------------
# the shorts file
# ---------------------------------------------------------------------------

@dataclass
class Story:
    number: int
    headline: str
    script: str
    area: str = ""
    keywords: str = ""
    points: list[str] = field(default_factory=list)

    @property
    def colour(self) -> tuple[int, int, int]:
        name = self.area.lower()
        for words, colour in AREA_COLOURS:
            if any(re.search(rf"\b{w}", name) for w in words):
                return colour
        return DEFAULT_COLOUR


_FIELD = re.compile(r"^[\s*_#>]*(headline|title|area|category|keywords?|points?|script|narration)[*_]*\s*:[*_\s]*(.*)$",
                    re.I)


def parse_shorts(text: str) -> list[Story]:
    """Read the stories from a shorts file. Blocks start with a line of === (with or without a number)."""
    text = text.replace("\r\n", "\n").replace(" ", "\n")
    blocks = re.split(r"(?m)^\s*={3,}.*$", text)
    stories: list[Story] = []
    for block in blocks:
        fields: dict[str, list[str]] = {}
        current = None
        for line in block.split("\n"):
            m = _FIELD.match(line)
            if m:
                key = m.group(1).lower()
                key = {"title": "headline", "category": "area", "keyword": "keywords", "point": "points",
                       "narration": "script"}.get(key, key)
                current = key
                fields.setdefault(key, [])
                if m.group(2).strip():
                    fields[key].append(m.group(2).strip())
            elif current:
                fields[current].append(line)
        headline = _clean(" ".join(fields.get("headline", [])))
        script = _clean(" ".join(x.strip() for x in fields.get("script", [])))
        if not headline or len(script) < 40:
            continue
        points = [_clean(re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", p)) for p in fields.get("points", [])]
        points = [p for p in points if p][:4]
        stories.append(Story(len(stories) + 1, headline[:120], script,
                             _clean(" ".join(fields.get("area", [])))[:40],
                             _clean(" ".join(fields.get("keywords", [])))[:80], points))
    return stories


def _clean(s: str) -> str:
    s = re.sub(r"[*_#`>]+", "", s)  # stray Markdown
    return re.sub(r"\s+", " ", s).strip()


def date_from(name: str) -> str:
    m = re.search(r"(\d{4}-\d{2}-\d{2})", name)
    return m.group(1) if m else datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%Y-%m-%d")


def nice_date(iso: str) -> str:
    return cloud.nice_title(iso)


# ---------------------------------------------------------------------------
# plan
# ---------------------------------------------------------------------------

def is_shorts_file(path: str) -> bool:
    p = Path(path)
    return (len(p.parts) >= 2 and p.parts[0] == SHORTS_DIR and p.suffix.lower() in cloud.SCRIPT_EXTS
            and not p.name.startswith("."))


def added_files(before: str, after: str, repo: Path = Path(".")) -> list[str]:
    if not before or set(before) == {"0"}:
        base = subprocess.run(["git", "hash-object", "-t", "tree", "/dev/null"], cwd=repo,
                              capture_output=True, text=True, check=True).stdout.strip()
    else:
        base = before
    out = subprocess.run(["git", "-c", "core.quotepath=off", "diff", "--name-only", "--diff-filter=A", "-z",
                          base, after, "--", SHORTS_DIR], cwd=repo, capture_output=True, text=True,
                         check=True).stdout
    return sorted(p for p in out.split("\0") if p and is_shorts_file(p))


def cmd_plan(a) -> int:
    path = (os.environ.get("SHORTS_FILE") or "").strip()
    if path:
        if not is_shorts_file(path) or not Path(path).is_file():
            print(f"No shorts file at {path!r}. Give a path under {SHORTS_DIR}/.", file=sys.stderr)
            return 1
    elif os.environ.get("AFTER"):
        found = added_files(os.environ.get("BEFORE", ""), os.environ["AFTER"])
        path = found[-1] if found else ""
    else:
        files = sorted(str(p) for p in Path(SHORTS_DIR).glob("*") if is_shorts_file(str(p)))
        path = files[-1] if files else ""
    if not path:
        print("No new shorts file, so nothing to do.", file=sys.stderr)
        print("file=")
        print("batches=[]")
        return 0
    stories = parse_shorts(Path(path).read_text(encoding="utf-8", errors="replace"))
    if not stories:
        print(f"{path} has no stories with a Headline and a Script.", file=sys.stderr)
        return 1
    stories = stories[: a.max_stories]
    n = max(1, min(a.batches, len(stories)))
    print(f"file={path}")
    print(f"date={date_from(path)}")
    print(f"count={len(stories)}")
    print(f"batches={json.dumps(list(range(n)))}")
    print(f"{path}: {len(stories)} stories in {n} batches.", file=sys.stderr)
    return 0


# ---------------------------------------------------------------------------
# voice, with a time for each word
# ---------------------------------------------------------------------------

def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+(?=[\"'“(A-Z0-9])", text.strip())
    out: list[str] = []
    for p in parts:
        p = p.strip()
        while len(p) > 300:  # Kokoro reads long sentences better in pieces
            cut = p.rfind(", ", 0, 300)
            cut = cut if cut > 80 else p.rfind(" ", 0, 300)
            out.append(p[:cut + 1].strip())
            p = p[cut + 1:].strip()
        if p:
            out.append(p)
    return out


def narrate(story: Story, synth, gap: float = 0.22):
    """Speak the story sentence by sentence. Returns (samples, words) where words are (word, start, end)."""
    import numpy as np

    pieces, words, t = [], [], 0.0
    sr = SAMPLE_RATE
    for sent in sentences(story.script):
        audio = np.asarray(synth.speak(sent), dtype=np.float32)
        sr = getattr(synth, "sample_rate", SAMPLE_RATE)
        dur = len(audio) / sr
        if t + dur > MAX_SECONDS - LEAD_IN - TAIL:
            print(f"  Story {story.number}: stopped before {MAX_SECONDS}s, the Shorts limit.", file=sys.stderr)
            break
        toks = sent.split()
        weights = [len(re.sub(r"\W", "", w)) + 2 for w in toks]
        total = sum(weights) or 1
        start, speak = t + dur * 0.04, dur * 0.92  # Kokoro leaves a little silence at each end
        acc = 0
        for w, wt in zip(toks, weights):
            ws = start + speak * acc / total
            acc += wt
            words.append((w, ws, start + speak * acc / total))
        pieces.append(audio)
        pieces.append(np.zeros(int(gap * sr), dtype=np.float32))
        t += dur + gap
    samples = np.concatenate(pieces) if pieces else np.zeros(sr, dtype=np.float32)
    if sr != SAMPLE_RATE:  # keep one rate for the music and the file
        idx = np.linspace(0, len(samples) - 1, int(len(samples) * SAMPLE_RATE / sr))
        samples = np.interp(idx, np.arange(len(samples)), samples).astype(np.float32)
    return samples, words


def music_bed(seconds: float, seed: int = 0):
    """A quiet synthesised pad, made here so there are no music rights to worry about."""
    import numpy as np

    sr = SAMPLE_RATE
    n = int(seconds * sr)
    t = np.arange(n) / sr
    progressions = [
        [(57, 60, 64), (53, 57, 60), (48, 52, 55), (55, 59, 62)],  # Am F C G
        [(50, 53, 57), (46, 50, 53), (53, 57, 60), (48, 52, 55)],  # Dm Bb F C
        [(52, 55, 59), (48, 52, 55), (55, 59, 62), (50, 54, 57)],  # Em C G D
    ]
    chords = progressions[seed % len(progressions)]
    bar = 4.0
    out = np.zeros(n, dtype=np.float64)
    for i, chord in enumerate(chords * (int(seconds // (bar * len(chords))) + 2)):
        s0 = int(i * bar * sr)
        if s0 >= n:
            break
        s1 = min(n, int((i + 1) * bar * sr + 1.5 * sr))
        seg = t[s0:s1] - t[s0]
        env = np.minimum(1, seg / 1.2) * np.minimum(1, np.maximum(0, (bar + 1.5 - seg) / 1.5))
        for note in chord + (chord[0] - 12,):
            f = 440 * 2 ** ((note - 69) / 12)
            for det in (-0.6, 0.6):
                ph = 2 * np.pi * (f + det) * seg
                out[s0:s1] += env * (np.sin(ph) + 0.25 * np.sin(2 * ph) + 0.08 * np.sin(3 * ph))
    pulse = 0.85 + 0.15 * np.sin(2 * np.pi * t / 8)
    out *= pulse
    k = 12  # soften the top end a little
    out = np.convolve(out, np.ones(k) / k, mode="same")
    out /= max(1e-9, np.abs(out).max())
    fade = np.minimum(1, t / 1.0) * np.minimum(1, (seconds - t) / 1.5)
    return (out * fade * 0.09).astype(np.float32)  # about -21 dBFS at its loudest


def write_wav(path: Path, samples) -> None:
    import numpy as np

    pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm.tobytes())


# ---------------------------------------------------------------------------
# photos (optional, from Pexels with your own free key)
# ---------------------------------------------------------------------------

def pexels_photo(query: str, used: set[int], dest: Path) -> dict | None:
    key = os.environ.get("PEXELS_API_KEY", "").strip()
    if not key or not query:
        return None
    base = os.environ.get("PEXELS_API", "https://api.pexels.com").rstrip("/")
    url = f"{base}/v1/search?" + urllib.parse.urlencode({"query": query, "orientation": "portrait",
                                                        "size": "large", "per_page": 8})
    try:
        req = urllib.request.Request(url, headers={"Authorization": key, "User-Agent": "briefing-shorts"})
        with urllib.request.urlopen(req, timeout=30) as r:
            photos = json.loads(r.read().decode()).get("photos", [])
        for p in photos:
            if p.get("id") in used:
                continue
            src = (p.get("src") or {}).get("large2x") or (p.get("src") or {}).get("original")
            if not src or not src.startswith("https://"):
                continue
            req = urllib.request.Request(src, headers={"User-Agent": "briefing-shorts"})
            with urllib.request.urlopen(req, timeout=60) as r:
                dest.write_bytes(r.read())
            used.add(p.get("id"))
            return {"path": dest, "photographer": str(p.get("photographer", ""))[:60]}
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as e:
        print(f"  No photo for {query!r}: {e}", file=sys.stderr)
    return None


# ---------------------------------------------------------------------------
# pictures
# ---------------------------------------------------------------------------

def _font(name: str, size: int):
    from PIL import ImageFont

    for p in (FONTS / name, Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")):
        if p.exists():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default(size)


def _wrap(draw, text: str, font, width: int) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=font) <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def _fit(draw, text: str, name: str, width: int, sizes, max_lines: int):
    for size in sizes:
        f = _font(name, size)
        lines = _wrap(draw, text, f, width)
        if len(lines) <= max_lines:
            return f, lines
    f = _font(name, sizes[-1])
    lines = _wrap(draw, text, f, width)
    return f, lines[:max_lines - 1] + [" ".join(lines[max_lines - 1:])[:60] + "..."]


def _mix(a, b, k):
    return tuple(int(x + (y - x) * k) for x, y in zip(a, b))


def background(story: Story, photo: Path | None):
    """A picture a little bigger than the frame, so it can drift slowly."""
    import numpy as np
    from PIL import Image, ImageFilter, ImageOps

    bw, bh = int(W * 1.12), int(H * 1.12)
    col = story.colour
    if photo:
        try:
            img = Image.open(photo).convert("RGB")
            img = ImageOps.fit(img, (bw, bh), Image.LANCZOS)
            arr = np.asarray(img).astype(np.float32) * 0.62
            y = np.linspace(0, 1, bh)[:, None, None]
            shade = 0.55 + 0.45 * (1 - np.clip((y - 0.25) / 0.45, 0, 1) ** 1.5)
            shade = np.minimum(shade, 0.35 + 0.65 * np.clip(y / 0.12, 0, 1))
            arr = arr * shade + np.array(col, dtype=np.float32) * 0.06
            return np.clip(arr, 0, 255).astype(np.uint8)
        except OSError:
            pass
    rng = np.random.default_rng(story.number)
    yy, xx = np.mgrid[0:bh // 4, 0:bw // 4].astype(np.float32)
    base = np.array([9, 12, 24], dtype=np.float32)
    img = np.zeros((bh // 4, bw // 4, 3), dtype=np.float32) + base
    for (cx, cy, r, c, s) in [(0.15, 0.18, 0.55, col, 0.55), (0.9, 0.62, 0.6, _mix(col, (80, 60, 200), 0.5), 0.35),
                              (0.4, 0.95, 0.5, _mix(col, (0, 0, 0), 0.3), 0.3)]:
        cx, cy = cx + rng.uniform(-0.08, 0.08), cy + rng.uniform(-0.05, 0.05)
        d = np.sqrt(((xx / (bw / 4)) - cx) ** 2 + ((yy / (bh / 4)) - cy) ** 2 * 0.55)
        g = np.clip(1 - d / r, 0, 1) ** 2
        img += g[..., None] * np.array(c, dtype=np.float32) * s
    small = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(6))
    big = small.resize((bw, bh), Image.BICUBIC)
    arr = np.asarray(big).astype(np.float32)
    # a faint grid, like a newsroom screen
    grid = np.zeros((bh, bw), dtype=np.float32)
    grid[::90, :] = 1
    grid[:, ::90] = 1
    arr += grid[..., None] * 7
    arr += rng.normal(0, 2.2, arr.shape[:2])[..., None]  # a little grain
    if story.area:  # the area's name, very faint and large, behind everything
        from PIL import ImageDraw
        mark = Image.new("L", (bw, bh), 0)
        md = ImageDraw.Draw(mark)
        f = _font("Anton-Regular.ttf", 420)
        word = story.area.split()[0].upper()
        md.text((60, bh - 1000), word, font=f, fill=255)
        mark = mark.rotate(90, center=(bw * 0.8, bh * 0.62), resample=Image.BICUBIC)
        arr += (np.asarray(mark, dtype=np.float32) / 255.0)[..., None] * np.array(col, dtype=np.float32) * 0.10
    return np.clip(arr, 0, 255).astype(np.uint8)


def _panel(size, radius, fill):
    from PIL import Image, ImageDraw

    im = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(im).rounded_rectangle([0, 0, size[0] - 1, size[1] - 1], radius=radius, fill=fill)
    return im


class Layout:
    """Everything that doesn't change from frame to frame, drawn once."""

    def __init__(self, story: Story, date_iso: str, brand: str):
        from PIL import Image, ImageDraw

        self.story = story
        col = story.colour
        self.col = col
        d = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
        # top row: brand, date and the area tag
        top = Image.new("RGBA", (W, 260), (0, 0, 0, 0))
        td = ImageDraw.Draw(top)
        f_brand, f_date = _font("Montserrat-ExtraBold.ttf", 34), _font("Montserrat-SemiBold.ttf", 30)
        td.ellipse([72, 96, 96, 120], fill=col + (255,))
        td.text((112, 90), brand.upper(), font=f_brand, fill=(255, 255, 255, 255))
        dt = nice_date(date_iso).upper()
        td.text((W - 72 - td.textlength(dt, font=f_date), 93), dt, font=f_date, fill=(255, 255, 255, 190))
        if story.area:
            f_area = _font("Montserrat-Black.ttf", 30)
            label = story.area.upper()
            tw = int(td.textlength(label, font=f_area))
            chip = _panel((tw + 56, 62), 31, col + (235,))
            top.alpha_composite(chip, (72, 165))
            td.text((100, 178), label, font=f_area, fill=(255, 255, 255, 255))
        self.top = top
        # headline and key-point cards; shrink both until every point fits above the captions
        limit = 1350
        for head_sizes, pt_size in [((132, 118, 104), 44), ((112, 100, 92), 42), ((96, 88, 80), 38),
                                    ((84, 76, 70), 36)]:
            f_head, lines = _fit(d, story.headline.upper(), "Anton-Regular.ttf", W - 144, head_sizes, 4)
            f_pt = _font("Montserrat-Bold.ttf", pt_size)
            wrapped = [_wrap(d, pt, f_pt, W - 144 - 150)[:2] for pt in story.points]
            lh = int(f_head.size * 1.08)
            head_h = lh * len(lines) + 30
            cards_h = sum(int(pt_size * 1.27) * len(ls) + 58 + 22 for ls in wrapped)
            if 270 + head_h + 60 + cards_h <= limit:
                break
        self.head = Image.new("RGBA", (W, head_h), (0, 0, 0, 0))
        hd = ImageDraw.Draw(self.head)
        for i, line in enumerate(lines):
            hd.text((72, i * lh), line, font=f_head, fill=(255, 255, 255, 255),
                    stroke_width=2, stroke_fill=(0, 0, 0, 90))
        self.head_y = 270
        bar_y = self.head_y + head_h + 6
        self.accent_bar = (72, bar_y, 72 + 150, bar_y + 10)
        self.cards = []
        y = bar_y + 54
        f_num = _font("Anton-Regular.ttf", int(pt_size * 1.27))
        step = int(pt_size * 1.27)
        for i, ls in enumerate(wrapped):
            ch = step * len(ls) + 58
            if y + ch > limit:
                break
            card = _panel((W - 144, ch), 26, (10, 14, 28, 178))
            cd = ImageDraw.Draw(card)
            cd.rounded_rectangle([0, 0, 12, ch - 1], radius=6, fill=col + (255,))
            cd.text((40, ch // 2 - int(step * 0.62)), f"{i + 1:02d}", font=f_num, fill=col + (255,))
            for j, ln in enumerate(ls):
                cd.text((130, 29 + j * step), ln, font=f_pt, fill=(255, 255, 255, 255))
            self.cards.append((card, y))
            y += ch + 22
        self.f_cap = _font("Montserrat-Black.ttf", 64)
        self.cap_box = (72, 1390, W - 72, 1620)  # kept clear of YouTube's buttons and title
        self.f_end = _font("Montserrat-ExtraBold.ttf", 40)


class Renderer:
    def __init__(self, story: Story, layout: Layout, bg, words, seconds: float):
        self.s, self.L, self.bg, self.words, self.seconds = story, layout, bg, words, seconds
        self.groups = self._groups(words)
        self._cap_cache: dict = {}
        n = max(1, len(layout.cards))
        voiced = words[-1][2] if words else seconds
        # show each card a little way into the story, spread over its first two thirds
        self.card_times = [LEAD_IN + 0.8 + i * max(1.2, (voiced * 0.62) / n) for i in range(len(layout.cards))]

    @staticmethod
    def _groups(words):
        groups, cur = [], []
        for i, (w, s, e) in enumerate(words):
            cur.append(i)
            ends = w[-1:] in ".!?,;:" or len(cur) >= 4
            if ends:
                groups.append(cur)
                cur = []
        if cur:
            groups.append(cur)
        return groups

    def _caption(self, gi: int, wi: int | None):
        from PIL import Image, ImageDraw

        key = (gi, wi)
        if key in self._cap_cache:
            return self._cap_cache[key]
        L = self.L
        idxs = self.groups[gi]
        x0, y0, x1, y1 = L.cap_box
        im = Image.new("RGBA", (x1 - x0, y1 - y0), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        f = L.f_cap
        tokens = [self.words[i][0].upper() for i in idxs]
        lines, line = [], []
        for i, tok in zip(idxs, tokens):
            trial = " ".join(t for _, t in line + [(i, tok)])
            if line and d.textlength(trial, font=f) > im.size[0]:
                lines.append(line)
                line = []
            line.append((i, tok))
        if line:
            lines.append(line)
        lh = 84
        y = (im.size[1] - lh * len(lines)) // 2
        space = d.textlength(" ", font=f)
        for ln in lines:
            widths = [d.textlength(t, font=f) for _, t in ln]
            x = (im.size[0] - (sum(widths) + space * (len(ln) - 1))) / 2
            for (i, tok), wdt in zip(ln, widths):
                if i == wi:
                    d.rounded_rectangle([x - 14, y - 4, x + wdt + 14, y + 78], radius=16, fill=L.col + (255,))
                d.text((x, y), tok, font=f, fill=(255, 255, 255, 255), stroke_width=5,
                       stroke_fill=(0, 0, 0, 220 if i != wi else 0))
                x += wdt + space
            y += lh
        self._cap_cache[key] = im
        if len(self._cap_cache) > 64:
            self._cap_cache.pop(next(iter(self._cap_cache)))
        return im

    def frames(self):
        from PIL import Image, ImageDraw

        L, bg = self.L, self.bg
        n = int(self.seconds * FPS)
        bh, bw = bg.shape[:2]
        settled = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        settled.alpha_composite(L.top)
        settled_cards = 0
        head_done = False
        gi, last_word_end = 0, 0.0
        for k in range(n):
            t = k / FPS
            p = k / max(1, n - 1)
            ease = 0.5 - 0.5 * math.cos(math.pi * p)
            ox = int((bw - W) * (0.15 + 0.7 * ease))
            oy = int((bh - H) * (0.8 - 0.6 * ease))
            frame = Image.fromarray(bg[oy:oy + H, ox:ox + W]).convert("RGBA")
            # headline slides up and fades in, then becomes part of the settled layer
            if not head_done:
                a = min(1.0, t / 0.55)
                e = 1 - (1 - a) ** 3
                if a >= 1:
                    settled.alpha_composite(L.head, (0, L.head_y))
                    ImageDraw.Draw(settled).rounded_rectangle(L.accent_bar, radius=5, fill=L.col + (255,))
                    head_done = True
                else:
                    h = L.head.copy()
                    h.putalpha(h.getchannel("A").point(lambda v: int(v * e)))
                    frame.alpha_composite(h, (0, L.head_y + int(60 * (1 - e))))
            while settled_cards < len(L.cards) and t >= self.card_times[settled_cards] + 0.35:
                card, y = L.cards[settled_cards]
                settled.alpha_composite(card, (72, y))
                settled_cards += 1
            frame.alpha_composite(settled)
            if settled_cards < len(L.cards) and t >= self.card_times[settled_cards]:
                a = (t - self.card_times[settled_cards]) / 0.35
                e = 1 - (1 - a) ** 3
                card, y = L.cards[settled_cards]
                c = card.copy()
                c.putalpha(c.getchannel("A").point(lambda v: int(v * e)))
                frame.alpha_composite(c, (72 + int(80 * (1 - e)), y))
            # captions, one short phrase at a time with the spoken word lit
            if self.words and self.groups:
                while gi < len(self.groups) - 1 and t >= self.words[self.groups[gi + 1][0]][1] + LEAD_IN:
                    gi += 1
                first = self.words[self.groups[gi][0]][1] + LEAD_IN
                last = self.words[self.groups[gi][-1]][2] + LEAD_IN
                if first - 0.15 <= t <= last + 0.6:
                    wi = None
                    for i in self.groups[gi]:
                        if self.words[i][1] + LEAD_IN <= t:
                            wi = i
                    frame.alpha_composite(self._caption(gi, wi), L.cap_box[:2])
            d = ImageDraw.Draw(frame)
            d.rectangle([0, 0, int(W * p), 9], fill=L.col + (255,))
            if t > self.seconds - TAIL + 0.2:
                a = min(1.0, (t - (self.seconds - TAIL + 0.2)) / 0.4)
                msg = "FOLLOW FOR TOMORROW'S BRIEFING"
                tw = d.textlength(msg, font=L.f_end)
                d.text(((W - tw) / 2, 1660), msg, font=L.f_end, fill=(255, 255, 255, int(255 * a)))
            yield frame.convert("RGB").tobytes()


def encode(frames, wav: Path, out: Path, seconds: float) -> None:
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-i", str(wav), "-map", "0:v", "-map", "1:a",
           "-c:v", "libx264", "-preset", os.environ.get("X264_PRESET", "veryfast"), "-crf", "20",
           "-pix_fmt", "yuv420p", "-profile:v", "high", "-g", str(FPS * 2),
           "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2",
           "-t", f"{seconds:.2f}", "-movflags", "+faststart", str(out)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for f in frames:
            proc.stdin.write(f)
    except BrokenPipeError:
        pass
    finally:
        proc.stdin.close()
    if proc.wait() != 0:
        raise SystemExit(f"ffmpeg could not make {out.name}.")


def make_short(story: Story, synth, date_iso: str, outdir: Path, used_photos: set[int],
               brand: str = "World Briefing", music: bool = True) -> dict:
    import numpy as np

    t0 = time.time()
    voice, words = narrate(story, synth)
    seconds = LEAD_IN + len(voice) / SAMPLE_RATE + TAIL
    audio = np.zeros(int(seconds * SAMPLE_RATE), dtype=np.float32)
    s0 = int(LEAD_IN * SAMPLE_RATE)
    audio[s0:s0 + len(voice)] += voice * 0.95
    if music:
        audio += music_bed(seconds, story.number)
    tmp = Path(tempfile.mkdtemp())
    wav = tmp / "audio.wav"
    write_wav(wav, audio)
    photo = pexels_photo(story.keywords or story.headline, used_photos, tmp / "photo.jpg")
    bg = background(story, photo["path"] if photo else None)
    layout = Layout(story, date_iso, brand)
    out = outdir / f"short-{story.number:02d}.mp4"
    encode(Renderer(story, layout, bg, words, seconds).frames(), wav, out, seconds)
    meta = {"number": story.number, "title": youtube_title(story), "description": youtube_description(story, date_iso, photo),
            "area": story.area, "seconds": round(seconds, 1), "photo": bool(photo)}
    out.with_suffix(".json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  Short {story.number}: {seconds:.0f}s video in {time.time() - t0:.0f}s"
          f"{' with a photo' if photo else ''}.", file=sys.stderr)
    return meta


def youtube_title(story: Story) -> str:
    title = story.headline.replace("<", "").replace(">", "").strip()
    tag = " #Shorts"
    return (title[: 100 - len(tag)].rstrip() + tag) if len(title) + len(tag) <= 100 else title[:100]


def youtube_description(story: Story, date_iso: str, photo: dict | None) -> str:
    first = " ".join(sentences(story.script)[:2])
    parts = [first]
    if story.points:
        parts.append("\n".join(f"• {p}" for p in story.points))
    parts.append(f"From the World Briefing for {nice_date(date_iso)}. Written with Claude and read by Kokoro, "
                 "an open-source AI voice.")
    if photo and photo.get("photographer"):
        parts.append(f"Photo: {photo['photographer']} on Pexels.")
    area_tag = re.sub(r"[^A-Za-z0-9]", "", story.area.title())
    parts.append("#Shorts #news #worldnews" + (f" #{area_tag}" if area_tag else ""))
    text = "\n\n".join(parts).replace("<", "").replace(">", "")
    return text[:4900]


def _synth(voice: str, speed: str):
    bp = cloud.bp
    cfg = bp.Config(scripts_dir=Path("."), episodes_dir=Path("."), voice=voice or "am_michael",
                    speed=float(speed or 1.0),
                    model_dir=Path(os.environ.get("KOKORO_MODEL_DIR", bp.CACHE_DIR / "models")))
    print(f"CPUs: {bp.usable_cpus()}", file=sys.stderr)
    return bp.KokoroSynth(cfg)


def cmd_render(a, synth=None) -> int:
    path = Path(a.file)
    stories = parse_shorts(path.read_text(encoding="utf-8", errors="replace"))[: a.max_stories]
    mine = [s for s in stories if (s.number - 1) % a.batches == a.batch]
    if not mine:
        print(f"Batch {a.batch} has no stories.", file=sys.stderr)
        return 0
    outdir = Path(a.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    synth = synth or _synth(a.voice, a.speed)
    used: set[int] = set()
    music = (os.environ.get("SHORTS_MUSIC") or "on").strip().lower() not in ("off", "no", "false", "0")
    brand = (os.environ.get("SHORTS_BRAND") or "World Briefing").strip()[:28]
    for s in mine:
        make_short(s, synth, date_from(path.name), outdir, used, brand=brand, music=music)
    return 0


# ---------------------------------------------------------------------------
# upload
# ---------------------------------------------------------------------------

def cmd_upload(a) -> int:
    if not os.environ.get("YOUTUBE_REFRESH_TOKEN", "").strip():
        print("YouTube isn't set up (no YOUTUBE_REFRESH_TOKEN secret), so nothing was uploaded.", file=sys.stderr)
        return 0
    privacy = (os.environ.get("YOUTUBE_PRIVACY") or "unlisted").strip().lower()
    if privacy not in ("private", "unlisted", "public"):
        raise SystemExit(f"YOUTUBE_PRIVACY must be private, unlisted or public, not {privacy!r}.")
    spacing = int((os.environ.get("SHORTS_SPACING_MINUTES") or "0").strip() or 0)
    videos = sorted(Path(a.dir).glob("short-*.mp4"))
    if not videos:
        raise SystemExit("No shorts were made, so there is nothing to upload.")
    token = cloud.youtube_access_token()
    done, stopped = [], ""
    now = datetime.now(timezone.utc)
    for i, v in enumerate(videos):
        meta = json.loads(v.with_suffix(".json").read_text(encoding="utf-8"))
        status = {"privacyStatus": privacy, "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True}
        if spacing > 0 and privacy == "public" and i > 0:
            # YouTube publishes a scheduled video itself; it must be uploaded as private until then
            status["privacyStatus"] = "private"
            status["publishAt"] = (now + timedelta(minutes=spacing * i)).strftime("%Y-%m-%dT%H:%M:%SZ")
        body = {"snippet": {"title": meta["title"], "description": meta["description"], "categoryId": "25",
                            "tags": ["world news", "daily briefing", "shorts", meta.get("area") or "news"]},
                "status": status}
        try:
            res = cloud.youtube_upload(v, body, token)
        except cloud.YouTubeLimit as e:
            stopped = str(e)
            print(stopped, file=sys.stderr)
            break
        link = f"https://youtube.com/shorts/{res.get('id')}"
        done.append((meta["title"].replace(" #Shorts", ""), link))
        print(f"Uploaded {meta['title']}: {link}", file=sys.stderr)
    if os.environ.get("TELEGRAM_BOT_TOKEN"):
        lines = [f"Today's {len(done)} shorts are on YouTube ({privacy}"
                 + (f", one every {spacing} minutes" if spacing and privacy == "public" else "") + "):"]
        lines += [f"{n}. {t}\n{l}" for n, (t, l) in enumerate(done, 1)]
        if stopped:
            lines.append(f"YouTube's daily limit stopped the rest ({len(videos) - len(done)} not uploaded).")
        text = "\n".join(lines)[:4000]
        try:
            cloud._telegram("sendMessage", {"chat_id": cloud._chat_id(), "text": text,
                                            "disable_web_page_preview": "true"})
        except (RuntimeError, SystemExit) as e:
            print(f"Couldn't send the links to Telegram: {e}", file=sys.stderr)
    return 0 if done else 1


# ---------------------------------------------------------------------------

def cmd_sample(a) -> int:
    stories = parse_shorts(Path(a.file).read_text(encoding="utf-8", errors="replace"))
    picks = [s for s in stories if not a.only or s.number in a.only]
    synth = _synth(a.voice, a.speed)
    used: set[int] = set()
    for s in picks:
        make_short(s, synth, date_from(Path(a.file).name), Path(a.outdir), used, music=not a.no_music)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--batches", type=int, default=5)
    p.add_argument("--max-stories", type=int, default=15)
    p = sub.add_parser("render")
    p.add_argument("--file", required=True)
    p.add_argument("--batch", type=int, required=True)
    p.add_argument("--batches", type=int, required=True)
    p.add_argument("--outdir", default="shorts-out")
    p.add_argument("--max-stories", type=int, default=15)
    p.add_argument("--voice", default=os.environ.get("VOICE") or "am_michael")
    p.add_argument("--speed", default=os.environ.get("SPEED") or "1.0")
    p = sub.add_parser("upload")
    p.add_argument("--dir", default="shorts-out")
    p = sub.add_parser("sample")
    p.add_argument("--file", required=True)
    p.add_argument("--outdir", default=".")
    p.add_argument("--only", type=int, nargs="*")
    p.add_argument("--no-music", action="store_true")
    p.add_argument("--voice", default="am_michael")
    p.add_argument("--speed", default="1.0")
    a = ap.parse_args(argv)
    return {"plan": cmd_plan, "render": cmd_render, "upload": cmd_upload, "sample": cmd_sample}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
