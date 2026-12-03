"""Shared import integration: overlapping URLs must not remove collection members."""
from dataclasses import replace

import pytest

from platforms import Cancelled, Media, Platforms


@pytest.mark.parametrize("collection_first", [False, True])
def test_single_url_overlap_keeps_collection_membership(monkeypatch, collection_first):
    first = Media("douyin:11", "抖音", "第一集", "https://www.douyin.com/video/11")
    second = Media("douyin:12", "抖音", "第二集", "https://www.douyin.com/video/12")
    members = [replace(item, collection_key="douyin:mix:100", collection_title="完整合集",
                       collection_index=index) for index, item in enumerate((first, second), 1)]
    platform = Platforms()
    monkeypatch.setattr(platform, "resolve_one", lambda value: members if value == "collection" else [first])
    raw = "collection\nsingle" if collection_first else "single\ncollection"
    items, duplicates = platform.resolve(raw, [], lambda: False)
    assert duplicates == 1
    assert len(items) == 2
    assert all(item.collection_key == "douyin:mix:100" for item in items)
    assert {item.collection_index for item in items} == {1, 2}
    assert all(not item.error for item in items)


@pytest.mark.parametrize("valid_first", [False, True])
def test_duplicate_prefers_readable_video_and_keeps_collection(monkeypatch, valid_first):
    readable = Media("bilibili:BVexample:1", "B 站", "可读视频", "https://www.bilibili.com/video/BVexample/", 12)
    failed = replace(readable, error="首次请求暂时失败。", collection_key="bilibili:season:1:2",
                     collection_title="测试合集", collection_index=1)
    platform = Platforms()
    monkeypatch.setattr(platform, "resolve_one", lambda value: [readable] if value == "single" else [failed])
    raw = "single\ncollection" if valid_first else "collection\nsingle"
    items, duplicates = platform.resolve(raw, [], lambda: False)
    assert len(items) == 1 and duplicates == 1
    assert not items[0].error
    assert items[0].duration == 12
    assert items[0].collection_key == failed.collection_key
    assert items[0].collection_title == failed.collection_title


def test_collection_resolve_context_does_not_leak_after_cancel(monkeypatch):
    platform = Platforms()
    def cancelled_resolve(_value):
        assert platform._resolve_context.options["max_items"] == 3
        raise Cancelled
    monkeypatch.setattr(platform, "resolve_one", cancelled_resolve)
    with pytest.raises(Cancelled):
        platform.resolve("collection", [], lambda: False, max_items=3)
    assert platform._resolve_context.options == {}
