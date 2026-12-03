import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import downloads
import storage
import youtube
from engine import Transcriber, process_media, result_text
from platforms import MediaError, Platforms
from storage import Store, run_batch


VIDEO_ID = "jNQXAC9IVRw"
URL = f"https://www.youtube.com/watch?v={VIDEO_ID}"
CAPTIONS = "https://www.youtube.com/api/timedtext"


def test_youtube_urls_are_canonicalized_before_resolving(monkeypatch):
    calls = []

    def info(_platform, url, _cancel):
        calls.append(url)
        return {"title": "YouTube 测试"}, 19

    monkeypatch.setattr(youtube, "youtube_info", info)
    inputs = f"https://youtu.be/{VIDEO_ID}?si=abc\n{URL}&list=PL123\nhttps://m.youtube.com/shorts/{VIDEO_ID}"
    items, duplicates = Platforms().resolve(inputs, [], lambda: False)
    assert duplicates == 2 and calls == [URL]
    assert [(item.key, item.source, item.ref) for item in items] == [(f"youtube:{VIDEO_ID}", "YouTube", URL)]
    for invalid in ("https://www.youtube.com/playlist?list=PL123", f"https://www.youtube.com.example.org/?v={VIDEO_ID}",
                    f"https://www.youtube.com:443/watch?v={VIDEO_ID}", f"https://abc@www.youtube.com/watch?v={VIDEO_ID}"):
        with pytest.raises(MediaError):
            youtube.canonical_youtube(invalid)


def test_title_without_streams_does_not_hide_youtube_rate_limit(monkeypatch):
    monkeypatch.setattr(youtube, "youtube_command", lambda _platform: ["yt-dlp"])
    warning = ("WARNING: Unable to download webpage: HTTP Error 429: Too Many Requests\n"
               "WARNING: Sign in to confirm you’re not a bot\n")
    partial = {"id": VIDEO_ID, "title": "Title from fallback metadata"}
    response = [warning + json.dumps(partial)]
    monkeypatch.setattr(downloads, "run_process", lambda *_a, **_kw: response[0])
    items, _ = Platforms().resolve(URL, [], lambda: False)
    assert len(items) == 1 and "人机验证" in items[0].error

    # A warning from one request must not hide a usable format from another.
    response[0] = warning + json.dumps(partial | {"format_id": "18", "duration": 19})
    items, _ = Platforms().resolve(URL, [], lambda: False)
    assert not items[0].error and items[0].duration == 19


def test_youtube_prefers_bundled_node_over_system_copy(tmp_path, monkeypatch):
    module = tmp_path / "playwright"
    bundled = module / "driver" / ("node.exe" if youtube.os.name == "nt" else "node")
    bundled.parent.mkdir(parents=True)
    bundled.touch()
    monkeypatch.setattr(youtube.importlib.util, "find_spec", lambda _name: SimpleNamespace(origin=str(module / "__init__.py")))
    monkeypatch.setattr(youtube.shutil, "which", lambda _name: "/path/to/old/node")
    args = youtube.youtube_command(Platforms(ytdlp="yt-dlp"))
    assert args[args.index("--js-runtimes") + 1] == f"node:{bundled}"


@pytest.mark.parametrize(("message", "code"), [
    ("ERROR: unable to download video data: HTTP Error 403: Forbidden", "youtube_forbidden"),
    ("ERROR: This is a private video. Sign in if you've been granted access", "restricted"),
    ("ERROR: The connection timed out", "network"),
    ("ERROR: Sign in to confirm you’re not a bot", "youtube_rate_limit"),
])
def test_youtube_error_distinguishes_request_failures(message, code):
    assert youtube.youtube_error(message).code == code


def test_original_caption_creates_transcript_and_recovers_subtitle_export(tmp_path, monkeypatch):
    info = {
        "automatic_captions": {"en-orig": [{"url": f"{CAPTIONS}?lang=en", "ext": "json3"}]},
        "subtitles": {
            "es": [{"url": f"{CAPTIONS}?lang=es", "ext": "vtt"}],
            "en": [{"url": f"{CAPTIONS}?lang=en&kind=human", "ext": "json3"}],
        },
    }
    platform = Platforms()
    monkeypatch.setattr(youtube, "youtube_info", lambda *_a, **_kw: (info | {"title": "字幕测试"}, 19))
    seen = []

    def subtitle_body(track):
        seen.append(track["url"])
        return json.dumps({"events": [{"tStartMs": 1250, "dDurationMs": 1500,
                                       "segs": [{"utf8": "English caption."}]}]})

    monkeypatch.setattr(platform, "subtitle_body", subtitle_body)
    media = platform.resolve_one(URL)[0]
    transcriber = Transcriber(tmp_path)
    monkeypatch.setattr(transcriber, "transcribe", lambda *_a, **_kw: pytest.fail("platform captions should skip speech recognition"))
    result = process_media(platform, transcriber, None, media, {"model": "small"}, tmp_path,
                           lambda *_: None, lambda: False)
    assert result_text(result) == "English caption."

    output = tmp_path / "export"
    store = Store(tmp_path / "state.sqlite3")
    batch = store.create([media], {"kind": "download", "download_mode": "subtitles", "root": str(output)})
    job = store.list_jobs(batch)[0]["id"]

    def run():
        run_batch(store, batch, job, "", platform, transcriber, None, tmp_path, lambda: None, lambda: False)

    with monkeypatch.context() as temporary:
        def denied(*_args):
            raise PermissionError
        temporary.setattr(storage, "publish_video", denied)
        run()
    assert store.item(job)["status"] == "save_pending"
    assert seen == [f"{CAPTIONS}?lang=en&kind=human"] * 2

    store.prepare_retry(batch, job)
    run()
    result = store.item(job)
    assert result["status"] == "done" and len(seen) == 2
    assert (Path(result["destination"]) / "字幕.srt").read_text(encoding="utf-8-sig") == (
        "1\n00:00:01,250 --> 00:00:02,750\nEnglish caption.\n"
    )


def test_youtube_missing_subtitle_does_not_download_audio(tmp_path, monkeypatch):
    monkeypatch.setattr(youtube, "youtube_info", lambda *_a, **_kw: ({"title": "无字幕"}, 19))
    monkeypatch.setattr(downloads, "fetch_youtube", lambda *_a: pytest.fail("subtitle-only job downloaded media"))
    platform = Platforms()
    with pytest.raises(MediaError) as error:
        downloads.download_video(platform, None, platform.resolve_one(URL)[0],
                                 {"_job_id": 1, "download_mode": "subtitles"}, tmp_path,
                                 lambda *_: None, lambda: False)
    assert error.value.code == "no_subtitle"
    assert not list(tmp_path.iterdir())
