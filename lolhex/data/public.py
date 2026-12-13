"""自采统计数据（公开数据仓库 github.com/czgreat/aramhex-data 的格式）。

一份数据 = 一个目录：
    latest.json                      清单：版本、样本时间、文件列表（SHA-256、大小）
    meta.json                        口径、样本时间窗、局限
    heroes.json / hero_augments.json 全体
    bands/<casual|mid|high|top>/heroes.json、hero_augments.json   分段（可选）

两个来源，用样本更新的那份：
- 安装包内置：lolhex/data/bundled/（发版时由 scripts/update_data.py 放进来）；
- 下载的：<app_home>/data/public/（启动时查数据仓库的 latest.json，有新数据就下载，逐个文件校验 SHA-256）。
  统计更新开启时只访问 DD HEX 的 GitHub 数据仓库及其 CDN，不访问原作者服务。

玩家模式的官方资料（英雄、海克斯字典、出装、加点）由托管本地快照提供。
"""

from __future__ import annotations

import hashlib
import json
import logging
import lzma
import math
import shutil
import threading
import time
from pathlib import Path
from urllib.parse import unquote

import requests

from .. import cloud
from ..distribution import DATA_RAW_URL, DATA_REPO, DATA_URLS
from . import http
from .store import DataStore, _read

log = logging.getLogger(__name__)

# 1.1.1 起只分三档（数据里 high、top 早就合成了「前 5%」，bands/top 和 bands/high 内容相同）
BANDS = {"casual": "娱乐", "mid": "中分", "high": "前 5%"}
BAND_ALIASES = {"top": "high"}  # 老设置文件、查分服务里的 top 当 high


def norm_band(band):
    return BAND_ALIASES.get(band, band) if band else band


# 1.1.6：装备推荐（核心三件、命运之武器首件装备）只有「全体」和「前 5%」两档，数据从 seq18 起有
# bands/high/core_builds.json、bands/high/hero_augment_items.json。选了前 5% 就用前 5% 的；
# 这个英雄前 5% 没有够格的（样本不够门槛）就用全体，并标明「全体」。中分、娱乐没有单独的装备推荐，用全体。
EQUIPMENT_BANDS = ("high",)
ALL_LABEL = "全体"
BUNDLED_DIR = Path(__file__).with_name("bundled")
# 保留旧工具使用的常量名，线路统一由 distribution 定义。
RAW_BASE = DATA_RAW_URL
DATA_SOURCES = list(DATA_URLS)
# 旧版的 tag 探测只对显式传入的测试地址启用；正式默认配置没有外部 tag 主机。
DATA_TAG_HOSTS: tuple[str, ...] = ()
DATA_TAG_FMT = "https://{host}/gh/" + DATA_REPO + "@data-v{seq}"
SYNC_EVERY_S = 6 * 3600
SYNC_TIMEOUT_S = 180
SYNC_BACKOFF_S = (120, 300, 900, 1800)
RETRY_DELAYS_S = (0.25, 0.5, 1.0)
MAX_MANIFEST_BYTES = 2 * 1024 ** 2
MAX_FILE_BYTES = 32 * 1024 ** 2
MAX_PACK_BYTES = 32 * 1024 ** 2
MAX_DATASET_BYTES = 128 * 1024 ** 2
SCHEMA_VERSION = 1


class DatasetError(ValueError):
    pass


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _relative_json(name: str) -> str:
    # Use the same path spelling on Windows and on the data server. In
    # particular, pathlib on Windows discards the root for drive-qualified paths.
    if (not isinstance(name, str) or not name or not name.endswith(".json")
            or unquote(name) != name or any(c in name for c in '\\:?#<>"|*')
            or any(ord(c) < 32 for c in name)):
        raise DatasetError(f"数据清单里有不合法的文件名：{name!r}")
    for part in name.split("/"):
        stem = part.split(".", 1)[0].upper()
        if (part in ("", ".", "..") or part.endswith((" ", "."))
                or stem in {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
                or stem in {f"{p}{n}" for p in ("COM", "LPT") for n in "123456789¹²³"}):
            raise DatasetError(f"数据清单里有不合法的文件名：{name!r}")
    return name


def _dataset_file(root: Path, name: str) -> Path:
    target = root / _relative_json(name)
    if not target.resolve().is_relative_to(root.resolve()):
        raise DatasetError(f"数据文件路径超出目录：{name!r}")
    return target


def check_manifest(manifest: dict) -> dict:
    if not isinstance(manifest, dict) or manifest.get("schema_version") != SCHEMA_VERSION:
        raise DatasetError("数据清单版本不支持")
    seq = manifest.get("seq")
    if seq is not None and (type(seq) is not int or seq < 0):
        raise DatasetError("数据清单的 seq 必须是非负整数")
    files = manifest.get("files")
    if not isinstance(files, dict) or "meta.json" not in files or "heroes.json" not in files \
            or "hero_augments.json" not in files:
        raise DatasetError("数据清单缺文件")
    total = 0
    for name, f in files.items():
        _relative_json(name)
        if not isinstance(f, dict) or len(str(f.get("sha256", ""))) != 64:
            raise DatasetError(f"数据清单里 {name} 没有 SHA-256")
        if "size" in f:
            size = f["size"]
            if type(size) is not int or not 0 <= size <= MAX_FILE_BYTES:
                raise DatasetError(f"数据清单里 {name} 的 size 无效或超限")
            total += size
            if total > MAX_DATASET_BYTES:
                raise DatasetError("数据清单总大小超过限制")
    return manifest


def _required_number(value, *, integer: bool = False, minimum=None, maximum=None) -> bool:
    if integer and type(value) is not int:
        return False
    if not integer and (type(value) not in (int, float) or isinstance(value, bool)):
        return False
    try:
        finite = math.isfinite(value)
    except OverflowError:
        return False
    if not finite:
        return False
    return ((minimum is None or value >= minimum) and
            (maximum is None or value <= maximum))


def _validate_table_shape(name: str, value, *, augment: bool = False) -> None:
    if not isinstance(value, dict) or not value:
        raise DatasetError(f"{name} 顶层必须是对象")
    for hid, row in value.items():
        if not isinstance(hid, str) or not hid.isdigit() or not isinstance(row, dict):
            raise DatasetError(f"{name} 有无效英雄记录")
        if augment:
            for aid, stats in row.items():
                if not isinstance(aid, str) or not aid.isdigit() or not isinstance(stats, dict):
                    raise DatasetError(f"{name} 有无效海克斯记录")
                _validate_stats(name, stats)
        else:
            _validate_stats(name, row, require_win_rate=True)


def _validate_stats(name: str, stats: dict, *, require_win_rate: bool = True) -> None:
    required = ("games", "wins") + (("win_rate",) if require_win_rate else ())
    if any(k not in stats for k in required):
        raise DatasetError(f"{name} 缺少统计字段")
    if not _required_number(stats["games"], integer=True, minimum=1):
        raise DatasetError(f"{name} 局数字段无效")
    if not _required_number(stats["wins"], integer=True, minimum=0, maximum=stats["games"]):
        raise DatasetError(f"{name} 胜场字段无效")
    if require_win_rate and not _required_number(stats["win_rate"], minimum=0, maximum=1):
        raise DatasetError(f"{name} 胜率字段无效")


def _validate_dataset_shape(folder: Path, manifest: dict) -> None:
    """校验下载资料的实际消费形状，避免正确 SHA 的坏 JSON 被激活。"""
    meta = _read(folder / "meta.json")
    if not isinstance(meta, dict):
        raise DatasetError("meta.json 顶层必须是对象")
    for key in ("provisional_augments", "removed_augments", "excluded_augments"):
        if key in meta and not isinstance(meta[key], dict):
            raise DatasetError(f"meta.json 的 {key} 必须是对象")
    _validate_table_shape("heroes.json", _read(folder / "heroes.json"))
    _validate_table_shape("hero_augments.json", _read(folder / "hero_augments.json"), augment=True)
    band_files = {name for name in manifest["files"] if name.startswith("bands/")}
    expected_bands = {f"bands/{band}/{kind}.json" for band in (*BANDS, "top")
                      for kind in ("heroes", "hero_augments")}
    if manifest.get("bands") is True and not expected_bands <= set(manifest["files"]):
        raise DatasetError("分段数据缺少完整表")
    if manifest.get("bands") is not True and band_files:
        raise DatasetError("清单声明无分段但包含分段数据")
    for name in manifest["files"]:
        if name.startswith("bands/") and name.endswith("/heroes.json"):
            _validate_table_shape(name, _read(folder / name))
        elif name.startswith("bands/") and name.endswith("/hero_augments.json"):
            _validate_table_shape(name, _read(folder / name), augment=True)
        elif name.rsplit("/", 1)[-1] in ("hero_spells.json", "hero_items.json"):
            # 可选表（含分段里的）只校验到「英雄 → 对象」这一层；每行坏数据由面板过滤，保留能用的行
            value = _read(folder / name)
            if not isinstance(value, dict):
                raise DatasetError(f"{name} 顶层必须是对象")
            for hid, rows in value.items():
                if not isinstance(hid, str) or not hid.isdigit() or not isinstance(rows, dict):
                    raise DatasetError(f"{name} 有无效英雄记录")


class Dataset:
    """读进内存的一份数据。构造时逐个文件核对 SHA-256，不对就整份不用。"""

    def __init__(self, folder: Path, origin: str):
        self.folder, self.origin = Path(folder), origin
        manifest = _read(self.folder / "latest.json")
        if manifest is None:
            raise DatasetError(f"{folder} 没有 latest.json")
        self.manifest = check_manifest(manifest)
        for name, f in self.manifest["files"].items():
            p = _dataset_file(self.folder, name)
            if not p.is_file() or _sha256(p) != f["sha256"]:
                raise DatasetError(f"{name} 缺失或校验不对")
        _validate_dataset_shape(self.folder, self.manifest)
        self.meta = _read(self.folder / "meta.json") or {}
        self.patch = str(self.manifest.get("patch") or self.meta.get("patch") or "")
        self.snapshot_at = str(self.manifest.get("snapshot_at") or "")
        self.seq = int(self.manifest.get("seq") or 0)  # 数据更新序号，对应 tag data-v<seq>
        self.mode = str(self.manifest.get("mode") or "normal")       # normal / first-prismatic 等
        self.mode_label = str(self.manifest.get("mode_label") or "")
        # 数据版本号：整份清单（全部文件的 SHA-256 + 样本时间）的摘要，任何一个文件变了都会变
        ident = json.dumps([self.patch, self.snapshot_at, self.manifest["files"]], sort_keys=True)
        self.revision = hashlib.sha256(ident.encode("utf-8")).hexdigest()[:12]
        self._tables: dict[str, tuple[dict, dict]] = {}
        self._shrink: dict[str, int] = {}

    def bands_available(self) -> bool:
        return all(f"bands/{b}/heroes.json" in self.manifest["files"] for b in BANDS)

    def band_shrink(self, band: str) -> int:
        if band not in self._shrink:
            self._shrink[band] = _band_shrink(self.table(None), self.table(band))
        return self._shrink[band]

    def optional_table(self, name: str, band: str | None = None) -> dict:
        """可选的数据文件（hero_spells.json、hero_items.json，1.1.1 起读）：清单里有就读，没有返回 {}。
        选了分段且有分段文件时读分段的。老版本客户端不认这些文件，忽略。"""
        for prefix in ((f"bands/{band}/",) if band else ()) + ("",):
            if prefix + name in self.manifest["files"]:
                key = "opt:" + prefix + name
                if key not in self._tables:
                    data = _read(self.folder / (prefix + name))
                    self._tables[key] = data if isinstance(data, dict) else {}
                return self._tables[key]
        return {}

    def band_table(self, name: str, band: str) -> dict | None:
        """只读分段自己的文件（bands/<band>/<name>），不退回全体；清单里没有返回 None。"""
        if f"bands/{band}/{name}" not in self.manifest["files"]:
            return None
        return self.optional_table(name, band)

    def table(self, band: str | None) -> tuple[dict, dict]:
        """(heroes, hero_augments)；band=None 为全体。"""
        key = band or ""
        if key not in self._tables:
            prefix = f"bands/{band}/" if band else ""
            self._tables[key] = (_read(self.folder / f"{prefix}heroes.json") or {},
                                 _read(self.folder / f"{prefix}hero_augments.json") or {})
        return self._tables[key]


SHRINK_DEFAULT, SHRINK_MIN, SHRINK_MAX = 3000, 1000, 30000


def _band_shrink(tables_all: tuple[dict, dict], tables_band: tuple[dict, dict]) -> int:
    """分段和全体综合时的 K（局数）：分段里有 K 局时，「这个海克斯比英雄平均高多少」分段和全体各信一半。
    按这份数据自己估：同英雄同海克斯，分段的优势减全体的优势，方差扣掉随机误差就是真实差别 τ²，K = 0.25 / τ²。
    16.20 估出来：娱乐、中分约 1.1 万，前 5% 约 3400。格子太少（新版本刚开始）用默认值。"""
    heroes_all, augs_all = tables_all
    heroes_b, augs_b = tables_band
    sq = noise = 0.0
    n = 0
    for hid, augs in augs_b.items():
        hb, ha = heroes_b.get(hid), heroes_all.get(hid)
        if not hb or not ha:
            continue
        for aid, x in augs.items():
            y = (augs_all.get(hid) or {}).get(aid)
            if not y or x.get("games", 0) < 1000 or not y.get("games"):
                continue
            d = (x["win_rate"] - hb["win_rate"]) - (y["win_rate"] - ha["win_rate"])
            p = x["win_rate"]
            sq += d * d
            noise += p * (1 - p) * max(1 / x["games"] - 1 / y["games"], 1 / y["games"])
            n += 1
    if n < 200:
        return SHRINK_DEFAULT
    tau2 = sq / n - noise / n
    if tau2 <= 0:
        return SHRINK_MAX
    return int(min(SHRINK_MAX, max(SHRINK_MIN, 0.25 / tau2)))


def load_best(folders: list[tuple[Path, str]]) -> Dataset | None:
    """在几个候选目录里挑样本最新、校验通过的一份。"""
    best = None
    for folder, origin in folders:
        try:
            ds = Dataset(folder, origin)
        except (OSError, ValueError, TypeError) as e:
            if (Path(folder) / "latest.json").exists():
                log.warning("统计数据 %s 不能用：%s", folder, e)
            continue
        if best is None or (ds.snapshot_at, ds.patch, ds.seq) > (best.snapshot_at, best.patch, best.seq):
            best = ds
    return best


def newer_manifest(remote: dict, current: Dataset | None) -> bool:
    """样本时间优先；同快照按发布序号防回退，再兼容同序号内容修订。"""
    if current is None:
        return True
    remote_time = (str(remote.get("snapshot_at") or ""), str(remote.get("patch") or ""))
    current_time = (current.snapshot_at, current.patch)
    if remote_time != current_time:
        return remote_time > current_time
    remote_seq = int(remote.get("seq") or 0)
    if remote_seq != current.seq:
        return remote_seq > current.seq
    ident = json.dumps([remote_time[1], remote_time[0], remote["files"]], sort_keys=True)
    return hashlib.sha256(ident.encode("utf-8")).hexdigest()[:12] != current.revision


PACK_FORMAT = "aramhex-pack-1"


def _dump_json(obj, limit: int = MAX_FILE_BYTES) -> bytes:
    """按仓库格式还原文件，在缩进和转义扩张时也限制输出，预留行末换行。"""
    body = bytearray()
    for part in json.JSONEncoder(ensure_ascii=False, indent=1, sort_keys=True).iterencode(obj):
        chunk = part.encode("utf-8")
        if len(body) + len(chunk) >= limit:
            raise DatasetError("压缩包还原文件超过大小限制")
        body.extend(chunk)
    body.extend(b"\n")
    return bytes(body)


def make_pack(folder: Path, manifest: dict) -> bytes:
    """一份数据 → 压缩包（官网镜像生成，和 unpack 配对）。"""
    files = {}
    for name in manifest["files"]:
        obj = json.loads(_dataset_file(Path(folder), name).read_text(encoding="utf-8"))
        if name.endswith("hero_augments.json"):
            obj = {h: [[int(a), s["games"], s["wins"], 1 if s.get("low_sample") else 0] for a, s in sorted(d.items())]
                   for h, d in obj.items()}
        files[name] = obj
    raw = json.dumps({"format": PACK_FORMAT, "files": files}, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return lzma.compress(raw.encode("utf-8"), preset=9 | lzma.PRESET_EXTREME)


def _unpack_json(blob: bytes, deadline, cancel_check) -> dict:
    if len(blob) > MAX_PACK_BYTES:
        raise DatasetError("压缩包超过大小限制")
    decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=128 * 1024 ** 2)
    raw = bytearray()
    block = 64 * 1024
    offset = 0
    try:
        while not decoder.eof:
            http.check_download(deadline, cancel_check)
            chunk = b""
            if decoder.needs_input:
                chunk = blob[offset:offset + block]
                if not chunk:
                    raise DatasetError("压缩包不完整")
                offset += len(chunk)
            # 多读一个字节区分刚好到达上限和仍有输出。未消费的输入由解码器保留。
            limit = min(block, MAX_DATASET_BYTES - len(raw) + 1)
            raw.extend(decoder.decompress(chunk, max_length=limit))
            if len(raw) > MAX_DATASET_BYTES:
                raise DatasetError("压缩包解压后超过大小限制")
        if decoder.unused_data or offset != len(blob):
            raise DatasetError("压缩包末尾有多余数据")
        pack = json.loads(raw)
    except (lzma.LZMAError, json.JSONDecodeError, UnicodeDecodeError) as e:
        raise DatasetError("压缩包内容无效") from e
    if not isinstance(pack, dict) or pack.get("format") != PACK_FORMAT or not isinstance(pack.get("files"), dict):
        raise DatasetError("压缩包格式不支持")
    return pack["files"]


def unpack(blob: bytes, *, deadline: float | None = None, cancel_check=None) -> dict[str, bytes]:
    """还原 XZ 里的统计文件。紧凑 JSON 和还原后的文件分别限制总大小。"""
    out = {}
    total = 0
    for name, obj in _unpack_json(blob, deadline, cancel_check).items():
        http.check_download(deadline, cancel_check)
        if name.endswith("hero_augments.json"):
            obj = {h: {str(a): {"games": g, "low_sample": bool(low), "win_rate": round(w / g, 6) if g else 0.0, "wins": w}
                       for a, g, w, low in rows} for h, rows in obj.items()}
        body = _dump_json(obj, min(MAX_FILE_BYTES, MAX_DATASET_BYTES - total))
        total += len(body)
        out[name] = body
    return out


def _sync_deadline(deadline: float | None) -> float:
    end = time.monotonic() + SYNC_TIMEOUT_S
    return min(end, deadline) if deadline is not None else end


def _fetch_json(base: str, name: str, deadline: float, cancel_check) -> dict:
    body = http.fetch(f"{base}/{name}", headers=cloud.headers(base + "/"), timeout=15, allow_redirects=False,
                      max_bytes=MAX_MANIFEST_BYTES, deadline=deadline, cancel_check=cancel_check)
    return json.loads(body)


def _retryable(error: Exception) -> bool:
    if isinstance(error, (http.DeadlineExceeded, requests.exceptions.SSLError)):
        return False
    if isinstance(error, requests.HTTPError):
        return error.response is not None and 500 <= error.response.status_code < 600
    return isinstance(error, (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError,
                              ConnectionError, TimeoutError))


def download(base_url: str, manifest: dict, dest: Path, timeout: float = 30, progress=None, *,
             deadline: float | None = None, cancel_check=None) -> None:
    """优先下载 XZ 包，不可用时逐个下载。所有重试和文件共享同一截止时间。"""
    deadline = _sync_deadline(deadline)
    check_manifest(manifest)
    path = str(manifest.get("path") or "").strip("/")
    if not path or ".." in path:
        raise DatasetError("数据清单没有 path")
    entries = manifest["files"]
    total = sum(f["size"] for f in entries.values()) if all("size" in f for f in entries.values()) else 0
    done = 0

    def fetch_file(suffix: str, limit: int, *, packed=False) -> bytes:
        def on_bytes(n):
            nonlocal received
            received += n
            if progress:
                if packed:
                    progress(0, 0)
                else:
                    progress(done + received, total)

        delays = iter(RETRY_DELAYS_S)
        while True:
            http.check_download(deadline, cancel_check)
            received = 0  # 重试时丢弃上次未完成的进度。
            try:
                return http.fetch(f"{base_url}/{path}{suffix}", timeout=timeout, headers=cloud.headers(base_url + "/"),
                                  on_bytes=on_bytes, max_bytes=limit, allow_redirects=False,
                                  deadline=deadline, cancel_check=cancel_check)
            except (requests.RequestException, ConnectionError, TimeoutError) as e:
                delay = next(delays, None)
                if delay is None or not _retryable(e):
                    raise
                http.check_download(deadline, cancel_check)
                time.sleep(min(delay, max(0, deadline - time.monotonic())))

    tmp = dest.with_name(dest.name + ".new")
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        tmp.mkdir(parents=True)
        try:
            files = unpack(fetch_file(".pack.xz", MAX_PACK_BYTES, packed=True),
                           deadline=deadline, cancel_check=cancel_check)
            log.info("统计数据用压缩包下载：%s", base_url)
        except (http.DeadlineExceeded, http.FetchCancelled):
            raise
        except (OSError, ValueError, TypeError, KeyError, AttributeError, ArithmeticError, RecursionError) as e:
            log.debug("没有可用的压缩包（%s），逐个文件下载", e)
            files = None
        for name, f in entries.items():
            http.check_download(deadline, cancel_check)
            limit = min(f.get("size", MAX_FILE_BYTES), MAX_DATASET_BYTES - done)
            body = files.pop(name, None) if files else None
            if body is None or hashlib.sha256(body).hexdigest() != f["sha256"]:
                if files:
                    log.info("压缩包里的 %s 对不上，改为逐个文件下载", name)
                    files = None
                body = fetch_file("/" + name, limit)
            if (len(body) > limit or ("size" in f and len(body) != f["size"])
                    or hashlib.sha256(body).hexdigest() != f["sha256"]):
                raise DatasetError(f"{name} 校验不对（下载不完整或文件被改过）")
            done += len(body)
            out = _dataset_file(tmp, name)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(body)
        (tmp / "latest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        Dataset(tmp, "downloaded")  # 整份再核一遍（含可消费结构）
        http.check_download(deadline, cancel_check)
        old = dest.with_name(dest.name + ".old")
        shutil.rmtree(old, ignore_errors=True)
        if dest.exists():
            dest.rename(old)
        try:
            tmp.rename(dest)
        except OSError:
            if old.exists():
                old.rename(dest)
            raise
        shutil.rmtree(old, ignore_errors=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class PublicStore(DataStore):
    def __init__(self, root: Path, refresh_hours: float = 6.0, bundled: Path | None = None,
                 check_updates: bool | None = None, base_url: str | list[str] | None = None,
                 tag_hosts=None, tag_fmt: str = DATA_TAG_FMT, event_source=None, managed_official: bool = False):
        super().__init__(root, refresh_hours, managed=managed_official)
        self.bundled = Path(bundled or BUNDLED_DIR)
        self.downloaded = self.root / "public"
        self.event_dir = self.root / "public-event"  # 活动规则的数据（首次必棱彩等）
        self.event: dict | None = None               # 正在进行的活动 {mode, label}（云控）
        self.event_fallback = False                  # 有活动但还没有活动数据：先用常规
        if event_source is None:
            event_source = cloud.event if base_url is None else (lambda: None)
        self._event_source = event_source
        self._check_updates = base_url is not None if check_updates is None else check_updates
        self._cancel_sync = threading.Event()
        if base_url is None:
            urls = DATA_SOURCES
        else:
            urls = [base_url] if isinstance(base_url, str) else base_url
        self._default_sources = base_url is None
        self.base_urls = [u.rstrip("/") for u in urls]
        # 默认关闭 tag 试探，显式传入的测试地址不混入外部线路。
        self.tag_hosts = tuple(DATA_TAG_HOSTS if tag_hosts is None and base_url is None else (tag_hosts or ()))
        self.tag_fmt = tag_fmt
        self.data_source: str | None = None  # 上次成功取到清单的地址
        self.band: str | None = None
        self.dataset: Dataset | None = None
        self.data_updated_at: float | None = None
        self.sync_state = "never_checked"
        self.last_successful_check_at: float | None = None
        self.last_check_source: str | None = None
        saved_check = _read(self.root / "statistics-check.json") or {}
        stamp = saved_check.get("checked_at") if isinstance(saved_check, dict) else None
        if type(stamp) in (int, float) and math.isfinite(stamp) and stamp > 0:
            self.last_successful_check_at = stamp
            self.last_check_source = str(saved_check.get("source") or "")
        self.sync_error: str | None = None
        self.sync_progress: dict | None = None  # 下载统计数据时 {done, total}（字节）
        self.sync_every_s = SYNC_EVERY_S  # 多久查一次数据仓库；引擎按云控 update.data_minutes 改
        self.hold = lambda: False  # 返回 True 时（正在对局）不在后台换数据，打完再换，一局里推荐前后一致
        self.activation_guard = lambda: self._lock
        self.data_note: dict | None = None   # 后台换了新数据：{id, text}，界面在游戏外提示一次
        self.data_offer: dict | None = None  # 关了自动更新、发现有新数据：{id, text}，界面在游戏外问一次
        self._last_sync: float | None = None
        self._sync_failures = 0
        self._retry_at = 0.0
        self._sync_lock = threading.Lock()
        self._views: dict = {}
        self.reload_dataset()

    @property
    def check_updates(self) -> bool:
        return self._check_updates

    @check_updates.setter
    def check_updates(self, enabled: bool) -> None:
        if enabled == self._check_updates:
            return
        self._check_updates = enabled
        self._last_sync = None
        self._sync_failures = 0
        self._retry_at = 0.0
        self.cancel_sync()

    def seconds_until_sync(self) -> float:
        """失败退避优先于上次成功的冷却，包括冷却期间手动检查失败的情形。"""
        if self._sync_failures:
            return max(0.0, self._retry_at - time.monotonic())
        if self._last_sync is None:
            return 0.0
        return max(0.0, self._last_sync + self.sync_every_s - time.monotonic())

    # ---------- 数据集 ----------

    def reload_dataset(self) -> bool:
        """重新挑选数据；换了一份返回 True。有活动且有活动数据时用活动的，否则用常规的。"""
        if self.hold():
            return False
        ds = load_best([(self.downloaded, "downloaded"), (self.bundled, "bundled")])
        self.event_fallback = False
        if self.event:
            ev = load_best([(self.event_dir, "downloaded")])
            if ev is not None and ev.mode == self.event["mode"]:
                ds = ev
            else:
                self.event_fallback = True
        with self.activation_guard():
            if self.hold():
                return False
            changed = ds is not None and (self.dataset is None or ds.revision != self.dataset.revision)
            # 内容不变但 seq 增加时，也更新已知序号，避免每次检查都重复下载。
            self.dataset = ds
            if changed or ds is None:
                self._views.clear()
            self._apply_ranks()
        return changed

    def _activate_pending_data(self) -> bool:
        """下载目录不覆盖当前资料；安全时才换目录并刷新内存。"""
        with self.activation_guard():
            if self.hold():
                return False
            promoted = False
            for dest in (self.downloaded, self.event_dir):
                pending = dest.with_name(dest.name + "-pending")
                if not (pending / "latest.json").is_file():
                    continue
                try:
                    candidate = Dataset(pending, "downloaded")  # 不完整的暂存目录不能进入使用状态。
                except (OSError, ValueError, KeyError, TypeError) as e:
                    # 坏的暂存目录删掉，下次重新下载；留着的话每次都卡在这里，再也换不了数据
                    log.warning("下载的统计数据不完整，删掉重下：%s", e)
                    shutil.rmtree(pending, ignore_errors=True)
                    continue
                folders = [(dest, "downloaded")]
                if dest == self.downloaded:
                    folders.append((self.bundled, "bundled"))
                current = load_best(folders)
                if current is not None and candidate.mode == current.mode and not newer_manifest(candidate.manifest, current):
                    shutil.rmtree(pending, ignore_errors=True)
                    continue
                backup = dest.with_name(dest.name + f".previous-{time.time_ns()}") if dest.exists() else None
                if backup is not None:
                    dest.rename(backup)
                try:
                    pending.rename(dest)
                except OSError:
                    if backup is not None:
                        backup.rename(dest)
                    raise
                if backup is not None:
                    shutil.rmtree(backup, ignore_errors=True)  # 换成功了，旧的一份不用留（每次更新约 3 MB）
                promoted = True
            if not promoted or not self.reload_dataset():
                return False
            self.data_updated_at = time.time()
            self.data_offer = None
            self.data_note = {"id": self.dataset.revision,
                              "text": "数据已更新：" + self._describe(self.dataset.manifest)}
            return True

    def _has_pending_data(self) -> bool:
        return any(dest.with_name(dest.name + "-pending").joinpath("latest.json").is_file()
                   for dest in (self.downloaded, self.event_dir))

    def _checked_remote(self, source: str, changed: bool) -> None:
        """Record success only after a valid remote manifest/download was consumed."""
        self.last_successful_check_at = time.time()
        self.last_check_source = source
        self.sync_error = None
        self.sync_state = "staged" if self._has_pending_data() else "updated" if changed else "unchanged"
        try:
            path = self.root / "statistics-check.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"checked_at": self.last_successful_check_at, "source": source}), encoding="utf-8")
            tmp.replace(path)
        except OSError:
            log.info("统计数据检查时间暂未保存")

    def cancel_sync(self) -> None:
        """应用退出或更新选项切换时，让本次检查停止，不影响下一次检查。"""
        self._cancel_sync.set()
        self._cancel_sync = threading.Event()

    def _sync_failed(self, reason: str) -> None:
        self.sync_error, self.sync_state = reason, "failed"
        self._sync_failures = min(self._sync_failures + 1, len(SYNC_BACKOFF_S))
        self._retry_at = time.monotonic() + SYNC_BACKOFF_S[self._sync_failures - 1]

    def sync_data(self, force: bool = False, manual: bool = False, *, deadline: float | None = None) -> bool:
        """返回是否启用了新数据。所有线路共享总时限，一轮全部失败只退避一次。"""
        cancel_check = self._cancel_sync.is_set
        if self._default_sources and not self.check_updates:
            self.sync_state = "disabled"
            return False
        if self.hold():
            self.sync_state = "staged" if self._has_pending_data() else "deferred"
            log.debug("对局中，统计数据更新推迟到打完")
            return False
        deadline = _sync_deadline(deadline)
        if not self._sync_lock.acquire(blocking=False):
            self.sync_state = "checking"
            return False
        changed = False
        try:
            http.check_download(deadline, cancel_check)
            changed = self._activate_pending_data()
            if not force and self.seconds_until_sync() > 0:
                if changed:
                    self.sync_state = "updated"
                return changed
            self.sync_state = "checking"
            offer_only = not self.check_updates and not manual
            if not offer_only:
                event = self._event_source()
                if event != self.event:
                    self.event = event
                    self.reload_dataset()
            errors = []
            for base in self._sources(deadline, cancel_check):
                http.check_download(deadline, cancel_check)
                try:
                    changed = self._sync_from(base, deadline, cancel_check, offer_only) or changed
                    if self.event and not offer_only:
                        changed = self._sync_event(base, deadline, cancel_check) or changed
                    http.check_download(deadline, cancel_check)
                except (http.FetchCancelled, http.DeadlineExceeded):
                    raise
                except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as e:
                    http.check_download(deadline, cancel_check)
                    errors.append(f"{base}：{e}")
                    log.info("从 %s 检查统计数据更新失败：%s", base, e)
                    continue
                self._last_sync = time.monotonic()
                self._sync_failures = 0
                self._retry_at = 0.0
                if offer_only:
                    self.sync_state = "offer" if self.data_offer else "disabled"
                    self.sync_error = None
                else:
                    self.data_source = base
                    self._checked_remote(base, changed)
                return changed
            self._sync_failed("；".join(errors)[:300] or "没有配置可用的统计数据源")
        except http.FetchCancelled:
            self.sync_state = "deferred" if self.check_updates else "disabled"
        except http.DeadlineExceeded as e:
            self._sync_failed(str(e))
        except Exception as e:
            self._sync_failed(str(e))
            raise
        finally:
            self._sync_lock.release()
        return changed

    def _sources(self, deadline, cancel_check):
        for i, base in enumerate(self.base_urls):
            if i == 1 and self.tag_hosts:
                tag = self._probe_tag(deadline, cancel_check)
                if tag:
                    yield tag
            yield base

    def _probe_tag(self, deadline, cancel_check, steps: int = 30) -> str | None:
        """从当前数据的序号往后试 data-v<序号+1>、+2……，返回最新一份的地址。"""
        seq = self.dataset.seq if self.dataset else 0
        for host in self.tag_hosts:
            best = None
            for k in range(seq + 1, seq + steps + 1):
                base = self.tag_fmt.format(host=host, seq=k)
                try:
                    remote = check_manifest(_fetch_json(base, "latest.json", deadline, cancel_check))
                except (requests.HTTPError, ValueError):
                    return best
                except requests.RequestException:
                    break
                if remote.get("seq") != k:
                    return best
                best = base
            if best:
                return best
        return None

    def _newer(self, remote: dict) -> bool:
        # 活动包和常规包的 seq 各自比较，不能拿活动序号判断常规包的新旧。
        current = self.dataset
        if current is not None and current.mode != "normal":
            current = load_best([(self.downloaded, "downloaded"), (self.bundled, "bundled")])
        return newer_manifest(remote, current)

    @staticmethod
    def _describe(remote: dict) -> str:
        """「16.20 版本，截至 10-17，3699 万局」"""
        parts = [f"{remote['patch']} 版本"] if remote.get("patch") else []
        if remote.get("snapshot_at"):
            parts.append("截至 " + str(remote["snapshot_at"])[5:10])
        m = remote.get("matches")
        m = m.get("valid") if isinstance(m, dict) else m
        if isinstance(m, int) and m > 0:
            parts.append(f"{m / 1e4:.0f} 万局" if m >= 1e4 else f"{m} 局")
        return "，".join(parts)

    def _sync_from(self, base: str, deadline, cancel_check, offer_only: bool = False) -> bool:
        remote = check_manifest(_fetch_json(base, "latest.json", deadline, cancel_check))
        if not self._newer(remote):
            return False
        if offer_only:
            revision = hashlib.sha256(json.dumps(remote, sort_keys=True).encode("utf-8")).hexdigest()[:12]
            self.data_offer = {"id": revision, "text": self._describe(remote)}
            return False
        log.info("统计数据有更新：%s（样本截至 %s），从 %s 下载", remote.get("patch"), remote.get("snapshot_at"), base)
        self.sync_progress = {"done": 0, "total": 0}
        try:
            download(base, remote, self.downloaded.with_name(self.downloaded.name + "-pending"),
                     progress=lambda d, t: setattr(self, "sync_progress", {"done": d, "total": t}),
                     deadline=deadline, cancel_check=cancel_check)
        finally:
            self.sync_progress = None
        return self._activate_pending_data()

    def _sync_event(self, base: str, deadline=None, cancel_check=None) -> bool:
        """活动期间：从数据仓库的 index.json 找同一规则最新的一份，下载到 public-event/。"""
        event = self.event
        if not event:
            return False
        deadline = _sync_deadline(deadline)
        idx = _fetch_json(base, "index.json", deadline, cancel_check)
        cands = [check_manifest(dict(d, schema_version=d.get("schema_version", idx.get("schema_version"))))
                 for d in idx.get("datasets") or [] if d.get("mode") == event["mode"]]
        if not cands:
            return False
        remote = max(cands, key=lambda d: (str(d.get("snapshot_at") or ""), str(d.get("patch") or ""),
                                          int(d.get("seq") or 0)))
        cur = load_best([(self.event_dir, "downloaded")])
        if cur and cur.mode == event["mode"] and not newer_manifest(remote, cur):
            return False
        log.info("下载活动数据：%s %s", event["label"], remote.get("patch"))
        download(base, remote, self.event_dir.with_name(self.event_dir.name + "-pending"),
                 deadline=deadline, cancel_check=cancel_check)
        return self._activate_pending_data()

    def refresh(self, force: bool = False) -> None:
        super().refresh(force)
        self.sync_data(force)

    # ---------- 分段 ----------

    def set_band(self, band: str | None) -> None:
        with self._lock:
            band = norm_band(band)
            self.band = band if band in BANDS else None
            self._apply_ranks()

    def bands_available(self) -> bool:
        return bool(self.dataset and self.dataset.bands_available())

    def effective_band(self) -> str | None:
        """实际使用的分数段：数据里没有分段时退回全体。"""
        return self.band if self.band and self.bands_available() else None

    def _apply_ranks(self) -> None:
        """英雄排名、胜率和全英雄海克斯胜率（未识别英雄时的兜底）换成当前分段的。调用方持锁。"""
        if not self.dataset:
            self.ranks = {}
            return
        heroes, hero_augs = self.dataset.table(self.effective_band())
        total = sum(h["games"] for h in heroes.values()) or 1
        order = sorted(heroes, key=lambda h: (-heroes[h]["win_rate"], int(h)))
        agg: dict[str, list[int]] = {}
        for augs in hero_augs.values():
            for aid, a in augs.items():
                s = agg.setdefault(aid, [0, 0])
                s[0] += a["games"]
                s[1] += a["wins"]
        self.ranks = {"source": "public", "patch": self.dataset.patch, "band": self.effective_band(),
                      "heroes": {hid: {"win": heroes[hid]["win_rate"], "games": heroes[hid]["games"],
                                       "pick": heroes[hid]["games"] / total, "rank": i + 1}
                                 for i, hid in enumerate(order)},
                      "augments": {aid: {"win": w / n, "games": n} for aid, (n, w) in agg.items() if n}}

    def excluded_augments(self) -> dict[str, str]:
        """数据集 meta.json 的 excluded_augments：{"1337": {"name": ..., "reason": ...}}。"""
        ex = (self.dataset.meta if self.dataset else {}).get("excluded_augments") or {}
        return {str(aid): str((v or {}).get("reason") or "") if isinstance(v, dict) else str(v or "")
                for aid, v in ex.items()} if isinstance(ex, dict) else {}

    def provisional_augments(self) -> dict[str, dict]:
        """meta.json 的 provisional_augments（scripts/pbe_overlay.py 生成的过渡数据才有）。"""
        pv = (self.dataset.meta if self.dataset else {}).get("provisional_augments") or {}
        return {str(aid): v for aid, v in pv.items() if isinstance(v, dict) and v.get("games")} if isinstance(pv, dict) else {}

    def label(self) -> str:
        if not self.dataset:
            return "暂无统计数据"
        band = self.effective_band()
        return f"自采统计·{self.dataset.patch}版本" + (f"·{BANDS[band]}" if band else "")

    # ---------- 查询（panel / recommend 用） ----------

    def band_shrink(self) -> int | None:
        """当前分段和全体综合用的 K（见 _band_shrink）；没选分段为 None。"""
        band = self.effective_band()
        return self.dataset.band_shrink(band) if band and self.dataset else None

    def win_data_all(self, hero_id: str) -> dict | None:
        """单英雄 × 海克斯胜率（全体，不管选了哪个分段）。"""
        return self.win_data(hero_id, band=None)

    def win_data(self, hero_id: str, allow_network: bool = True, band: str | None = "") -> dict | None:
        """单英雄 × 海克斯胜率（当前分段；band=None 为全体）。"""
        if not self.dataset:
            return None
        band = self.effective_band() if band == "" else band
        heroes, hero_augs = self.dataset.table(band)
        h = heroes.get(str(hero_id))
        if not h:
            return None
        return {"source": "public", "label": self.label(), "patch": self.dataset.patch,
                "sample_games": h["games"], "wins": h["wins"], "sample_win": h["win_rate"],
                "augments": {aid: {"games": a["games"], "wins": a["wins"], "win": a["win_rate"],
                                   "low_sample": a.get("low_sample", False)}
                             for aid, a in (hero_augs.get(str(hero_id)) or {}).items()},
                "band": band, "band_label": BANDS.get(band)}

    def _hero_rows(self, name: str, hero_id: str) -> tuple[list[dict], str]:
        """hero_spells / hero_items 里这个英雄的各行：[{key, games, wins, win}]，按局数从多到少。"""
        if not self.dataset:
            return [], ""
        band = self.effective_band()
        table = self.dataset.optional_table(name, band)
        rows = []
        for key, x in (table.get(str(hero_id)) or {}).items():
            if not isinstance(x, dict):
                continue
            g, w = x.get("games"), x.get("wins")
            if isinstance(g, int) and g > 0 and isinstance(w, int) and 0 <= w <= g:
                rows.append({"key": str(key), "games": g, "wins": w, "win": w / g})
        rows.sort(key=lambda r: -r["games"])
        return rows, self.label()

    def hero_spells(self, hero_id: str) -> tuple[list[dict], str]:
        """自采统计的召唤师技能组合（hero_spells.json：英雄 → "4+32" → 局数/胜场）。没有这个文件返回 []。
        返回 ([{spells: [ID, ID], games, win, pick}], 来源说明)。"""
        rows, label = self._hero_rows("hero_spells.json", hero_id)
        total = sum(r["games"] for r in rows) or 1
        out = [{"spells": [x for x in r["key"].split("+") if x], "games": r["games"], "win": r["win"],
                "pick": r["games"] / total} for r in rows]
        return [r for r in out if len(r["spells"]) == 2], label

    def hero_items(self, hero_id: str) -> tuple[list[dict], str]:
        """自采统计的装备（hero_items.json：英雄 → 装备 ID → 局数/胜场）。没有这个文件返回 []。"""
        rows, label = self._hero_rows("hero_items.json", hero_id)
        return [{"item": r["key"], "games": r["games"], "win": r["win"]} for r in rows], label

    def equipment_band(self) -> str | None:
        """装备推荐实际可用的分段：选了前 5% 且数据有分段时为 "high"，其余（没选、中分、娱乐）为 None。"""
        band = self.effective_band()
        return band if band in EQUIPMENT_BANDS else None

    def equipment_label(self, band_rows: bool) -> str | None:
        """装备推荐标签：没选分段不标；选了分段时，用上前 5% 的写「前 5%」，其余写「全体」。"""
        if not self.effective_band():
            return None
        return BANDS["high"] if band_rows else ALL_LABEL

    def core_builds(self, hero_id: str) -> list[dict] | None:
        """选了前 5% 时这个英雄前 5% 的核心三件（bands/high/core_builds.json）；
        没选前 5%、数据里没有分段三件套、或这个英雄前 5% 没有够格路线时返回 None，界面用官方资料包里的全体。
        门槛、排序、最多 3 条都在数据里定好，这里只校验格式、保持顺序。"""
        band = self.equipment_band()
        table = self.dataset.band_table("core_builds.json", band) if band and self.dataset else None
        raw = table.get(str(hero_id)) if table else None
        if not isinstance(raw, list):
            return None
        rows = []
        for x in raw:
            if not isinstance(x, dict) or x.get("ordered") is not True:
                continue
            items = x.get("items")
            # 先看每个 ID 是不是数字串再去重：混进 {} 之类时 set() 会抛错，整个面板出不来
            if (not isinstance(items, list) or len(items) != 3
                    or not all(isinstance(i, str) and i.isascii() and i.isdigit() and len(i) <= 6 for i in items)
                    or len(set(items)) != 3):
                continue
            g, w, pick = x.get("games"), x.get("wins"), x.get("pick")
            if not (type(g) is int and g > 0 and type(w) is int and 0 <= w <= g):
                continue
            row = {"items": list(items), "ordered": True, "games": g, "wins": w, "win": w / g}
            if type(pick) in (int, float) and 0 <= pick <= 1:
                row["pick"] = pick
            rows.append(row)
            if len(rows) == 3:
                break
        return rows or None

    def augment_items(self, hero_id: str, augment_id: str) -> dict | None:
        """按英雄、海克斯配置的装备建议；独立于普通出装统计，保持数据提供的顺序。
        选了前 5% 时先用前 5% 的；前 5% 没有够格装备就用全体。选了分段时结果带 band_label（「前 5%」或「全体」）。"""
        if not self.dataset:
            return None
        band = self.equipment_band()
        if band:
            table = self.dataset.band_table("hero_augment_items.json", band)
            hint = self._augment_items_from(table, hero_id, augment_id) if table else None
            if hint and hint["items"]:
                return {**hint, "band_label": self.equipment_label(True)}
        hint = self._augment_items_from(self.dataset.optional_table("hero_augment_items.json"), hero_id, augment_id)
        label = self.equipment_label(False)
        return {**hint, "band_label": label} if hint and label else hint

    def _augment_items_from(self, table: dict, hero_id: str, augment_id: str) -> dict | None:
        hero = table.get(str(hero_id))
        cfg = hero.get(str(augment_id)) if isinstance(hero, dict) else None
        if not isinstance(cfg, dict) or cfg.get("source") not in ("stats", "community", "manual"):
            return None
        raw = cfg.get("items")
        if not isinstance(raw, list):
            return None
        total = cfg.get("total") if type(cfg.get("total")) is int and cfg.get("total") > 0 else None
        # 基准由数据源提供（目前是该英雄基础统计），客户端不猜基准，也不做样本平滑。
        baseline = cfg.get("baseline")
        bg, bw = (baseline.get("games"), baseline.get("wins")) if isinstance(baseline, dict) else (None, None)
        baseline_valid = type(bg) is int and bg > 0 and type(bw) is int and 0 <= bw <= bg
        rows, seen = [], set()
        for x in raw:
            if not isinstance(x, dict):
                continue
            iid = str(x.get("item") or "")
            if not iid.isascii() or not iid.isdigit() or len(iid) > 6 or iid in seen:
                continue
            meta = self.items.get(iid) or {}
            name = meta.get("name") or x.get("name")
            if not isinstance(name, str) or not name.strip():
                continue
            g, w = x.get("games"), x.get("wins")
            if (g is not None or w is not None) and not (type(g) is int and g > 0 and type(w) is int and 0 <= w <= g):
                continue
            show = cfg.get("show_winrate", True) is True and x.get("show_winrate", True) is True
            delta = None
            if (show and g and baseline_valid and cfg.get("show_delta", True) is True
                    and g <= bg and w <= bw and g - w <= bg - bw):
                delta = (w / g - bw / bg) * 100
            rows.append({"item": iid, "name": name[:24], "icon": meta.get("icon"),
                         "games": g, "win": w / g if show and g else None,
                         "delta": delta,
                         "pick": min(g / total, 1.0) if total and g else None,
                         "low_sample": x.get("low_sample") is True})
            seen.add(iid)
            if len(rows) == 3:  # 卡片另一侧的空位只放三行；人工推荐的先后顺序不重排
                break
        if rows:
            return {"source": cfg["source"], "items": rows,
                    "show_rate": cfg.get("show_rate", True) is True,
                    "show_sample_size": cfg.get("show_sample_size") is True,
                    "show_pick_rate": cfg.get("show_pick_rate") is True}
        note = cfg.get("note")  # 都不够格：门槛在数据里定，这里只显示写好的一句话
        return {"source": cfg["source"], "items": [], "note": note[:30]} if isinstance(note, str) and note.strip() else None

    def hero(self, hero_id: str, allow_network: bool = True) -> dict | None:
        """官方出装、加点 + 海克斯列表（有统计的在前，带出场占比；官方层级一并保留）。"""
        data = self.official_hero(hero_id, allow_network) or {}
        stats = self.win_data(hero_id)
        if not stats:
            return data or None
        official = {a["id"]: a for a in data.get("augments") or []}
        augments = []
        for aid, a in stats["augments"].items():
            t = official.pop(aid, {})
            augments.append({**t, "id": aid, "rarity": t.get("rarity") or self.augments.get(aid, {}).get("rarity"),
                             "pick": a["games"] / stats["sample_games"]})
        augments += list(official.values())  # 统计里还没有的（新海克斯）：只有官方层级
        return {**data, "augments": augments}

    def status(self) -> dict:
        s = super().status()
        ds = self.dataset
        meta = ds.meta if ds else {}
        s.update(dataset=bool(ds), dataset_patch=ds.patch if ds else None,
                 dataset_snapshot=ds.snapshot_at if ds else None, dataset_origin=ds.origin if ds else None,
                 dataset_revision=ds.revision if ds else None, dataset_window=meta.get("window"),
                 dataset_matches=(meta.get("matches") or {}).get("valid") if isinstance(meta.get("matches"), dict) else meta.get("matches"),
                 dataset_collected=(meta.get("matches") or {}).get("collected") if isinstance(meta.get("matches"), dict) else None,
                 dataset_regions=meta.get("regions"),
                 dataset_label=self.label(), bands_available=self.bands_available(),
                 band=self.band, band_effective=self.effective_band(),
                 dataset_mode=ds.mode if ds else None,
                 dataset_mode_label=(ds.mode_label or ds.mode) if ds and ds.mode != "normal" else None,
                 event_label=(self.event or {}).get("label"), event_fallback=self.event_fallback,
                 data_updated_at=self.data_updated_at, sync_error=self.sync_error,
                 data_check_state=("disabled" if self._default_sources and not self.check_updates else self.sync_state),
                 data_last_checked_at=self.last_successful_check_at, data_check_source=self.last_check_source,
                 data_progress=self.sync_progress, data_note=self.data_note, data_offer=self.data_offer)
        return s
