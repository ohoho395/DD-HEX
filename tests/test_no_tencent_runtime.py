"""玩家端（托管官方资料）运行时一个腾讯请求都不发：只在测试里从 requests 最底层记下所有出站请求来查，
统计检查即使遇到重定向也只能使用独立数据仓库的预设线路。"""

from io import BytesIO

import pytest
import requests

from lolhex import cloud, distribution
from lolhex.data.icons import IconCache
from lolhex.data.public import PublicStore


@pytest.fixture
def outbound(monkeypatch):
    sent = []

    def send(self, request, **kw):
        sent.append(request.url)
        raise requests.ConnectionError("测试：不联网")
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    # 云控把官方资料源和检查都打开，走一遍真实的「检查更新」路径
    monkeypatch.setattr(cloud, "get", lambda: {**cloud.DEFAULT,
                                               "mirrors": {"update": [], "data": [], "official": ["https://independent.example/u/official"]},
                                               "update": {**cloud.DEFAULT["update"], "official_minutes": 60}})
    return sent


def test_managed_store_never_contacts_tencent(tmp_path, outbound):
    store = PublicStore(tmp_path / "data", managed_official=True, check_updates=True)
    store.refresh(force=True)
    hid = next(iter(store.heroes))
    assert store.hero(hid, allow_network=True)            # 英雄资料来自内置
    assert store.official_hero(hid, allow_network=True)
    icons = IconCache(tmp_path / "img", allow_network=False)
    icons.local("item", "3031", "https://game.gtimg.cn/images/lol/act/img/item/3031.png")
    assert not [u for u in outbound if any(d in u for d in ("qq.com", "gtimg.c", "czgreat"))], outbound
    stats = [u for u in outbound if not u.startswith("https://independent.example/")]
    assert stats == [f"{base}/latest.json" for base in distribution.DATA_URLS]



@pytest.mark.parametrize("target", [
    "https://game.gtimg.cn/data.json",
    "https://raw.githubusercontent.com/czgreat/aramhex-data/main/latest.json",
])
def test_statistics_redirect_cannot_leave_configured_routes(tmp_path, monkeypatch, target):
    sent = []

    def send(self, request, **kw):
        sent.append(request.url)
        if request.url == target:
            pytest.fail("统计请求跟随了外部重定向")
        response = requests.Response()
        response.request = request
        response.url = request.url
        response.status_code = 302
        response.headers["Location"] = target
        response.raw = BytesIO()
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    store = PublicStore(tmp_path, bundled=tmp_path / "missing", check_updates=True)
    assert not store.sync_data()
    assert store.sync_state == "failed"
    assert sent == [f"{base}/latest.json" for base in distribution.DATA_URLS]
