import json
import os
from pathlib import Path
from threading import Event

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")

from PySide6.QtCore import QMimeData, QObject, QPointF, QUrl, Qt
from PySide6.QtGui import QDesktopServices, QDragEnterEvent, QDropEvent, QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow
from PySide6.QtTest import QTest

from engine import Segment
from main import Controller
from platforms import Media


def test_click_through_import_selection_and_export(tmp_path, monkeypatch):
    app = QGuiApplication.instance() or QGuiApplication([])
    controller = Controller(tmp_path)
    source = tmp_path / "测试视频标题很长以便检查队列里的自动简称以及原始文件名是否保留完整.mp4"
    source.touch()
    removed_source = tmp_path / "待移除.mp4"
    removed_source.touch()
    later_source = tmp_path / "稍后转写.mp4"
    later_source.touch()
    advance = Event()
    complete = Event()

    def transcribe(path, _model, report, _cancel):
        report("transcribing", 0.25)
        if path == source:
            advance.wait(timeout=6)
            report("transcribing", 0.5)
            complete.wait(timeout=6)
        return [Segment(0, 2, "桌面流程测试。")]

    monkeypatch.setattr(controller.platforms, "duration", lambda *_: 2)
    monkeypatch.setattr(controller.transcriber, "transcribe", transcribe)
    controller.saveSettings(str(tmp_path / "导出"), "medium", "both")
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))
    engine.rootContext().setContextProperty("appState", controller)
    engine.load(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1] / "ui/Main.qml")))
    window = engine.rootObjects()[0]
    assert isinstance(window, QQuickWindow)

    def find(name):
        def scan(item):
            if item.objectName() == name:
                return item
            return next((match for child in item.childItems() if (match := scan(child))), None)

        return window.findChild(QObject, name) or scan(window.contentItem())

    def click(name, modifiers=Qt.NoModifier):
        QTest.qWait(60)
        control = find(name)
        assert control and control.property("visible") and control.property("enabled"), name
        point = control.mapToScene(QPointF(control.width() / 2, control.height() / 2)).toPoint()
        QTest.mouseClick(window, Qt.LeftButton, modifiers, point)

    def wait(predicate):
        for _ in range(150):
            if predicate():
                return
            QTest.qWait(25)
        raise AssertionError("desktop transition timed out")

    snapshot_dir = os.environ.get("PIANYU_TEST_SCREENSHOTS")

    def snapshot(name):
        if snapshot_dir:
            directory = Path(snapshot_dir)
            directory.mkdir(parents=True, exist_ok=True)
            assert window.grabWindow().save(str(directory / name))

    QTest.qWait(200)
    wait(lambda: controller.folderCheck["status"] == "valid")
    snapshot("01-import.png")
    find("sourceInput").setProperty("text", f"{source}\n{removed_source}\n{later_source}")
    click("resolveMaterials")
    wait(lambda: controller.stage == 2)
    click("selectAllMaterials")
    assert controller.selectedCount == 3
    QTest.qWait(100)
    snapshot("02-select.png")
    click("submitBatch")
    wait(lambda: len(controller.waitingJobs) == 3)
    assert not controller.running
    chosen = next(job for job in controller.waitingJobs if job["locator"] == str(source))
    removed = next(job for job in controller.waitingJobs if job["locator"] == str(removed_source))
    later = next(job for job in controller.waitingJobs if job["locator"] == str(later_source))
    assert chosen["displayTitle"] != chosen["title"]
    snapshot("03-waiting.png")
    click(f"editWaiting_{chosen['id']}")
    find("waitingAlias").setProperty("text", "采访初稿")
    click("saveWaiting")
    assert controller.waitingJobs[0]["displayTitle"] == "采访初稿"
    click(f"removeWaiting_{removed['id']}")
    click("confirmRemoveWaiting")
    assert len(controller.waitingJobs) == 2
    assert removed_source.is_file()
    click(f"startWaiting_{chosen['id']}")
    wait(lambda: controller.activeJobs and controller.activeJobs[0]["progress"] == 0.25)
    assert [job["id"] for job in controller.waitingJobs] == [later["id"]]
    assert find("queueModel").property("count") == 2
    wait_edit = find(f"editWaiting_{later['id']}")
    wait_edit.forceActiveFocus()
    QTest.qWait(1600)
    advance.set()
    wait(lambda: controller.activeJobs and controller.activeJobs[0]["progress"] == 0.5)
    assert find(f"editWaiting_{later['id']}") is wait_edit
    assert wait_edit.hasActiveFocus()
    assert "50%" in find(f"activeStatus_{chosen['id']}").property("text")
    assert "剩余约" in find(f"activeStatus_{chosen['id']}").property("text")
    snapshot("04-running.png")
    window.resize(860, 620)
    QTest.qWait(100)
    snapshot("05-running-compact.png")
    complete.set()
    wait(lambda: not controller.running)
    click("startAllWaiting")
    wait(lambda: not controller.running and not controller.waitingJobs)
    click("navHistory")
    click(f"historyBatch_{chosen['batch']}")
    assert controller.detail["status"] == "done"
    assert controller.detail["text"] == "桌面流程测试。"
    assert {f.name for f in Path(controller.detail["destination"]).iterdir()} == {"文案.txt", "字幕.srt"}
    QTest.qWait(100)
    copy_button = find("copyResult")
    assert copy_button.mapToScene(QPointF(0, copy_button.height())).y() < window.height() - 20
    snapshot("06-result-compact.png")
    window.resize(1280, 800)
    QTest.qWait(100)
    snapshot("07-result.png")
    click("navSettings")
    click("defaultFormat")
    wait(lambda: find("defaultFormatOption0") and find("defaultFormatOption1"))
    option = find("defaultFormatOption0")
    point = option.mapToScene(QPointF(option.width() / 2, option.height() / 2)).toPoint()
    QTest.mouseMove(window, point)
    wait(lambda: option.property("hovered"))
    assert option.property("contentItem").property("color").name() == "#292d26"
    snapshot("08-format-hover.png")
    QTest.keyClick(window, Qt.Key_Escape)
    wait(lambda: not (row := find("defaultFormatOption0")) or not row.property("visible"))
    click("defaultFormat")
    QTest.keyClick(window, Qt.Key_Down)
    QTest.keyClick(window, Qt.Key_Return)
    wait(lambda: find("defaultFormat").property("currentIndex") == 1)
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(Path(url.toLocalFile())) or True)
    click("settingsOutput", Qt.ControlModifier)
    assert opened == [tmp_path / "导出"]
    click("checkOutput")
    wait(lambda: controller.folderCheck["status"] == "valid")
    find("parallelism").setProperty("currentIndex", 1)
    click("saveSettings")
    wait(lambda: controller.settings["parallelism"] == 2)
    assert controller.settings["format"] == "txt"
    QTest.qWait(180)
    snapshot("09-settings.png")
    download_complete = Event()
    cached = Event()
    monkeypatch.setattr("main.model_path", lambda name, root: root if name == "small" and cached.is_set() else None)

    def download_model(_name, report, _cancel):
        report("model", .42)
        assert download_complete.wait(5)
        cached.set()
        return tmp_path

    monkeypatch.setattr(controller.transcriber, "ensure_model", download_model)
    controller.stateChanged.emit()
    click("downloadSmall")
    wait(lambda: find("smallDownloadPercentage").property("text") == "42%")
    QTest.qWait(180)
    snapshot("10-downloading.png")
    download_complete.set()
    wait(lambda: controller.smallDownload["status"] == "ready")
    assert "可离线使用" in find("smallDownloadMessage").property("text")
    click("reducedMotion")
    assert controller.settings["reducedMotion"] is True
    assert not warnings, warnings
    window.close()
    app.processEvents()


def test_flat_save_mode_settings_batch_queue_and_open_folder(tmp_path, monkeypatch):
    app = QGuiApplication.instance() or QGuiApplication([])
    controller = Controller(tmp_path)
    root = tmp_path / "集中导出"
    controller.saveSettings(str(root), "small", "both")
    sources = [tmp_path / str(number) / "同名文案.mp4" for number in range(2)]
    for source in sources:
        source.parent.mkdir()
        source.touch()
    monkeypatch.setattr(controller.platforms, "duration", lambda *_: 2)
    monkeypatch.setattr(controller.transcriber, "transcribe",
                        lambda *_: [Segment(0, 2, "集中保存流程测试。")])
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))
    engine.rootContext().setContextProperty("appState", controller)
    engine.load(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1] / "ui/Main.qml")))
    window = engine.rootObjects()[0]

    def find(name):
        def scan(item):
            if item.objectName() == name:
                return item
            return next((match for child in item.childItems() if (match := scan(child))), None)
        return window.findChild(QObject, name) or scan(window.contentItem())

    def click(name):
        QTest.qWait(60)
        control = find(name)
        assert control and control.property("visible") and control.property("enabled"), name
        point = control.mapToScene(QPointF(control.width() / 2, control.height() / 2)).toPoint()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)

    def wait(predicate):
        for _ in range(160):
            if predicate():
                return
            QTest.qWait(25)
        raise AssertionError("flat-save desktop transition timed out")

    def snapshot(name):
        if directory := os.environ.get("PIANYU_TEST_SCREENSHOTS"):
            Path(directory).mkdir(parents=True, exist_ok=True)
            assert window.grabWindow().save(str(Path(directory) / name))

    try:
        wait(lambda: controller.folderCheck["status"] == "valid")
        click("navSettings")
        click("defaultSaveMode")
        QTest.keyClick(window, Qt.Key_Down)
        QTest.keyClick(window, Qt.Key_Return)
        assert find("defaultSaveMode").property("currentIndex") == 1
        click("saveSettings")
        wait(lambda: controller.settings["save_mode"] == "flat")
        assert controller.store.settings({})["save_mode"] == "flat"
        snapshot("flat-01-settings.png")
        click("navWork")
        find("sourceInput").setProperty("text", "\n".join(map(str, sources)))
        click("resolveMaterials")
        wait(lambda: controller.stage == 2)
        assert find("batchSaveMode").property("currentIndex") == 1
        # This batch can retain the original layout despite a flat default.
        find("batchSaveMode").setProperty("currentIndex", 0)
        click("selectAllMaterials")
        snapshot("flat-02-batch-choice.png")
        click("submitBatch")
        wait(lambda: len(controller.waitingJobs) == 2)
        assert all(job["save_mode"] == "folder" for job in controller.waitingJobs)
        chosen = controller.waitingJobs[0]
        click(f"editWaiting_{chosen['id']}")
        find("editSaveMode").setProperty("currentIndex", 1)
        click("saveWaiting")
        assert [job["save_mode"] for job in controller.waitingJobs] == ["flat", "folder"]
        click("selectAllWaiting")
        click("bulkEditWaiting")
        find("bulkSaveMode").setProperty("currentIndex", 2)
        snapshot("flat-03-bulk-choice.png")
        click("applyBulkWaiting")
        assert all(job["save_mode"] == "flat" for job in controller.waitingJobs)
        click("startAllWaiting")
        wait(lambda: not controller.running and not controller.waitingJobs)
        assert len(list(root.iterdir())) == 4
        assert all(path.is_file() for path in root.iterdir())
        controller.viewBatch(chosen["batch"])
        controller.openJob(chosen["id"])
        window.setProperty("page", "result")
        opened = []
        monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(Path(url.toLocalFile())) or True)
        click("openResultFolder")
        assert opened == [root]
        snapshot("flat-04-result.png")
        assert not warnings, warnings
    finally:
        controller._pool.shutdown(wait=True)
        window.close()
        app.processEvents()


def test_drag_drop_bulk_waiting_and_video_result(tmp_path, monkeypatch):
    app = QGuiApplication.instance() or QGuiApplication([])
    controller = Controller(tmp_path)
    local_file = tmp_path / "拖入的本地视频.mp4"
    local_file.touch()
    folder = tmp_path / "导入文件夹"
    folder.mkdir()
    options = {"root": str(tmp_path / "默认导出"), "model": "medium", "format": "both"}
    controller.saveSettings(options["root"], options["model"], options["format"])
    remote_one = Media("bilibili:BVtest:1", "B 站", "远程视频一", "https://www.bilibili.com/video/BVtest/")
    remote_two = Media("douyin:12345", "抖音", "远程视频二", "https://www.douyin.com/video/12345")
    local_media = Media("local:" + str(local_file), "本地文件", "拖入的本地视频", str(local_file))
    monkeypatch.setattr(controller.platforms, "resolve", lambda *_, **_kw: ([remote_one, remote_two, local_media], 0))
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))
    engine.rootContext().setContextProperty("appState", controller)
    engine.load(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1] / "ui/Main.qml")))
    window = engine.rootObjects()[0]

    def find(name):
        def scan(item):
            if item.objectName() == name:
                return item
            return next((match for child in item.childItems() if (match := scan(child))), None)

        return window.findChild(QObject, name) or scan(window.contentItem())

    def click(name):
        QTest.qWait(70)
        control = find(name)
        assert control and control.property("visible") and control.property("enabled"), name
        point = control.mapToScene(QPointF(control.width() / 2, control.height() / 2)).toPoint()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)

    def choose(name, index):
        click(name)
        QTest.keyClick(window, Qt.Key_Home)
        for _ in range(index):
            QTest.keyClick(window, Qt.Key_Down)
        QTest.keyClick(window, Qt.Key_Return)

    def wait(predicate):
        for _ in range(160):
            if predicate():
                return
            QTest.qWait(25)
        raise AssertionError("desktop transition timed out")

    def snapshot(name):
        if directory := os.environ.get("PIANYU_TEST_SCREENSHOTS"):
            Path(directory).mkdir(parents=True, exist_ok=True)
            assert window.grabWindow().save(str(Path(directory) / name))

    QTest.qWait(180)
    wait(lambda: controller.folderCheck["status"] == "valid")
    original = "https://www.bilibili.com/video/BVexisting/"
    find("sourceInput").setProperty("text", original)
    point = find("sourceInput").mapToScene(QPointF(80, 80)).toPoint()
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(local_file)), QUrl.fromLocalFile(str(folder))])
    entering = QDragEnterEvent(point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    assert app.sendEvent(window, entering) and entering.isAccepted()
    snapshot("11-drag-over.png")
    drop = QDropEvent(QPointF(point), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    app.sendEvent(window, drop)
    wait(lambda: str(local_file) in find("sourceInput").property("text"))
    assert original in find("sourceInput").property("text")
    assert controller.folders == [str(folder)]
    click("resolveMaterials")
    wait(lambda: controller.stage == 2)
    click("selectAllMaterials")
    assert controller.selectedCount == 3
    text_root = str(tmp_path / "文案专用目录")
    window.setProperty("batchFolder", text_root)
    choose("batchModel", 0)
    choose("batchFormat", 1)
    click("navDownload")
    assert controller.importKind == "download" and not controller.inputs
    assert find("downloadInput").property("text") == ""
    download_text = "抖音分享文字 https://v.douyin.com/example/\nhttps://www.bilibili.com/video/BVtest/"
    find("downloadInput").setProperty("text", download_text)
    click("resolveDownloads")
    wait(lambda: len(controller.inputs) == 3)
    click("selectAllDownloads")
    assert controller.selectedCount == 2
    assert next(row for row in controller.inputs if row["source"] == "本地文件")["usable"] is False
    download_root = str(tmp_path / "视频专用目录")
    window.setProperty("downloadFolder", download_root)
    choose("downloadQuality", 1)
    click("navWork")
    assert controller.importKind == "transcribe" and controller.stage == 2
    assert controller.selectedCount == 3
    assert original in find("sourceInput").property("text")
    assert find("batchOutput").property("text") == text_root
    assert find("batchModel").property("currentIndex") == 0
    assert find("batchFormat").property("currentIndex") == 1
    click("navDownload")
    assert controller.selectedCount == 2 and len(controller.inputs) == 3
    assert find("downloadInput").property("text") == download_text
    assert find("downloadRoot").property("text") == download_root
    assert find("downloadQuality").property("currentIndex") == 1
    snapshot("12-dedicated-download.png")
    find("downloadInput").setProperty("text", download_text + "\nhttps://v.douyin.com/another/")
    assert not find("submitDownloads").property("enabled")
    assert not find("startDownloads").property("enabled")
    assert find("downloadLinksChanged").property("visible")
    find("downloadInput").setProperty("text", download_text)
    click("submitDownloads")
    wait(lambda: len(controller.waitingJobs) == 2)
    assert window.property("page") == "download"
    assert find("downloadInput").property("text") == download_text
    assert controller.selectedCount == 0 and len(controller.inputs) == 3
    assert find("startDownload_" + str(controller.waitingJobs[0]["id"]))
    download_jobs = controller.waitingJobs[:]
    assert all(job["kind"] == "download" and job["quality"] == "1080" for job in download_jobs)
    controller.store.create([local_media], options | {"kind": "transcribe"}, waiting=True)
    controller.refresh()
    click("navQueue")
    wait(lambda: find("queueModel").property("count") == 3)
    click("selectAllWaiting")
    click("bulkEditWaiting")
    new_root = str(tmp_path / "统一保存目录")
    find("bulkOutput").setProperty("text", new_root)
    find("bulkModel").setProperty("currentIndex", 1)
    find("bulkFormat").setProperty("currentIndex", 2)
    find("bulkQuality").setProperty("currentIndex", 3)
    snapshot("13-bulk-config.png")
    click("applyBulkWaiting")
    assert all(job["root"] == new_root for job in controller.waitingJobs)
    assert all(job["quality"] == "best" for job in controller.waitingJobs if job["kind"] == "download")
    text_job = next(job for job in controller.waitingJobs if job["kind"] != "download")
    assert text_job["model"] == "small" and text_job["format"] == "txt"
    click("selectAllWaiting")
    click(f"checkWaiting_{text_job['id']}")
    click("removeWaitingMany")
    click("confirmRemoveWaitingMany")
    assert local_file.is_file() and len(controller.waitingJobs) == 2
    assert window.property("selectedWaiting").toVariant() == []
    chosen = download_jobs[0]
    started, finish_download = Event(), Event()

    def fake_video(_platforms, _ffmpeg, media, job_options, _temp, report, _cancel):
        report("downloading", .4)
        started.set()
        assert finish_download.wait(8)
        return {"kind": "video", "path": str(tmp_path / "staged.mp4"), "bytes": 2048, "width": 1280, "height": 720, "duration": 5}

    def fake_publish(root, title, _suffix, _result, _reserved, remember, _cancel):
        destination = Path(root) / title
        destination.mkdir(parents=True, exist_ok=True)
        (destination / "视频.mp4").write_bytes(b"mock-video-result")
        remember(str(destination))
        return str(destination)

    monkeypatch.setattr("storage.download_video", fake_video)
    monkeypatch.setattr("storage.publish_video", fake_publish)
    click("navDownload")
    click(f"startDownload_{chosen['id']}")
    try:
        wait(lambda: started.is_set() and controller.running)
        wait(lambda: "40%" in find(f"downloadProgress_{chosen['id']}").property("text"))
        assert window.property("page") == "download"
        snapshot("14-download-progress.png")
    finally:
        finish_download.set()
    wait(lambda: not controller.running)
    assert controller.store.item(chosen["id"])["status"] == "done"
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(Path(url.toLocalFile())) or True)
    video = Path(new_root) / chosen["title"] / "视频.mp4"
    click(f"playDownload_{chosen['id']}")
    assert opened == [video]
    click(f"openDownloadFolder_{chosen['id']}")
    assert opened[-1] == video.parent
    second = download_jobs[1]
    controller.store.change(second["id"], status="failed", error="网络中断，请重试。")
    unrelated_batch = controller.store.create([local_media], options | {"kind": "transcribe"}, waiting=True)
    controller.viewBatch(unrelated_batch)
    controller.refresh()
    click(f"retryDownload_{second['id']}")
    wait(lambda: not controller.running and controller.store.item(second["id"])["status"] == "done")
    assert controller.store.list_jobs(unrelated_batch)[0]["status"] == "waiting"
    window.resize(860, 620)
    QTest.qWait(140)
    snapshot("15-dedicated-download-compact.png")
    scroll = find("downloadScroll").property("contentItem")
    scroll.setProperty("contentY", max(0, scroll.property("contentHeight") - scroll.height()))
    QTest.qWait(140)
    snapshot("16-dedicated-download-tasks-compact.png")
    click(f"viewDownload_{chosen['id']}")
    assert controller.detail["resultType"] == "video"
    assert not find("copyResult").property("visible")
    assert not find("resultViewSwitch").property("visible")
    click("playResultVideo")
    assert opened[-1] == video
    play = find("playResultVideo")
    assert play.mapToScene(QPointF(0, play.height())).y() < window.height() - 20
    snapshot("17-video-result-compact.png")
    window.resize(1280, 800)
    QTest.qWait(140)
    snapshot("18-video-result.png")
    click("navDownload")
    click("clearDownloadLinks")
    assert find("downloadInput").property("text") == ""
    assert controller.inputs == [] and controller.selectedCount == 0
    assert len(controller.downloadJobs) == 2
    assert not find("startDownloads").property("enabled")
    assert not warnings, warnings
    window.close()
    app.processEvents()
