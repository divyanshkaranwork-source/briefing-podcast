"""Tests for podcast/cloud.py. Run: python -m unittest discover tests

Set KOKORO_TEST=1 (and KOKORO_MODEL_DIR to a folder with the model files) to also run real Kokoro.
"""
import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "podcast"))
import cloud  # noqa: E402

LONG = "\n\n".join(f"Story {i}. " + "Something happened in the world today, and here is why it matters. " * (2 + i % 5)
                   for i in range(40))


def run_plan(env: dict, cwd: Path, parts=3) -> tuple[int, dict]:
    old = {k: os.environ.get(k) for k in ("SCRIPT", "BEFORE", "AFTER")}
    here = os.getcwd()
    try:
        for k in old:
            os.environ.pop(k, None)
        os.environ.update(env)
        os.chdir(cwd)
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cloud.main(["plan", "--parts", str(parts)])
    finally:
        os.chdir(here)
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return code, dict(line.split("=", 1) for line in buf.getvalue().splitlines() if "=" in line)


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


class SplitTest(unittest.TestCase):
    def test_parts_keep_order_and_balance(self):
        paras = cloud.bp.paragraphs(LONG)
        groups = cloud.split_parts(paras, 3)
        self.assertEqual(len(groups), 3)
        self.assertEqual(sum(groups, []), paras)
        sizes = [sum(len(p) for p in g) for g in groups]
        self.assertLess(max(sizes) / min(sizes), 1.3, sizes)

    def test_fewer_paragraphs_than_parts(self):
        self.assertEqual(cloud.split_parts(["a", "b"], 3), [["a"], ["b"]])
        self.assertEqual(cloud.split_parts(["a"], 3), [["a"]])

    def test_one_huge_paragraph_still_leaves_no_empty_part(self):
        groups = cloud.split_parts(["x" * 1000, "y", "z", "w"], 3)
        self.assertTrue(all(groups))
        self.assertEqual(sum(groups, []), ["x" * 1000, "y", "z", "w"])


class PlanTest(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "t@example.com")
        git(self.repo, "config", "user.name", "t")
        (self.repo / "scripts").mkdir()
        (self.repo / "scripts" / ".gitkeep").write_text("")
        (self.repo / "README.md").write_text("x")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "start")
        self.first = git(self.repo, "rev-parse", "HEAD")

    def tearDown(self):
        shutil.rmtree(self.repo)

    def add(self, name, text=LONG):
        (self.repo / "scripts" / name).write_text(text, encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", f"Add {name}")
        return git(self.repo, "rev-parse", "HEAD")

    def test_push_picks_the_added_script(self):
        after = self.add("World briefing, 2026-12-16.txt")
        code, out = run_plan({"BEFORE": self.first, "AFTER": after}, self.repo)
        self.assertEqual(code, 0)
        self.assertEqual(out["script"], "scripts/World briefing, 2026-12-16.txt")
        self.assertEqual(out["title"], "World briefing, 2026-12-16")
        self.assertEqual(json.loads(out["parts"]), [0, 1, 2])
        self.assertEqual(out["count"], "3")

    def test_push_with_no_new_script_does_nothing(self):
        before = self.add("World briefing, 2026-12-16.txt")
        (self.repo / "scripts" / "World briefing, 2026-12-16.txt").write_text(LONG + "\n\nMore.")
        git(self.repo, "commit", "-qam", "edit")
        code, out = run_plan({"BEFORE": before, "AFTER": git(self.repo, "rev-parse", "HEAD")}, self.repo)
        self.assertEqual(code, 0)
        self.assertEqual(out["script"], "")
        self.assertEqual(out["parts"], "[]")

    def test_first_push_of_a_new_branch(self):
        after = self.add("World briefing, 2026-12-16.txt")
        code, out = run_plan({"BEFORE": "0" * 40, "AFTER": after}, self.repo)
        self.assertEqual(out["script"], "scripts/World briefing, 2026-12-16.txt")

    def test_by_hand_takes_a_path_or_the_newest(self):
        self.add("World briefing, 2026-12-16.txt")
        self.add("World briefing, 2026-12-17.txt")
        code, out = run_plan({}, self.repo)
        self.assertEqual(out["script"], "scripts/World briefing, 2026-12-17.txt")
        code, out = run_plan({"SCRIPT": "scripts/World briefing, 2026-12-16.txt"}, self.repo)
        self.assertEqual(out["script"], "scripts/World briefing, 2026-12-16.txt")
        code, out = run_plan({"SCRIPT": "README.md"}, self.repo)
        self.assertEqual(code, 1)

    def test_too_short_fails(self):
        after = self.add("World briefing, 2026-12-16.txt", "Hello.")
        code, _ = run_plan({"BEFORE": self.first, "AFTER": after}, self.repo)
        self.assertEqual(code, 1)


class FakeSynth:
    sample_rate = 24000

    def __init__(self):
        self.said = []

    def speak(self, text):
        import numpy as np
        self.said.append(text)
        t = np.arange(int(0.5 * self.sample_rate)) / self.sample_rate
        return (0.2 * np.sin(2 * np.pi * 220 * t)).astype("float32")


def ffprobe_seconds(p: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                         capture_output=True, text=True, check=True).stdout
    return float(out)


def decode_errors(p: Path) -> str:
    return subprocess.run(["ffmpeg", "-v", "error", "-i", str(p), "-f", "null", "-"],
                          capture_output=True, text=True).stderr.strip()


@unittest.skipUnless(shutil.which("ffprobe"), "needs ffmpeg")
class SpeakJoinTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.script = self.dir / "World briefing, 2026-12-16.txt"
        self.script.write_text(LONG, encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.dir)

    def speak_all(self, parts=3):
        said = []
        for i in range(parts):
            synth = FakeSynth()
            a = cloud.main.__globals__["argparse"].Namespace(
                script=str(self.script), part=i, parts=parts, out=str(self.dir / f"part-{i}.mp3"),
                voice="am_michael", speed="1.0", bitrate=48)
            self.assertEqual(cloud.cmd_speak(a, synth=synth), 0)
            said += synth.said
        return said

    def test_parts_say_every_paragraph_once_in_order(self):
        said = self.speak_all()
        self.assertEqual(said, cloud.bp.paragraphs(cloud.bp.clean_script(LONG)))

    def test_join_makes_one_clean_mp3_of_the_right_length(self):
        self.speak_all()
        parts = [str(self.dir / f"part-{i}.mp3") for i in (2, 0, 1)]  # any order in, numeric order out
        out = self.dir / "episode.mp3"
        self.assertEqual(cloud.main(["join", "--out", str(out), *parts]), 0)
        meta = json.loads(Path(str(out) + ".json").read_text())
        n = len(cloud.bp.paragraphs(cloud.bp.clean_script(LONG)))
        expected = n * 0.5 + (n - 3) * 0.6 + 2 * 0.61  # speech, pauses inside parts, lead-ins of parts 2 and 3
        self.assertAlmostEqual(meta["seconds"], expected, delta=0.1)
        self.assertAlmostEqual(ffprobe_seconds(out), expected, delta=1.0)
        self.assertEqual(decode_errors(out), "")
        head = out.read_bytes()[:4]
        self.assertEqual(head[0], 0xFF)

    def test_audio_frames_strips_tags_and_info_frame(self):
        tone = self.dir / "tagged.mp3"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:d=2", "-ar", "24000", "-ac", "1",
                        "-b:a", "48k", "-metadata", "title=x", str(tone)], check=True)
        raw = tone.read_bytes()
        self.assertTrue(raw.startswith(b"ID3"))
        frames = cloud.audio_frames(raw)
        self.assertEqual(frames[0], 0xFF)
        first = frames[:cloud.frame_len(frames, 0)]
        self.assertNotIn(b"Xing", first)
        self.assertNotIn(b"Info", first)
        self.assertLess(len(frames), len(raw))


class TelegramServer:
    """A stand-in for api.telegram.org that records what it was sent."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                outer.requests.append((self.path, self.headers.get("Content-Type"), body))
                code, reply = outer.replies.pop(0) if outer.replies else (200, {"ok": True, "result": []})
                data = json.dumps(reply).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"

    def close(self):
        self.httpd.shutdown()


def fields(content_type: str, body: bytes) -> dict:
    from email.parser import BytesParser
    from email.policy import HTTP
    msg = BytesParser(policy=HTTP).parsebytes(b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + body)
    out = {}
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        out[name] = (part.get_filename(), part.get_payload(decode=True))
    return out


class TelegramTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.env = {k: os.environ.get(k) for k in ("TELEGRAM_API", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")}
        os.environ["TELEGRAM_BOT_TOKEN"] = "123:secret"
        os.environ["TELEGRAM_CHAT_ID"] = "987654"
        self._sleep = cloud.time.sleep
        cloud.time.sleep = lambda s: None

    def tearDown(self):
        cloud.time.sleep = self._sleep
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.dir)

    def episode(self, size=1000, seconds=3125.4):
        p = self.dir / "episode.mp3"
        p.write_bytes(b"\xff\xfb" + os.urandom(size))
        Path(str(p) + ".json").write_text(json.dumps({"seconds": seconds}))
        return p

    def test_send_posts_the_audio_with_title_and_length(self):
        srv = TelegramServer([(200, {"ok": True})])
        os.environ["TELEGRAM_API"] = srv.url
        try:
            p = self.episode()
            self.assertEqual(cloud.main(["send", "--audio", str(p), "--title", "World briefing, 2026-12-16"]), 0)
        finally:
            srv.close()
        path, ctype, body = srv.requests[0]
        self.assertEqual(path, "/bot123:secret/sendAudio")
        f = fields(ctype, body)
        self.assertEqual(f["chat_id"][1], b"987654")
        self.assertEqual(f["title"][1], b"World briefing, 2026-12-16")
        self.assertEqual(f["duration"][1], b"3125")
        self.assertEqual(f["caption"][1].decode(), "World briefing, 2026-12-16 · 52 min")
        self.assertEqual(f["audio"][0], "World briefing, 2026-12-16.mp3")
        self.assertEqual(f["audio"][1], p.read_bytes())

    def test_send_retries_a_server_error_but_not_a_bad_chat(self):
        srv = TelegramServer([(502, {"ok": False}), (200, {"ok": True})])
        os.environ["TELEGRAM_API"] = srv.url
        try:
            self.assertEqual(cloud.main(["send", "--audio", str(self.episode())]), 0)
            self.assertEqual(len(srv.requests), 2)
            srv.replies = [(400, {"ok": False, "description": "Bad Request: chat not found"})] * 3
            with self.assertRaisesRegex(RuntimeError, "chat not found"):
                cloud.main(["send", "--audio", str(self.episode())])
            self.assertEqual(len(srv.requests), 3)
        finally:
            srv.close()

    def test_errors_never_show_the_token(self):
        srv = TelegramServer([(401, {"ok": False, "description": "Unauthorized"})])
        os.environ["TELEGRAM_API"] = srv.url
        try:
            with self.assertRaises(RuntimeError) as cm:
                cloud.main(["notify", "--text", "hi"])
        finally:
            srv.close()
        self.assertNotIn("secret", str(cm.exception))

    def test_too_big_for_telegram_is_refused_before_sending(self):
        p = self.dir / "big.mp3"
        with open(p, "wb") as f:
            f.truncate(cloud.TELEGRAM_LIMIT + 1)
        os.environ["TELEGRAM_API"] = "http://127.0.0.1:9"  # nothing listens; must not be called
        self.assertEqual(cloud.main(["send", "--audio", str(p)]), 1)

    def test_chat_id_lists_who_wrote_to_the_bot(self):
        srv = TelegramServer([(200, {"ok": True, "result": [
            {"update_id": 1, "message": {"chat": {"id": 555, "first_name": "Divya", "last_name": "K"}}}]})])
        os.environ["TELEGRAM_API"] = srv.url
        buf = io.StringIO()
        try:
            with redirect_stdout(buf):
                self.assertEqual(cloud.main(["chat-id"]), 0)
        finally:
            srv.close()
        self.assertIn("Chat id 555: Divya K", buf.getvalue())

    def test_missing_secrets_say_what_to_set(self):
        os.environ.pop("TELEGRAM_CHAT_ID")
        with self.assertRaisesRegex(SystemExit, "TELEGRAM_CHAT_ID"):
            cloud.main(["notify", "--text", "hi"])


class FakeGoogle:
    """Stands in for Google's token endpoint and YouTube's resumable upload."""

    def __init__(self, token_reply=(200, {"access_token": "acc-1"}), fail_once_at=None):
        self.token_reply = token_reply
        self.fail_once_at = fail_once_at
        self.received = bytearray()
        self.meta = None
        self.token_form = None
        self.puts = []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def _send(self, code, body=b"", headers=()):
                self.send_response(code)
                for k, v in headers:
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                if self.path.startswith("/token"):
                    from urllib.parse import parse_qs
                    outer.token_form = {k: v[0] for k, v in parse_qs(body.decode()).items()}
                    code, reply = outer.token_reply
                    return self._send(code, json.dumps(reply).encode())
                assert self.headers["Authorization"] == "Bearer acc-1"
                outer.meta = (self.path, json.loads(body), self.headers["X-Upload-Content-Length"])
                self._send(200, headers=[("Location", f"{outer.url}/session/1")])

            def do_PUT(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                rng = self.headers["Content-Range"]
                outer.puts.append(rng)
                total = int(rng.rsplit("/", 1)[1])
                if rng.startswith("bytes */"):
                    if len(outer.received) >= total:
                        return self._send(200, json.dumps({"id": "vid123"}).encode())
                    return self._send(308, headers=[("Range", f"bytes=0-{len(outer.received) - 1}")]
                                      if outer.received else [])
                start = int(rng.split()[1].split("-")[0])
                if outer.fail_once_at is not None and start >= outer.fail_once_at:
                    outer.fail_once_at = None
                    return self._send(503, b"{}")
                assert start == len(outer.received), (start, len(outer.received))
                outer.received += body
                if len(outer.received) >= total:
                    return self._send(201, json.dumps({"id": "vid123", "status": {"privacyStatus": "unlisted"}}).encode())
                self._send(308, headers=[("Range", f"bytes=0-{len(outer.received) - 1}")])

            def log_message(self, *a):
                pass

        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"

    def close(self):
        self.httpd.shutdown()


class YouTubeTest(unittest.TestCase):
    KEYS = ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN", "YOUTUBE_TOKEN_URL",
            "YOUTUBE_UPLOAD_URL", "YOUTUBE_PRIVACY")

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.saved = {k: os.environ.get(k) for k in self.KEYS}
        for k in self.KEYS:
            os.environ.pop(k, None)
        os.environ.update({"YOUTUBE_CLIENT_ID": "cid", "YOUTUBE_CLIENT_SECRET": "csecret",
                           "YOUTUBE_REFRESH_TOKEN": "rtok"})
        self._sleep = cloud.time.sleep
        cloud.time.sleep = lambda s: None
        self._chunk = cloud.CHUNK
        cloud.CHUNK = 256 * 1024
        self.video = self.dir / "episode.mp4"
        self.video.write_bytes(os.urandom(256 * 1024 * 3 + 1000))
        self.script = self.dir / "World briefing, 2026-12-15.txt"
        self.script.write_text("World briefing, 2026-12-15\n\nOpening\n\n" + LONG, encoding="utf-8")

    def tearDown(self):
        cloud.time.sleep = self._sleep
        cloud.CHUNK = self._chunk
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.dir)

    def run_upload(self, g, *extra):
        os.environ["YOUTUBE_TOKEN_URL"] = g.url + "/token"
        os.environ["YOUTUBE_UPLOAD_URL"] = g.url + "/upload"
        link = self.dir / "link.txt"
        code = cloud.main(["youtube", "--video", str(self.video), "--title", "World briefing, 2026-12-15",
                           "--script", str(self.script), "--link-file", str(link), *extra])
        return code, link

    def test_uploads_in_chunks_with_the_right_details(self):
        g = FakeGoogle()
        try:
            code, link = self.run_upload(g)
        finally:
            g.close()
        self.assertEqual(code, 0)
        self.assertEqual(bytes(g.received), self.video.read_bytes())
        self.assertEqual(len(g.puts), 4)
        self.assertEqual(g.token_form, {"client_id": "cid", "client_secret": "csecret", "refresh_token": "rtok",
                                        "grant_type": "refresh_token"})
        path, meta, length = g.meta
        self.assertIn("uploadType=resumable", path)
        self.assertEqual(length, str(self.video.stat().st_size))
        self.assertEqual(meta["snippet"]["title"], "World briefing, 15 Dec 2026")
        self.assertTrue(meta["snippet"]["description"].startswith("Story"))
        self.assertIn("AI voice", meta["snippet"]["description"])
        self.assertEqual(meta["status"], {"privacyStatus": "unlisted", "selfDeclaredMadeForKids": False,
                                          "containsSyntheticMedia": True})
        self.assertEqual(link.read_text().strip(), "https://youtu.be/vid123")

    def test_resumes_after_a_server_error(self):
        g = FakeGoogle(fail_once_at=256 * 1024)
        try:
            code, _ = self.run_upload(g)
        finally:
            g.close()
        self.assertEqual(code, 0)
        self.assertEqual(bytes(g.received), self.video.read_bytes())
        self.assertTrue(any(r.startswith("bytes */") for r in g.puts))

    def test_privacy_comes_from_the_repository_variable(self):
        os.environ["YOUTUBE_PRIVACY"] = "Private"
        g = FakeGoogle()
        try:
            self.run_upload(g)
        finally:
            g.close()
        self.assertEqual(g.meta[1]["status"]["privacyStatus"], "private")
        os.environ["YOUTUBE_PRIVACY"] = "everyone"
        with self.assertRaisesRegex(SystemExit, "private, unlisted or public"):
            self.run_upload(FakeGoogle())

    def test_an_expired_link_says_what_to_renew(self):
        g = FakeGoogle(token_reply=(400, {"error": "invalid_grant"}))
        try:
            with self.assertRaises(SystemExit) as cm:
                self.run_upload(g)
        finally:
            g.close()
        self.assertIn("YOUTUBE_REFRESH_TOKEN", str(cm.exception))
        self.assertNotIn("rtok", str(cm.exception))
        self.assertNotIn("csecret", str(cm.exception))

    def test_not_set_up_does_nothing(self):
        os.environ.pop("YOUTUBE_REFRESH_TOKEN")
        self.assertEqual(cloud.main(["youtube", "--video", str(self.video)]), 0)

    def test_nice_title(self):
        self.assertEqual(cloud.nice_title("World briefing, 2026-12-15"), "World briefing, 15 Dec 2026")
        self.assertEqual(cloud.nice_title("No date here"), "No date here")


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class VideoTest(unittest.TestCase):
    def test_video_matches_the_audio_length_with_a_title_card(self):
        d = Path(tempfile.mkdtemp())
        try:
            mp3 = d / "World briefing, 2026-12-15.mp3"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=330:d=12", "-ar", "24000", "-ac",
                            "1", "-b:a", "48k", str(mp3)], check=True)
            out = d / "episode.mp4"
            self.assertEqual(cloud.main(["video", "--audio", str(mp3), "--out", str(out),
                                         "--title", "World briefing, 2026-12-15", "--cover", ""]), 0)
            self.assertAlmostEqual(ffprobe_seconds(out), 12, delta=1.2)
            self.assertEqual(decode_errors(out), "")
            streams = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width",
                                      "-of", "csv=p=0", str(out)], capture_output=True, text=True).stdout
            self.assertIn("h264,1280", streams)
            self.assertIn("aac", streams)
        finally:
            shutil.rmtree(d)


@unittest.skipUnless(os.environ.get("KOKORO_TEST") == "1", "set KOKORO_TEST=1 to use the real model")
class RealKokoroTest(unittest.TestCase):
    def test_three_parts_with_real_voices_join_cleanly(self):
        d = Path(tempfile.mkdtemp())
        try:
            script = d / "World briefing, test.txt"
            script.write_text("\n\n".join(LONG.split("\n\n")[:6]), encoding="utf-8")
            outs = []
            for i in range(3):
                out = d / f"part-{i}.mp3"
                self.assertEqual(cloud.main(["speak", "--script", str(script), "--part", str(i), "--parts", "3",
                                             "--out", str(out), "--voice", "bm_george"]), 0)
                outs.append(str(out))
            ep = d / "episode.mp3"
            self.assertEqual(cloud.main(["join", "--out", str(ep), *outs]), 0)
            secs = json.loads(Path(str(ep) + ".json").read_text())["seconds"]
            self.assertGreater(secs, 20)
            if shutil.which("ffprobe"):
                self.assertAlmostEqual(ffprobe_seconds(ep), secs, delta=1.0)
                self.assertEqual(decode_errors(ep), "")
            shutil.copy(ep, os.environ.get("KOKORO_KEEP", d / "keep.mp3"))
        finally:
            shutil.rmtree(d)


if __name__ == "__main__":
    unittest.main()
