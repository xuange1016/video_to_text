"""Expand public Douyin mixes through an isolated, ordinary browser session.

The page makes its own requests, including pagination through its load-more
control. No user browser profile, exported cookie or signing implementation is
used. Media requests are blocked while only the collection directory is read.
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from platforms import Cancelled, Media, MediaError, host_is


_MIX_PATH = re.compile(r"^/(?:share/)?(?:collection|mix)/(?:detail/)?(\d+)(?:/|$)")
_API_PATH = "/aweme/v1/web/mix/aweme/"
_PAGE_TIMEOUT = 14.0


def _mix_id(url):
    try:
        parsed = urlsplit(url)
        if (parsed.scheme not in ("https", "http") or parsed.username or parsed.password or parsed.port
                or not host_is(parsed.hostname or "", "douyin.com", "iesdouyin.com")):
            return None
        ids = set()
        match = _MIX_PATH.match(parsed.path)
        if match:
            ids.add(match[1])
        query = parse_qs(parsed.query)
        for key in ("mix_id", "mixId"):
            for value in query.get(key, []):
                if not re.fullmatch(r"\d+", value):
                    return None
                ids.add(value)
        return ids.pop() if len(ids) == 1 else None
    except (ValueError, TypeError):
        return None


def is_douyin_collection(url):
    """A normal /video/ link alone never expands its containing mix."""
    return _mix_id(url) is not None


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        result = int(value)
        return result if str(value).strip() == str(result) and result >= 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _pagination(body, requested_cursor):
    if not isinstance(body, dict):
        raise MediaError("collection", "抖音合集返回了无法识别的目录，请稍后重试。")
    status = body.get("status_code", 0)
    if status not in (None, 0, "0"):
        message = str(body.get("status_msg") or body.get("message") or "")
        restricted = any(word in message.lower() for word in ("login", "verify", "登录", "验证", "权限", "限制"))
        raise MediaError("restricted" if restricted else "collection",
                         "抖音暂未允许读取该合集，可能需要登录或完成访问验证。" if restricted
                         else "抖音合集目录请求失败，请检查链接或稍后重试。")
    more = body.get("has_more", body.get("hasMore"))
    if more not in (0, 1, False, True, "0", "1"):
        raise MediaError("collection", "抖音未返回有效的合集分页状态，无法确认是否已读取完整。")
    more = more in (1, True, "1")
    cursor = _number(body.get("cursor"))
    if more and (cursor is None or cursor <= requested_cursor):
        raise MediaError("collection", "抖音合集分页没有继续前进，请稍后重新解析。")
    return more, cursor


class _MixEntries:
    def __init__(self, mix_id, max_items, progress):
        self.mix_id, self.max_items, self.progress = mix_id, max_items, progress
        self.title = "抖音合集 " + mix_id
        self.expected = None
        self.entries = {}
        self.episodes = {}
        self.cursors = set()
        self.ended = False

    def add(self, body, cursor):
        if cursor in self.cursors:
            raise MediaError("collection", "抖音重复返回同一页，无法确认合集已读取完整。")
        self.cursors.add(cursor)
        more, _next = _pagination(body, cursor)
        rows = body.get("aweme_list")
        if rows is None:
            rows = []
        if not isinstance(rows, list):
            raise MediaError("collection", "抖音合集的视频列表格式异常，请稍后重试。")
        mapping = body.get("item_id_to_episode") or {}
        if isinstance(mapping, str):
            try:
                mapping = json.loads(mapping)
            except (ValueError, TypeError):
                mapping = {}
        if not isinstance(mapping, dict):
            mapping = {}
        totals = [_number(body.get(key)) for key in ("total", "total_count", "total_num")]
        added = 0
        for row in rows:
            if not isinstance(row, dict) or not re.fullmatch(r"\d+", str(row.get("aweme_id", ""))):
                raise MediaError("collection", "抖音合集包含缺少视频标识的条目，未能读取完整目录。")
            info = row.get("mix_info") or {}
            if not isinstance(info, dict):
                raise MediaError("collection", "抖音合集信息格式异常，请稍后重试。")
            if info.get("mix_id") is not None and str(info["mix_id"]) != self.mix_id:
                raise MediaError("collection", "抖音返回的条目不属于当前合集，已停止导入。")
            if info.get("mix_name"):
                self.title = " ".join(str(info["mix_name"]).split())
            statistics = info.get("statis") or {}
            if not isinstance(statistics, dict):
                raise MediaError("collection", "抖音合集集数信息格式异常，无法确认目录是否完整。")
            totals.append(_number(statistics.get("updated_to_episode")))
            video_id = str(row["aweme_id"])
            episode = _number(mapping.get(video_id))
            if episode:
                self.episodes[video_id] = episode
            if video_id in self.entries:
                continue
            self.entries[video_id] = row
            added += 1
        known = [total for total in totals if total is not None and total > 0]
        if known:
            self.expected = max(known + ([self.expected] if self.expected is not None else []))
        if len(self.entries) > self.max_items or (self.expected is not None and self.expected > self.max_items):
            raise MediaError("collection_limit", f"该抖音合集超过本次 {self.max_items} 条素材上限，请缩小范围或调整上限。")
        if more and not added:
            raise MediaError("collection", "抖音合集分页未返回新视频，已停止以避免重复或遗漏。")
        if self.progress:
            self.progress(len(self.entries), self.expected, self.title)
        self.ended = not more

    def finish(self):
        if not self.ended:
            raise MediaError("collection", "抖音合集只读取了部分目录，请重新解析后再提取。")
        if not self.entries:
            raise MediaError("collection_empty", "该抖音合集没有可读取的公开视频，可能已删除或需要登录。")
        if self.expected is not None and len(self.entries) < self.expected:
            raise MediaError("collection", f"合集显示 {self.expected} 集，但只读取到 {len(self.entries)} 条。可能有视频已下架或不可访问，请检查后重试。")
        ordered = list(self.entries.items())
        # The official episode map is authoritative when available for every item.
        if all(video_id in self.episodes for video_id in self.entries):
            ordered.sort(key=lambda pair: self.episodes[pair[0]])
        result = []
        for index, (video_id, row) in enumerate(ordered, 1):
            video = row.get("video") or {}
            raw_duration = video.get("duration", row.get("duration")) if isinstance(video, dict) else None
            try:
                duration = float(raw_duration) / 1000
                if not math.isfinite(duration) or duration <= 0:
                    duration = None
            except (ValueError, TypeError, OverflowError):
                duration = None
            title = " ".join(str(row.get("desc") or row.get("item_title") or f"抖音 {video_id}").split())
            result.append(Media(f"douyin:{video_id}", "抖音", title,
                                f"https://www.douyin.com/video/{video_id}", duration,
                                collection_key="douyin:mix:" + self.mix_id,
                                collection_title=self.title, collection_index=index))
        if self.progress:
            self.progress(len(result), len(result), self.title)
        return result


def _browser_options():
    yield {"channel": "chromium"}
    # Also find a frozen runtime when running the source checkout next to it.
    roots = [Path(sys.argv[0]).resolve().parent / "browsers",
             Path(__file__).resolve().parent / "browsers",
             Path(__file__).resolve().parent.parent / "片语" / "browsers"]
    configured = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if configured:
        roots.insert(0, Path(configured))
    visited = set()
    for root in roots:
        for relative in ("chromium-*/chrome-win/chrome.exe", "chromium-*/chrome-win64/chrome.exe"):
            for executable in root.glob(relative):
                key = str(executable.resolve())
                if key not in visited:
                    visited.add(key)
                    yield {"executable_path": key}
    yield {"channel": "msedge"}
    yield {"channel": "chrome"}


def _block_content(route):
    request = route.request
    host = urlsplit(request.url).hostname or ""
    if request.resource_type in ("media", "image", "font") or host_is(host, "douyinvod.com", "douyincdn.com"):
        route.abort()
    else:
        route.continue_()


def _click_more(page):
    buttons = page.get_by_text("点击加载更多", exact=True)
    for button in buttons.all():
        if button.is_visible():
            button.evaluate("element => element.click()")
            return
    page.locator('[data-e2e="aweme-mix"]').evaluate_all("""panels => {
        for (const panel of panels) {
            for (const element of [panel, ...panel.querySelectorAll('*')]) {
                if (element.scrollHeight > element.clientHeight + 8) element.scrollTop = element.scrollHeight;
            }
        }
    }""")


def _browser_pages(mix_id, cancelled):
    from playwright.sync_api import Error, sync_playwright

    def check():
        if cancelled():
            raise Cancelled

    with sync_playwright() as pw:
        browser = None
        for options in _browser_options():
            check()
            try:
                browser = pw.chromium.launch(headless=True, timeout=8000, **options)
                break
            except Error:
                continue
        if browser is None:
            raise MediaError("collection", "未找到可用的隔离浏览器，无法读取抖音合集。请检查 Chromium 或本机 Edge 是否可用。")
        try:
            page = browser.new_page()
            page.route("**/*", _block_content)
            responses, consumed = {}, set()

            def capture(response):
                parsed = urlsplit(response.url)
                if (not host_is(parsed.hostname or "", "douyin.com") or parsed.path != _API_PATH
                        or parse_qs(parsed.query).get("mix_id") != [mix_id]):
                    return
                cursor = _number(parse_qs(parsed.query).get("cursor", ["0"])[0])
                if cursor is None or cursor in consumed:
                    return
                try:
                    raw = response.body()
                    if len(raw) > 12 * 1024 * 1024:
                        raise ValueError("collection response too large")
                    data = json.loads(raw)
                except (Error, ValueError, TypeError):
                    data = None
                record = (response.status, data)
                if (record[0] == 200 and isinstance(data, dict)) or cursor not in responses:
                    responses[cursor] = record

            page.on("response", capture)
            check()
            try:
                page.goto(f"https://www.douyin.com/collection/{mix_id}", wait_until="domcontentloaded", timeout=14000)
            except Error as exc:
                check()
                raise MediaError("network", "抖音合集页面打开失败，请检查网络后重试。") from exc
            cursor = 0
            while True:
                check()
                deadline = time.monotonic() + _PAGE_TIMEOUT
                clicked_at = 0.0
                while cursor not in responses:
                    check()
                    now = time.monotonic()
                    if now >= deadline:
                        raise MediaError("collection", "抖音未返回完整的合集目录。可能需要登录、完成访问验证或稍后重试。")
                    # Normal page interaction lets the platform fetch and sign its
                    # own next page. The same control is used in the public UI.
                    if cursor and now - clicked_at >= 1.5:
                        _click_more(page)
                        clicked_at = now
                    page.wait_for_timeout(150)
                status, body = responses.pop(cursor)
                consumed.add(cursor)
                check()
                if status in (401, 403, 429):
                    raise MediaError("restricted", "抖音限制了当前合集目录的访问，请稍后重试或确认合集公开可访问。")
                if status == 404:
                    raise MediaError("expired", "该抖音合集已失效或无法访问，请检查合集链接。")
                if status != 200 or body is None:
                    raise MediaError("collection", "抖音合集目录响应异常，未能完整读取，请稍后重试。")
                more, next_cursor = _pagination(body, cursor)
                yield cursor, body
                if not more:
                    return
                cursor = next_cursor
        except Error as exc:
            check()
            raise MediaError("collection", "抖音合集页面在读取时发生异常，请重新解析。") from exc
        finally:
            try:
                browser.close()
            except Error:
                pass


def resolve_douyin_collection(platform, url, cancelled=lambda: False, progress=None, max_items=1000):
    mix_id = _mix_id(url)
    if mix_id is None:
        raise MediaError("invalid", "无法识别抖音合集链接，请复制合集的分享链接。")
    if isinstance(max_items, bool) or not isinstance(max_items, int) or max_items < 1:
        raise MediaError("collection_limit", "合集素材上限必须为正整数。")
    if cancelled():
        raise Cancelled
    entries = _MixEntries(mix_id, max_items, progress)
    with closing(_browser_pages(mix_id, cancelled)) as pages:
        for cursor, body in pages:
            if cancelled():
                raise Cancelled
            entries.add(body, cursor)
    if cancelled():
        raise Cancelled
    return entries.finish()
