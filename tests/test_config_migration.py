import json

import pytest

from lolhex.config import Settings


@pytest.mark.parametrize("legacy", [{}, {"user_set": []}, {"user_set": ["badge_position"]}])
def test_migrate_implicit_data_updates_default_only_once(tmp_path, legacy):
    path = tmp_path / "config.json"
    data = {"check_data_updates": False, "badge_position": "bottom", "custom": 42, **legacy}
    path.write_text(json.dumps(data), encoding="utf-8")

    settings = Settings.load(path)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert settings.check_data_updates is True
    assert saved["check_data_updates"] is True
    assert saved["check_data_updates_migrated"] is True
    assert saved["user_set"] == legacy.get("user_set", ["badge_position"])
    assert saved["custom"] == 42

    # 迁移后即使直接手改文件、没有留下 user_set 记录，也要尊重关闭选择。
    saved["check_data_updates"] = False
    path.write_text(json.dumps(saved), encoding="utf-8")
    assert Settings.load(path).check_data_updates is False


def test_keep_explicit_data_updates_opt_out(tmp_path):
    path = tmp_path / "config.json"
    data = {"check_data_updates": False, "user_set": ["check_data_updates"]}
    path.write_text(json.dumps(data), encoding="utf-8")

    settings = Settings.load(path)
    assert settings.check_data_updates is False
    assert settings.user_set == ["check_data_updates"]
    assert json.loads(path.read_text(encoding="utf-8"))["check_data_updates"] is False
    assert Settings.load(path).check_data_updates is False


def test_fresh_config_already_uses_new_data_updates_default(tmp_path):
    path = tmp_path / "config.json"
    settings = Settings.load(path)
    assert settings.fresh_install and settings.check_data_updates is True
    settings.check_data_updates = False
    assert settings.save(path)
    assert Settings.load(path).check_data_updates is False
