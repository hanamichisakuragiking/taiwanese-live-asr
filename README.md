# Taiwanese audio transcriber

Writes a transcript with a timeline for a YouTube video, or for whatever this PC is
playing. Speech recognition runs entirely on the local GPU; the internet is only used to
fetch the video.

See [`examples/example.txt`](examples/example.txt) and [`examples/example.srt`](examples/example.srt)
for what the output looks like (made-up text).

## Speech models

The language option picks the model. **Breeze-ASR-25 is the default.**

| | Breeze-ASR-25 (default) | Breeze-ASR-26 |
|---|---|---|
| Option | `--lang mandarin` | `--lang taigi` |
| For | Taiwanese Mandarin, also mixed with English | Taiwanese Hokkien / 台語 |
| Writes | Traditional Chinese and English | Mandarin characters, not 台語正字 |
| Original model | [MediaTek-Research/Breeze-ASR-25](https://huggingface.co/MediaTek-Research/Breeze-ASR-25) | [MediaTek-Research/Breeze-ASR-26](https://huggingface.co/MediaTek-Research/Breeze-ASR-26) |
| Version used here | [SoybeanMilk/faster-whisper-Breeze-ASR-25](https://huggingface.co/SoybeanMilk/faster-whisper-Breeze-ASR-25) | [SoybeanMilk/faster-whisper-Breeze-ASR-26](https://huggingface.co/SoybeanMilk/faster-whisper-Breeze-ASR-26) |
| License | Apache 2.0 | Apache 2.0 |

Breeze-ASR-25 was chosen because it is tuned for Taiwanese Mandarin and for switching between Chinese and English
mid-sentence. Both models are fine-tuned from OpenAI's Whisper large-v2. The exact
versions are pinned in `MODELS` in `transcriber.py`.

Neither model translates: English speech is written in English.

### Inference engine

The engine that runs the model is [CTranslate2](https://github.com/OpenNMT/CTranslate2), written in C++. Python only
controls it:

| Layer | Job |
|---|---|
| `transcriber.py` (Python) | Gets the audio, starts the transcription, saves the text and times |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (Python) | Finds the speech, prepares the audio, turns the model's output into timed lines |
| CTranslate2 (C++) | Runs the model's calculations |
| NVIDIA CUDA libraries | Carry out those calculations on the GPU |

There is no separate engine to install or keep running, such as Ollama. These are all installed as Python packages, and
the model is only in GPU memory while the program is open. CTranslate2 needs models in its own format, which is why
this project downloads converted copies of the MediaTek models.

## Prerequisites

| Needed | Why |
|---|---|
| Windows, 64-bit | Records PC sound through Windows' own audio system |
| NVIDIA GPU with a current driver | Runs the speech model. Tested only on an RTX 3090 (24 GB) |
| [uv](https://docs.astral.sh/uv/) | Installs Python 3.12 and all Python packages for you |
| [ffmpeg](https://ffmpeg.org/) | YouTube links only: joins the video and its sound |
| [Node.js](https://nodejs.org/) 22 or newer | YouTube links only: needed by the downloader, yt-dlp |
| About 6 GB of free disk space | Python packages and the default model, plus room for your videos |

With [Chocolatey](https://chocolatey.org/), in a terminal opened as administrator:

    choco install git uv ffmpeg nodejs-lts -y

**Not needed:** Ollama or any other chat model, Python, the CUDA Toolkit, or an API key. The CUDA libraries are
installed along with the Python packages.

## Setup

    git clone https://github.com/hanamichisakuragiking/taiwanese-live-asr.git

Then double-click one of the `.bat` files in the folder. The first run installs the Python packages and downloads
the speech model (about 3 GB), so it takes a while. After that, only fetching YouTube videos needs the internet.

## YouTube video

1. Copy the video's link.
2. Double-click `youtube.bat`. No need to play the video.

Times match the video. The transcript is saved in `transcripts/`, a small copy of the video in
`recordings/`, and the review page opens.

## Correcting a transcript

The review page opens after each transcription; `review.bat` reopens it for any transcript.

Everything works from the keyboard, with vim-style keys between lines. The page lists all the keys; these are the
main ones:

| Between lines | What it does |
|---|---|
| **j** / **k** | Next / previous line, and hear it |
| **i** / **a** | Edit at the start / end of the line (**Esc** saves and leaves it) |
| **cc** / **dd** | Retype / delete the line |
| **.** / **u** | Make the same fix in the other lines / undo |
| **w** / **b** | Next / previous doubtful line |
| **/** then **n** / **N** | Search |
| **s** (or **Alt R** at any time) | Playback speed: 1, 1.5, 2, 2.5, 3 |
| **v** (or **Alt V** at any time) | Preview on / off: the subtitles show on the video, next to the transcript. All the other keys still work, and edits show as you type |
| **Space**, **h**, **l** | Play or pause, back 2 seconds, forward 2 seconds |

| While editing | What it does |
|---|---|
| **Enter** | Save and go to the next line (**Shift Enter**: previous) |
| **Tab** / **Esc** | Hear the line again / save and leave the line |
| **Alt K**, **Alt J**, **Alt L** | Pause or play, back 2 seconds, forward 2 seconds |
| **Alt N** | Go to the next doubtful line |
| **Alt A** / **Alt S** | Make the same fix in the other lines / in future videos |
| **Alt [** / **Alt ]** | The line starts / ends at the moment you are hearing |
| **Alt Z** | Undo |

- Highlighted words are ones the model was unsure of. It can also be wrong without knowing it.
- After a fix, the page offers to change the same word in other lines, or in future videos.
- Edits save straight into the `.txt` and `.srt`. The first version is kept in `review/original/`.

## Fixing words it keeps getting wrong

Add them to `corrections.txt` as `wrong = right`. The review page creates the file for you, or copy
`corrections.example.txt`. They are applied to every new transcript.

## Record PC sound (live streams, other apps)

1. Double-click `record.bat` (or run `uv run transcriber.py record`).
2. Play the video. Recording starts at the first sound, so `00:00:00` is the start of the video.
3. Press **Enter** when finished. The transcript is saved in `transcripts/` as `.txt` and `.srt`.

| Option | Meaning |
|---|---|
| `--lang taigi` | Use the Taiwanese Hokkien model instead of the default |
| `--offset 12:30` | You started the video at 12:30, so shift the timeline to match |

Transcribe an existing file, or redo a recording in the other language:

    uv run transcriber.py file recordings\2026-12-30_23-50-00.wav --lang taigi

## Good to know

- The Taigi model's authors report about 30% character error on their benchmark, so expect to
  correct some of it.
- *All* PC sound is recorded, so mute notifications and other tabs.
- Pausing, seeking, ads or changing playback speed shifts the timeline away from the video's.
- Changing the output device (e.g. plugging in headphones) mid-recording loses the sound after it.
- Each model is about 3 GB and is downloaded into `models/` on first use.
- Recordings are kept in `recordings/` (about 0.6-0.7 GB per hour); delete them when done.
