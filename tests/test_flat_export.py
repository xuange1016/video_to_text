import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import storage
from engine import Segment, export_contents, export_result, result_payload
from platforms import Media
from storage import Store, run_batch


@pytest.mark.parametrize("fmt,extensions", [
    ("txt", {".txt"}), ("srt", {".srt"}), ("both", {".txt", ".srt"}),
])
def test_flat_exports_are_title_named_and_retry_without_duplicates(tmp_path, fmt, extensions):
    files = export_contents(result_payload([Segment(0, 1.25, "完整文案。")], "语音转写"), fmt)
    remembered = []
    destination = export_result(str(tmp_path), "教程.第一节", "id", files, "", remembered.append, "flat")
    assert Path(destination).is_file() and Path(destination).parent == tmp_path
    assert {path.name for path in tmp_path.iterdir()} == {"教程.第一节" + ext for ext in extensions}
    assert (tmp_path / ("教程.第一节" + next(iter(extensions)))).read_bytes().startswith(b"\xef\xbb\xbf")
    assert export_result(str(tmp_path), "教程.第一节", "id", files, destination, remembered.append, "flat") == destination
    assert len(list(tmp_path.iterdir())) == len(extensions)
    if fmt == "both":
        (tmp_path / "教程.第一节.srt").unlink()
        assert export_result(str(tmp_path), "教程.第一节", "id", files, destination, remembered.append, "flat") == destination
        assert "00:00:01,250" in (tmp_path / "教程.第一节.srt").read_text(encoding="utf-8-sig")


def test_parallel_same_title_exports_preserve_existing_files_and_keep_pairs_together(tmp_path):
    existing = tmp_path / "同名标题.txt"
    existing.write_text("已有文案，不能覆盖。", encoding="utf-8")

    def publish(number):
        files = export_contents(result_payload([Segment(0, 1, f"第{number}条。")], "语音转写"), "both")
        return export_result(str(tmp_path), "同名标题", "同一个来源", files, "", lambda _: None, "flat")

    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(publish, range(3)))
    assert len(set(results)) == 3
    assert existing.read_text(encoding="utf-8") == "已有文案，不能覆盖。"
    assert len(list(tmp_path.iterdir())) == 7 and all(path.is_file() for path in tmp_path.iterdir())
    for number, destination in enumerate(results):
        txt = Path(destination)
        assert txt.read_text(encoding="utf-8-sig") == f"第{number}条。"
        assert f"第{number}条。" in txt.with_suffix(".srt").read_text(encoding="utf-8-sig")


@pytest.mark.parametrize("write_error", [PermissionError, UnicodeError])
def test_flat_save_failure_rolls_back_partial_pair_and_resumes_without_transcribing(tmp_path, monkeypatch, write_error):
    root = tmp_path / "集中导出"
    store = Store(tmp_path / "tasks.sqlite3")
    batch = store.create([Media("local:a", "本地文件", "测试视频", "a")],
                         {"root": str(root), "model": "small", "format": "both", "save_mode": "flat"})
    job = store.list_jobs(batch)[0]["id"]
    calls = []

    def process(*_args):
        calls.append(True)
        return result_payload([Segment(0, 1, "重试保留原结果。")], "语音转写")

    monkeypatch.setattr(storage, "process_media", process)
    original_open = Path.open
    fail = [True]

    def fail_subtitle(path, *args, **kwargs):
        if path.suffix == ".srt" and args and args[0] == "x" and fail[0]:
            fail[0] = False
            raise write_error("test: second file cannot be saved")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_subtitle)
    run_batch(store, batch, job, "", None, None, None, tmp_path, lambda: None, lambda: False)
    failed = store.item(job)
    assert failed["status"] == "save_pending" and failed["result"]
    assert not list(root.iterdir())
    restarted = Store(store.path)
    run_batch(restarted, batch, job, "", None, None, None, tmp_path, lambda: None, lambda: False)
    saved = restarted.item(job)
    assert saved["status"] == "done" and saved["destination"] == failed["destination"]
    assert calls == [True]
    assert {path.name for path in root.iterdir()} == {"测试视频.txt", "测试视频.srt"}


def test_flat_name_sanitizing_and_other_format_collision(tmp_path):
    (tmp_path / "_CON.srt").write_text("已有字幕", encoding="utf-8")
    files = {"文案.txt": "文案"}
    saved = Path(export_result(str(tmp_path), "CON", "id", files, "", lambda _: None, "flat"))
    assert saved.name == "_CON（id）.txt"
    saved = Path(export_result(str(tmp_path), "../标题:*?", "id", files, "", lambda _: None, "flat"))
    assert saved.parent == tmp_path and saved.is_file()


def test_flat_export_never_overwrites_a_file_created_after_reservation(tmp_path):
    def another_application_writes(destination):
        Path(destination).write_text("其他程序刚保存的文案", encoding="utf-8")

    with pytest.raises(FileExistsError):
        export_result(str(tmp_path), "标题", "id", {"文案.txt": "新文案"}, "", another_application_writes, "flat")
    assert (tmp_path / "标题.txt").read_text(encoding="utf-8") == "其他程序刚保存的文案"


def test_bulk_save_mode_only_updates_transcription_and_survives_restart(tmp_path):
    store = Store(tmp_path / "tasks.sqlite3")
    media = Media("bilibili:test:1", "B 站", "原始标题", "https://www.bilibili.com/video/test/")
    options = {"root": str(tmp_path / "导出"), "model": "small", "format": "txt"}
    text = store.create([media], options, waiting=True)
    video = store.create([media], options | {"kind": "download", "quality": "720"}, waiting=True)
    ids = [row["id"] for row in store.waiting_jobs()]
    store.edit_waiting_many(ids, {"save_mode": "flat"})
    restarted = Store(store.path)
    text_row = restarted.item(restarted.list_jobs(text)[0]["id"])
    video_row = restarted.item(restarted.list_jobs(video)[0]["id"])
    assert json.loads(text_row["options"])["save_mode"] == "flat"
    assert "save_mode" not in json.loads(video_row["options"])
    assert restarted.waiting_jobs()[0]["save_mode"] == "flat"
