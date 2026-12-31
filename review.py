"""Local review page: play the video next to the transcript and fix lines in place."""

import json
import mimetypes
import os
import re
import secrets
import shutil
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "transcripts"
MEDIA = ROOT / "recordings"
INFO = ROOT / "review"  # doubtful words, and untouched originals
CORRECTIONS = ROOT / "corrections.txt"

STAMP = re.compile(r"(\d+):(\d\d):(\d\d),(\d{3}) --> (\d+):(\d\d):(\d\d),(\d{3})")


def clock(seconds, millis=False):
    ms = max(0, round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}" if millis else f"{h:02}:{m:02}:{s:02}"


def replace_file(path, text):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8-sig")
    os.replace(tmp, path)


def write_transcript(stem, lines):
    """lines: [(start, end, text)] -> transcripts/<stem>.txt and .srt"""
    OUT.mkdir(exist_ok=True)
    txt, srt = OUT / f"{stem}.txt", OUT / f"{stem}.srt"
    replace_file(txt, "".join(f"[{clock(a)} - {clock(b)}] {t}\n" for a, b, t in lines))
    replace_file(srt, "".join(
        f"{i}\n{clock(a, True)} --> {clock(b, True)}\n{t}\n\n" for i, (a, b, t) in enumerate(lines, 1)))
    return txt, srt


def read_transcript(stem):
    srt, txt = OUT / f"{stem}.srt", OUT / f"{stem}.txt"
    lines = []
    for block in re.split(r"\n\s*\n", srt.read_text(encoding="utf-8-sig")):
        rows = block.strip().split("\n")
        m = next((STAMP.match(r) for r in rows[:2] if STAMP.match(r)), None)
        if m:
            n = [int(x) for x in m.groups()]
            at = lambda h, mi, s, ms: h * 3600 + mi * 60 + s + ms / 1000
            text = " ".join(r for r in rows if not STAMP.match(r))
            lines.append([at(*n[:4]), at(*n[4:]), re.sub(r"^\d+ ", "", text, count=1)])
    # The .txt may have been corrected by hand in an editor: keep those edits.
    if txt.exists() and txt.stat().st_mtime > srt.stat().st_mtime + 1:
        rows = [r for r in txt.read_text(encoding="utf-8-sig").splitlines() if r.strip()]
        if len(rows) == len(lines):
            for line, row in zip(lines, rows):
                line[2] = re.sub(r"^\[[^\]]*\]\s*", "", row)
    return lines


def stems():
    found = sorted(OUT.glob("*.srt"), key=lambda p: p.stat().st_mtime, reverse=True)
    return [p.name[:-4] for p in found]


def version(stem):
    return max(p.stat().st_mtime_ns for p in (OUT / f"{stem}.srt", OUT / f"{stem}.txt") if p.exists())


def info(stem):
    base = stem.removesuffix(".corrected")
    path = INFO / f"{base}.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not (data.get("media") and Path(data["media"]).is_file()):
        data["media"] = next((str(p) for p in MEDIA.iterdir() if p.stem == base), None) if MEDIA.exists() else None
    return data


def unused(stem):
    """A name that will not overwrite a transcript somebody has corrected."""
    name, n = stem, 1
    while True:
        srt, txt = OUT / f"{name}.srt", OUT / f"{name}.txt"
        by_hand = srt.exists() and txt.exists() and txt.stat().st_mtime > srt.stat().st_mtime + 1
        if not by_hand and not (srt.exists() and (INFO / "original" / f"{name}.srt").exists()):
            return name
        n += 1
        name = f"{stem} ({n})"


def save_info(stem, **data):
    INFO.mkdir(exist_ok=True)
    (INFO / f"{stem}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def add_correction(wrong, right):
    wrong, right = wrong.strip(), right.strip()
    if not wrong or not right or wrong == right or wrong.startswith("#") or re.search(r"[=\r\n]", wrong + right):
        raise ValueError("Those words cannot be saved as a correction.")
    old = CORRECTIONS.read_text(encoding="utf-8-sig") if CORRECTIONS.exists() else ""
    keep = [r for r in old.splitlines() if r.startswith("#") or r.partition("=")[0].strip() != wrong]
    replace_file(CORRECTIONS, "\n".join([*keep, f"{wrong} = {right}"]) + "\n")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    token = ""

    def log_message(self, *args):
        pass

    def reply(self, body, kind="application/json", status=200):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def allowed(self, query):
        """Only this page may talk to the server, not other sites in the browser."""
        host = f"localhost:{self.server.server_port}"
        return self.headers.get("Host") == host and secrets.compare_digest(
            query.get("key", [""])[0].encode(), self.token.encode())

    def do_GET(self):
        url = urlparse(self.path)
        query = parse_qs(url.query)
        if not self.allowed(query):
            return self.reply({"error": "Open this page from review.bat."}, status=403)
        if url.path == "/":
            return self.reply((ROOT / "review.html").read_bytes(), "text/html; charset=utf-8")
        names = stems()
        stem = query.get("name", names[:1])[0] if names else None
        if stem not in names:
            return self.reply({"error": "No such transcript."}, status=404)
        if url.path == "/data":
            extra = info(stem)
            return self.reply({
                "name": stem, "names": names, "version": str(version(stem)), "lines": read_transcript(stem),
                "media": bool(extra["media"]), "doubts": extra.get("doubts", []),
                "offset": extra.get("offset", 0),
            })
        if url.path == "/media" and (media := info(stem)["media"]):
            return self.send_media(Path(media))
        self.reply({"error": "Not found."}, status=404)

    def send_media(self, path):
        size = path.stat().st_size
        m = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
        start = int(m[1]) if m else 0
        end = min(int(m[2]) if m and m[2] else size - 1, size - 1)
        if start > end:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            return self.end_headers()
        self.send_response(206 if m else 200)
        self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if m:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            try:
                while left > 0 and (chunk := f.read(min(left, 1 << 16))):
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except ConnectionError:
                self.close_connection = True  # the browser skipped elsewhere

    def do_POST(self):
        url = urlparse(self.path)
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if not self.allowed(parse_qs(url.query)):
            return self.reply({"error": "Not allowed."}, status=403)
        try:
            data = json.loads(body)
            if url.path == "/correction":
                add_correction(data["wrong"], data["right"])
                return self.reply({"ok": True})
            if url.path == "/save":
                stem = data["name"]
                if stem not in stems():
                    return self.reply({"error": "No such transcript."}, status=404)
                if str(version(stem)) != data["version"]:
                    return self.reply({"error": "This transcript was changed somewhere else. Reload the page."}, status=409)
                lines = [(float(a), float(b), " ".join(str(t).split())) for a, b, t in data["lines"]]
                backup = INFO / "original"
                backup.mkdir(parents=True, exist_ok=True)
                for kind in ("txt", "srt"):
                    source, copy = OUT / f"{stem}.{kind}", backup / f"{stem}.{kind}"
                    if source.exists() and not copy.exists():
                        shutil.copy2(source, copy)
                write_transcript(stem, [x for x in lines if x[2]])
                return self.reply({"version": str(version(stem))})
        except (ValueError, KeyError, TypeError) as e:
            return self.reply({"error": str(e)}, status=400)
        except OSError as e:
            return self.reply({"error": f"Could not save: {e}"}, status=500)
        self.reply({"error": "Not found."}, status=404)


def serve(stem=None, open_browser=True):
    if not stems():
        raise SystemExit("There are no transcripts yet.")
    Handler.token = secrets.token_urlsafe(16)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    from urllib.parse import quote
    link = f"http://localhost:{server.server_port}/?key={Handler.token}" + (f"&name={quote(stem)}" if stem else "")
    print(f"\nReview page: {link}\nKeep this window open while you edit. Close it when you are done.", flush=True)
    if open_browser:
        webbrowser.open(link)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
