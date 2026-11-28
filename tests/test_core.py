"""Pruebas de la lógica (sin ventana): configuración, escaneo, comandos y flujo de descarga simulado."""
import os
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

FAKE = r'''
import os, sys, time
a = sys.argv[1:]
out = a[a.index("-o") + 1]
fmt_audio = "-x" in a
for p in (10, 55, 100):
    print("KM| %.1f%%" % p, flush=True)
if "FAILME" in a[-1]:
    print("ERROR: [youtube] abc: Please sign in", flush=True)
    sys.exit(1)
ext = "mp3" if fmt_audio else "mp4"
path = out.replace("%(title).100s", "Mi cancion").replace("%(ext)s", ext)
open(path, "wb").write(b"x" * 2048)
'''


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ["HOME"] = self.tmp
        os.environ["APPDATA"] = self.tmp
        os.environ["XDG_CONFIG_HOME"] = self.tmp
        from konmusic import paths
        self.paths = paths
        self._orig = (paths.ytdlp_cmd, paths.find_ffmpeg)

    def tearDown(self):
        self.paths.ytdlp_cmd, self.paths.find_ffmpeg = self._orig

    def test_media_scan_and_sizes(self):
        from konmusic import media
        d = os.path.join(self.tmp, "m", "sub")
        os.makedirs(d)
        for n in ("a.mp3", "b.MKV", "c.txt"):
            open(os.path.join(d, n), "wb").write(b"1234")
        found = media.scan_folder(os.path.join(self.tmp, "m"))
        self.assertEqual(sorted(e["name"] for e in found), ["a", "b"])
        self.assertTrue([e for e in found if e["name"] == "b"][0]["video"])
        self.assertEqual(media.human_size(500), "500 B")
        self.assertEqual(media.human_size(1536), "1.5 KB")

    def test_config_persists_and_excludes(self):
        from konmusic.config import Config
        from konmusic import media
        f1 = os.path.join(self.tmp, "f1")
        os.makedirs(f1)
        for n in ("x.mp3", "y.mp3"):
            open(os.path.join(f1, n), "wb").write(b"1")
        cfg = Config(os.path.join(self.tmp, "c.json"))
        self.assertTrue(cfg.add_folder(f1))
        self.assertFalse(cfg.add_folder(f1))
        cfg.apply_scan(media.scan_folder(f1), {cfg.folders[0]})
        self.assertEqual(len(cfg.items), 2)
        cfg.remove_item(cfg.items[0]["path"])
        self.assertEqual(len(cfg.items), 1)
        # reabrir: recuerda carpetas, playlist y lo quitado
        cfg2 = Config(os.path.join(self.tmp, "c.json"))
        self.assertEqual(cfg2.folders, cfg.folders)
        self.assertEqual(len(cfg2.items), 1)
        self.assertEqual(len(cfg2.data["excluded"]), 1)
        # volver a analizar no vuelve a meter lo quitado hasta limpiar exclusiones
        cfg2.apply_scan(media.scan_folder(f1), set(cfg2.folders), replace_all=True)
        self.assertEqual(len(cfg2.items), 1)
        cfg2.clear_excluded()
        cfg2.apply_scan(media.scan_folder(f1), set(cfg2.folders), replace_all=True)
        self.assertEqual(len(cfg2.items), 2)
        cfg2.remove_folder(cfg2.folders[0])
        self.assertEqual(cfg2.items, [])

    def test_build_cmd_and_parsers(self):
        from konmusic import downloader as d
        job = d.Job("https://youtu.be/x", False, 1080, "mp4", 192)
        cmd = d.build_cmd(["yt-dlp"], job, "/tmp/o", "/bin/ffmpeg", None, "android_vr")
        self.assertIn("bv*[height<=1080]+ba/b[height<=1080]/b", cmd)
        self.assertIn("youtube:player_client=android_vr", cmd)
        self.assertEqual(cmd[-1], "https://youtu.be/x")
        a = d.build_cmd(["yt-dlp"], d.Job("u", True, 0, "mp3", 320), "/t")
        self.assertIn("-x", a)
        self.assertIn("320K", a)
        w = d.build_cmd(["yt-dlp"], d.Job("u", True, 0, "wav", 0), "/t")
        self.assertNotIn("--audio-quality", w)
        self.assertAlmostEqual(d.parse_progress("KM| 45.3%"), 0.453)
        self.assertIsNone(d.parse_progress("otra cosa"))
        self.assertIn("sign in", d.last_error(["x", "ERROR: Please sign in", "y"]))

    def test_download_flow_with_fake_ytdlp(self):
        from konmusic import downloader as d
        fake = os.path.join(self.tmp, "fake.py")
        open(fake, "w").write(FAKE)
        self.paths.ytdlp_cmd = lambda: [sys.executable, fake]
        self.paths.find_ffmpeg = lambda: None
        events = []
        done = threading.Event()
        dm = d.DownloadManager(lambda fn: fn(), lambda: None, lambda: (events.append("done"), done.set()))
        dm.enqueue("https://example.com/video", False, 720, "mp4", 192)
        self.assertTrue(done.wait(15))
        self.assertEqual(dm.jobs[0].status, "Completado")
        self.assertTrue(os.path.isfile(os.path.join(self.paths.videos_dir(), "Mi cancion.mp4")))
        # audio y nombre repetido -> no pisa archivos
        done.clear()
        dm.enqueue("https://example.com/a", True, 0, "mp3", 192)
        self.assertTrue(done.wait(15))
        self.assertTrue(os.path.isfile(os.path.join(self.paths.music_dir(), "Mi cancion.mp3")))
        done.clear()
        dm.enqueue("https://example.com/video", False, 720, "mp4", 192)
        self.assertTrue(done.wait(15))
        self.assertTrue(os.path.isfile(os.path.join(self.paths.videos_dir(), "Mi cancion (1).mp4")))

    def test_failure_reports_error(self):
        from konmusic import downloader as d
        fake = os.path.join(self.tmp, "fake.py")
        open(fake, "w").write(FAKE)
        self.paths.ytdlp_cmd = lambda: [sys.executable, fake]
        self.paths.find_ffmpeg = lambda: None
        dm = d.DownloadManager(lambda fn: fn(), lambda: None, lambda: None)
        job = dm.enqueue("https://example.com/FAILME", False, 720, "mp4", 192)
        for _ in range(100):
            if not job.active:
                break
            time.sleep(0.1)
        self.assertTrue(job.status.startswith("Error"))
        self.assertIn("sign in", job.status)


if __name__ == "__main__":
    unittest.main()


class SearchTests(unittest.TestCase):
    def test_search_url(self):
        from konmusic import websearch
        self.assertEqual(websearch.search_url(" Bohemian Rhapsody  letra "),
                         "https://www.google.com/search?q=Bohemian+Rhapsody++letra")
        self.assertTrue(websearch.search_url("canción ñ").startswith("https://www.google.com/search?q=canci%C3%B3n"))

    def test_make_cover(self):
        import subprocess
        import tempfile
        from konmusic import thumbs
        d = tempfile.mkdtemp()
        os.environ["XDG_CONFIG_HOME"] = d
        os.environ["APPDATA"] = d
        sin = os.path.join(d, "sin.mp3")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=1", sin], check=True)
        self.assertIsNone(thumbs.make_cover(sin))  # sin carátula -> se usará el gorila
        img = os.path.join(d, "c.jpg")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=300x300:d=1",
                        "-frames:v", "1", img], check=True)
        con = os.path.join(d, "con.mp3")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-i", sin, "-i", img, "-map", "0", "-map", "1",
                        "-c", "copy", "-id3v2_version", "3", con], check=True)
        self.assertTrue(thumbs.make_cover(con))


class RecognizeTests(unittest.TestCase):
    def test_wav_and_parse(self):
        from konmusic import recognize as r
        wav = r.make_wav(b"\x00\x01" * 1000)
        self.assertEqual(wav[:4], b"RIFF")
        self.assertEqual(wav[8:12], b"WAVE")
        found = r.parse_response({"status": "success", "result": {
            "artist": "Queen", "title": "Bohemian Rhapsody", "album": "A Night at the Opera",
            "release_date": "1975-10-31", "song_link": "https://lis.tn/x",
            "spotify": {"external_urls": {"spotify": "https://open.spotify.com/track/1"}},
            "apple_music": {"url": "https://music.apple.com/x"}}})
        self.assertIsNone(found[1])
        self.assertEqual((found[0]["title"], found[0]["year"], found[0]["spotify"]),
                         ("Bohemian Rhapsody", "1975", "https://open.spotify.com/track/1"))
        self.assertEqual(r.parse_response({"status": "success", "result": None}), (None, None))
        self.assertIn("límite", r.parse_response({"status": "error", "error": {"error_code": 901}})[1])
        self.assertEqual(r.parse_response({"status": "error", "error": {"error_code": 5, "error_message": "x"}})[1], "x")

    def test_recognize_against_fake_server(self):
        import http.server
        import json
        import threading
        from konmusic import recognize as r
        seen = {}

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers["Content-Length"])
                body = self.rfile.read(n)
                seen["ctype"] = self.headers["Content-Type"]
                seen["body"] = body
                ans = {"status": "success", "result": {"artist": "A", "title": "T", "release_date": "2000-01-01"}}
                out = json.dumps(ans).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        res, err = r.recognize(r.make_wav(b"\x00\x00" * 500), "MI_TOKEN", f"http://127.0.0.1:{srv.server_port}/")
        srv.shutdown()
        self.assertIsNone(err)
        self.assertEqual(res["title"], "T")
        self.assertTrue(seen["ctype"].startswith("multipart/form-data; boundary="))
        self.assertIn(b'name="api_token"\r\n\r\nMI_TOKEN', seen["body"])
        self.assertIn(b'name="file"; filename="rec.wav"', seen["body"])
        self.assertIn(b"RIFF", seen["body"])
        # sin servidor -> mensaje de conexión, no excepción
        res2, err2 = r.recognize(b"x", "", "http://127.0.0.1:9/")
        self.assertIsNone(res2)
        self.assertTrue(err2)

    def test_record_with_fake_microphone(self):
        import types
        from konmusic import recognize as r

        class Stream:
            def __init__(self, **kw):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n):
                return (b"\x00\x00" * n, False)

        fake = types.ModuleType("sounddevice")
        fake.RawInputStream = Stream
        sys.modules["sounddevice"] = fake
        try:
            prog = []
            pcm = r.record(1, prog.append, threading.Event())
            self.assertEqual(len(pcm), r.RATE * 2)
            self.assertAlmostEqual(prog[-1], 1.0)
            ev = threading.Event()
            ev.set()
            self.assertIsNone(r.record(1, lambda p: None, ev))
        finally:
            del sys.modules["sounddevice"]
