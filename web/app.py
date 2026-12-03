"""Run with: python -m uvicorn web.app:app --host 127.0.0.1 --port 8765 --workers 1."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import secrets
import shutil
import time
import zipfile
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import anyio
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from downloads import DOWNLOAD_FILES, DOWNLOAD_TYPES
from engine import export_contents, safe_name
from platforms import Cancelled, EXTENSIONS, Media, MediaError, VIDEO_LINK
from storage import ACTIVE, RETRYABLE
from web.config import Config
from web.runtime import COOKIE, DEFAULTS, Runtime
from web.security import platform_url

STATIC = Path(__file__).parent / "static"


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ResolveBody(Body):
    text: str = Field(default="", max_length=20000)
    uploads: list[str] = Field(default_factory=list, max_length=100)
    kind: Literal["transcribe", "download"] = "transcribe"


class JobBody(Body):
    tokens: list[str] = Field(min_length=1, max_length=1000)
    kind: Literal["transcribe", "download"] = "transcribe"
    model: Literal["small", "medium"] = "small"
    format: Literal["txt", "srt", "both"] = "both"
    quality: Literal["720", "1080", "best"] = "720"
    download_mode: Literal["video", "audio", "subtitles"] = "video"
    folder: str = Field(default="片语导出", max_length=64)
    start: bool = False


class ActionBody(Body):
    action: Literal["start", "cancel", "retry", "remove", "force_audio"]
    ids: list[int] = Field(default_factory=list, max_length=200)
    folder: str = Field(default="", max_length=64)


class EditBody(Body):
    ids: list[int] = Field(min_length=1, max_length=200)
    alias: str | None = Field(default=None, max_length=120)
    folder: str = Field(default="", max_length=64)
    model: str = Field(default="", max_length=10)
    format: str = Field(default="", max_length=10)
    quality: str = Field(default="", max_length=10)


class SettingsBody(Body):
    folder: str = Field(default="片语导出", max_length=64)
    model: Literal["small", "medium"] = "small"
    format: Literal["txt", "srt", "both"] = "both"
    quality: Literal["720", "1080", "best"] = "720"
    parallelism: int = Field(default=1, ge=1, le=3)
    reducedMotion: bool = False


class ExportBody(Body):
    ids: list[int] = Field(min_length=1, max_length=200)


class RequestLimit:
    def __init__(self, app, config):
        self.app, self.config = app, config

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        limit = self.config.max_file_mb * 1024 ** 2 + 1024 ** 2 if path == "/api/uploads" else 128 * 1024
        received = 0

        async def bounded_receive():
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > limit:
                raise HTTPException(413, "提交内容太大，请减少文件或缩短输入。")
            return message
        await self.app(scope, bounded_receive, send)


class EphemeralFileResponse(FileResponse):
    """Release disk reservations even if the client disconnects during a download."""
    def __init__(self, *args, cleanup, **kwargs):
        super().__init__(*args, **kwargs)
        self.cleanup = cleanup

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await run_in_threadpool(self.cleanup)


def create_app(config: Config | None = None):
    config = config or Config()

    @asynccontextmanager
    async def lifespan(application):
        application.state.runtime = Runtime(config)
        yield
        await asyncio.to_thread(application.state.runtime.close)

    application = FastAPI(title="片语", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    application.add_middleware(RequestLimit, config=config)

    @application.exception_handler(ValueError)
    async def value_error(_request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @application.exception_handler(RequestValidationError)
    async def validation_error(_request, _exc):
        return JSONResponse({"detail": "输入内容或配置不符合要求，请检查后重试。"}, status_code=422)

    @application.middleware("http")
    async def boundary(request, call_next):
        runtime = getattr(application.state, "runtime", None)
        if request.url.path.startswith("/api/"):
            if request.method not in {"GET", "HEAD"}:
                origin = request.headers.get("origin")
                if request.headers.get("x-pianyu-request") != "1" or (
                        origin and urlsplit(origin).netloc != request.url.netloc):
                    return JSONResponse({"detail": "请求来源无效，请刷新本页后重试。"}, status_code=403)
            if not runtime:
                return JSONResponse({"detail": "服务正在准备，请稍后刷新。"}, status_code=503)
            ip = request.client.host if request.client else "unknown"
            try:
                identifier, visitor, cookie, created = runtime.visitor(request.cookies.get(COOKIE), ip)
            except ValueError as exc:
                return JSONResponse({"detail": str(exc)}, status_code=429)
            request.state.identifier, request.state.visitor = identifier, visitor
            if request.method not in {"GET", "HEAD"}:
                maximum = 8 if request.url.path == "/api/resolve" else 60
                if not runtime.rate(("mutation", ip, request.url.path), maximum):
                    return JSONResponse({"detail": "操作比较频繁，请稍等一分钟再试。"}, status_code=429)
            response = await call_next(request)
            response.set_cookie(COOKIE, cookie, httponly=True, samesite="strict", secure=config.secure_cookie,
                                max_age=config.retention_days * 86400, path="/")
            response.headers["Cache-Control"] = "no-store"
        else:
            response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "font-src 'self'; connect-src 'self'; media-src 'self' blob:; object-src 'none'; "
            "frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
        return response

    def rt():
        return application.state.runtime

    def require_jobs(visitor, ids):
        ids = sorted(set(ids))
        if any(job <= 0 or not visitor.store.item(job) for job in ids):
            raise HTTPException(404, "没有找到这个任务，可能已被移除或清理。")
        return ids

    @application.get("/api/state")
    def state(request: Request):
        visitor, runtime = request.state.visitor, rt()
        jobs = runtime.public_jobs(request.state.identifier, visitor)
        return {"settings": visitor.settings(), "jobs": jobs, "batches": visitor.store.list_batches(),
                "models": runtime.model_state(request.state.identifier),
                "limits": {"fileMb": config.max_file_mb, "sessionMb": config.session_mb,
                           "duration": config.max_duration, "batchSize": config.batch_size,
                           "collectionSize": min(config.max_jobs, 1000), "maxJobs": config.max_jobs,
                           "parallel": config.parallel, "retentionDays": config.retention_days},
                "tools": {"ffmpeg": bool(config.ffmpeg), "ffprobe": bool(config.ffprobe),
                          "ytdlp": bool(config.ytdlp)},
                "site": {"icp": __import__("os").getenv("PIANYU_WEB_ICP", "")}}

    @application.post("/api/uploads")
    async def upload(request: Request, files: list[UploadFile] = File(...)):
        visitor, runtime = request.state.visitor, rt()
        if not config.ffprobe:
            raise HTTPException(503, "本站尚未配置媒体读取工具，请联系站长。")
        if not 1 <= len(files) <= config.batch_size:
            raise ValueError(f"一次最多上传 {config.batch_size} 个文件。")
        runtime.capacity(visitor)
        saved, created_paths = [], []
        total = 0
        with visitor.lock:
            visitor.uploads_active += 1
        try:
            for file in files:
                name = (file.filename or "素材").replace("\\", "/").rsplit("/", 1)[-1]
                extension = Path(name).suffix.lower().lstrip(".")
                if extension not in EXTENSIONS:
                    raise ValueError(f"不支持「{name[:60]}」的格式，请选择音频或视频。")
                identifier = secrets.token_hex(16)
                path = visitor.root / "uploads" / f"{identifier}.{extension}"
                digest, size = hashlib.sha256(), 0
                created_paths.append(path)
                with path.open("xb") as stream:
                    while chunk := await file.read(1024 * 1024):
                        size += len(chunk)
                        total += len(chunk)
                        if total > config.max_file_mb * 1024 ** 2:
                            raise ValueError(f"本次上传总大小不能超过 {config.max_file_mb} MB，请分批上传。")
                        runtime.capacity(visitor, len(chunk))
                        digest.update(chunk)
                        stream.write(chunk)
                if not size:
                    raise ValueError("不能上传空文件，请重新选择。")
                duration = await asyncio.to_thread(runtime.platforms().duration, path)
                if not duration or duration <= 0:
                    raise ValueError(f"无法读取「{name[:60]}」，请确认它是完整的音视频文件。")
                if duration > config.max_duration:
                    raise ValueError(f"「{name[:60]}」超过本站 {config.max_duration // 60} 分钟的时长上限。")
                hexdigest = digest.hexdigest()
                with visitor.store.connect() as db:
                    old = db.execute("SELECT id, name FROM web_uploads WHERE digest=?", (hexdigest,)).fetchone()
                    if old:
                        path.unlink()
                        identifier = old["id"]
                    else:
                        db.execute("INSERT INTO web_uploads VALUES (?, ?, ?, ?, ?, ?)",
                                   (identifier, name[:200], str(path), hexdigest, size, time.time()))
                saved.append({"id": identifier, "name": name[:200], "bytes": size, "duration": duration})
            return {"files": saved}
        except Exception:
            for path in created_paths:
                path.unlink(missing_ok=True)
            # A batch is atomic from the browser's point of view.
            with visitor.store.connect() as db:
                for path in created_paths:
                    db.execute("DELETE FROM web_uploads WHERE path=?", (str(path),))
            raise
        finally:
            for file in files:
                await file.close()
            with visitor.lock:
                visitor.uploads_active -= 1

    @application.get("/api/resolve/progress")
    def resolve_progress(request: Request):
        with request.state.visitor.lock:
            return dict(request.state.visitor.parse_progress)

    @application.post("/api/resolve")
    async def resolve(request: Request, body: ResolveBody):
        visitor, runtime = request.state.visitor, rt()
        if not visitor.parse_lock.acquire(blocking=False):
            raise HTTPException(409, "上一批素材正在解析，请等待或先取消。")
        if not runtime.parse_slots.acquire(blocking=False):
            visitor.parse_lock.release()
            raise HTTPException(429, "当前解析较多，请稍后再试。")
        cancel = __import__("threading").Event()
        with visitor.lock:
            visitor.parse_progress = {"active": True, "kind": body.kind, "loaded": 0,
                                      "total": None, "title": "", "message": "正在解析素材或合集目录"}

        def progress(loaded, total, title):
            title = str(title or "合集")[:200]
            total = int(total) if total is not None else None
            loaded = max(0, int(loaded))
            message = f"正在解析《{title}》：已读取 {loaded}" + (f" / {total}" if total is not None else " 条")
            with visitor.lock:
                visitor.parse_progress = {"active": True, "kind": body.kind, "loaded": loaded,
                                          "total": total, "title": title, "message": message}

        def work():
            try:
                urls = [m.group().rstrip(").,;!?") for m in VIDEO_LINK.finditer(body.text)]
                if len(urls) + len(body.uploads) > config.batch_size:
                    raise ValueError(f"每批最多解析 {config.batch_size} 条素材。")
                valid, errors = [], []
                for url in urls:
                    if platform_url(url):
                        valid.append(url)
                    else:
                        errors.append(Media("invalid:" + hashlib.sha256(url.encode()).hexdigest(),
                                            "无法识别", url[:100], "", error="支持抖音、B 站和 YouTube 链接；本地文件请使用上传。"))
                if body.text.strip() and not urls:
                    errors.append(Media("invalid:text", "无法识别", body.text[:100], "",
                                        error="没有找到视频链接。电脑文件和文件夹请使用上传入口。"))
                platform = runtime.platforms()
                try:
                    with platform.session:
                        media, duplicates = platform.resolve("\n".join(valid), [], cancel.is_set,
                                                              progress=progress, max_items=min(config.max_jobs, 1000)) if valid else ([], 0)
                        if len(media) > min(config.max_jobs, 1000):
                            raise ValueError(f"合集展开后超过本站 {min(config.max_jobs, 1000)} 条素材上限。")
                        if sum(not item.collection_key for item in media) > config.batch_size:
                            raise ValueError(f"链接包含过多分 P，请指定单个分 P；每批最多 {config.batch_size} 条。")
                        if body.kind == "transcribe":
                            with visitor.store.connect() as db:
                                for upload_id in body.uploads:
                                    row = db.execute("SELECT * FROM web_uploads WHERE id=?", (upload_id,)).fetchone()
                                    if not row or not Path(row["path"]).is_file():
                                        raise ValueError("上传文件已失效，请重新选择文件。")
                                    media.append(Media("local:" + row["digest"], "本地文件", Path(row["name"]).stem,
                                                       row["path"], platform.duration(row["path"])))
                finally:
                    platform.session.close()
                seen, result = set(), []
                for item in media + errors:
                    if cancel.is_set():
                        raise Cancelled
                    if item.key and item.key in seen:
                        duplicates += 1
                        continue
                    if item.key:
                        seen.add(item.key)
                    if item.duration and item.duration > config.max_duration:
                        item = Media(**(asdict(item) | {"error": f"超过本站 {config.max_duration // 60} 分钟时长上限。"}))
                    token = visitor.register(item)
                    result.append({"token": token, "title": item.title, "source": item.source,
                                   "duration": item.duration, "error": item.error,
                                   "collection_key": item.collection_key, "collection_title": item.collection_title,
                                   "collection_index": item.collection_index})
                if not result:
                    raise ValueError("请先粘贴链接，或上传音视频文件。")
                return {"items": result, "duplicates": duplicates,
                        "collections": len({item.collection_key for item in media if item.collection_key})}
            finally:
                with visitor.lock:
                    visitor.parse_progress = visitor.parse_progress | {"active": False}
                visitor.parse_lock.release()
                runtime.parse_slots.release()
        task = asyncio.create_task(asyncio.to_thread(work))
        try:
            while not task.done():
                if await request.is_disconnected():
                    cancel.set()
                await asyncio.sleep(.1)
            return await task
        except Cancelled:
            raise HTTPException(409, "解析已取消，输入内容已保留。")
        except MediaError as exc:
            raise HTTPException(400, str(exc)) from exc
        finally:
            if not task.done():
                cancel.set()

    @application.post("/api/jobs")
    def create_jobs(request: Request, body: JobBody):
        visitor, runtime = request.state.visitor, rt()
        runtime.capacity(visitor)
        with visitor.lock:
            rows = visitor.all_jobs()
            materials = [visitor.material(token) for token in dict.fromkeys(body.tokens)]
            if sum(not media.collection_key for media in materials) > config.batch_size:
                raise ValueError(f"普通素材每批最多提交 {config.batch_size} 条。")
            if len(materials) > min(config.max_jobs, 1000):
                raise ValueError(f"合集素材每批最多提交 {min(config.max_jobs, 1000)} 条。")
            current = {(row["key"], row["kind"], row["downloadMode"])
                       for row in rows if row["status"] in (*ACTIVE, "waiting")}
            mode = body.download_mode if body.kind == "download" else "video"
            items, seen = [], set()
            for media in materials:
                if media.error or (body.kind == "download" and media.source == "本地文件"):
                    raise ValueError("所选素材中包含不可用项目，请重新勾选。")
                if (media.key, body.kind, mode) not in current and media.key not in seen:
                    items.append(media)
                    seen.add(media.key)
            if not items:
                raise HTTPException(409, "这些素材已在队列中，不会重复添加。")
            if len(rows) + len(items) > config.max_jobs:
                raise ValueError("当前任务记录已达到上限，请联系站长或等待自动清理。")
            options = visitor.options(body.model_dump()) | {"kind": body.kind}
            if body.kind == "download":
                options["download_mode"] = mode
            batch = visitor.store.create(items, options, waiting=True)
            ids = [row["id"] for row in visitor.store.list_jobs(batch)]
            if body.start:
                runtime.schedule(request.state.identifier, visitor, visitor.store.release_waiting_batch(batch))
        return {"batch": batch, "ids": ids, "count": len(ids)}

    @application.post("/api/jobs/action")
    def action(request: Request, body: ActionBody):
        visitor, runtime = request.state.visitor, rt()
        with visitor.lock:
            ids = require_jobs(visitor, body.ids)
            if not ids:
                if body.action == "start":
                    ids = [row["id"] for row in visitor.store.waiting_jobs()]
                elif body.action == "cancel":
                    ids = [row["id"] for row in visitor.store.active_jobs()]
                else:
                    raise ValueError("请先选择任务。")
            if body.action == "start":
                released = [jid for job in ids for jid in visitor.store.release_waiting(job)]
                runtime.schedule(request.state.identifier, visitor, released)
            elif body.action == "cancel":
                runtime.cancel(request.state.identifier, visitor, ids)
            elif body.action == "remove":
                return {"count": visitor.store.delete_waiting_many(ids)}
            elif body.action == "retry":
                options = visitor.options({"folder": body.folder}, patch=True) if body.folder else {}
                released = []
                for job in ids:
                    row = visitor.store.item(job)
                    if row["status"] not in RETRYABLE:
                        continue
                    if options:
                        visitor.store.change(job, target=options["root"])
                    released.extend(visitor.store.prepare_retry(row["batch"], job))
                runtime.schedule(request.state.identifier, visitor, released)
            else:
                if len(ids) != 1:
                    raise ValueError("请一次选择一条文稿进行语音重转。")
                row = visitor.store.item(ids[0])
                options = json.loads(row["options"])
                if options.get("kind") == "download" or row["status"] != "done":
                    raise ValueError("只有已完成的文稿可以语音重转。")
                if len(visitor.all_jobs()) >= config.max_jobs:
                    raise ValueError("当前任务记录已达到上限。")
                media = Media(**json.loads(row["media"]))
                if row["target"]:
                    options["root"] = row["target"]
                batch = visitor.store.create([media], options, parent=row["id"])
                runtime.schedule(request.state.identifier, visitor, visitor.store.jobs_to_run(batch))
                return {"batch": batch, "ids": [x["id"] for x in visitor.store.list_jobs(batch)]}
        return {"count": len(ids)}

    @application.patch("/api/jobs")
    def edit(request: Request, body: EditBody):
        visitor = request.state.visitor
        with visitor.lock:
            ids = require_jobs(visitor, body.ids)
            options = visitor.options(body.model_dump(), patch=True)
            if body.alias is not None:
                if len(ids) != 1:
                    raise ValueError("简称只能逐条修改。")
                count = int(visitor.store.edit_waiting(ids[0], body.alias, options))
            else:
                if not options:
                    raise ValueError("请先选择需要调整的配置。")
                count = visitor.store.edit_waiting_many(ids, options)
        return {"count": count}

    @application.get("/api/jobs/{job_id}")
    def job_detail(request: Request, job_id: int):
        visitor = request.state.visitor
        require_jobs(visitor, [job_id])
        return visitor.public_job(visitor.store.item(job_id), detail=True)

    @application.put("/api/settings")
    def settings(request: Request, body: SettingsBody):
        visitor = request.state.visitor
        visitor.options(body.model_dump())
        visitor.store.save_settings(body.model_dump())
        return {"settings": visitor.settings()}

    @application.post("/api/space/cleanup")
    def clear_space(request: Request):
        visitor, runtime = request.state.visitor, rt()
        if not visitor.parse_lock.acquire(blocking=False):
            raise HTTPException(409, "素材正在解析，请先停止解析后再清理。")
        try:
            with visitor.lock, runtime.lock:
                if visitor.store.active_jobs() or visitor.store.waiting_jobs():
                    raise HTTPException(409, "请先停止运行任务、移除等待任务，再清理空间。")
                if visitor.downloads_active or visitor.uploads_active or visitor.exports_active:
                    raise HTTPException(409, "文件正在上传、打包或下载，请等操作结束后再清理。")
                for name in ("uploads", "exports", "temp", "media-cache"):
                    target = visitor.root / name
                    if target.is_symlink() or target.resolve().parent != visitor.root.resolve():
                        raise HTTPException(409, "无法安全清理目录，请联系站长。")
                    if target.exists():
                        shutil.rmtree(target)
                    target.mkdir()
                with visitor.store.connect() as db:
                    db.executescript("DELETE FROM jobs; DELETE FROM batches; DELETE FROM web_uploads; DELETE FROM web_media;")
            return {"cleared": True}
        finally:
            visitor.parse_lock.release()

    @application.post("/api/models/small/{operation}")
    def model(request: Request, operation: Literal["download", "cancel"]):
        runtime = rt()
        if operation == "download":
            runtime.start_model(request.state.identifier)
        elif runtime.model_owner == request.state.identifier:
            runtime.model_stop.set()
            runtime.model_status["message"] = "正在停止下载"
        else:
            raise HTTPException(403, "只能停止由你发起的模型下载。")
        return runtime.model_state(request.state.identifier)

    def output_file(visitor, row, name):
        if row["status"] not in {"done", "save_pending"} or not row["result"]:
            raise HTTPException(409, "结果尚未就绪，请等待任务完成。")
        result = json.loads(row["result"])
        if name == DOWNLOAD_FILES.get(result.get("kind")):
            destination = Path(row["destination"]) / name if row["status"] == "done" else Path(result.get("path", ""))
            if not destination.is_file() or not destination.resolve().is_relative_to(visitor.root.resolve()):
                raise HTTPException(404, "文件已被清理，请重新下载。")
            return destination
        if "segments" in result and name in {"文案.txt", "字幕.srt"}:
            return export_contents(result, "both")[name]
        raise HTTPException(404, "没有找到该格式的文件。")

    @application.get("/api/jobs/{job_id}/files/{name}")
    def download(request: Request, job_id: int, name: str, inline: bool = False):
        visitor = request.state.visitor
        require_jobs(visitor, [job_id])
        row = visitor.store.item(job_id)
        payload = output_file(visitor, row, name)
        title = safe_name(json.loads(row["media"])["title"])
        if isinstance(payload, Path):
            with visitor.lock:
                visitor.downloads_active += 1

            def finished():
                with visitor.lock:
                    visitor.downloads_active -= 1
            mode = json.loads(row["options"]).get("download_mode", "video")
            return EphemeralFileResponse(payload, media_type=DOWNLOAD_TYPES[mode], filename=title + Path(name).suffix, cleanup=finished,
                                         content_disposition_type="inline" if inline else "attachment")
        # RFC 5987 filename preserves Chinese names without unsafe header interpolation.
        from urllib.parse import quote
        return Response(payload.encode("utf-8-sig"), media_type="text/plain; charset=utf-8",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(title + Path(name).suffix)}"})

    @application.post("/api/exports")
    def export(request: Request, body: ExportBody):
        visitor, runtime = request.state.visitor, rt()
        ids = require_jobs(visitor, body.ids)
        if not runtime.export_slot.acquire(blocking=False):
            raise HTTPException(429, "有一份文件正在打包或下载，请稍后再试。")
        with visitor.lock:
            visitor.exports_active += 1
        archive = visitor.root / "temp" / f"export-{secrets.token_hex(8)}.zip"
        reservation = secrets.token_hex(16)

        def cleanup():
            try:
                archive.unlink(missing_ok=True)
            finally:
                with visitor.lock:
                    visitor.exports_active -= 1
                with runtime.lock:
                    runtime.export_reservations.pop(reservation, None)
                runtime.export_slot.release()
        try:
            entries = []
            for job in ids:
                row = visitor.store.item(job)
                options = json.loads(row["options"])
                title = safe_name(json.loads(row["media"])["title"])
                names = [DOWNLOAD_FILES[options.get("download_mode", "video")]] if options.get("kind") == "download" else (
                    ["文案.txt", "字幕.srt"] if options["format"] == "both" else
                    ["文案.txt"] if options["format"] == "txt" else ["字幕.srt"])
                for name in names:
                    payload = output_file(visitor, row, name)
                    if isinstance(payload, str):
                        payload = payload.encode("utf-8-sig")
                    entries.append((f"{job}-{title}/{name}", payload))
            expected = sum(payload.stat().st_size if isinstance(payload, Path) else len(payload)
                           for _, payload in entries) + 4096 * len(entries) + 22
            with runtime.lock:
                try:
                    runtime.capacity(visitor, expected)
                except ValueError as exc:
                    raise ValueError("打包所需的临时空间不足，请分别下载文件。") from exc
                runtime.export_reservations[reservation] = (visitor.root.name, expected)
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as zip:
                for entry, payload in entries:
                    if isinstance(payload, Path):
                        zip.write(payload, entry)
                    else:
                        zip.writestr(entry, payload)
            return EphemeralFileResponse(archive, media_type="application/zip", filename="片语导出.zip", cleanup=cleanup)
        except Exception:
            cleanup()
            raise

    @application.get("/healthz")
    def health():
        return {"status": "ok", "app": "pianyu"}

    application.mount("/assets", StaticFiles(directory=STATIC), name="assets")

    from web.pages import register_pages
    register_pages(application, STATIC)

    return application


app = create_app()
