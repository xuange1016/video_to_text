"""Web-only boundaries; the desktop engine may still use local file paths."""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

import requests

from platforms import MediaError, host_is
from youtube import YOUTUBE_HOSTS


def platform_url(value: str) -> bool:
    try:
        url = urlsplit(value)
        return (url.scheme in {"http", "https"} and not url.username and not url.password
                and url.port in {None, 80, 443}
                and ((url.hostname in YOUTUBE_HOSTS and url.port is None)
                     or host_is((url.hostname or "").lower().rstrip("."),
                                "douyin.com", "iesdouyin.com", "bilibili.com", "b23.tv", "bili2233.cn")))
    except ValueError:
        return False


def require_public_url(value: str):
    try:
        url = urlsplit(value)
        if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password:
            raise ValueError
        if url.port not in {None, 80, 443}:
            raise ValueError
        addresses = socket.getaddrinfo(url.hostname, url.port or (443 if url.scheme == "https" else 80),
                                       type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(row[4][0]).is_global for row in addresses):
            raise ValueError
    except (ValueError, OSError) as exc:
        raise requests.RequestException("不允许访问非公网媒体地址。") from exc


class PublicSession(requests.Session):
    """Check every request, including redirects, before the engine consumes URLs."""
    def __init__(self):
        super().__init__()
        self.trust_env = False

    def send(self, request, **kwargs):
        require_public_url(request.url)
        return super().send(request, **kwargs)


def folder_name(value: str) -> str:
    value = value.strip() or "片语导出"
    if (len(value) > 64 or value in {".", ".."} or value.endswith((".", " "))
            or any(c in value for c in '/\\<>:"|?*') or any(ord(c) < 32 for c in value)):
        raise ValueError("文件夹名称不能包含路径或特殊字符，最多 64 个字。")
    return value


class LimitedPlatformsMixin:
    """Also validate provider-reported duration before expensive media fetching."""
    max_duration: int

    def _limited(self, result):
        duration = result[-1]
        if duration and duration > self.max_duration:
            raise MediaError("restricted", f"这条视频超过本站 {self.max_duration // 60} 分钟的时长上限。")
        return result

    def bilibili(self, media, force_audio):
        return self._limited(super().bilibili(media, force_audio))

    def douyin(self, media, force_audio):
        return self._limited(super().douyin(media, force_audio))

    def douyin_video(self, media, quality):
        return self._limited(super().douyin_video(media, quality))
