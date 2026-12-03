import json
from pathlib import Path

import pytest

import collection_douyin as module
from collection_douyin import is_douyin_collection, resolve_douyin_collection
from platforms import Cancelled, MediaError


@pytest.mark.parametrize('url', [
    'https://www.douyin.com/collection/123',
    'https://www.douyin.com/mix/123/',
    'https://www.iesdouyin.com/share/mix/detail/123/?from=share',
    'https://m.douyin.com/share/mix/detail/123',
    'https://www.douyin.com/video/456?mix_id=123',
    'https://www.douyin.com/collection/123?mix_id=123',
    'https://www.douyin.com/?mixId=123',
])
def test_explicit_mix_links(url):
    assert is_douyin_collection(url)


@pytest.mark.parametrize('url', [
    'https://www.douyin.com/video/456',
    'https://www.douyin.com/user/some-user',
    'https://www.douyin.com/user/self?showTab=favorite_collection',
    'https://www.douyin.com/collection/123?mix_id=456',
    'https://www.douyin.com/collection/123?mix_id=abc',
    'https://www.douyin.com.evil.test/collection/123',
    'https://www.douyin.com@evil.test/collection/123',
    'https://user:secret@www.douyin.com/collection/123',
    'https://www.douyin.com:8443/collection/123',
    'file:///collection/123',
])
def test_single_video_and_untrusted_or_conflicting_urls_do_not_expand(url):
    assert not is_douyin_collection(url)


def row(video_id, *, total=3, title=None, duration=2500, mix_id='123'):
    return {'aweme_id': str(video_id), 'desc': title or '标题 ' + str(video_id),
            'video': {'duration': duration},
            'mix_info': {'mix_id': mix_id, 'mix_name': '合集标题',
                         'statis': {'updated_to_episode': total}}}


def page(rows, *, more=0, cursor=3, episodes=None):
    return {'status_code': 0, 'aweme_list': rows, 'has_more': more, 'cursor': cursor,
            'item_id_to_episode': json.dumps(episodes or {})}


def fake_pages(monkeypatch, pages):
    closed = []
    def generate(_mix_id, _cancelled):
        try:
            yield from pages
        finally:
            closed.append(True)
    monkeypatch.setattr(module, '_browser_pages', generate)
    return closed


def test_all_pages_are_deduplicated_then_sorted_by_official_episode_mapping(monkeypatch):
    pages = [(0, page([row('2'), row('1')], more=1, cursor=2, episodes={'1': 1, '2': 2})),
             (2, page([row('2'), row('3', duration=None)], episodes={'2': 2, '3': 3}))]
    closed = fake_pages(monkeypatch, pages)
    progress = []
    media = resolve_douyin_collection(object(), 'https://www.douyin.com/collection/123',
                                     progress=lambda *args: progress.append(args))
    assert [item.key for item in media] == ['douyin:1', 'douyin:2', 'douyin:3']
    assert [item.collection_index for item in media] == [1, 2, 3]
    assert all(item.collection_title == '合集标题' and item.collection_key == 'douyin:mix:123' for item in media)
    assert [item.duration for item in media] == [2.5, 2.5, None]
    assert media[0].ref == 'https://www.douyin.com/video/1'
    assert progress[-1] == (3, 3, '合集标题')
    assert closed == [True]


def test_final_page_without_total_is_complete_and_keeps_server_order(monkeypatch):
    rows = [{'aweme_id': '8', 'desc': '第八条'}, {'aweme_id': '2', 'desc': '第二条'}]
    fake_pages(monkeypatch, [(0, page(rows, cursor=2))])
    result = resolve_douyin_collection(object(), 'https://www.douyin.com/mix/123')
    assert [item.key for item in result] == ['douyin:8', 'douyin:2']


def test_partial_pages_are_never_returned_as_a_complete_collection(monkeypatch):
    fake_pages(monkeypatch, [(0, page([row('1')], more=1, cursor=1))])
    with pytest.raises(MediaError, match='部分目录') as error:
        resolve_douyin_collection(object(), 'https://www.douyin.com/collection/123')
    assert error.value.code == 'collection'


def test_terminal_total_mismatch_explains_missing_videos(monkeypatch):
    fake_pages(monkeypatch, [(0, page([row('1', total=3)], cursor=1))])
    with pytest.raises(MediaError, match='3 集.*1 条'):
        resolve_douyin_collection(object(), 'https://www.douyin.com/collection/123')


def test_limit_failure_closes_the_browser_generator(monkeypatch):
    closed = fake_pages(monkeypatch, [(0, page([row('1', total=100)], more=1, cursor=1))])
    with pytest.raises(MediaError) as error:
        resolve_douyin_collection(object(), 'https://www.douyin.com/collection/123', max_items=20)
    assert error.value.code == 'collection_limit'
    assert closed == [True]


def test_actual_count_is_limited_even_when_platform_omits_total(monkeypatch):
    fake_pages(monkeypatch, [(0, page([{'aweme_id': str(n)} for n in range(4)]))])
    with pytest.raises(MediaError) as error:
        resolve_douyin_collection(object(), 'https://www.douyin.com/collection/123', max_items=3)
    assert error.value.code == 'collection_limit'


@pytest.mark.parametrize('payload,pattern', [
    (page([row('1')], more=1, cursor=0), '分页没有继续'),
    (page([], more=1, cursor=1), '未返回新视频'),
    ({'aweme_list': [row('1')]}, '分页状态'),
    (page({'bad': 'shape'}), '列表格式'),
    (page([{'desc': '没有标识'}]), '视频标识'),
    (page([row('1', mix_id='999')]), '不属于当前合集'),
    (page([{'aweme_id': '1', 'mix_info': {'statis': ['bad']}}]), '集数信息格式'),
])
def test_malformed_or_stalled_pages_fail_explicitly(monkeypatch, payload, pattern):
    fake_pages(monkeypatch, [(0, payload)])
    with pytest.raises(MediaError, match=pattern):
        resolve_douyin_collection(object(), 'https://www.douyin.com/collection/123')


def test_repeated_cursor_is_rejected(monkeypatch):
    fake_pages(monkeypatch, [(0, page([row('1')], more=1, cursor=1)),
                             (0, page([row('2')]))])
    with pytest.raises(MediaError, match='重复返回同一页'):
        resolve_douyin_collection(object(), 'https://www.douyin.com/collection/123')


def test_login_restriction_is_not_reported_as_an_empty_collection(monkeypatch):
    fake_pages(monkeypatch, [(0, {'status_code': 8, 'status_msg': '需要登录验证'})])
    with pytest.raises(MediaError) as error:
        resolve_douyin_collection(object(), 'https://www.douyin.com/collection/123')
    assert error.value.code == 'restricted'


def test_empty_or_deleted_mix_has_a_readable_error(monkeypatch):
    fake_pages(monkeypatch, [(0, page([], cursor=None))])
    with pytest.raises(MediaError, match='没有可读取的公开视频') as error:
        resolve_douyin_collection(object(), 'https://www.douyin.com/collection/123')
    assert error.value.code == 'collection_empty'


def test_cancellation_between_pages_closes_the_browser(monkeypatch):
    cancelled = [False]
    closed = []
    def generate(*_args):
        try:
            yield 0, page([row('1')], more=1, cursor=1)
            cancelled[0] = True
            yield 1, page([row('2')])
        finally:
            closed.append(True)
    monkeypatch.setattr(module, '_browser_pages', generate)
    with pytest.raises(Cancelled):
        resolve_douyin_collection(object(), 'https://www.douyin.com/collection/123', cancelled=lambda: cancelled[0])
    assert closed == [True]


def test_cancellation_before_browser_start(monkeypatch):
    monkeypatch.setattr(module, '_browser_pages', lambda *_: pytest.fail('browser should not start'))
    with pytest.raises(Cancelled):
        resolve_douyin_collection(object(), 'https://www.douyin.com/collection/123', cancelled=lambda: True)


@pytest.mark.parametrize('limit', [0, -1, True, '10'])
def test_invalid_limits_rejected_before_browser_start(limit):
    with pytest.raises(MediaError) as error:
        resolve_douyin_collection(object(), 'https://www.douyin.com/collection/123', max_items=limit)
    assert error.value.code == 'collection_limit'


def test_real_browser_uses_normal_load_more_and_only_the_requested_mix(monkeypatch):
    chrome = Path(__file__).resolve().parents[2] / '片语/browsers/chromium-1194/chrome-win/chrome.exe'
    if not chrome.is_file():
        pytest.skip('An optional local bundled Chromium is not available')
    seen = []
    html = '''<!doctype html><html><body><button onclick="load(1)">点击加载更多</button>
    <script>function load(cursor){fetch('/aweme/v1/web/mix/aweme/?mix_id=123&cursor='+cursor)}load(0)</script>
    </body></html>'''
    def route(request):
        from urllib.parse import urlsplit, parse_qs
        parsed = urlsplit(request.request.url)
        if parsed.path.startswith('/collection/'):
            request.fulfill(status=200, content_type='text/html; charset=utf-8', body=html)
        elif parsed.path == '/aweme/v1/web/mix/aweme/':
            cursor = int(parse_qs(parsed.query)['cursor'][0])
            seen.append(cursor)
            payload = page([row(str(cursor + 1), total=2)], more=int(cursor == 0), cursor=cursor + 1)
            request.fulfill(status=200, content_type='application/json', body=json.dumps(payload))
        else:
            request.abort()
    monkeypatch.setattr(module, '_block_content', route)
    monkeypatch.setattr(module, '_browser_options', lambda: iter([{'executable_path': str(chrome)}]))
    result = resolve_douyin_collection(object(), 'https://www.douyin.com/collection/123')
    assert len(result) == 2 and seen == [0, 1]
