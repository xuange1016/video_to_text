"""Web-specific acceptance: real HTTP, upload decoding, ownership and recovery.

Inference/platform fetching is controlled here; live media checks are separate.
"""
import io
import json
import threading
import time
import wave
import zipfile
from pathlib import Path

import pytest
import requests
from fastapi.testclient import TestClient

import storage
from engine import Segment, result_payload
from platforms import Cancelled, Media, MediaError, Platforms
from web.app import create_app
from web.config import Config
from web.security import folder_name, platform_url, require_public_url

HEADERS = {"X-Pianyu-Request": "1"}


def test_independent_documents_and_missing_routes(web):
    from web.pages import PAGES

    client, _, _ = web
    titles = set()
    for path, (key, title, description) in PAGES.items():
        response = client.get(path)
        assert response.status_code == 200, path
        assert "text/html" in response.headers["content-type"]
        assert f"<title>{title}</title>" in response.text
        assert f'content="{description}"' in response.text
        assert f'data-page="{key}"' in response.text
        assert client.head(path).status_code == 200
        titles.add(title)
    assert len(titles) == len(PAGES)
    response = client.get("/results/123")
    assert response.status_code == 200
    assert 'data-page="result/123"' in response.text
    assert client.head("/results/123").status_code == 200
    # An HTML result address never grants access to another visitor's result.
    assert client.get("/api/jobs/123").status_code == 404
    assert client.get("/does-not-exist").status_code == 404
    assert 'data-page="notfound"' in client.get("/does-not-exist").text
    for path in ("/api/missing", "/assets/missing.js", "/missing.css", "/results/0"):
        assert client.get(path).status_code == 404
    assert client.get("/features/").url.path == "/features"


def audio():
    stream = io.BytesIO()
    with wave.open(stream, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(b"\x00\x00" * 16000)
    return stream.getvalue()


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setenv("PIANYU_WEB_MODELS", str(tmp_path / "models"))
    config = Config(data=tmp_path / "data", test_mode=True)
    app = create_app(config)
    with TestClient(app, headers=HEADERS) as client:
        yield client, app, config


def material(client, name="采访.wav"):
    response = client.post("/api/uploads", files={"files": (name, audio(), "audio/wav")})
    assert response.status_code == 200, response.text
    uploaded = response.json()["files"][0]
    response = client.post("/api/resolve", json={"uploads": [uploaded["id"]]})
    assert response.status_code == 200, response.text
    return response.json()["items"][0]


def create(client, token, start=False, **kw):
    response = client.post("/api/jobs", json={"tokens": [token], "start": start, **kw})
    assert response.status_code == 200, response.text
    return response.json()["ids"][0]


def wait(client, job, statuses=("done",), timeout=5):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        result = client.get(f"/api/jobs/{job}").json()
        if result["status"] in statuses:
            return result
        time.sleep(.02)
    pytest.fail(f"Job did not reach {statuses}: {result}")


def text_process(_platforms, _transcriber, _ffmpeg, _media, _options, _temp, report, cancel):
    if cancel():
        raise Cancelled
    report("transcribing", .5)
    return result_payload([Segment(0, 1, "这里是测试文稿。"), Segment(1, 2, "保留时间码。")], "语音转写")


def test_real_upload_parse_queue_result_exports_and_isolation(web, monkeypatch):
    client, app, _ = web
    monkeypatch.setattr(storage, "process_media", text_process)
    item = material(client)
    job = create(client, item["token"])
    assert client.get(f"/api/jobs/{job}").json()["status"] == "waiting"
    assert client.post("/api/jobs/action", json={"action": "start", "ids": [job]}).status_code == 200
    result = wait(client, job)
    assert result["text"] == "这里是测试文稿。\n保留时间码。"
    state = client.get("/api/state")
    assert "HttpOnly" in state.headers["set-cookie"]
    assert "SameSite=strict" in state.headers["set-cookie"]
    assert str(app.state.runtime.config.data) not in state.text
    assert str(app.state.runtime.config.data) not in json.dumps(result, ensure_ascii=False)
    assert "00:00:01,000 --> 00:00:02,000" in client.get(f"/api/jobs/{job}/files/字幕.srt").text
    exported = client.post("/api/exports", json={"ids": [job]})
    assert exported.status_code == 200
    with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
        assert {Path(n).name for n in archive.namelist()} == {"文案.txt", "字幕.srt"}
    other = TestClient(app, headers=HEADERS)
    assert other.get(f"/api/jobs/{job}").status_code == 404
    assert other.get(f"/api/jobs/{job}/files/文案.txt").status_code == 404
    assert other.post("/api/exports", json={"ids": [job]}).status_code == 404
    assert other.get("/api/state").json()["jobs"] == []
    other.close()


def test_settings_bulk_edit_and_start_only_selected_batch(web):
    client, app, _ = web
    item = material(client)
    job = create(client, item["token"])
    duplicate = client.post("/api/jobs", json={"tokens": [item["token"]]})
    assert duplicate.status_code == 409
    response = client.patch("/api/jobs", json={"ids": [job], "alias": "采访初稿", "model": "medium", "folder": "工作素材"})
    assert response.json()["count"] == 1
    row = client.get(f"/api/jobs/{job}").json()
    assert row["alias"] == "采访初稿" and row["model"] == "medium" and row["folder"] == "工作素材"
    settings = {"folder": "我的资料", "model": "small", "format": "txt", "quality": "1080", "parallelism": 3, "reducedMotion": True}
    assert client.put("/api/settings", json=settings).json()["settings"] == settings
    assert client.get(f"/api/jobs/{job}").json()["model"] == "medium"
    assert client.post("/api/jobs/action", json={"action": "remove", "ids": [job]}).json()["count"] == 1
    assert client.get(f"/api/jobs/{job}").status_code == 404


def test_errors_invalid_urls_and_no_arbitrary_server_paths(web):
    client, _, config = web
    for raw in ("/etc/passwd.mp4", "C:\\Windows\\secret.wav", "http://127.0.0.1/admin", "https://example.org/x"):
        response = client.post("/api/resolve", json={"text": raw})
        assert response.status_code == 200
        item = response.json()["items"][0]
        assert item["error"]
        assert client.post("/api/jobs", json={"tokens": [item["token"]]}).status_code == 400
    assert client.post("/api/jobs", json={"tokens": ["forged"]}).status_code == 400
    assert client.post("/api/resolve", json={"uploads": ["../../private"]}).status_code == 400
    assert client.post("/api/uploads", files={"files": ("script.exe", b"MZ", "application/octet-stream")}).status_code == 400
    assert client.post("/api/uploads", files={"files": ("fake.mp4", b"not media", "video/mp4")}).status_code == 400
    assert not list(config.data.glob("sessions/*/uploads/*"))


@pytest.mark.parametrize("name", ["../secret", "C:\\private", "/root", "a/b", "..", "foo\x00bar"])
def test_folder_name_validation(name):
    with pytest.raises(ValueError):
        folder_name(name)


def test_forged_cookie_and_cross_origin_mutation(web):
    client, _, _ = web
    client.get("/api/state")
    assert client.post("/api/jobs/action", json={"action": "start"}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/jobs/action", json={"action": "start"}, headers={"X-Pianyu-Request": ""}).status_code == 403
    original = client.cookies.get("pianyu_session")
    client.cookies.clear()
    client.cookies.set("pianyu_session", original[:-1] + ("1" if original[-1] != "1" else "2"), domain="testserver.local", path="/")
    assert client.get("/api/state").status_code == 200
    assert client.cookies.get("pianyu_session") != original


def test_cancellation_and_retry_preserve_queue(web, monkeypatch):
    client, app, _ = web
    entered = threading.Event()

    def blocked(*args):
        entered.set()
        while not args[-1]():
            time.sleep(.01)
        raise Cancelled

    monkeypatch.setattr(storage, "process_media", blocked)
    item = material(client)
    job = create(client, item["token"], start=True)
    assert entered.wait(2)
    assert client.post("/api/jobs/action", json={"action": "cancel", "ids": [job]}).status_code == 200
    wait(client, job, ("cancelled",))
    monkeypatch.setattr(storage, "process_media", text_process)
    client.post("/api/jobs/action", json={"action": "retry", "ids": [job]})
    wait(client, job)


def test_saved_result_recovery_does_not_retranscribe(web, monkeypatch):
    client, app, _ = web
    calls = []
    original_export = storage.export_result

    def process(*args):
        calls.append(1)
        return text_process(*args)

    monkeypatch.setattr(storage, "process_media", process)
    monkeypatch.setattr(storage, "export_result", lambda *_: (_ for _ in ()).throw(PermissionError()))
    item = material(client)
    job = create(client, item["token"], start=True)
    result = wait(client, job, ("save_pending",))
    assert result["text"]
    assert client.get(f"/api/jobs/{job}/files/文案.txt").status_code == 200
    monkeypatch.setattr(storage, "export_result", original_export)
    client.post("/api/jobs/action", json={"action": "retry", "ids": [job], "folder": "补存"})
    wait(client, job)
    assert len(calls) == 1


def test_force_audio_keeps_original_and_sets_parent(web, monkeypatch):
    client, _, _ = web
    monkeypatch.setattr(storage, "process_media", text_process)
    item = material(client)
    job = create(client, item["token"], start=True)
    wait(client, job)
    response = client.post("/api/jobs/action", json={"action": "force_audio", "ids": [job]})
    new_job = response.json()["ids"][0]
    result = wait(client, new_job)
    assert result["parent_job"] == job and result["force_audio"] == 1
    assert client.get(f"/api/jobs/{job}").json()["status"] == "done"


def test_network_boundary_rejects_private_and_unsafe_domains(monkeypatch):
    assert platform_url("https://v.douyin.com/example/")
    assert platform_url("https://bili2233.cn/test")
    assert not platform_url("https://bilibili.com.attacker.test/")
    assert not platform_url("https://user:pass@bilibili.com/")
    assert not platform_url("https://bilibili.com:8000/")
    monkeypatch.setattr("socket.getaddrinfo", lambda *_a, **_kw: [(2, 1, 6, "", ("127.0.0.1", 443))])
    with pytest.raises(requests.RequestException):
        require_public_url("https://media.example/")


def test_upload_and_json_request_limits(web):
    client, _, config = web
    assert client.post("/api/resolve", json={"text": "x" * 140000}).status_code == 413
    assert client.post("/api/resolve", json={"text": "x" * 21000}).status_code == 422
    config.max_file_mb = 1
    response = client.post("/api/uploads", files={"files": ("large.wav", b"x" * (3 * 1024 ** 2), "audio/wav")})
    assert response.status_code == 413


def test_private_results_persist_across_runtime_restart(web):
    client, app, config = web
    item = material(client)
    job = create(client, item["token"])
    cookie = client.cookies.get("pianyu_session")
    from web.runtime import Runtime
    old = app.state.runtime
    old.close()
    app.state.runtime = Runtime(config)
    assert client.cookies.get("pianyu_session") == cookie
    assert client.get(f"/api/jobs/{job}").json()["status"] == "waiting"


def test_download_kind_is_independent_and_batch_start_does_not_release_others(web, monkeypatch):
    client, app, _ = web
    monkeypatch.setattr(storage, "process_media", text_process)
    local = material(client)
    waiting = create(client, local["token"])
    _, visitor, _, _ = app.state.runtime.visitor(client.cookies.get("pianyu_session"), "testclient")
    token = visitor.register(Media("bilibili:BV1test:1", "B 站", "测试视频", "https://www.bilibili.com/video/BV1test", 1))

    def video(_p, _f, _m, options, cache, report, cancel):
        path = cache / "ready.mp4"
        path.write_bytes(b"verified elsewhere")
        return {"kind": "video", "path": str(path), "duration": 1, "bytes": path.stat().st_size,
                "width": 720, "height": 1280, "sha256": __import__("hashlib").sha256(path.read_bytes()).hexdigest()}

    monkeypatch.setattr(storage, "download_video", video)
    response = client.post("/api/jobs", json={"tokens": [token], "kind": "download", "start": True})
    download = response.json()["ids"][0]
    wait(client, download)
    assert client.get(f"/api/jobs/{waiting}").json()["status"] == "waiting"
    assert client.get(f"/api/jobs/{download}/files/视频.mp4").content == b"verified elsewhere"
    partial = client.get(f"/api/jobs/{download}/files/视频.mp4?inline=true", headers={"Range": "bytes=0-4"})
    assert partial.status_code == 206 and partial.content == b"verif"
    assert "path" not in client.get(f"/api/jobs/{download}").json()["result"]
    exported = client.post("/api/exports", json={"ids": [download]})
    assert exported.status_code == 200
    with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
        assert archive.read(archive.namelist()[0]) == b"verified elsewhere"
    assert not app.state.runtime.export_reservations


def test_cleanup_refuses_waiting_jobs_and_reclaims_finished_space(web, monkeypatch):
    client, app, _ = web
    monkeypatch.setattr(storage, "process_media", text_process)
    item = material(client)
    job = create(client, item["token"])
    assert client.post("/api/space/cleanup").status_code == 409
    client.post("/api/jobs/action", json={"action": "start", "ids": [job]})
    wait(client, job)
    assert client.post("/api/space/cleanup").status_code == 200
    assert client.get("/api/state").json()["jobs"] == []
    assert not list(app.state.runtime.sessions.glob("*/uploads/*"))
    assert client.post("/api/jobs", json={"tokens": [item["token"]]}).status_code == 400
    assert material(client)["token"]


def test_export_serialization_reservation_and_cleanup(web, monkeypatch):
    client, app, config = web
    monkeypatch.setattr(storage, "process_media", text_process)
    item = material(client)
    job = create(client, item["token"], start=True)
    wait(client, job)
    runtime = app.state.runtime
    runtime.export_slot.acquire()
    try:
        assert client.post("/api/exports", json={"ids": [job]}).status_code == 429
    finally:
        runtime.export_slot.release()
    monkeypatch.setattr(runtime, "capacity", lambda *_args: (_ for _ in ()).throw(ValueError("空间不足")))
    assert client.post("/api/exports", json={"ids": [job]}).status_code == 400
    assert not runtime.export_reservations
    assert runtime.export_slot.acquire(blocking=False)
    runtime.export_slot.release()


def test_file_cleanup_survives_response_cancellation(monkeypatch):
    import anyio
    from fastapi.responses import FileResponse
    from web.app import EphemeralFileResponse
    cleaned = []

    async def disconnected(*_args):
        await anyio.sleep_forever()

    monkeypatch.setattr(FileResponse, "__call__", disconnected)

    async def run():
        with anyio.move_on_after(.02):
            await EphemeralFileResponse("unused", cleanup=lambda: cleaned.append(True))({}, None, None)

    anyio.run(run)
    assert cleaned == [True]


def test_space_scan_tolerates_disappearing_temporary_files(tmp_path):
    from types import SimpleNamespace
    from web.runtime import directory_bytes
    present = tmp_path / "present"
    present.write_bytes(b"123")
    fake_root = SimpleNamespace(rglob=lambda _pattern: iter([present, tmp_path / "gone.sqlite3-wal"]))
    assert directory_bytes(fake_root) == 3


def test_immediate_retry_is_not_lost_before_old_worker_finally(web, monkeypatch):
    client, app, _ = web
    monkeypatch.setattr(storage, "process_media", text_process)
    item = material(client)
    job = create(client, item["token"])
    runtime = app.state.runtime
    identifier, visitor, _, _ = runtime.visitor(client.cookies.get("pianyu_session"), "testclient")
    key = (identifier, job)
    visitor.store.change(job, status="cancelled")
    with runtime.lock:
        runtime.inflight[key] = threading.Event()
    client.post("/api/jobs/action", json={"action": "retry", "ids": [job]})
    with runtime.lock:
        assert key in runtime.pending
        runtime.inflight.pop(key)
        runtime._pump()
    wait(client, job)


def test_combined_collection_limit_returns_readable_error_and_releases_parse(web, monkeypatch):
    client, app, config = web
    config.max_jobs = 3

    def resolve_one(_platform, url):
        identity = url.rstrip("/").rsplit("/", 1)[-1]
        return [Media(f"douyin:{identity}{index}", "抖音", f"第 {index} 集", url,
                      collection_key=f"douyin:mix:{identity}", collection_title="测试合集",
                      collection_index=index) for index in (1, 2)]

    monkeypatch.setattr(Platforms, "resolve_one", resolve_one)
    response = client.post("/api/resolve", json={"text": (
        "https://www.douyin.com/collection/101\nhttps://www.douyin.com/collection/202")})
    assert response.status_code == 400, response.text
    assert "超过 3 条素材" in response.json()["detail"]
    assert client.get("/api/resolve/progress").json()["active"] is False
    # Both global slots must be available, even after the failing parse.
    slots = app.state.runtime.parse_slots
    acquired = 0
    try:
        for _ in range(2):
            assert slots.acquire(blocking=False)
            acquired += 1
        assert not slots.acquire(blocking=False)
    finally:
        for _ in range(acquired):
            slots.release()
    # A subsequent successful request also proves the visitor lock was released.
    response = client.post("/api/resolve", json={"text": "https://www.douyin.com/collection/101"})
    assert response.status_code == 200 and len(response.json()["items"]) == 2


def test_single_collection_limit_keeps_unavailable_row(web, monkeypatch):
    client, _, _ = web

    def resolve_one(_platform, _url):
        raise MediaError("collection_limit", "该合集包含 300 个视频，超过本次最多 200 条的上限。")

    monkeypatch.setattr(Platforms, "resolve_one", resolve_one)
    response = client.post("/api/resolve", json={"text": "https://www.douyin.com/collection/101"})
    assert response.status_code == 200, response.text
    item = response.json()["items"][0]
    assert "超过本次最多 200 条" in item["error"]
    assert client.post("/api/jobs", json={"tokens": [item["token"]]}).status_code == 400


def test_collection_expansion_submits_more_than_link_limit_without_releasing_old_jobs(web, monkeypatch):
    client, app, config = web
    ordinary = material(client)
    waiting = create(client, ordinary["token"])

    def resolve_one(_platform, url):
        return [Media(f"bilibili:BVcollection{index}:1", "B 站", f"第 {index} 集", url, 30,
                      collection_key="bilibili:season:1:2", collection_title="完整合集",
                      collection_index=index) for index in range(1, 65)]

    monkeypatch.setattr(Platforms, "resolve_one", resolve_one)
    resolved = client.post("/api/resolve", json={"text": "https://space.bilibili.com/1/lists/2?type=season"})
    assert resolved.status_code == 200, resolved.text
    data = resolved.json()
    assert data["collections"] == 1
    assert len(data["items"]) == 64 > config.batch_size
    scheduled = []
    monkeypatch.setattr(app.state.runtime, "schedule", lambda _id, _visitor, jobs: scheduled.extend(jobs))
    response = client.post("/api/jobs", json={"tokens": [item["token"] for item in data["items"]],
                                              "start": True, "model": "medium"})
    assert response.status_code == 200, response.text
    jobs = response.json()["ids"]
    assert len(jobs) == 64 and set(scheduled) == set(jobs)
    assert waiting not in scheduled
    assert client.get(f"/api/jobs/{waiting}").json()["status"] == "waiting"
    stored = client.get(f"/api/jobs/{jobs[0]}").json()
    assert stored["collection_title"] == "完整合集" and stored["collection_index"] == 1


def test_parse_progress_is_private_to_each_visitor(web):
    client, app, _ = web
    client.get("/api/state")
    _, visitor, _, _ = app.state.runtime.visitor(client.cookies.get("pianyu_session"), "testclient")
    with visitor.lock:
        visitor.parse_progress = {"active": True, "kind": "transcribe", "loaded": 6,
                                  "total": 30, "title": "私人合集", "message": "解析中"}
    assert client.get("/api/resolve/progress").json()["loaded"] == 6
    other = TestClient(app, headers=HEADERS)
    try:
        assert other.get("/api/resolve/progress").json() == {
            "active": False, "kind": "", "loaded": 0, "total": None, "title": "", "message": ""}
    finally:
        other.close()
