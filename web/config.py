"""Conservative self-hosted defaults; no cloud account or paid API required."""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]


def find_binary(name: str) -> str | None:
    explicit = os.getenv(f"PIANYU_{name.replace('-', '_').upper()}")
    if explicit:
        return explicit
    executable = name + (".exe" if os.name == "nt" else "")
    # The adjacent Windows release is useful for local development only.
    for folder in (PROJECT / "tools", PROJECT / ".build/tools", PROJECT.parent / "片语/tools"):
        if (folder / executable).is_file():
            return str(folder / executable)
    return shutil.which(name)


@dataclass
class Config:
    data: Path = field(default_factory=lambda: Path(os.getenv("PIANYU_WEB_DATA", str(PROJECT / ".web-data"))).resolve())
    parallel: int = field(default_factory=lambda: max(1, min(3, int(os.getenv("PIANYU_WEB_PARALLEL", "1")))))
    max_file_mb: int = field(default_factory=lambda: int(os.getenv("PIANYU_WEB_MAX_FILE_MB", "100")))
    session_mb: int = field(default_factory=lambda: int(os.getenv("PIANYU_WEB_SESSION_MB", "500")))
    total_mb: int = field(default_factory=lambda: int(os.getenv("PIANYU_WEB_TOTAL_MB", "4096")))
    max_duration: int = field(default_factory=lambda: int(os.getenv("PIANYU_WEB_MAX_DURATION", "1800")))
    batch_size: int = field(default_factory=lambda: int(os.getenv("PIANYU_WEB_BATCH_SIZE", "20")))
    max_jobs: int = field(default_factory=lambda: int(os.getenv("PIANYU_WEB_MAX_JOBS", "200")))
    retention_days: int = field(default_factory=lambda: int(os.getenv("PIANYU_WEB_RETENTION_DAYS", "7")))
    secure_cookie: bool = field(default_factory=lambda: os.getenv("PIANYU_WEB_SECURE_COOKIE", "0") == "1")
    ffmpeg: str | None = field(default_factory=lambda: find_binary("ffmpeg"))
    ffprobe: str | None = field(default_factory=lambda: find_binary("ffprobe"))
    ytdlp: str | None = field(default_factory=lambda: find_binary("yt-dlp"))
    test_mode: bool = False

    def __post_init__(self):
        if min(self.max_file_mb, self.session_mb, self.total_mb, self.max_duration,
               self.batch_size, self.max_jobs, self.retention_days) <= 0:
            raise ValueError("网页资源限额必须为正数。")
        self.data.mkdir(parents=True, exist_ok=True)
