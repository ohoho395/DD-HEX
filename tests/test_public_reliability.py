"""统计同步的超时、重试和冷却。所有请求都在进程内模拟。"""
import json
import threading
import time
from collections import Counter
from types import SimpleNamespace

import pytest
import requests
from conftest import make_dataset

from lolhex.data import http, public


@pytest.fixture
def clock(monkeypatch):
    now = SimpleNamespace(seconds=0.0)

    def advance(seconds):
        now.seconds += seconds

    fake = SimpleNamespace(monotonic=lambda: now.seconds, sleep=advance, time=time.time, time_ns=time.time_ns)
    monkeypatch.setattr(public, "time", fake)
    monkeypatch.setattr(http, "time", fake)
    return now


def http_error(status):
    return requests.HTTPError(response=SimpleNamespace(status_code=status))


@pytest.mark.parametrize("cancel", [False, True])
def test_fetch_checks_each_chunk_and_closes_response(monkeypatch, clock, cancel):
    seen = []
    response = requests.Response()
    response.status_code = 200

    def chunks(_):
        yield b"ok"
        clock.seconds = 2
        yield b"too late"
        pytest.fail("读取应已停止")

    def get(url, **kw):
        assert kw["timeout"] == 2 and kw["stream"]
        return response

    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(response, "iter_content", chunks)
    monkeypatch.setattr(response, "close", lambda: seen.append("closed"))
    with pytest.raises(http.FetchCancelled if cancel else TimeoutError):
        http.fetch("https://example.invalid", deadline=2, cancel_check=lambda: cancel and clock.seconds == 2,
                   on_bytes=seen.append)
    assert seen == [2, "closed"]


def test_slow_first_chunk_cannot_hold_sync_lock(tmp_path, monkeypatch):
    release, closed = threading.Event(), threading.Event()
    response = requests.Response()
    response.status_code = 200

    def blocked(_):
        release.wait(3)
        yield b"too late"

    monkeypatch.setattr(requests, "get", lambda *a, **kw: response)
    monkeypatch.setattr(response, "iter_content", blocked)
    monkeypatch.setattr(response, "close", closed.set)
    store = public.PublicStore(tmp_path, bundled=tmp_path / "missing", check_updates=True)
    start = time.monotonic()
    try:
        assert not store.sync_data(deadline=start + 0.15)
        assert time.monotonic() - start < 2
        assert store.sync_state == "failed" and not store._sync_lock.locked()
        assert store.last_successful_check_at is None
    finally:
        release.set()
    assert closed.wait(1)


def test_file_and_pack_retry_share_deadline_and_do_not_double_count(tmp_path, monkeypatch, clock):
    manifest = make_dataset(tmp_path / "src", bands=False)
    del manifest["files"]["meta.json"]["size"]
    calls, progress = Counter(), []

    def fetch(url, **kw):
        name = url.rsplit("/", 1)[1]
        calls[name] += 1
        assert kw["deadline"] == 180
        if name.endswith(".xz"):
            assert kw["max_bytes"] == 32 * 1024**2
            if calls[name] == 1:
                raise http_error(503)
            raise http_error(404)
        assert kw["max_bytes"] == manifest["files"][name].get("size", public.MAX_FILE_BYTES)
        if name == "heroes.json" and calls[name] < 3:
            kw["on_bytes"](10)
            raise (requests.Timeout() if calls[name] == 1 else requests.ConnectionError())
        body = (tmp_path / "src" / name).read_bytes()
        kw["on_bytes"](len(body))
        return body

    monkeypatch.setattr(http, "fetch", fetch)
    public.download("https://example.invalid", manifest, tmp_path / "dest",
                    progress=lambda done, total: progress.append(done))
    assert calls == {"16.20.pack.xz": 2, "heroes.json": 3, "hero_augments.json": 1, "meta.json": 1}
    assert progress[-1] == sum((tmp_path / "src" / name).stat().st_size for name in manifest["files"])
    assert 0 < clock.seconds < 5


@pytest.mark.parametrize("failure,attempts", [(503, 4), (404, 1), ("bad hash", 1)])
def test_file_retries_are_bounded_and_keep_old_dataset(tmp_path, monkeypatch, clock, failure, attempts):
    dest = tmp_path / "public"
    make_dataset(dest, bands=False)
    previous = (dest / "latest.json").read_bytes()
    manifest = make_dataset(tmp_path / "src", bands=False, seq=2)
    calls = []

    def fetch(url, **kw):
        calls.append(url)
        if url.endswith(".xz"):
            raise http_error(404)
        if failure == "bad hash":
            return b"x" * kw["max_bytes"]
        raise http_error(failure)

    monkeypatch.setattr(http, "fetch", fetch)
    with pytest.raises(public.DatasetError if failure == "bad hash" else requests.HTTPError):
        public.download("https://example.invalid", manifest, dest)
    assert len(calls) == 1 + attempts
    assert (dest / "latest.json").read_bytes() == previous and not (tmp_path / "public.new").exists()


def test_undeclared_sizes_still_share_dataset_cap(tmp_path, monkeypatch):
    src = tmp_path / "src"
    manifest = make_dataset(src, bands=False)
    for entry in manifest["files"].values():
        del entry["size"]
    monkeypatch.setattr(public, "MAX_DATASET_BYTES", (src / "heroes.json").stat().st_size + 3)
    limits = []

    def fetch(url, **kw):
        if url.endswith(".xz"):
            raise http_error(404)
        limits.append(kw["max_bytes"])
        return (src / url.rsplit("/", 1)[1]).read_bytes()

    monkeypatch.setattr(http, "fetch", fetch)
    with pytest.raises(public.DatasetError):
        public.download("https://example.invalid", manifest, tmp_path / "dest")
    assert limits == [public.MAX_DATASET_BYTES, 3] and not (tmp_path / "dest.new").exists()


@pytest.mark.parametrize("disable", [True, False])
def test_sync_stops_across_routes_and_cleans_up(tmp_path, monkeypatch, clock, disable):
    manifest = make_dataset(tmp_path / "src", bands=False)
    store = public.PublicStore(tmp_path, bundled=tmp_path / "missing", check_updates=True)
    calls = []

    def fetch(url, **kw):
        calls.append(url)
        assert kw["deadline"] == 180
        if len(calls) == 1:
            clock.seconds += 15
            raise requests.ConnectionError()
        if url.endswith("latest.json"):
            assert kw["max_bytes"] == public.MAX_MANIFEST_BYTES
            return json.dumps(manifest).encode()
        if url.endswith(".xz"):
            raise http_error(404)
        assert (tmp_path / "public-pending.new").is_dir()
        if disable:
            store.check_updates = False
        else:
            clock.seconds = 180
        raise requests.Timeout()

    monkeypatch.setattr(http, "fetch", fetch)
    assert not store.sync_data()
    assert len(calls) == 4
    assert store.sync_state == ("disabled" if disable else "failed")
    assert store.sync_progress is None and not store._sync_lock.locked()
    assert not list(tmp_path.glob("public*")) and store.last_successful_check_at is None


def test_disabling_while_waiting_for_game_state_prevents_all_requests(tmp_path, no_network):
    store = public.PublicStore(tmp_path, bundled=tmp_path / "missing", check_updates=True)

    def disable():
        store.check_updates = False
        return False

    store.hold = disable
    assert not store.sync_data(force=True, manual=True)
    assert store.sync_state == "disabled" and not store._sync_lock.locked()


def test_data_loop_wakes_for_first_retry_instead_of_its_usual_interval(tmp_path, monkeypatch, clock):
    from lolhex.config import Settings
    from lolhex.engine import Engine

    def offline(*args, **kwargs):
        raise requests.ConnectionError()

    store = public.PublicStore(tmp_path, bundled=tmp_path / "missing", check_updates=True)
    engine = Engine(Settings(), home=tmp_path, store=store)
    monkeypatch.setattr(http, "fetch", offline)
    monkeypatch.setattr(store, "refresh", store.sync_data)
    engine._warm_up = engine._load_icons = engine._reevaluate = lambda: None
    waits = []

    def wait(seconds):
        waits.append(seconds)
        engine.stop()

    monkeypatch.setattr(engine._data_wake, "wait", wait)
    engine._data_loop()
    assert waits == [120]


def test_success_and_failure_have_separate_monotonic_intervals(tmp_path, monkeypatch, clock):
    manifest = make_dataset(tmp_path / "bundled", bands=False)
    store = public.PublicStore(tmp_path, bundled=tmp_path / "bundled", base_url="https://example.invalid")
    calls = []

    def fetch(url, **kw):
        calls.append(url)
        clock.seconds += 3
        if len(calls) in (1, 7):
            return json.dumps(manifest).encode()
        raise requests.ConnectionError()

    monkeypatch.setattr(http, "fetch", fetch)
    store.sync_data()
    assert store.seconds_until_sync() == store.sync_every_s
    for i, delay in enumerate((120, 300, 900, 1800, 1800), start=2):
        store.sync_data(force=i == 2)
        assert store.sync_state == "failed" and store.seconds_until_sync() == delay
        clock.seconds += delay - 1
        store.sync_data()
        assert len(calls) == i
        clock.seconds += 1
    store.sync_data()
    assert store.sync_state == "unchanged" and store.seconds_until_sync() == store.sync_every_s
    store.sync_data(force=True)
    assert store.seconds_until_sync() == 120


@pytest.mark.parametrize("offline", [True, False])
def test_reenabling_bypasses_both_cooldowns_once(tmp_path, monkeypatch, clock, offline):
    manifest = make_dataset(tmp_path / "bundled", bands=False)
    store = public.PublicStore(tmp_path, bundled=tmp_path / "bundled", check_updates=True)
    calls = []

    def fetch(url, **kw):
        calls.append(url)
        if offline:
            raise requests.ConnectionError()
        return json.dumps(manifest).encode()

    monkeypatch.setattr(http, "fetch", fetch)
    store.sync_data()
    before = len(calls)
    assert before and store.seconds_until_sync() > 0
    store.check_updates = False
    store.sync_data(force=True, manual=True)
    assert len(calls) == before
    store.check_updates = True
    store.sync_data()
    store.check_updates = True
    store.sync_data()
    assert len(calls) == 2 * before
