#!/usr/bin/env python3
"""
Briefing podcast, local version: turns each briefing script in a Google Drive folder into an
MP3 with the free, open-source Kokoro voice model, on your own computer.

Google Drive for desktop syncs the folders, so this program only reads and writes local files:
no API keys, no accounts, no OAuth.

    python briefing_podcast.py init          # find your Drive folder, make the folders and config.toml
    python briefing_podcast.py sample        # make a short voice sample in the Episodes folder
    python briefing_podcast.py voices        # list the English voices
    python briefing_podcast.py run           # make episodes for any scripts that don't have one yet
    python briefing_podcast.py preview FILE  # show the text that would be read aloud

Run `run` on a schedule (see SETUP.md). It is safe to run as often as you like: a script is done
when "<same name>.mp3" exists in Episodes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import sys
import time
import tomllib
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Protocol

APP_NAME = "briefing-podcast"
HERE = Path(__file__).resolve().parent
DEFAULT_CONFIG = HERE / "config.toml"
CACHE_DIR = Path(os.environ.get("BRIEFING_PODCAST_HOME", Path.home() / ".briefing-podcast"))

MODEL_FILES = {
    # name: (url, sha256)
    "kokoro-v1.0.onnx": (
        "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx",
        "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5",
    ),
    "voices-v1.0.bin": (
        "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin",
        "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
    ),
}

SCRIPT_SUFFIXES = {".txt", ".md", ".text"}
MAX_FAILURES = 3
log = logging.getLogger(APP_NAME)


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

@dataclass
class Config:
    scripts_dir: Path
    episodes_dir: Path
    voice: str = "am_michael"
    speed: float = 1.0
    bitrate_kbps: int = 48
    paragraph_pause: float = 0.6
    max_chars: int = 120_000
    min_age_seconds: int = 120  # leave a file alone until Drive has finished syncing it
    state_file: Path = field(default_factory=lambda: CACHE_DIR / "state.json")
    model_dir: Path = field(default_factory=lambda: CACHE_DIR / "models")

    @property
    def lang(self) -> str:
        return "en-gb" if self.voice.startswith("b") else "en-us"

    @classmethod
    def load(cls, path: Path) -> "Config":
        if not path.exists():
            raise SystemExit(f"No config at {path}. Run: python briefing_podcast.py init")
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        kw = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        for k in ("scripts_dir", "episodes_dir", "state_file", "model_dir"):
            if k in kw:
                kw[k] = Path(os.path.expanduser(str(kw[k])))
        return cls(**kw)


def find_drive_root() -> Path | None:
    """Best guess at the "My Drive" folder that Google Drive for desktop creates."""
    home = Path.home()
    candidates: list[Path] = []
    if sys.platform == "win32":
        for letter in "GHIJKLMNOPDEF":
            candidates.append(Path(f"{letter}:/My Drive"))
    candidates += sorted((home / "Library" / "CloudStorage").glob("GoogleDrive-*/My Drive"))
    candidates += [home / "Google Drive" / "My Drive", home / "My Drive", home / "GoogleDrive" / "My Drive"]
    return next((c for c in candidates if c.is_dir()), None)


def write_config(path: Path, drive_root: Path, voice: str = "am_michael") -> Config:
    base = drive_root / "Briefing podcast"
    cfg = Config(scripts_dir=base / "Scripts", episodes_dir=base / "Episodes", voice=voice)
    q = lambda p: json.dumps(str(p))  # TOML basic strings use JSON-style escaping
    path.write_text(
        "# Briefing podcast settings\n"
        f"scripts_dir = {q(cfg.scripts_dir)}\n"
        f"episodes_dir = {q(cfg.episodes_dir)}\n"
        "\n# Voice: run `python briefing_podcast.py voices` to list them.\n"
        "# The samples you heard: am_michael, af_heart, bm_george.\n"
        f"voice = {q(cfg.voice)}\n"
        "speed = 1.0            # 0.8 slower, 1.2 faster\n"
        "bitrate_kbps = 48      # MP3 quality; 48 is clear for speech (about 21 MB an hour)\n"
        "paragraph_pause = 0.6  # seconds of silence between paragraphs\n"
        "max_chars = 120000     # skip a script longer than this, in case something odd lands there\n",
        encoding="utf-8",
    )
    return cfg


# ---------------------------------------------------------------------------
# Text: same rules as the Apps Script version (apps-script/Core.gs)
# ---------------------------------------------------------------------------

_SPEAKER = re.compile(
    r"^\s*(?:\*\*|__)?\s*(?:host|co-?host|narrator|speaker|anchor|presenter|announcer)(?:\s*\d+)?"
    r"\s*(?:\([^)]*\))?\s*:\s*(?:\*\*|__)?\s*",
    re.I,
)


def clean_script(text: str) -> str:
    """Turns a podcast-style script (often markdown) into text that reads well aloud."""
    t = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    t = re.sub(r"```[\s\S]*?```", " ", t)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", t)
    t = re.sub(r"\[([^\]]+)\]\((?:[^()]|\([^)]*\))*\)", r"\1", t)
    t = re.sub(r"<https?://[^>]+>", " ", t)
    t = re.sub(r"\(\s*https?://[^)\s]+\s*\)", " ", t)
    t = re.sub(r"https?://\S+", " ", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"\[(?:[^\]\n]{0,80})\]", " ", t)  # stage directions like [MUSIC]

    lines = []
    for line in t.split("\n"):
        l = line
        heading = bool(re.match(r"^\s{0,3}#{1,6}\s+", l))
        bullet = bool(re.match(r"^\s*(?:[-*+•]|\d+[.)])\s+\S", l))
        l = re.sub(r"^\s{0,3}#{1,6}\s+", "", l)
        l = re.sub(r"^\s{0,3}>\s?", "", l)
        l = re.sub(r"^\s*[-*+•]\s+", "", l)
        l = re.sub(r"^\s*\d+[.)]\s+", "", l)
        l = re.sub(r"^\s*([-*_]\s*){3,}$", "", l)
        l = re.sub(r"^\s*\|?(\s*:?-+:?\s*\|)+\s*:?-*:?\s*$", "", l)
        l = re.sub(r"\s*\|\s*", ", ", l)
        l = re.sub(r"^,\s*|,\s*$", "", l)
        l = _SPEAKER.sub("", l, count=1)
        l = re.sub(r"(\*\*|__)(.+?)\1", r"\2", l)
        l = re.sub(r"`([^`]+)`", r"\1", l)
        l = re.sub(r"#(\d)", r"number \1", l)
        l = re.sub(r"[*_~`#]+", " ", l)
        l = re.sub(r"\s*—\s*", ", ", l)
        l = re.sub(r"[ \t]+", " ", l)
        l = re.sub(r" ([,.;:!?])", r"\1", l).strip()
        if bullet and l and not re.search(r"[.!?:;,]$", l):
            l += "."
        if heading and l:
            l = "\n" + l + ("" if re.search(r"[.!?:;,]$", l) else ".") + "\n"
        lines.append(l)

    paras = []
    for para in re.split(r"\n\s*\n", "\n".join(lines)):
        para = para.strip()
        if para and "\n" not in para and not re.search(r"""[.!?:;,"')\]]$""", para):
            para += "."
        if para:
            paras.append(para)
    return "\n\n".join(paras)


def paragraphs(text: str) -> list[str]:
    return [re.sub(r"\s*\n\s*", " ", p).strip() for p in re.split(r"\n\s*\n", text) if p.strip()]


def episode_name_for(script: Path) -> str:
    return re.sub(r"\.(txt|md|text)$", "", script.name, flags=re.I) + ".mp3"


# ---------------------------------------------------------------------------
# Speech and MP3
# ---------------------------------------------------------------------------

class Synth(Protocol):
    sample_rate: int

    def speak(self, text: str) -> "object":  # returns a float32 numpy array in [-1, 1]
        ...


def ensure_models(model_dir: Path) -> tuple[Path, Path]:
    model_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, (url, sha) in MODEL_FILES.items():
        p = model_dir / name
        if not p.exists() or _sha256(p) != sha:
            log.info("Downloading %s (one time, %s)...", name, "325 MB" if name.endswith(".onnx") else "28 MB")
            tmp = p.with_suffix(p.suffix + ".part")
            urllib.request.urlretrieve(url, tmp)
            if _sha256(tmp) != sha:
                tmp.unlink(missing_ok=True)
                raise RuntimeError(f"{name} did not match its expected checksum; not using it.")
            tmp.replace(p)
        paths.append(p)
    return paths[0], paths[1]


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def usable_cpus() -> int:
    try:
        return max(1, len(os.sched_getaffinity(0)))
    except AttributeError:  # macOS and Windows
        return max(1, os.cpu_count() or 1)


class KokoroSynth:
    def __init__(self, cfg: Config):
        from kokoro_onnx import Kokoro  # imported here so tests and preview don't need the model

        import onnxruntime as ort

        model, voices = ensure_models(cfg.model_dir)
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = usable_cpus()  # one thread per CPU this process may use
        sess = ort.InferenceSession(str(model), sess_options=opts, providers=["CPUExecutionProvider"])
        self._k = Kokoro.from_session(sess, str(voices))
        if cfg.voice not in self._k.get_voices():
            raise SystemExit(f"Unknown voice {cfg.voice!r}. Run: python briefing_podcast.py voices")
        self.cfg = cfg
        self.sample_rate = 24000

    def voices(self) -> list[str]:
        return sorted(self._k.get_voices())

    def speak(self, text: str):
        samples, sr = self._k.create(text, voice=self.cfg.voice, speed=self.cfg.speed, lang=self.cfg.lang)
        self.sample_rate = sr
        return samples


def write_mp3(pieces: Iterable, out: Path, sample_rate: Callable[[], int], bitrate_kbps: int,
              pause_seconds: float) -> float:
    """Encodes float32 audio pieces to one MP3 as they arrive, so memory stays small.
    Writes to a temporary file outside the Drive folder and moves it in at the end, so Drive
    never syncs half a file. Returns the audio length in seconds."""
    import shutil
    import tempfile

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(suffix=".mp3", dir=CACHE_DIR)
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        samples = _encode(pieces, tmp, sample_rate, bitrate_kbps, pause_seconds)
        os.chmod(tmp, 0o644)  # mkstemp makes the file private to you; an episode needn't be
        shutil.move(str(tmp), str(out))
    finally:
        tmp.unlink(missing_ok=True)
    return samples / sample_rate()


def _encode(pieces: Iterable, tmp: Path, sample_rate: Callable[[], int], bitrate_kbps: int,
            pause_seconds: float) -> int:
    import lameenc
    import numpy as np

    enc = None
    total = 0
    with open(tmp, "wb") as f:
        for i, piece in enumerate(pieces):
            if enc is None:  # the sample rate is known once the first piece exists
                enc = lameenc.Encoder()
                enc.set_bit_rate(bitrate_kbps)
                enc.set_in_sample_rate(sample_rate())
                enc.set_channels(1)
                enc.set_quality(2)
            pcm = (np.clip(np.asarray(piece, dtype=np.float32), -1, 1) * 32767).astype("<i2")
            if i and pause_seconds:
                pcm = np.concatenate([np.zeros(int(pause_seconds * sample_rate()), dtype="<i2"), pcm])
            total += len(pcm)
            f.write(enc.encode(pcm.tobytes()))
        if enc is None:
            raise ValueError("No audio was produced.")
        f.write(enc.flush())
    return total


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------

class State:
    """Failure counts per script, so a broken file is retried a few times and then left alone."""

    def __init__(self, path: Path):
        self.path = path
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            self.data = {}
        self.data.setdefault("failures", {})

    def failures(self, name: str) -> int:
        return int(self.data["failures"].get(name, 0))

    def fail(self, name: str) -> int:
        self.data["failures"][name] = self.failures(name) + 1
        self.save()
        return self.failures(name)

    def clear(self, name: str) -> None:
        if self.data["failures"].pop(name, None) is not None:
            self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")


class RunLock:
    """Stops two scheduled runs from working at once. A lock older than 3 hours is stale."""

    def __init__(self, path: Path):
        self.path = path

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if time.time() - self.path.stat().st_mtime > 3 * 3600:
                self.path.unlink()
        except FileNotFoundError:
            pass
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            self.held = True
        except FileExistsError:
            self.held = False
        return self

    def __exit__(self, *exc):
        if self.held:
            self.path.unlink(missing_ok=True)


def pending_scripts(cfg: Config, state: State, now: float | None = None) -> list[Path]:
    now = time.time() if now is None else now
    out = []
    for p in cfg.scripts_dir.iterdir():
        if not p.is_file() or p.suffix.lower() not in SCRIPT_SUFFIXES or p.name.startswith("."):
            continue
        if (cfg.episodes_dir / episode_name_for(p)).exists():
            continue
        if state.failures(p.name) >= MAX_FAILURES:
            continue
        if now - p.stat().st_mtime < cfg.min_age_seconds:
            log.info("Waiting for %s to finish syncing.", p.name)
            continue
        out.append(p)
    return sorted(out, key=lambda p: p.stat().st_mtime)


def make_episode(script: Path, cfg: Config, synth: Synth) -> Path:
    text = clean_script(script.read_text(encoding="utf-8", errors="replace"))
    if len(text) < 200:
        raise ValueError(f"The script has almost no text ({len(text)} characters).")
    if len(text) > cfg.max_chars:
        raise ValueError(f"The script has {len(text)} characters, over max_chars = {cfg.max_chars}.")
    paras = paragraphs(text)
    out = cfg.episodes_dir / episode_name_for(script)
    started = time.time()

    def audio():
        for i, p in enumerate(paras, 1):
            if i == 1 or i % 10 == 0 or i == len(paras):
                log.info("  paragraph %d of %d", i, len(paras))
            yield synth.speak(p)

    seconds = write_mp3(audio(), out, lambda: synth.sample_rate, cfg.bitrate_kbps, cfg.paragraph_pause)
    log.info("Made %s: %.1f minutes of audio in %.1f minutes.", out.name, seconds / 60, (time.time() - started) / 60)
    return out


def run(cfg: Config, synth_factory: Callable[[Config], Synth] = KokoroSynth, now: float | None = None) -> list[Path]:
    for d in (cfg.scripts_dir, cfg.episodes_dir):
        if not d.is_dir():
            raise SystemExit(f"Folder not found: {d}\nIs Google Drive for desktop running? Or run init again.")
    with RunLock(cfg.state_file.with_name("run.lock")) as lock:
        if not lock.held:
            log.info("Another run is in progress.")
            return []
        state = State(cfg.state_file)
        todo = pending_scripts(cfg, state, now)
        if not todo:
            log.info("Nothing new.")
            return []
        synth = synth_factory(cfg)  # load the model only when there is work
        made = []
        for script in todo:
            log.info("Making an episode from %s", script.name)
            try:
                made.append(make_episode(script, cfg, synth))
                state.clear(script.name)
            except Exception as e:  # keep going with the other scripts
                n = state.fail(script.name)
                log.error("Failed on %s (try %d of %d): %s", script.name, n, MAX_FAILURES, e)
                if n >= MAX_FAILURES:
                    log.error("Giving up on %s. Delete its line in %s to try again.", script.name, cfg.state_file)
        return made


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

SAMPLE_TEXT = (
    "Good morning, and welcome to your world briefing. "
    "If this voice sounds right, you're all set, and tomorrow's episode will be waiting in this folder."
)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Turn briefing scripts in Google Drive into MP3s with Kokoro.")
    ap.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_init = sub.add_parser("init", help="find your Drive folder, make the folders and config.toml")
    p_init.add_argument("--drive", type=Path, help='path to your "My Drive" folder, if it isn\'t found')
    p_init.add_argument("--voice", default="am_michael")
    sub.add_parser("run", help="make episodes for scripts that don't have one yet")
    p_sample = sub.add_parser("sample", help="make a short voice sample in Episodes")
    p_sample.add_argument("--voice")
    sub.add_parser("voices", help="list the English voices")
    p_prev = sub.add_parser("preview", help="show the text that would be read aloud")
    p_prev.add_argument("file", type=Path)
    args = ap.parse_args(argv)

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(CACHE_DIR / "briefing-podcast.log", encoding="utf-8")],
    )
    logging.getLogger("phonemizer").setLevel(logging.ERROR)  # harmless "words count mismatch" noise

    if args.cmd == "init":
        root = args.drive or find_drive_root()
        if not root or not root.is_dir():
            print('Couldn\'t find your Google Drive folder. Run again with --drive "<path to My Drive>".')
            return 1
        cfg = write_config(args.config, root, args.voice)
        cfg.scripts_dir.mkdir(parents=True, exist_ok=True)
        cfg.episodes_dir.mkdir(parents=True, exist_ok=True)
        print(f"Scripts:  {cfg.scripts_dir}\nEpisodes: {cfg.episodes_dir}\nConfig:   {args.config}")
        return 0

    if args.cmd == "preview":
        text = clean_script(args.file.read_text(encoding="utf-8"))
        words = len(text.split())
        print(text)
        print(f"\n{len(text):,} characters, {words:,} words, about {round(words / 150)} minutes.")
        return 0

    cfg = Config.load(args.config)
    if args.cmd == "run":
        run(cfg)
        return 0
    if args.cmd == "voices":
        names = KokoroSynth(cfg).voices()
        print("American English:", ", ".join(v for v in names if v[0] == "a"))
        print("British English: ", ", ".join(v for v in names if v[0] == "b"))
        return 0
    if args.cmd == "sample":
        if args.voice:
            cfg.voice = args.voice
        synth = KokoroSynth(cfg)
        out = cfg.episodes_dir / f"Voice sample, {cfg.voice}.mp3"
        write_mp3([synth.speak(SAMPLE_TEXT)], out, lambda: synth.sample_rate, cfg.bitrate_kbps, 0)
        print(f"Saved {out}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
