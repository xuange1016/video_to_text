"""YouTube single-video integration with the upstream yt-dlp command line."""
from __future__ import annotations

import importlib.util
import json
import math
import os
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from requests.utils import get_environ_proxies

from platforms import Media, MediaError


YOUTUBE_HOSTS = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com",
                           "youtu.be", "www.youtu.be", "www.youtube-nocookie.com", "youtube-nocookie.com"})
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")


def canonical_youtube(value):
    url = urlsplit(value)
    host = url.hostname
    video_id = ""
    if (url.scheme in {"http", "https"} and host in YOUTUBE_HOSTS
            and not url.username and not url.password and url.port is None):
        parts = url.path.strip("/").split("/")
        if host in {"youtu.be", "www.youtu.be"} and len(parts) == 1:
            video_id = parts[0]
        elif len(parts) == 2 and parts[0] in {"shorts", "embed", "live", "v"}:
            video_id = parts[1]
        elif parts == ["watch"]:
            video_id = parse_qs(url.query).get("v", [""])[0]
    if not VIDEO_ID.fullmatch(video_id):
        raise MediaError("invalid", "请粘贴 YouTube 的单条视频或 Shorts 链接。播放列表和频道链接暂不支持。")
    return video_id, f"https://www.youtube.com/watch?v={video_id}"


def youtube_command(platform):
    if platform.ytdlp:
        executable = [platform.ytdlp]
    elif not getattr(sys, "frozen", False) and importlib.util.find_spec("yt_dlp"):
        executable = [sys.executable, "-m", "yt_dlp"]
    else:
        raise MediaError("platform", "找不到 yt-dlp，请检查片语的媒体工具。")
    command = [*executable, "--ignore-config", "--no-plugin-dirs", "--no-cache-dir", "--no-playlist",
               "--use-extractors", "youtube", "--socket-timeout", "10", "--retries", "1",
               "--extractor-retries", "1", "--fragment-retries", "1", "--encoding", "utf-8"]
    # Playwright's pinned runtime meets yt-dlp's minimum, even if PATH has an older Node.
    playwright = importlib.util.find_spec("playwright")
    node = None
    if playwright and playwright.origin:
        bundled = Path(playwright.origin).parent / "driver" / ("node.exe" if os.name == "nt" else "node")
        if bundled.is_file():
            node = str(bundled)
    node = node or shutil.which("node")
    if node:
        command.extend(["--js-runtimes", f"node:{node}"])
    return command


def youtube_error(message):
    message = message.lower()
    if re.search(r"\bhttp(?: error)? 429\b", message) or any(token in message for token in (
            "too many requests", "not a bot", "confirm you are human", "confirm you're human", "captcha")):
        return MediaError("youtube_rate_limit", "YouTube 暂时限制下载请求或要求人机验证。使用代理时可切换节点，或稍后重试。")
    if any(token in message for token in ("private video", "sign in", "log in", "age-restricted",
                                          "not available in your country", "members-only")):
        return MediaError("restricted", "YouTube 提示此视频需要登录，或受私密、年龄、会员或地区限制。")
    if re.search(r"\bhttp(?: error)? 403\b", message):
        return MediaError("youtube_forbidden", "YouTube 拒绝了获取请求（HTTP 403）。请稍后重试；使用代理时可换节点再试。")
    if any(token in message for token in ("timed out", "connection", "proxy", "unable to download webpage",
                                          "certificate_verify_failed", "network is unreachable")):
        return MediaError("network", "片语连接 YouTube 时超时或连接中断。请检查系统网络或代理后重试。")
    if any(token in message for token in ("video unavailable", "has been removed", "http error 404")):
        return MediaError("expired", "该 YouTube 视频已删除或不可用。")
    if "requested format" in message:
        return MediaError("no_quality", "YouTube 没有提供符合当前选项的可用媒体。可换清晰度或链接重试。")
    if "javascript runtime" in message or "challenge solving failed" in message:
        return MediaError("platform", "YouTube 解析需要新版 yt-dlp 及 Deno 或 Node.js 22 及以上。")
    return MediaError("platform", "YouTube 返回异常。请稍后重试，或检查 yt-dlp 是否需要更新。")


def youtube_info(platform, value, cancel, *, captions=False):
    from downloads import run_process

    video_id, url = canonical_youtube(value)
    fields = "id,title,duration,live_status,language,format_id"
    if captions:
        fields += ",subtitles,automatic_captions"
    response = run_process([*youtube_command(platform), "--simulate", "--ignore-no-formats-error",
                            "--print", f"%(.{{{fields}}})j", "--", url], cancel,
                           total_timeout=55, error=youtube_error)
    try:
        info = json.loads(next(line for line in reversed(response.splitlines()) if line.startswith("{")))
        if not isinstance(info, dict) or info.get("id") != video_id:
            raise ValueError
        duration = float(info.get("duration") or 0)
        if not math.isfinite(duration) or duration < 0:
            raise ValueError
    except (ValueError, TypeError, StopIteration) as exc:
        raise MediaError("platform", "无法读取 YouTube 视频信息。请稍后重试。") from exc
    if info.get("live_status") in {"is_live", "is_upcoming", "post_live"}:
        raise MediaError("restricted", "请等待 YouTube 直播结束且回放可播放后再试。")
    # yt-dlp can exit successfully with a title from fallback metadata after the
    # player rejects the request. A usable format or caption still suffices.
    if not info.get("format_id") and not (captions and next(caption_tracks(info), None)):
        diagnostics = "\n".join(line for line in response.splitlines() if line.startswith(("WARNING:", "ERROR:")))
        error = youtube_error(diagnostics)
        if error.code in {"youtube_rate_limit", "youtube_forbidden", "restricted", "network", "expired"}:
            raise error
    limit = getattr(platform, "max_duration", None)
    if limit and (not duration or duration > limit):
        raise MediaError("restricted", f"本站只处理可确认时长且不超过 {limit // 60} 分钟的视频。")
    return info, duration or None


def resolve_youtube(platform, value, cancel):
    video_id, url = canonical_youtube(value)
    info, duration = youtube_info(platform, url, cancel)
    title = str(info.get("title") or "").strip() or f"YouTube {video_id}"
    return Media(f"youtube:{video_id}", "YouTube", title, url, duration)


def caption_tracks(info):
    auto = info.get("automatic_captions") or {}
    original = next((code for code in auto if code.lower().endswith("-orig")), "")
    language = str(original or info.get("language") or "").lower().split("-")[0]
    proxy = get_environ_proxies("https://www.youtube.com/").get("https")
    request_options = {"allow_redirects": False}
    if proxy:
        # Use the same configured connection as yt-dlp only for trusted caption URLs.
        request_options["proxies"] = {"https": proxy}
    groups = []
    for name in ("subtitles", "automatic_captions"):
        for code, tracks in (info.get(name) or {}).items():
            if code == "live_chat":
                continue
            choices = []
            for track in tracks:
                url = urlsplit(track.get("url") or "")
                ext = track.get("ext")
                if (ext in {"json3", "vtt", "srt"} and url.scheme == "https"
                        and url.hostname in YOUTUBE_HOSTS and url.path == "/api/timedtext"
                        and url.port is None and not url.username and not url.password
                        and "tlang" not in parse_qs(url.query, keep_blank_values=True)):
                    choices.append({"url": url.geturl(), "ext": ext,
                                    "request_options": request_options})
            if choices:
                base = code.lower().split("-")[0]
                rank = (base != language, name != "subtitles", base not in {"zh", "en"},
                        not code.lower().endswith("-orig"))
                groups.append((rank, sorted(choices, key=lambda t: ("json3", "vtt", "srt").index(t["ext"]))))
    for _, tracks in sorted(groups, key=lambda group: group[0])[:3]:
        yield from tracks
