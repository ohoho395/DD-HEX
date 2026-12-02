"""官方资料刷新独立于统计及软件版本。"""

from lolhex.data.store import DataStore


class FakeOfficial:
    def __init__(self, changed):
        self.changed, self.calls = changed, []

    def sync(self, force=False):
        self.calls.append(force)
        return self.changed

    def status(self):
        return {"official_revision": 2, "official_error": None}


def test_sync_official_forces_and_clears_hero_cache(tmp_path):
    st = DataStore(tmp_path)
    st.official = FakeOfficial(True)
    st._heroes["17"] = {"old": True}
    assert st.sync_official(force=True) is True
    assert st.official.calls == [True] and st._heroes == {}


def test_refresh_still_uses_interval(tmp_path):
    st = DataStore(tmp_path)
    st.official = FakeOfficial(False)
    st.refresh()
    assert st.official.calls == [False]


def test_sync_official_without_managed_official_does_nothing(tmp_path):
    assert DataStore(tmp_path).sync_official(force=True) is False
