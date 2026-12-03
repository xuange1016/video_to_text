"""Isolated browser stores and a single, global, durable-job scheduler."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import shutil
import stat
import threading
import time
from collections import OrderedDict, defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

from downloads import DOWNLOAD_LABELS
from engine import MODEL_SIZES, Transcriber, model_path, result_text
from platforms import Cancelled, Media, Platforms
from storage import ACTIVE, RETRYABLE, Store, run_batch
from web.config import Config
from web.security import LimitedPlatformsMixin, PublicSession, folder_name

LOG = logging.getLogger("pianyu.web")
COOKIE = "pianyu_session"
DEFAULTS = {"folder": "片语导出", "model": "small", "format": "both", "parallelism": 1,
            "reducedMotion": False, "quality": "720"}


def directory_bytes(path: Path) -> int:
    total = 0
    for candidate in path.rglob("*"):
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            # SQLite WALs, temporary exports and cancelled-job files can disappear during a scan.
            continue
        if stat.S_ISREG(info.st_mode):
            total += info.st_size
    return total


class WebPlatforms(LimitedPlatformsMixin, Platforms):
    def __init__(self, config):
        super().__init__(config.ffprobe, config.ytdlp)
        headers = dict(self.session.headers)
        self.session.close()
        self.session = PublicSession()
        self.session.headers.update(headers)
        self.max_duration = config.max_duration


class WebTranscriber(Transcriber):
    def __init__(self, models):
        super().__init__(models, cpu_threads=max(1, min(2, os.cpu_count() or 1)), num_workers=1)
        self.inference_lock = threading.Lock()

    def transcribe(self, *args, **kwargs):
        # Downloads can run concurrently; only one CPU model is loaded/inferred at a time.
        cancel = args[3] if len(args) > 3 else kwargs["cancel"]
        report = args[2] if len(args) > 2 else kwargs["report"]
        while not self.inference_lock.acquire(timeout=.2):
            report("loading", None)
            if cancel():
                raise Cancelled
        try:
            return super().transcribe(*args, **kwargs)
        finally:
            self.inference_lock.release()


class Visitor:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        for name in ("uploads", "exports", "temp", "media-cache"):
            (root / name).mkdir(exist_ok=True)
        self.store = Store(root / "state.sqlite3")
        self.lock = threading.RLock()
        self.parse_lock = threading.Lock()
        self.parse_progress = {"active": False, "kind": "", "loaded": 0,
                               "total": None, "title": "", "message": ""}
        self.downloads_active = 0
        self.uploads_active = 0
        self.exports_active = 0
        self.touched = 0.0
        self.touch()
        with self.store.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS web_uploads (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, path TEXT NOT NULL,
                    digest TEXT NOT NULL, bytes INTEGER NOT NULL, created REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS web_media (
                    token TEXT PRIMARY KEY, media TEXT NOT NULL, created REAL NOT NULL
                );
            """)

    def touch(self):
        if time.time() - self.touched > 60:
            (self.root / "visited").touch()
            self.touched = time.time()

    def settings(self):
        return self.store.settings(DEFAULTS)

    def register(self, media):
        token = secrets.token_hex(16)
        with self.store.connect() as db:
            db.execute("INSERT INTO web_media VALUES (?, ?, ?)",
                       (token, json.dumps(asdict(media), ensure_ascii=False), time.time()))
        return token

    def material(self, token):
        with self.store.connect() as db:
            row = db.execute("SELECT media FROM web_media WHERE token=?", (token,)).fetchone()
        if not row:
            raise ValueError("素材信息已失效，请重新解析。")
        return Media(**json.loads(row["media"]))

    def options(self, values, *, patch=False):
        result = {} if patch else self.settings()
        for key, allowed in (("model", {"small", "medium"}), ("format", {"txt", "srt", "both"}),
                             ("quality", {"720", "1080", "best"})):
            if values.get(key):
                if values[key] not in allowed:
                    raise ValueError("请选择可用的模型、格式或清晰度。")
                result[key] = values[key]
        if values.get("folder") or not patch:
            result["folder"] = folder_name(values.get("folder") or result.get("folder", ""))
        if "folder" in result:
            result["root"] = str(self.root / "exports" / result["folder"])
        return result

    def all_jobs(self):
        return self.store._job_rows("1=1", ())

    def public_job(self, row, detail=False):
        row = dict(row)
        if detail:
            media = json.loads(row.pop("media"))
            options = json.loads(row.pop("options"))
            payload = json.loads(row["result"]) if row.get("result") else None
            row.update(media)
            mode = options.get("download_mode", "video")
            row.update(kind=options.get("kind", "transcribe"), model=options.get("model", "small"),
                       downloadMode=mode, kindLabel=DOWNLOAD_LABELS[mode] if options.get("kind") == "download" else "提取文案",
                       format=options.get("format", "both"), quality=options.get("quality", "720"),
                       folder=Path(options["root"]).name,
                       text=result_text(payload) if payload and "segments" in payload else "",
                       result=payload)
            if payload and row["kind"] == "download":
                row["result"] = {k: v for k, v in payload.items() if k not in {"cache", "path"}}
        else:
            row["folder"] = Path(row.get("root") or "片语导出").name
        local = row.get("source") == "本地文件"
        row["locator"] = row.get("title", "") if local else row.get("ref", "")
        for key in ("ref", "root", "destination", "target", "job_options"):
            row.pop(key, None)
        row.pop("media", None)
        row["key"] = hashlib.sha256(row.get("key", "").encode()).hexdigest()[:20]
        # Error messages may originate from OS calls; use the engine's Chinese descriptions only.
        return row


class Runtime:
    def __init__(self, config: Config):
        self.config = config
        self.sessions = config.data / "sessions"
        self.sessions.mkdir(exist_ok=True)
        self.models = Path(os.getenv("PIANYU_WEB_MODELS", str(config.data / "models")))
        self.models.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("HF_HOME", str(config.data / "huggingface"))
        secret_file = config.data / ".session-key"
        try:
            descriptor = os.open(secret_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            self.secret = secret_file.read_bytes()
        else:
            self.secret = secrets.token_bytes(32)
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(self.secret)
        self.lock = threading.RLock()
        self.visitors = {}
        self.pending = OrderedDict()
        self.inflight = {}
        self.estimates = {}
        self.closed = False
        self.pool = ThreadPoolExecutor(max_workers=config.parallel, thread_name_prefix="pianyu-media")
        self.transcriber = WebTranscriber(self.models)
        self.parse_slots = threading.BoundedSemaphore(2)
        self.export_slot = threading.BoundedSemaphore(1)
        self.export_reservations = {}
        self.buckets = defaultdict(deque)
        self.model_stop = threading.Event()
        self.model_owner = ""
        self.model_thread = None
        self.model_status = {"status": "idle", "progress": None, "message": ""}
        self.last_cleanup = 0.0
        self.sweeper_stop = threading.Event()
        self.sweeper = threading.Thread(target=self._sweep_loop, daemon=True, name="pianyu-cleanup")
        self.sweeper.start()

    def platforms(self):
        return WebPlatforms(self.config)

    def signature(self, identifier):
        return hmac.new(self.secret, identifier.encode(), hashlib.sha256).hexdigest()

    def rate(self, key, maximum, window=60):
        with self.lock:
            now = time.monotonic()
            queue = self.buckets[key]
            while queue and queue[0] < now - window:
                queue.popleft()
            if len(queue) >= maximum:
                return False
            queue.append(now)
            if len(self.buckets) > 5000:
                for old in list(self.buckets):
                    if not self.buckets[old] or self.buckets[old][-1] < now - 3600:
                        self.buckets.pop(old, None)
            return True

    def visitor(self, cookie, ip):
        identifier = None
        if cookie and re.fullmatch(r"[a-f0-9]{32}\.[a-f0-9]{64}", cookie):
            candidate, signature = cookie.split(".")
            if hmac.compare_digest(signature, self.signature(candidate)) and (self.sessions / candidate).is_dir():
                identifier = candidate
        created = identifier is None
        with self.lock:
            if created:
                if not self.rate(("new", ip), 12, 3600) or len(list(self.sessions.iterdir())) >= 200:
                    raise ValueError("当前访问较多，请稍后再试。")
                identifier = secrets.token_hex(16)
            if identifier not in self.visitors:
                self.visitors[identifier] = Visitor(self.sessions / identifier)
            visitor = self.visitors[identifier]
        visitor.touch()
        return identifier, visitor, f"{identifier}.{self.signature(identifier)}", created

    def capacity(self, visitor, incoming=0):
        cfg = self.config
        with self.lock:
            reserved = list(self.export_reservations.values())
        own = sum(size for identifier, size in reserved if identifier == visitor.root.name)
        total = sum(size for _, size in reserved)
        if directory_bytes(visitor.root) + incoming + own > cfg.session_mb * 1024 ** 2:
            raise ValueError("你的临时空间已满。请先下载结果，再到设置中清理空间。")
        if directory_bytes(self.sessions) + incoming + total > cfg.total_mb * 1024 ** 2:
            raise ValueError("本站临时空间已满，请稍后再试。")
        if shutil.disk_usage(cfg.data).free < incoming + 256 * 1024 ** 2:
            raise ValueError("服务器剩余空间不足，请稍后再试。")

    def model_state(self, owner):
        return {"items": {name: {"ready": bool(model_path(name, self.models)), "size": size}
                          for name, size in MODEL_SIZES.items()},
                "smallDownload": self.model_status | {"canCancel": self.model_owner == owner}}

    def start_model(self, owner):
        with self.lock:
            if self.model_thread and self.model_thread.is_alive():
                raise ValueError("模型正在下载，请等待完成。")
            if model_path("small", self.models):
                return
            if shutil.disk_usage(self.models).free < 600 * 1024 ** 2:
                raise ValueError("模型缓存空间不足，请联系站长。")
            self.model_stop.clear()
            self.model_owner = owner
            self.model_status = {"status": "downloading", "progress": None, "message": "正在准备下载"}

            def target():
                try:
                    def report(_stage, progress):
                        self.model_status = {"status": "downloading", "progress": progress,
                                             "message": "正在下载 small 模型"}
                    self.transcriber.ensure_model("small", report, self.model_stop.is_set)
                    self.model_status = {"status": "done", "progress": 1, "message": "small 模型已就绪"}
                except Cancelled:
                    self.model_status = {"status": "cancelled", "progress": None, "message": "下载已停止，可以重试"}
                except Exception:
                    LOG.exception("Model preparation failed")
                    self.model_status = {"status": "failed", "progress": None,
                                         "message": "模型下载失败，请检查网络或联系站长后重试"}
            self.model_thread = threading.Thread(target=target, daemon=True, name="pianyu-model")
            self.model_thread.start()

    def schedule(self, identifier, visitor, jobs):
        with self.lock:
            for job in jobs:
                key = (identifier, job)
                # A terminal status can be visible just before the old worker's finally runs.
                # Preserve that immediate retry and release it once the old worker exits.
                self.pending[key] = visitor
            self._pump()

    def _pump(self):
        while self.pending and len(self.inflight) < self.config.parallel and not self.closed:
            active_counts = defaultdict(int)
            for identifier, _ in self.inflight:
                active_counts[identifier] += 1
            key = next((key for key, visitor in self.pending.items()
                        if key not in self.inflight and active_counts[key[0]] < visitor.settings()["parallelism"]), None)
            if key is None:
                return
            visitor = self.pending.pop(key)
            if not visitor.store.item(key[1]):
                continue
            stop = threading.Event()
            self.inflight[key] = stop
            self.pool.submit(self._run, key, visitor, stop)

    def observe(self, key, stage, progress):
        with self.lock:
            if progress is None or stage not in {"audio", "downloading", "transcribing"}:
                self.estimates.pop(key, None)
                return
            now = time.monotonic()
            old = self.estimates.get(key)
            if not old or old[0] != stage or progress < old[3]:
                self.estimates[key] = (stage, now, progress, progress, now, None)
                return
            _, started, initial, _, _, _ = old
            elapsed, gain = now - started, progress - initial
            eta = math.ceil((1 - progress) * elapsed / gain) if elapsed >= 1.5 and gain >= .04 else None
            self.estimates[key] = (stage, started, initial, progress, now, eta)

    def _run(self, key, visitor, stop):
        job = key[1]
        started, last_check = time.monotonic(), [0.0]
        quota_error = [""]

        def cancelled():
            now = time.monotonic()
            if now - last_check[0] > 3:
                last_check[0] = now
                try:
                    self.capacity(visitor)
                    if now - started > max(600, self.config.max_duration * 3):
                        raise ValueError("处理时间过长，任务已停止。请缩短素材后重试。")
                except ValueError as exc:
                    quota_error[0] = str(exc)
                    stop.set()
            return stop.is_set() or self.closed
        try:
            record = visitor.store.item(job)
            platform = self.platforms()
            with platform.session:
                run_batch(visitor.store, record["batch"], job, "", platform, self.transcriber,
                          self.config.ffmpeg, visitor.root / "temp", lambda: None, cancelled,
                          observe=lambda jid, stage, progress: self.observe((key[0], jid), stage, progress),
                          media_cache=visitor.root / "media-cache")
            if quota_error[0]:
                record = visitor.store.item(job)
                visitor.store.change(job, status="save_pending" if record["result"] else "failed",
                                     progress=None, error=quota_error[0])
        except Exception:
            LOG.exception("Web task failed")
            record = visitor.store.item(job)
            if record:
                visitor.store.change(job, status="save_pending" if record["result"] else "failed",
                                     error="任务处理失败，请重试。", progress=None)
        finally:
            with self.lock:
                self.inflight.pop(key, None)
                self.estimates.pop(key, None)
                self._pump()

    def cancel(self, identifier, visitor, jobs):
        with self.lock:
            for job in jobs:
                key = (identifier, job)
                if key in self.pending:
                    self.pending.pop(key)
                    row = visitor.store.item(job)
                    visitor.store.change(job, status="save_pending" if row["result"] else "cancelled",
                                         progress=None, error="已取消，可单独重试。")
                if key in self.inflight:
                    self.inflight[key].set()

    def public_jobs(self, identifier, visitor):
        result = []
        for row in visitor.all_jobs():
            row = visitor.public_job(row)
            if row["kind"] == "download" and row["hasResult"] and not row.get("duration"):
                record = visitor.store.item(row["id"])
                if record and record["result"]:
                    row["duration"] = json.loads(record["result"]).get("duration")
            with self.lock:
                key = (identifier, row["id"])
                estimate = self.estimates.get(key)
                row["eta"] = estimate[5] if estimate and time.monotonic() - estimate[4] < 10 else None
                row["stopping"] = bool(key in self.inflight and self.inflight[key].is_set())
            result.append(row)
        return result

    def _sweep_loop(self):
        while not self.sweeper_stop.wait(60):
            if time.time() - self.last_cleanup >= 3600:
                self.cleanup()

    def cleanup(self):
        self.last_cleanup = time.time()
        cutoff = time.time() - self.config.retention_days * 86400
        with self.lock:
            busy = {key[0] for key in (*self.pending, *self.inflight)}
            for path in self.sessions.iterdir():
                if not re.fullmatch(r"[a-f0-9]{32}", path.name) or not path.is_dir() or path.is_symlink():
                    continue
                marker = path / "visited"
                if path.name in busy or (marker.stat().st_mtime if marker.exists() else path.stat().st_mtime) >= cutoff:
                    continue
                # The exact resolved target must be an immediate child of the session root.
                if path.resolve().parent == self.sessions.resolve():
                    self.visitors.pop(path.name, None)
                    shutil.rmtree(path)

    def close(self):
        self.closed = True
        self.sweeper_stop.set()
        self.model_stop.set()
        with self.lock:
            for stop in self.inflight.values():
                stop.set()
        self.pool.shutdown(wait=True, cancel_futures=True)
