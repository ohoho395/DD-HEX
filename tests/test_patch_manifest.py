"""增量清单异常时应转用完整安装包，不能清空已有程序文件。"""

import pytest

from lolhex import patch

CORE = "_internal/lolhex/data/hero_aliases.json"
META = {"size": 0, "sha256": "AB" * 32}


def _manifest(files):
    return {"schema_version": 1, "version": "0.2.3", "files": files, "patchable": list(files)}


@pytest.mark.parametrize("files", [{}, {"_internal/base_library.zip": META}, {"_internal/lolhex-old/a": META}])
def test_manifest_requires_application_files(files):
    with pytest.raises(patch.NeedFullInstall):
        patch.check_manifest(_manifest(files), "0.2.3")


@pytest.mark.parametrize("files", [{}, {"DD HEX.exe": META}, {"_internal/lolhex/other.json": META}])
def test_plan_cannot_remove_entire_lolhex_tree(tmp_path, files):
    installed = tmp_path / CORE
    installed.parent.mkdir(parents=True)
    installed.write_bytes(b"keep")
    with pytest.raises(patch.NeedFullInstall):
        patch.plan(_manifest(files), tmp_path)


def test_apply_rechecks_remaining_files_after_download(tmp_path):
    keep = tmp_path / CORE
    keep.parent.mkdir(parents=True)
    keep.write_bytes(b"keep")
    old = keep.with_name("old.json")
    old.write_bytes(b"old")
    manifest = _manifest({CORE: {"size": 4, "sha256": patch.sha256_file(keep).upper()}})
    changed, stale = patch.plan(manifest, tmp_path)
    assert changed == [] and stale == [old.relative_to(tmp_path).as_posix()]
    keep.unlink()  # 比对后保留的文件已不在，不能再删最后一个文件
    with pytest.raises(patch.NeedFullInstall):
        patch.apply_script(tmp_path, changed, stale, 123, "0.2.3", None)


@pytest.mark.parametrize("entry", [None, [], {"size": 1}, {"sha256": META["sha256"]}])
def test_manifest_checks_every_file_entry(entry):
    m = _manifest({"DD HEX.exe": META, CORE: entry})
    with pytest.raises(patch.NeedFullInstall):
        patch.check_manifest(m, "0.2.3")


@pytest.mark.parametrize("field", ["size", "packed"])
@pytest.mark.parametrize("value", [-1, True, False, 1.5, "1", None])
def test_manifest_rejects_invalid_byte_count(field, value):
    with pytest.raises(patch.NeedFullInstall):
        patch.check_manifest(_manifest({CORE: {**META, field: value}}), "0.2.3")


@pytest.mark.parametrize("digest", [None, 123, "a" * 63, "a" * 65, "g" * 64, "a" * 64 + "\n"])
def test_manifest_rejects_invalid_sha256(digest):
    with pytest.raises(patch.NeedFullInstall):
        patch.check_manifest(_manifest({CORE: {**META, "sha256": digest}}), "0.2.3")


@pytest.mark.parametrize("packed", [[], "1", {"missing": 1}, {CORE: -1}, {CORE: False}, {CORE: "1"}, {CORE: 1.5}])
def test_manifest_checks_gzip_progress_metadata(packed):
    m = {**_manifest({CORE: META}), "encoding": "gzip", "packed": packed}
    with pytest.raises(patch.NeedFullInstall):
        patch.check_manifest(m, "0.2.3")


def test_download_checks_metadata_before_clearing_staging(tmp_path):
    staged = tmp_path / patch.STAGING / "keep"
    staged.parent.mkdir()
    staged.write_bytes(b"keep")
    m = {**_manifest({CORE: META}), "encoding": "gzip", "packed": {CORE: "bad"}}
    with pytest.raises(patch.NeedFullInstall):
        patch.download(m, [CORE], tmp_path, sources=[])
    assert staged.read_bytes() == b"keep"


@pytest.mark.parametrize("rel", ["DD HEX.exe", CORE])
def test_minimal_manifest_allows_zero_sizes_and_uppercase_hash(tmp_path, rel):
    m = _manifest({rel: {**META, "packed": 0}})
    assert patch.plan(m, tmp_path) == ([rel], [])
