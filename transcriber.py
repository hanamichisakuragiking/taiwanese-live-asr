"""Write a timestamped transcript of a YouTube video, or of whatever the PC is playing.

    uv run transcriber.py youtube <link>         # link optional: uses the copied one
    uv run transcriber.py record                 # Taiwanese Mandarin (+ English)
    uv run transcriber.py record --lang taigi    # Taiwanese Hokkien
    uv run transcriber.py file some_audio.mp4       # transcribe an existing file

Speech recognition runs locally; audio never leaves the machine.
"""

import argparse
import msvcrt
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from datetime import datetime
from pathlib import Path

import numpy as np

import review
from review import clock

ROOT = Path(__file__).resolve().parent
CORRECTIONS = ROOT / "corrections.txt"
SAMPLE_RATE = 16_000

# name -> (folder, Hugging Face repo, pinned revision)
MODELS = {
    "taigi": (
        "breeze-asr-26",
        "SoybeanMilk/faster-whisper-Breeze-ASR-26",
        "7dd82ac4750ce34bd1ca1d0951bb7ee249e38faa",
    ),
    "mandarin": (
        "breeze-asr-25",
        "SoybeanMilk/faster-whisper-Breeze-ASR-25",
        "85be11de5f67aaa6a92e931622f1c2b55cc1dd3a",
    ),
}

# Hesitant little words that are rarely worth checking.
FILLERS = set("那 的 啊 呢 就 也 都 了 吧 嗯 您 你 我 他 她 做 來 在 有 是 說 會 這 這個 那個 那我們 但是 因為 所以 其實 然後 就是".split())

AUDIBLE = 60  # int16 peak (about -55 dBFS) that counts as "something is playing"


def parse_offset(text):
    """'90', '12:30' or '1:02:03' -> seconds."""
    try:
        parts = [float(p) for p in text.split(":")]
    except ValueError:
        parts = []
    if not 1 <= len(parts) <= 3 or min(parts) < 0:
        raise argparse.ArgumentTypeError(f"not a time: {text!r} (use 90, 12:30 or 1:02:03)")
    total = 0.0
    for p in parts:
        total = total * 60 + p
    return total


# --------------------------------------------------------------- recording


def stop_requested():
    while msvcrt.kbhit():
        if msvcrt.getwch() in "\r\n":
            return True
    return False


def record(path, max_seconds=None):
    """Record the default speakers to `path`. Returns seconds recorded.

    The clock starts at the first audible sound, so 00:00:00 is when the video
    started playing, not when this program was launched.
    """
    import pyaudiowpatch as pyaudio

    chunks = queue.Queue()

    def on_audio(data, frames, time_info, status):
        chunks.put(data)
        return None, pyaudio.paContinue

    with pyaudio.PyAudio() as pa:
        device = pa.get_default_wasapi_loopback()
        rate, channels = int(device["defaultSampleRate"]), device["maxInputChannels"]
        print(f"Listening to: {device['name']}")
        print("Play the video now. Press Enter here to stop.\n")

        started = None
        written = 0  # frames
        last_data = last_status = launched = time.monotonic()
        peak = 0

        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(channels)
            wav.setsampwidth(2)
            wav.setframerate(rate)
            stream = pa.open(
                format=pyaudio.paInt16,
                channels=channels,
                rate=rate,
                input=True,
                input_device_index=device["index"],
                frames_per_buffer=rate // 20,
                stream_callback=on_audio,
            )
            try:
                while True:
                    try:
                        data = chunks.get(timeout=0.1)
                    except queue.Empty:
                        data = None
                    now = time.monotonic()
                    if data:
                        last_data = now
                        chunk_peak = int(np.abs(np.frombuffer(data, np.int16).astype(np.int32)).max())
                        peak = max(peak, chunk_peak)
                        if started is None and chunk_peak >= AUDIBLE:
                            started = now
                        if started is not None:
                            wav.writeframes(data)
                            written += len(data) // (2 * channels)
                    elif started is not None and now - last_data > 0.3:
                        # Windows sends nothing at all while nothing plays:
                        # fill with silence so the timeline stays true.
                        gap = int((now - started) * rate) - written
                        if gap > 0:
                            wav.writeframes(bytes(gap * 2 * channels))
                            written += gap

                    if now - last_status > 0.25:
                        bar = "#" * min(20, int(20 * (peak / 32768) ** 0.5))
                        state = f"REC {clock(written / rate)}" if started else "waiting for sound"
                        print(f"\r{state}  [{bar:<20}]", end="", flush=True)
                        last_status, peak = now, 0
                    if stop_requested():
                        break
                    if max_seconds and now - (started or launched) >= max_seconds:
                        break
            except KeyboardInterrupt:
                pass
            finally:
                stream.stop_stream()
                stream.close()
    print()
    return written / rate


# ----------------------------------------------------------------- youtube


def copied_link():
    """The YouTube link on the clipboard, or None."""
    text = subprocess.run(
        ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
        capture_output=True, text=True, errors="replace",
    ).stdout or ""
    m = re.search(r"https?://(?:[\w-]+\.)*(?:youtube\.com|youtu\.be)/\S+", text)
    return m.group(0) if m else None


def youtube(link, lang):
    """Transcribe a video from its own audio track, so times match the video exactly."""
    import yt_dlp

    link = link or copied_link() or input("Paste the YouTube link: ").strip()
    if not link.startswith(("http://", "https://")):
        sys.exit(f"Not a link: {link!r}")
    with tempfile.TemporaryDirectory() as tmp:
        options = {
            # A small video that every browser plays; sound alone if there is none.
            "format": "bv*[height<=480][vcodec^=avc1]+ba[ext=m4a]/b[height<=480]/bv*[height<=480]+ba/ba/b",
            "merge_output_format": "mp4/mkv",
            "outtmpl": str(Path(tmp) / "video.%(ext)s"),
            "noplaylist": True,
            "extract_flat": "in_playlist",  # do not crawl a whole playlist
            "js_runtimes": {"node": {}},
            "quiet": True,
            "no_warnings": True,
        }
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(link, download=False)
                if info.get("_type") in ("playlist", "multi_video"):
                    sys.exit("That is a playlist or channel. Copy the link of a single video.")
                if info.get("live_status") in ("is_live", "is_upcoming"):
                    sys.exit("That video is live. Use record.bat for live streams.")
                print(f"Video: {info['title']}\nGetting the video...")
                ydl.extract_info(link)
        except yt_dlp.utils.DownloadError as e:
            sys.exit(f"Could not get the video: {e}\nYou can still use record.bat while it plays.")
        video = next(Path(tmp).glob("video.*"))
        title = yt_dlp.utils.sanitize_filename(info["title"])[:80].strip(" .")
        stem = f"{title} [{info['id']}]"
        folder = ROOT / "recordings"
        folder.mkdir(exist_ok=True)
        kept = folder / f"{stem}{video.suffix}"
        shutil.move(video, kept)  # lets the review page work offline
    return transcribe(kept, lang, stem=stem)


# ----------------------------------------------------------- transcription


def load_corrections():
    """Lines of `wrong = right` from corrections.txt, longest first."""
    pairs = []
    if CORRECTIONS.exists():
        for line in CORRECTIONS.read_text(encoding="utf-8-sig").splitlines():
            wrong, eq, right = line.partition("=")
            if eq and wrong.strip() and not line.lstrip().startswith("#"):
                pairs.append((wrong.strip(), right.strip()))
    return sorted(pairs, key=lambda p: -len(p[0]))


def load_model(lang):
    # CTranslate2 finds the pip-installed CUDA libraries through PATH.
    nvidia = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia"
    dirs = [str(p) for p in nvidia.glob("*/bin")]
    os.environ["PATH"] = os.pathsep.join(dirs + [os.environ["PATH"]])

    from faster_whisper import WhisperModel

    folder, repo, revision = MODELS[lang]
    path = ROOT / "models" / folder
    if not (path / "model.bin").exists():
        from huggingface_hub import snapshot_download

        print(f"Downloading the {lang} model (3 GB, first time only)...")
        snapshot_download(repo, revision=revision, local_dir=path)
    return WhisperModel(str(path), device="cuda", compute_type="float16")


def speech_times(seg):
    """Start and end of a line, not counting a stray word across a long silence.

    Silence and music are cut out before recognition, so the first or last word of a
    line can land on the wrong side of a cut and stretch the line over all of it.
    """
    words = seg.words or []
    start, end = seg.start, seg.end
    for i in range(1, len(words)):
        if words[i].start - words[i - 1].end > 3:
            before = len("".join(w.word for w in words[:i]).strip())
            after = len("".join(w.word for w in words[i:]).strip())
            if before <= 2 < after:
                start = words[i].start
            elif after <= 2 < before:
                end = min(end, words[i - 1].end)
    return (start, end) if start < end else (seg.start, seg.end)


def transcribe(audio_path, lang, offset=0.0, stem=None):
    from faster_whisper import decode_audio

    audio = decode_audio(str(audio_path), sampling_rate=SAMPLE_RATE)
    print(f"Transcribing {clock(len(audio) / SAMPLE_RATE)} of audio ({lang})...\n")
    model = load_model(lang)
    segments, _ = model.transcribe(
        audio,
        language="zh",
        beam_size=5,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 500},
        condition_on_previous_text=False,  # stops one mistake repeating for minutes
        word_timestamps=True,
    )

    stem = stem or Path(audio_path).stem
    corrections = load_corrections()
    lines, doubts = [], []
    for seg in segments:
        text = seg.text.strip()
        for wrong, right in corrections:
            text = text.replace(wrong, right)
        if not text:
            continue
        start, end = speech_times(seg)
        lines.append((start + offset, end + offset, text))
        print(f"[{clock(lines[-1][0])} - {clock(lines[-1][1])}] {text}", flush=True)
        doubts += [
            (round(min(max((w.start + w.end) / 2, start), end) + offset, 2), w.word.strip())
            for w in seg.words or []
            if w.probability < 0.6 and "\ufffd" not in w.word and w.word.strip() not in FILLERS
        ]
    if not lines:
        print("\nNo speech found.")
        return None
    stem = review.unused(stem)
    txt, srt = review.write_transcript(stem, lines)
    review.save_info(stem, doubts=doubts, offset=offset, media=str(Path(audio_path).resolve()))
    print(f"\n{len(lines)} lines saved to:\n  {txt}\n  {srt}")
    return stem


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--lang", choices=MODELS, default="mandarin",
                        help="mandarin = Taiwanese Mandarin + English (default); taigi = Taiwanese Hokkien")
    common.add_argument("--offset", type=parse_offset, default=0.0, metavar="TIME",
                        help="video position where the audio starts, e.g. 12:30")
    common.add_argument("--no-review", action="store_true", help="do not open the review page afterwards")
    parser = argparse.ArgumentParser(description="Transcribe Taiwanese audio with a timeline.")
    sub = parser.add_subparsers(dest="command", required=True)
    rec = sub.add_parser("record", parents=[common], help="record PC audio, then transcribe")
    rec.add_argument("--seconds", type=float, help="stop automatically after this long")
    yt = sub.add_parser("youtube", help="transcribe a YouTube video from its link")
    yt.add_argument("link", nargs="?", help="default: the link you last copied")
    yt.add_argument("--lang", choices=MODELS, default="mandarin")
    yt.add_argument("--no-review", action="store_true")
    f = sub.add_parser("file", parents=[common], help="transcribe an audio/video file")
    f.add_argument("path", type=Path)
    sub.add_parser("review", help="correct transcripts next to the video or audio")
    args = parser.parse_args()

    if args.command == "review":
        return review.serve()
    if args.command == "youtube":
        stem = youtube(args.link, args.lang)
    elif args.command == "file":
        if not args.path.is_file():
            sys.exit(f"No such file: {args.path}")
        stem = transcribe(args.path, args.lang, args.offset)
    else:
        folder = ROOT / "recordings"
        folder.mkdir(exist_ok=True)
        path = folder / f"{datetime.now():%Y-%m-%d_%H-%M-%S}.wav"
        if record(path, args.seconds) == 0:
            path.unlink()
            sys.exit("Nothing was playing, so nothing was recorded.")
        print(f"Recording saved: {path}")
        stem = transcribe(path, args.lang, args.offset)
    if stem and not args.no_review:
        review.serve(stem)


if __name__ == "__main__":
    main()
