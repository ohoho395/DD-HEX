"""游戏内详情窗口的两页正文（支持夜间/日间液态玻璃双主题），使用 Qt 支持的表格与内联样式。"""
from html import escape

from ..panel import split_augment_samples
from . import buildview, desktop_style

INK = "#E6ECF5"
MUTED = "#9AA5B8"
ACCENT = "#5EEAD4"


def _rarity_color(rarity: str | None, t: dict) -> str:
    return {
        "prismatic": t["rarity_prismatic"],
        "gold": t["rarity_gold"],
        "silver": t["rarity_silver"],
    }.get(rarity or "", t["muted"])


def _text(value, color=INK, size=13, bold=False):
    return (f"<span style='font-size:{size}px;color:{color};font-weight:{600 if bold else 400}'>"
            + escape(str(value)) + "</span>")


def _pct(value):
    return "—" if value is None else f"{value*100:.1f}%"


def _header(title, note="", *, t):
    return ("<table width='100%' cellspacing='0' cellpadding='0'><tr>"
            "<td align='left' style='padding:6px 0 3px'>" + _text(title, t["muted"], size=12, bold=True) + "</td>"
            "<td align='right' style='padding:6px 0 3px'>" + _text(note, t["subtle"], 11) + "</td></tr></table>")


def _table(rows):
    return "<table width='100%' cellspacing='0' cellpadding='2'>" + "".join(rows) + "</table>"


def _row(left, middle, right=""):
    return (f"<tr><td valign='middle'>{left}</td><td valign='middle'>{middle}</td>"
            f"<td valign='middle' align='right'>{right}</td></tr>")


def _item(icons, item, size=22):
    return buildview.item(icons, {**item, "name": escape(str(item.get("name") or item.get("id") or ""))}, size)


def _loadout(d, icons, show_win, *, t):
    builds = d.get("builds") or {}
    parts = []

    def rate(row, emphasize=False):
        if not (show_win and row.get("win") is not None):
            return ""
        return _text(_pct(row["win"]), t["accent"] if emphasize else t["ink"], size=14, bold=True)

    rows = []
    for i, route in enumerate((builds.get("core") or [])[:3], 1):
        joiner = " → " if route.get("ordered") is True else " + "
        items = joiner.join(_item(icons, it, 26) for it in route.get("items") or [])
        if items:
            rows.append(_row(_text(f"方案 {i}", t["accent"] if i == 1 else t["muted"], bold=i == 1),
                             items, rate(route, emphasize=i == 1)))
    if rows:
        note = " · ".join(s for s in (d.get("core_band"), "胜率" if show_win else "") if s)
        parts += [_header("核心三件", note, t=t), _table(rows)]

    spells = []
    for idx, row in enumerate((d.get("summoners") or [])[:3]):
        entries = [{**spell, "name": escape(str(spell.get("name") or ""))} for spell in row.get("spells") or []]
        pair = buildview.spell_pair(icons, {"spells": entries}, 22)
        pick = _text(f"出场 {_pct(row['pick'])}", t["muted"]) if row.get("pick") is not None else ""
        spells.append(_row(pair, pick, rate(row, emphasize=idx == 0)))
    if spells:
        source = " · ".join(str(s) for s in (d.get("summoner_source"), d.get("summoner_source_date")) if s)
        parts += [_header("召唤师技能", source, t=t), _table(spells)]

    support = []
    skills = d.get("skills") or []
    order = [k for k in (skills[0].get("max") or []) if k in ("Q", "W", "E")] if skills else []
    if order:
        priority = "　".join(f"{role} {key}" for role, key in zip(("主", "副"), order))
        support.append(_row(_text("加点", t["muted"]), _text(priority, t["ink"], bold=True), rate(skills[0])))
    for label, entries in (("出门装", (builds.get("start") or [])[:1]),
                           ("鞋子", (builds.get("shoes") or [])[:2])):
        for i, row in enumerate(entries):
            items = row.get("items") or ([row["item"]] if row.get("item") else [])
            support.append(_row(_text(label if i == 0 else "", t["muted"]),
                                " + ".join(_item(icons, item) for item in items), rate(row, emphasize=i == 0)))
    common = (d.get("item_stats") or [])[:4]
    if common:
        values = [_item(icons, row["item"], 20) + " " + rate(row) for row in common]
        for i in range(0, len(values), 2):
            support.append(_row(_text("常出装备" if i == 0 else "", t["muted"]), "　".join(values[i:i+2])))
    if support:
        parts += [_header("装备与加点", t=t), _table(support)]
    return "".join(parts) or _text("暂无出装与加点资料", t["muted"])


def _augments(d, reliable_games, *, t):
    qualified, low = split_augment_samples(d.get("augments") or [], reliable_games)
    sections = []
    for label, rows in (("推荐海克斯", qualified[:5]), ("小样本参考", low[:2])):
        if not rows:
            continue
        threshold = f"门槛 {reliable_games:,} 局" if label == "推荐海克斯" else f"不足 {reliable_games:,} 局"
        scopes = {r.get("evidence_scope") or "全段位" for r in rows}
        scope = next(iter(scopes)) if len(scopes) == 1 else ""
        header = _row(_text("海克斯", t["muted"], 12), _text(scope + "样本", t["muted"], 12),
                      _text("较基准（百分点）", t["muted"], 12))
        result = [header]
        for row in rows:
            n = row.get("evidence_games") or row.get("games") or 0
            count = f"{n:,} 局" if scope else f"{row.get('evidence_scope') or '全段位'} {n:,} 局"
            rarity_code = row.get("rarity")
            dot = f"<span style='color:{_rarity_color(rarity_code, t)};font-size:10px'>●</span> " if rarity_code else ""
            strong = label == "推荐海克斯" and (row.get("delta") or 0) > 0
            result.append(_row(dot + _text(row["name"], t["ink"]), _text(count, t["muted"]),
                               _text(f"{row['delta']:+.1f}", t["accent"] if strong else t["muted"], bold=strong)))
        sections += [_header(label, threshold, t=t), _table(result)]
    return "".join(sections) or _text("当前英雄暂无可靠海克斯样本", t["muted"])


def render_details(d, icons, show_win, reliable_games, view, *, theme="dark"):
    """根据真实英雄资料渲染出装或海克斯正文；不会修改引擎或读取网络。"""
    t = desktop_style.tokens(theme)
    if not d:
        return _text("选定英雄后可查看详情", t["muted"])
    if view == "loadout":
        return _loadout(d, icons, show_win, t=t)
    if view == "augments":
        return _augments(d, reliable_games, t=t)
    raise ValueError(f"未知详情页：{view!r}")
