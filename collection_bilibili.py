"""Read public Bilibili collection directories, then resolve their video parts."""
from __future__ import annotations

from dataclasses import replace
from urllib.parse import parse_qs, urlsplit
import math
import re

import requests

from platforms import Cancelled, Media, MediaError, network_error


_SPACE_PATH = re.compile(r"^/(?P<mid>\d{1,20})/(?:(?:lists/(?P<list>\d{1,20}))|channel/(?P<old>collectiondetail|seriesdetail))/?$")
_PLAYER_PATH = re.compile(r"^/(?:list|medialist/play)/(?P<mid>\d{1,20})/?$")
_API = "https://api.bilibili.com"
_PAGE_SIZE = 30


def _single(query, key):
    values = query.get(key, [])
    if len(set(values)) > 1:
        raise ValueError("Ambiguous collection parameter")
    return values[0] if values else None


def _spec(url):
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or parsed.username or parsed.password or parsed.port:
        return None
    query = parse_qs(parsed.query)
    host = (parsed.hostname or "").lower()
    kind = (_single(query, "type") or "").lower()
    if kind and kind not in {"season", "series"}:
        return None
    if host == "space.bilibili.com":
        match = _SPACE_PATH.fullmatch(parsed.path)
        if not match:
            return None
        mid, sid = match["mid"], match["list"] or _single(query, "sid")
        if match["old"]:
            expected = "series" if match["old"] == "seriesdetail" else "season"
            if kind and kind != expected:
                return None
            kind = expected
        else:
            kind = kind or "season"
    elif host in {"bilibili.com", "www.bilibili.com"}:
        match = _PLAYER_PATH.fullmatch(parsed.path)
        if not match:
            return None
        mid = match["mid"]
        business = _single(query, "business")
        if business:
            expected = {"space_collection": "season", "space_series": "series"}.get(business)
            if not expected or (kind and kind != expected):
                return None
            kind = expected
            sid = _single(query, "business_id") or _single(query, "sid")
        else:
            sid = _single(query, "sid")
            kind = kind or "series"
    else:
        return None
    if not sid or not re.fullmatch(r"\d{1,20}", sid) or int(mid) == 0 or int(sid) == 0:
        return None
    return kind, mid, sid


def is_bilibili_collection(url):
    try:
        return _spec(url) is not None
    except (TypeError, ValueError):
        return False


def _cancel(cancelled):
    if cancelled():
        raise Cancelled


def _count(value):
    if isinstance(value, bool):
        raise ValueError("Invalid count")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and re.fullmatch(r"\d{1,12}", value):
        return int(value)
    raise ValueError("Invalid count")


def _read(platform, endpoint, params, referer, cancelled):
    _cancel(cancelled)
    try:
        response = platform.get_json(_API + endpoint, params=params, headers={"Referer": referer})
    except requests.RequestException as exc:
        raise network_error(exc) from exc
    _cancel(cancelled)
    if not isinstance(response, dict):
        raise MediaError("collection", "B 站返回了无法识别的合集目录，请稍后重试。")
    code = response.get("code")
    if code != 0:
        error = "expired" if code in {-404, 62002, 11010} else "restricted" if code in {-101, -403, -352, 412, 62012} else "collection"
        raise MediaError(error, "B 站合集不存在或已失效。" if error == "expired" else
                         "B 站暂时限制访问该合集，请检查链接是否公开，或稍后重试。" if error == "restricted" else
                         "B 站返回合集目录异常，请稍后重试。")
    data = response.get("data")
    if not isinstance(data, dict):
        raise MediaError("collection", "B 站没有返回完整的合集目录，请稍后重试。")
    return data


def _video_id(entry):
    if not isinstance(entry, dict):
        raise ValueError("Invalid archive entry")
    bvid = entry.get("bvid") or entry.get("bv_id")
    if isinstance(bvid, str) and re.fullmatch(r"BV[A-Za-z0-9]+", bvid, re.I):
        return "BV" + bvid[2:]
    aid = entry.get("aid")
    if isinstance(aid, (str, int)) and re.fullmatch(r"\d{1,20}", str(aid)) and int(aid) > 0:
        return "av" + str(aid)
    raise ValueError("Missing archive ID")


def _duration(entry):
    value = entry.get("duration")
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0 else None


def resolve_bilibili_collection(platform, url, cancelled=lambda: False, progress=None, max_items=1000):
    """Return every listed video/part; fail explicitly if a directory page is missing.

    Progress counts resolved source videos. One source video can expand to several
    Media rows when it contains multiple parts. No media bytes are fetched here.
    """
    try:
        spec = _spec(url)
    except (TypeError, ValueError) as exc:
        raise MediaError("invalid", "请复制完整的 B 站合集或系列列表链接。") from exc
    if not spec:
        raise MediaError("invalid", "请复制完整的 B 站合集或系列列表链接。")
    if isinstance(max_items, bool) or not isinstance(max_items, int) or max_items < 1:
        raise MediaError("collection_limit", "合集解析上限必须为正整数。")
    kind, mid, sid = spec
    collection_key = f"bilibili:{kind}:{mid}:{sid}"
    title = f"B站{'系列' if kind == 'series' else '合集'} {sid}"
    if kind == "series":
        data = _read(platform, "/x/series/series", {"series_id": sid}, url, cancelled)
        meta = data.get("meta") or {}
        if not isinstance(meta, dict):
            raise MediaError("collection", "B 站系列信息格式异常，请重新复制链接。")
        if meta.get("mid") is not None and str(meta["mid"]) != mid:
            raise MediaError("invalid", "合集链接中的 UP 主与系列信息不一致，请重新复制完整链接。")
        title = str(meta.get("name") or meta.get("title") or title).strip()

    entries, seen_videos, signatures = [], set(), set()
    total = page_size = None
    received = 0
    page_number = 1
    while total is None or received < total:
        _cancel(cancelled)
        if kind == "season":
            endpoint = "/x/polymer/web-space/seasons_archives_list"
            params = {"mid": mid, "season_id": sid, "page_num": page_number, "page_size": _PAGE_SIZE}
        else:
            endpoint = "/x/series/archives"
            params = {"mid": mid, "series_id": sid, "pn": page_number, "ps": _PAGE_SIZE}
        try:
            data = _read(platform, endpoint, params, url, cancelled)
        except MediaError as exc:
            raise MediaError(exc.code, f"读取 B 站合集第 {page_number} 页失败，目录未完整读取。{exc}") from exc
        try:
            page = data["page"]
            response_total = _count(page["total"])
            response_size = _count(page["page_size" if kind == "season" else "size"])
            returned_page = page.get("page_num" if kind == "season" else "num")
            if response_total < 0 or response_size < 1 or (returned_page is not None and _count(returned_page) != page_number):
                raise ValueError("Invalid page counters")
            if total is None:
                total, page_size = response_total, response_size
                if total > max_items:
                    raise MediaError("collection_limit", f"该合集包含 {total} 个视频，超过本次最多 {max_items} 条的上限。请分段导入，或调整合集解析上限。")
                if total == 0:
                    raise MediaError("collection_empty", "这个 B 站合集当前没有可读取的视频。")
                meta = data.get("meta") or {}
                if kind == "season" and isinstance(meta, dict):
                    title = str(meta.get("name") or meta.get("title") or title).strip()
                if progress:
                    progress(0, total, title)
            elif response_total != total or response_size != page_size:
                raise MediaError("collection", "合集目录在解析期间发生变化，请重新解析以获取完整列表。")
            archives = data["archives"]
            if not isinstance(archives, list) or len(archives) != min(page_size, total - received):
                raise ValueError("Empty or invalid page")
            ids = tuple(_video_id(entry) for entry in archives)
            if ids in signatures:
                raise ValueError("Repeated directory page")
            signatures.add(ids)
            received += len(archives)
            if received > total:
                raise ValueError("Directory size mismatch")
            for video_id, entry in zip(ids, archives):
                if video_id not in seen_videos:
                    seen_videos.add(video_id)
                    entries.append((video_id, entry))
        except (KeyError, TypeError, ValueError) as exc:
            raise MediaError("collection", f"B 站合集第 {page_number} 页不完整或格式异常，无法确认已读取全部视频，请重试。") from exc
        page_number += 1

    result, seen_parts = [], set()
    for video_number, (video_id, entry) in enumerate(entries, 1):
        _cancel(cancelled)
        video_url = f"https://www.bilibili.com/video/{video_id}/"
        try:
            parts = platform.resolve_one(video_url)
            _cancel(cancelled)
            if not isinstance(parts, list) or not parts:
                raise MediaError("platform", "未能读取该视频的分 P 信息。")
        except (MediaError, requests.RequestException, OSError, ValueError, KeyError, TypeError) as exc:
            error = exc if isinstance(exc, MediaError) else network_error(exc) if isinstance(exc, requests.RequestException) else MediaError("platform")
            parts = [Media(f"bilibili:{video_id}:1", "B 站", str(entry.get("title") or video_id),
                           video_url, _duration(entry), error=f"合集中的这个视频暂时无法读取。{error}")]
        for media in parts:
            _cancel(cancelled)
            if media.key in seen_parts:
                continue
            if len(result) >= max_items:
                raise MediaError("collection_limit", f"合集展开分 P 后超过本次最多 {max_items} 条的上限，请分段导入或调整上限。")
            seen_parts.add(media.key)
            result.append(replace(media, collection_key=collection_key, collection_title=title,
                                  collection_index=len(result) + 1))
        if progress:
            progress(video_number, len(entries), title)
    return result
