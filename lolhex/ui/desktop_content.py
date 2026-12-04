"""桌面资料与选卡页的极简液态玻璃排版（支持夜间/日间双主题）。数据顺序由 panel / recommend 决定。"""
from html import escape

from .. import recommend
from ..panel import split_augment_samples
from ..data.tencent import RARITY_CN
from . import desktop_style


INK = "#F3F6FA"
MUTED = "#9AA5B8"
ACCENT = "#5EEAD4"
SHEET = "#121620"
HEADER = "#171C28"
LEADING = "#122625"


def _palette(theme: str = "dark") -> dict:
    return desktop_style.tokens(theme)


def _rarity_color(rarity: str | None, t: dict) -> str:
    return {
        "prismatic": t["rarity_prismatic"],
        "gold": t["rarity_gold"],
        "silver": t["rarity_silver"],
    }.get(rarity or "", t["muted"])


def _text(value, *, size=14, color=INK, bold=False):
    weight = "600" if bold else "400"
    return f"<span style='font-size:{size}px;color:{color};font-weight:{weight}'>{escape(str(value))}</span>"


def _pct(value):
    return "—" if value is None else f"{value * 100:.1f}%"


def _heading(name, scope="", *, t):
    return ("<table width='100%' cellspacing='0' cellpadding='0'><tr>"
            "<td style='padding:14px 0 6px'>" + _text(name, size=16, color=t["ink"], bold=True) + "</td>"
            "<td align='right' valign='middle' style='padding:14px 0 6px'>"
            + _text(scope, size=12, color=t["muted"]) + "</td></tr></table>")


def _table(headings, rows, numeric=(), *, compact=False, emphasize_first=False, t):
    pad = 4 if compact else 7

    def row(cells, fill, header=False):
        out = []
        rule = t["rule_header"] if header else t["rule"]
        bg = f" bgcolor='{fill}'" if fill else ""
        for i, cell in enumerate(cells):
            align = "right" if i in numeric else "left"
            content = _text(cell, size=12, color=t["muted"], bold=False) if header else cell
            out.append(f"<td valign='middle' align='{align}'{bg} "
                       f"style='border-bottom:1px solid {rule}'>{content}</td>")
        return "<tr>" + "".join(out) + "</tr>"

    return (f"<table width='100%' cellspacing='0' cellpadding='{pad}' style='border-collapse:collapse'>"
            + row(headings, None, header=True)
            + "".join(row(cells, t["card_best"] if i == 0 and emphasize_first else None)
                      for i, cells in enumerate(rows)) + "</table>")


def _icon(icons, asset, kind, size):
    path = icons.local(kind, asset.get("id"), asset.get("icon")) if icons and asset.get("id") else None
    return f'<img src="{escape(str(path), quote=True)}" width="{size}" height="{size}" align="middle">' if path else ""


def _named_item(icons, item, size, *, t):
    icon = _icon(icons, item, "item", size)
    return (icon + " " if icon else "") + _text(item.get("name") or item.get("id") or "—", size=14, color=t["ink"])


def _core_routes(d, icons, show_win, compact, *, t):
    builds = (d.get("builds") or {}).get("core") or []
    if not builds:
        return ""
    builds = builds[:3]
    ordered = all(b.get("ordered") is True for b in builds)
    columns = ["路线", *(["第一件", "第二件", "第三件"] if ordered else ["装备一", "装备二", "装备三"]), "出场率"]
    if show_win:
        columns.append("胜率")
    rates = [b.get("win") for b in builds]
    sorted_rates = show_win and all(v is not None for v in rates) and rates == sorted(rates, reverse=True)
    # A tied displayed percentage should not give one route extra emphasis.
    first_leads = sorted_rates and len(rates) > 1 and _pct(rates[0]) != _pct(rates[1])
    rows = []
    for i, b in enumerate(builds, 1):
        note = "（无固定顺序）" if not ordered and b.get("ordered") is not True else ""
        lead = i == 1 and first_leads
        cells = [_text(f"方案 {i}{note}", color=t["accent"] if lead else t["muted"], size=13, bold=lead)]
        entries = b.get("items") or []
        cells.extend(_named_item(icons, entries[j], 22 if compact else 26, t=t) if j < len(entries) else _text("—", color=t["muted"])
                     for j in range(3))
        cells.append(_text(_pct(b.get("pick")), color=t["muted"]))
        if show_win:
            cells.append(_text(_pct(b.get("win")), size=15 if lead else 14, color=t["accent"] if lead else t["ink"], bold=lead))
        rows.append(cells)
    sort_note = "按胜率降序" if sorted_rates else ""
    sub = " · ".join(s for s in (d.get("core_band"), sort_note) if s)
    return _heading("核心三件", sub, t=t) + _table(columns, rows, numeric=(4, 5), compact=compact, emphasize_first=first_leads, t=t)


def _augment_ranking(d, reliable_games, compact, *, t):
    qualified, low = split_augment_samples(d.get("augments", []), reliable_games)
    groups = []
    for label, rows in (("推荐海克斯", qualified[:8]), ("小样本参考", low[:3])):
        if not rows:
            continue
        scopes = {row.get("evidence_scope") or "全段位" for row in rows}
        scope = next(iter(scopes)) if len(scopes) == 1 else ""
        columns = ["海克斯", "稀有度", f"{scope}样本数", "较基准（百分点）"]
        data = []
        for a in rows:
            games = a.get("evidence_games") or a.get("games") or 0
            amount = f"{games:,} 局" if scope else f"{a.get('evidence_scope') or '全段位'} {games:,} 局"
            rarity_code = a.get("rarity")
            rcolor = _rarity_color(rarity_code, t)
            rarity = " · ".join(s for s in (RARITY_CN.get(rarity_code), a.get("tier")) if s)
            dot = f"<span style='color:{rcolor};font-size:11px'>●</span> " if rarity_code else ""
            strong = label == "推荐海克斯" and (a.get("delta") or 0) > 0
            data.append([
                dot + _text(a["name"], color=t["ink"]),
                _text(rarity, size=13, color=rcolor if rarity_code else t["muted"]),
                _text(amount, color=t["muted"]),
                _text(f"{a['delta']:+.1f}", color=t["accent"] if strong else t["muted"], bold=strong),
            ])
        limit = ("首选样本门槛" if label == "推荐海克斯" else "不足首选门槛") + f" {reliable_games:,} 局"
        groups.append(_heading(label, limit, t=t) + _table(columns, data, numeric=(2, 3), compact=compact, t=t))
    return "".join(groups)


def _spells_and_skills(d, icons, show_win, compact, *, t):
    out = []
    spells = d.get("summoners") or []
    if spells:
        scope = " · ".join(str(s) for s in (d.get("summoner_source"), d.get("summoner_source_date")) if s)
        columns = ["技能组合", "出场率"] + (["胜率"] if show_win else [])
        rows = []
        for idx, row in enumerate(spells):
            pair = row.get("spells") or []
            images = " ".join(_icon(icons, spell, "spell", 22) for spell in pair).strip()
            names = " + ".join(s.get("name") or str(s.get("id") or "") for s in pair)
            cells = [(images + "　" if images else "") + _text(names, color=t["ink"]),
                     _text(_pct(row.get("pick")), color=t["muted"])]
            if show_win:
                cells.append(_text(_pct(row.get("win")), color=t["accent"] if idx == 0 else t["ink"], bold=idx == 0))
            rows.append(cells)
        out += [_heading("召唤师技能", scope, t=t), _table(columns, rows, numeric=(1, 2), compact=compact, t=t)]
    skills = d.get("skills") or []
    keys = [k for k in (skills[0].get("max") or []) if k in ("Q", "W", "E")] if skills else []
    if keys:
        words = "　".join(_text(role, color=t["muted"]) + " " + _text(key, color=t["accent"] if i == 0 else t["ink"], bold=True)
                          for i, (role, key) in enumerate(zip(("主升", "副升"), keys)))
        win = skills[0].get("win")
        if show_win and win is not None:
            words += "　" + _text(f"胜率 {_pct(win)}", size=13, color=t["muted"])
        out += [_heading("加点顺序", t=t), words]
    return "".join(out)


def _other_items(d, icons, show_win, compact, *, t):
    builds = d.get("builds") or {}
    rows = []
    for title, entries in (("出门装", (builds.get("start") or [])[:1]),
                           ("鞋子", (builds.get("shoes") or [])[:2]),
                           ("常出装备", (d.get("item_stats") or [])[:6])):
        for i, entry in enumerate(entries):
            items = entry.get("items") or [entry["item"]]
            cells = [_text(title if i == 0 else "", color=t["muted"]),
                     " + ".join(_named_item(icons, it, 22, t=t) for it in items)]
            if show_win:
                cells.append(_text(_pct(entry.get("win")), color=t["accent"] if i == 0 and title in ("出门装", "鞋子") else t["ink"]))
            rows.append(cells)
    if not rows:
        return ""
    return _heading("其他装备", t=t) + _table(["类型", "装备"] + (["胜率"] if show_win else []),
                                            rows, numeric=(2,), compact=compact, t=t)


def hero_html(d, icons, show_win, reliable_games=recommend.RELIABLE_GAMES, *, compact=False, theme="dark"):
    t = _palette(theme)
    core = _core_routes(d, icons, show_win, compact, t=t)
    ranking = _augment_ranking(d, reliable_games, compact, t=t)
    detail = _spells_and_skills(d, icons, show_win, compact, t=t) + _other_items(d, icons, show_win, compact, t=t)
    if not compact and ranking and detail:
        lower = ("<table width='100%' cellspacing='0' cellpadding='0'><tr>"
                 f"<td width='52%' valign='top'>{ranking}</td><td width='3%'></td>"
                 f"<td width='45%' valign='top'>{detail}</td></tr></table>")
    else:
        lower = ranking + detail
    return core + lower or _text("当前英雄暂无装备或海克斯资料", color=t["muted"])


def offer_html(row, show_win, *, theme="dark"):
    t = _palette(theme)
    verdict = row["verdict"]
    label = {"best": "首选", "ok": "可选", "reroll": "可考虑刷新",
             "nodata": "无数据"}.get(verdict, "未识别")
    if verdict == "best" and row.get("sample_warning"):
        label = "相对较好，仅供参考"
    leading = verdict == "best" and not row.get("sample_warning")
    rarity_code = row.get("rarity")
    rcolor = _rarity_color(rarity_code, t)
    tier = " · ".join(s for s in (RARITY_CN.get(rarity_code), row.get("tier")) if s)
    heading = _text(label, size=13, bold=leading, color=t["accent"] if leading else t["muted"])
    if tier:
        dot = f"<span style='color:{rcolor};font-size:10px'>●</span> " if rarity_code else ""
        heading += "　" + dot + _text(tier, size=12, color=rcolor if rarity_code else t["muted"])
    title = _text(row.get("name") or "未识别", size=20, bold=True, color=t["ink"])
    sections = ["<p style='margin:0 0 8px'>" + heading + "</p>",
                "<p style='margin:0 0 12px'>" + title + "</p>"]
    if show_win:
        rate = recommend.win_text(row)
        if rate.startswith("胜率"):
            rate_html = (_text(rate[2:], size=28 if leading else 21, color=t["ink"], bold=True)
                         + "　" + _text("胜率", size=12, color=t["muted"]))
        else:
            # Global/PBE fallbacks include their scope and counts in the rate text.
            rate_html = _text(rate, size=15, color=t["ink"])
        if rate:
            sections.append("<p style='margin:0 0 8px'>" + rate_html + "</p>")
    lines = []
    if row.get("basis") == "hero_win" and row.get("score") is not None:
        lines.append(_text(f"较基准 {row['score']:+.1f}", color=t["accent"] if leading else t["muted"], bold=leading))
    if row.get("games") is not None:
        lines.append(_text(f"样本 {row['games']:,} 局", color=t["muted"]))
    if row.get("thin") or row.get("sample_warning"):
        lines.append(_text("样本太少" if row.get("thin") == "too_few" else "样本偏少", color=t["warn"]))
    if verdict == "nodata":
        note = {"excluded": recommend.NODATA_NOTE, "new": recommend.NEW_NOTE,
                "rare": "本英雄暂无可靠样本", "tier_only": "仅有官方评级，暂无胜率样本"}.get(
                    row.get("basis"), "暂无可靠样本")
        lines.append(_text(note, color=t["muted"]))
    elif row.get("basis") == "pbe":
        games = row.get("pbe_games")
        data = f"全英雄 {games} 局" if games else ""
        if show_win and games and row.get("pbe_win") is not None:
            data += f" · 胜率 {row['pbe_win']*100:.1f}%"
        lines.append(_text(f"{recommend.PBE_NOTE}　{data}".strip(), color=t["muted"]))
    elif row.get("basis") == "tier_only":
        lines.append(_text("按官方评级估计", color=t["muted"]))
    elif row.get("basis") == "rare":
        lines.append(_text("本英雄样本不足", color=t["muted"]))
    if lines:
        sections.append("<p style='margin:0'>" + "<br>".join(lines) + "</p>")
    return "".join(sections)
