from collections import Counter

import pytest

from collection_bilibili import is_bilibili_collection, resolve_bilibili_collection
from platforms import Cancelled, Media, MediaError


URL = "https://space.bilibili.com/88/lists/99?type=season"


def archive(video, title=None):
    return {"bvid": video, "title": title or video, "duration": 30}


class CollectionPlatform:
    def __init__(self, pages, *, total=None, page_size=2, parts=None):
        self.pages = pages
        self.total = sum(len(page) for page in pages) if total is None else total
        self.page_size = page_size
        self.parts = parts or {}
        self.requests = []
        self.resolutions = []

    def get_json(self, url, *, params, headers):
        self.requests.append((url, params.copy(), headers.copy()))
        if url.endswith("/x/series/series"):
            return {"code": 0, "data": {"meta": {"mid": 88, "name": "系列课程"}}}
        series = url.endswith("/x/series/archives")
        number = params["pn" if series else "page_num"]
        page = self.pages[number - 1] if number <= len(self.pages) else []
        if isinstance(page, Exception):
            raise page
        if isinstance(page, dict):
            return page
        counters = {"total": self.total, "size" if series else "page_size": self.page_size,
                    "num" if series else "page_num": number}
        return {"code": 0, "data": {"meta": {"name": "合集课程"}, "page": counters, "archives": page}}

    def resolve_one(self, url):
        video = url.rstrip("/").split("/")[-1]
        self.resolutions.append(video)
        configured = self.parts.get(video)
        if isinstance(configured, Exception):
            raise configured
        if configured is not None:
            return configured
        return [Media(f"bilibili:{video}:1", "B 站", "标题 " + video,
                      f"https://www.bilibili.com/video/{video}/?p=1", 30)]


@pytest.mark.parametrize("url", [
    URL,
    "https://space.bilibili.com/88/lists/99",
    "https://space.bilibili.com/88/lists/99/?type=series&sort_field=pubtime",
    "https://space.bilibili.com/88/channel/collectiondetail?foo=1&sid=99",
    "https://space.bilibili.com/88/channel/seriesdetail/?sid=99&ctype=0",
    "https://www.bilibili.com/list/88?sid=99",
    "https://www.bilibili.com/list/88?sid=99&type=season",
    "https://www.bilibili.com/medialist/play/88?business=space_collection&business_id=99",
    "https://www.bilibili.com/medialist/play/88?business=space_series&business_id=99&desc=1",
])
def test_recognizes_public_collection_url_forms(url):
    assert is_bilibili_collection(url)


@pytest.mark.parametrize("url", [
    "https://www.bilibili.com/video/BV1example/",
    "https://space.bilibili.com/88/",
    "https://space.bilibili.com/88/favlist?fid=99",
    "https://www.bilibili.com/list/ml123",
    "https://space.bilibili.com/88/lists/99?type=unsupported",
    "https://space.bilibili.com/88/channel/collectiondetail?sid=99&type=series",
    "https://space.bilibili.com/88/lists/99?type=season&type=series",
    "https://space.bilibili.com/88/channel/seriesdetail?sid=99&sid=100",
    "https://space.bilibili.com.evil.test/88/lists/99",
    "https://name:secret@space.bilibili.com/88/lists/99",
    "https://space.bilibili.com:443/88/lists/99",
    "file://space.bilibili.com/88/lists/99",
    "https://www.bilibili.com/list/88?business=private&business_id=99",
    "https://space.bilibili.com/0/lists/99",
])
def test_rejects_other_and_ambiguous_urls_without_requests(url):
    assert not is_bilibili_collection(url)
    platform = CollectionPlatform([])
    with pytest.raises(MediaError, match="完整"):
        resolve_bilibili_collection(platform, url)
    assert platform.requests == []


@pytest.mark.parametrize("url,series", [(URL, False),
    ("https://space.bilibili.com/88/lists/99?type=series", True),
    ("https://space.bilibili.com/88/channel/collectiondetail?sid=99", False),
    ("https://www.bilibili.com/medialist/play/88?business=space_series&business_id=99", True),
    ("https://www.bilibili.com/list/88?sid=99&type=season", False)])
def test_reads_all_pages_in_order_and_annotates_collection(url, series):
    platform = CollectionPlatform([[archive("BV1first"), archive("BV1second")], [archive("BV1third")]])
    progress = []
    result = resolve_bilibili_collection(platform, url, progress=lambda *step: progress.append(step))
    assert platform.resolutions == ["BV1first", "BV1second", "BV1third"]
    assert [row.collection_index for row in result] == [1, 2, 3]
    assert {row.collection_title for row in result} == {"系列课程" if series else "合集课程"}
    assert {row.collection_key for row in result} == {f"bilibili:{'series' if series else 'season'}:88:99"}
    endpoint = "/x/series/archives" if series else "/x/polymer/web-space/seasons_archives_list"
    calls = [params for target, params, _ in platform.requests if target.endswith(endpoint)]
    assert [call["pn" if series else "page_num"] for call in calls] == [1, 2]
    assert progress[0] == (0, 3, result[0].collection_title)
    assert progress[-1] == (3, 3, result[0].collection_title)


def test_deduplicates_videos_and_parts_and_preserves_multi_part_titles():
    second = Media("bilibili:BV1multi:2", "B 站", "课程 · P2 第二节", "https://www.bilibili.com/video/BV1multi/?p=2", 25)
    first = Media("bilibili:BV1multi:1", "B 站", "课程 · P1 第一节", "https://www.bilibili.com/video/BV1multi/?p=1", 20)
    platform = CollectionPlatform([[archive("BV1multi"), archive("BV1multi")], [archive("BV1last")]],
                                  parts={"BV1multi": [first, second, second]})
    result = resolve_bilibili_collection(platform, URL)
    assert Counter(platform.resolutions) == {"BV1multi": 1, "BV1last": 1}
    assert [row.key for row in result] == [first.key, second.key, "bilibili:BV1last:1"]
    assert [row.collection_index for row in result] == [1, 2, 3]
    assert result[1].title == "课程 · P2 第二节"


def test_keeps_a_failed_video_visible_and_continues_other_videos():
    platform = CollectionPlatform([[archive("BV1gone", "已删除课程"), archive("BV1good")]],
                                  parts={"BV1gone": MediaError("expired")})
    result = resolve_bilibili_collection(platform, URL)
    assert len(result) == 2
    assert result[0].key == "bilibili:BV1gone:1"
    assert result[0].title == "已删除课程" and result[0].error
    assert "失效" in result[0].error
    assert not result[1].error
    assert result[0].collection_index == 1 and result[1].collection_index == 2


def test_does_not_return_the_first_page_after_a_later_page_fails():
    platform = CollectionPlatform([[archive("BV1first"), archive("BV1second")], MediaError("network")], total=3)
    with pytest.raises(MediaError, match="第 2 页.*未完整") as error:
        resolve_bilibili_collection(platform, URL)
    assert error.value.code == "network"
    assert platform.resolutions == []


@pytest.mark.parametrize("empty_code", [None, 0])
def test_rejects_empty_or_missing_directory_data(empty_code):
    platform = CollectionPlatform([[]], total=0)
    if empty_code is None:
        platform.pages = [{"code": 0, "data": None}]
    with pytest.raises(MediaError) as error:
        resolve_bilibili_collection(platform, URL)
    assert error.value.code == ("collection" if empty_code is None else "collection_empty")


def test_rejects_repeated_pages_instead_of_silently_losing_entries():
    page = [archive("BV1first"), archive("BV1second")]
    platform = CollectionPlatform([page, page], total=4)
    with pytest.raises(MediaError, match="第 2 页.*不完整"):
        resolve_bilibili_collection(platform, URL)
    assert platform.resolutions == []


def test_rejects_an_incomplete_non_final_page_immediately():
    platform = CollectionPlatform([[archive("BV1first")]], total=3)
    with pytest.raises(MediaError, match="第 1 页.*不完整"):
        resolve_bilibili_collection(platform, URL)
    assert len(platform.requests) == 1
    assert platform.resolutions == []


def test_rejects_collection_changes_during_pagination():
    changed = {"code": 0, "data": {"page": {"total": 4, "page_size": 2, "page_num": 2},
                                   "archives": [archive("BV1third")]}}
    platform = CollectionPlatform([[archive("BV1first"), archive("BV1second")], changed], total=3)
    with pytest.raises(MediaError, match="发生变化"):
        resolve_bilibili_collection(platform, URL)


def test_rejects_the_known_count_over_limit_before_resolving_video_details():
    platform = CollectionPlatform([[archive("BV1first"), archive("BV1second")]], total=3)
    with pytest.raises(MediaError, match="3.*2") as error:
        resolve_bilibili_collection(platform, URL, max_items=2)
    assert error.value.code == "collection_limit"
    assert platform.resolutions == []


def test_checks_limit_again_after_expanding_multi_part_video():
    parts = [Media(f"bilibili:BV1multi:{n}", "B 站", f"P{n}", f"https://www.bilibili.com/video/BV1multi/?p={n}")
             for n in range(1, 4)]
    platform = CollectionPlatform([[archive("BV1multi")]], parts={"BV1multi": parts})
    with pytest.raises(MediaError, match="分 P") as error:
        resolve_bilibili_collection(platform, URL, max_items=2)
    assert error.value.code == "collection_limit"


def test_cancellation_stops_before_requests_and_during_detail_resolution():
    platform = CollectionPlatform([[archive("BV1first"), archive("BV1second")]])
    with pytest.raises(Cancelled):
        resolve_bilibili_collection(platform, URL, cancelled=lambda: True)
    assert platform.requests == []
    stopped = False

    def observe(loaded, _total, _title):
        nonlocal stopped
        stopped = loaded == 1

    with pytest.raises(Cancelled):
        resolve_bilibili_collection(platform, URL, cancelled=lambda: stopped, progress=observe)
    assert platform.resolutions == ["BV1first"]


def test_cancellation_during_directory_pagination_stops_before_next_page():
    platform = CollectionPlatform([[archive("BV1first"), archive("BV1second")], [archive("BV1third")]])
    stopped = False

    def stop_after_count_is_known(*_):
        nonlocal stopped
        stopped = True

    with pytest.raises(Cancelled):
        resolve_bilibili_collection(platform, URL, cancelled=lambda: stopped, progress=stop_after_count_is_known)
    assert len(platform.requests) == 1
    assert platform.resolutions == []


@pytest.mark.parametrize("code,expected", [(-404, "expired"), (-352, "restricted"), (-101, "restricted"), (500, "collection")])
def test_classifies_platform_access_failures(code, expected):
    platform = CollectionPlatform([[archive("BV1first")]])
    platform.pages = [{"code": code, "message": "ignored server message"}]
    with pytest.raises(MediaError) as error:
        resolve_bilibili_collection(platform, URL)
    assert error.value.code == expected


def test_can_resolve_an_archive_aid_when_bvid_is_missing():
    platform = CollectionPlatform([[{"aid": 123456, "title": "旧投稿"}]])
    result = resolve_bilibili_collection(platform, URL)
    assert platform.resolutions == ["av123456"]
    assert len(result) == 1
