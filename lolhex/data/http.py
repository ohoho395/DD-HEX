"""公开数据源的最小 HTTP 封装：超时、重试、限速。"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future

import requests

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0 Safari/537.36"
)

_session = requests.Session()
_session.headers.update({"User-Agent": UA, "Accept": "application/json,*/*"})
_lock = threading.Lock()
_last_request = 0.0
# 两次请求之间至少间隔多少秒；所有数据源共用，保证低频。
MIN_INTERVAL = 0.35


class FetchError(RuntimeError):
    pass


class FetchCancelled(FetchError):
    pass


class DeadlineExceeded(TimeoutError):
    pass


def check_download(deadline: float | None, cancel_check: Callable[[], bool] | None) -> None:
    if cancel_check is not None and cancel_check():
        raise FetchCancelled("下载已取消")
    if deadline is not None and time.monotonic() >= deadline:
        raise DeadlineExceeded("下载超过整体时限")


def _throttle() -> None:
    global _last_request
    with _lock:
        wait = _last_request + MIN_INTERVAL - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_request = time.monotonic()


def get(url: str, *, timeout: float = 20, retries: int = 2, referer: str | None = None) -> requests.Response:
    headers = {"Referer": referer} if referer else None
    last: Exception | None = None
    for attempt in range(retries + 1):
        _throttle()
        try:
            r = _session.get(url, timeout=timeout, headers=headers)
            if r.status_code == 200:
                return r
            last = FetchError(f"HTTP {r.status_code} {url}")
            if r.status_code in (403, 404):
                break
        except requests.RequestException as e:  # 连接错误、超时
            last = e
        time.sleep(0.8 * (attempt + 1))
    raise FetchError(str(last))


def get_json(url: str, **kw):
    r = get(url, **kw)
    # 腾讯部分 .js 文件本身就是 JSON；统一用 utf-8 解。
    return json.loads(r.content.decode("utf-8-sig"))


def _reject_redirect(response: requests.Response, **kwargs) -> None:
    # 在 requests 为重定向准备下一次请求、读完整个响应体之前拒绝。
    if 300 <= response.status_code < 400:
        response.close()
        raise requests.HTTPError(f"不接受重定向 HTTP {response.status_code}", response=response)


def fetch(url: str, *, timeout: float = 30, headers: dict | None = None, on_bytes=None,
          max_bytes: int | None = None, allow_redirects: bool = True, deadline: float | None = None,
          cancel_check: Callable[[], bool] | None = None) -> bytes:
    """按块报告进度。deadline 是单调时钟的绝对截止时间，cancel_check 返回真时停止。"""
    def read() -> bytes:
        check_download(deadline, cancel_check)
        limit = timeout if deadline is None else min(timeout, max(0.001, deadline - time.monotonic()))
        hooks = None if allow_redirects else {"response": _reject_redirect}
        with requests.get(url, headers=headers, timeout=limit, stream=True,
                          allow_redirects=allow_redirects, hooks=hooks) as r:
            r.raise_for_status()
            body = bytearray()
            for chunk in r.iter_content(64 * 1024):
                check_download(deadline, cancel_check)
                if max_bytes is not None and len(body) + len(chunk) > max_bytes:
                    raise ValueError(f"响应体超过大小限制（>{max_bytes} 字节）")
                body.extend(chunk)
                if on_bytes:
                    on_bytes(len(chunk))
            check_download(deadline, cancel_check)
            return bytes(body)

    if deadline is None:
        return read()

    # requests 的读超时只限制相邻两次收包的间隔。慢连接可能始终凑不齐一块，
    # 因此持有同步锁的调用方也必须能按时结束，读取线程不负责写文件或激活数据。
    result: Future[bytes] = Future()

    def run():
        try:
            result.set_result(read())
        except BaseException as e:  # noqa: BLE001 - 将读取线程的异常原样交还调用方。
            result.set_exception(e)

    check_download(deadline, cancel_check)
    reader = threading.Thread(target=run, daemon=True)
    reader.start()
    while not result.done():
        remaining = deadline - time.monotonic()
        reader.join(min(remaining, 0.25) if cancel_check else remaining)
        check_download(deadline, cancel_check)
    return result.result()


def head_ok(url: str, timeout: float = 10) -> bool:
    _throttle()
    try:
        r = _session.head(url, timeout=timeout, allow_redirects=True)
        return r.status_code == 200
    except requests.RequestException:
        return False
