#!/usr/bin/env python3
"""Data-linked figures and byte-local edits to an existing SVG. See references/chart.md."""
import argparse
import csv
import hashlib
import io
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from xml.parsers import expat
from xml.sax.saxutils import escape

VERSION = "1.0"
PALETTE = ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9", "#333333", "#654EA3"]
NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[Ee][-+]?\d+)?"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(b):
    return hashlib.sha256(b).hexdigest()


def dump(x):
    return json.dumps(x, ensure_ascii=False, indent=2, allow_nan=False)


def write_json(path, value):
    path.write_text(dump(value) + "\n", encoding="utf-8")


def number(x, location):
    try:
        f = float(x)
    except (TypeError, ValueError):
        raise ValueError(f"{location} 缺值或非数字 {x!r}") from None
    require(math.isfinite(f), f"{location} 不是有限数")
    return f


def table(cfg, base, audit):
    file = (base / cfg["data"]).resolve()
    raw = file.read_bytes()
    sheet = cfg.get("sheet", "")
    header = cfg.get("header", 1)
    require(isinstance(header, int) and header >= 1, "header 是从 1 开始的表头行号")
    if file.suffix.lower() in (".xlsx", ".xlsm"):
        import openpyxl
        book = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        if not sheet:
            require(len(book.sheetnames) == 1, f"请指定 sheet，可选 {book.sheetnames}")
            sheet = book.sheetnames[0]
        values = list(book[sheet].values)
        book.close()
        audit["versions"]["openpyxl"] = openpyxl.__version__
    else:
        sep = cfg.get("delimiter", "\t" if file.suffix.lower() in (".tsv", ".tab") else ",")
        values = list(csv.reader(io.StringIO(raw.decode(cfg.get("encoding", "utf-8-sig"))), delimiter=sep))
    require(len(values) > header, f"{file.name} 表头之后没有记录")
    names = [str(x).strip() if x is not None else "" for x in values[header - 1]]
    while names and not names[-1]:
        names.pop()
    require(names and all(names) and len(set(names)) == len(names), f"存在空列名或重复列名 {names}")
    rows = {}
    for row, record in enumerate(values[header:], header + 1):
        if all(x is None or not str(x).strip() for x in record):
            continue
        require(not any(x is not None and str(x).strip() for x in record[len(names):]), f"第 {row} 行超出表头")
        rows[row] = dict(zip(names, ["" if x is None else str(x).strip() for x in record] + [""] * len(names)))
    selected = cfg.get("rows", list(rows))
    require(len(set(selected)) == len(selected) and set(selected) <= set(rows), "rows 中有重复、空白或不存在的行")
    filters = cfg.get("where", {})
    require(set(filters) <= set(names), f"where 缺少列，可用 {names}")
    selected = [i for i in selected if all(rows[i][k] == str(v) for k, v in filters.items())]
    require(selected, f"{file.name} 无匹配记录")
    sid = len(audit["sources"]) + 1
    audit["sources"].append(dict(source=sid, file=str(file), sha256=digest(raw), sheet=sheet,
                                 header=header, columns=names, selected=selected, records=len(rows)))
    return sid, [(i, rows[i]) for i in selected]


def prepare(cfg, base, audit):
    sid, rows = table(cfg, base, audit)
    kind = cfg.get("kind", "bar")
    require(kind in ("bar", "line", "scatter", "heatmap", "pie"), f"不支持的 kind={kind}")
    xcol, group = cfg["x"], cfg.get("group")
    cat = cfg.get("categorical", kind in ("bar", "heatmap", "pie"))
    require(cat or kind in ("line", "scatter"), "柱、扇区和热图使用分类 x")
    require(not (group and cfg.get("series")), "长表 group 与宽表 series 二选一")
    require(not (kind in ("heatmap", "pie") and (group or "series" in cfg)), "热图或扇区每面板一组")
    cols = list(rows[0][1])

    def read(row, name):
        i, d = row
        require(name in d, f"找不到列 {name!r}，可用 {cols}")
        require(d[name] != "", f"第 {i} 行 {name} 为空，先核查缺失原因")
        return d[name]

    groups = list(dict.fromkeys(read(r, group) for r in rows)) if group else [None]
    specs = cfg.get("series", [{}])
    require(specs, "series 不能为空")
    series = []
    for g in groups:
        for item in specs:
            p = {**cfg, **item}
            ycol = p["y"]
            name = g if group else str(p.get("name", ycol))
            err = p.get("error")
            errors = [err, err] if isinstance(err, str) else err
            if err:
                require(kind in ("bar", "line", "scatter") and len(errors) == 2 and p.get("error_type"),
                        "error 是非负误差长度列或 [下侧长度列,上侧长度列]，须注明 error_type")
            marks = []
            for r in rows:
                if group and read(r, group) != g:
                    continue
                i = r[0]
                def val(col):
                    return number(read(r, col), f"第 {i} 行 {col}")
                x = read(r, xcol) if cat else val(xcol)
                y = read(r, ycol) if kind == "heatmap" else val(ycol)
                value = val(p["value"]) if kind == "heatmap" else y
                m = dict(source=sid, row=i, series=name, group_field=group, x_field=xcol, x=x,
                         y_field=ycol, y=y, value_field=p.get("value") if kind == "heatmap" else ycol, value=value)
                if err:
                    lo, hi = [val(k) for k in errors]
                    require(lo >= 0 and hi >= 0, f"第 {i} 行误差长度不能为负")
                    m.update(error_minus_field=errors[0], error_plus_field=errors[1], minus=lo, plus=hi,
                             low=y-lo, high=y+hi, error_type=p["error_type"])
                for key in ("n", "label"):
                    if p.get(key):
                        col = p[key]
                        require(col in r[1], f"缺少列 {col}")
                        m[key+"_field"] = col
                        m[key] = read(r, col) if key == "n" else r[1][col]
                        if key == "n":
                            n = val(col)
                            require(n > 0 and n.is_integer(), f"第 {i} 行样本量应是正整数")
                marks.append(m)
            require(kind not in ("bar", "pie") or len({m["x"] for m in marks}) == len(marks),
                    f"{name} 的分类重复，请核查分组或按已给统计表重排")
            series.append((name, p, marks))
    require(len({s[0] for s in series}) == len(series), "图例名重复，请核对 series.name")
    return kind, cat, series


def choose_font(config, chars, base, audit):
    from matplotlib import font_manager as fm
    from matplotlib.ft2font import FT2Font
    if config.get("font_file"):
        path = str((base / config["font_file"]).resolve())
        fm.fontManager.addfont(path)
        requested = fm.FontProperties(fname=path).get_name()
    else:
        requested = config.get("font")
    choices = [requested] if requested else ["DejaVu Sans", "Noto Sans CJK SC", "Source Han Sans SC",
                                              "Microsoft YaHei", "SimHei", "WenQuanYi Zen Hei", "Arial Unicode MS"]
    chars = set("".join(chars) + "0123456789-.,") - set("\n\t ")
    seen = set()
    for family in choices + ([] if requested else [f.name for f in fm.fontManager.ttflist]):
        if family in seen:
            continue
        seen.add(family)
        try:
            path = fm.findfont(fm.FontProperties(family=[family]), fallback_to_default=False)
            ft = FT2Font(path)
            missing = [c for c in chars if not ft.get_char_index(ord(c))]
        except (ValueError, RuntimeError, OSError):
            continue
        if not missing:
            audit["font"] = dict(family=family, file=path, sha256=digest(Path(path).read_bytes()))
            return family
    raise ValueError("无覆盖全部标签的字体，请指定已安装的 font 或提供可用 font_file")


def decorate(m, fmt, show):
    return "\n".join(s for s in (format(m["value"], fmt) if show else "", m.get("label"),
                                  "n="+m["n"] if m.get("n") else "") if s)


def axis_title(p, key, fallback):
    label, unit = p.get(key+"label", fallback), p.get(key+"unit", "")
    return label + (f" ({unit})" if unit else "")


def render_panel(ax, p, data, pid, audit, mapping):
    from matplotlib import colors
    from matplotlib.colors import to_hex
    import numpy as np
    kind, cat, series = data
    marks = [m for _, _, group in series for m in group]
    palette = p.get("palette", PALETTE)
    require(palette, "palette 不能为空")
    xvals = list(dict.fromkeys(m["x"] for m in marks))
    if p.get("order") is not None:
        require(cat and Counter(xvals) == Counter(p["order"]), "order 必须逐一对应所有分类字符串")
        xvals = p["order"]
    xindex = {x: i for i, x in enumerate(xvals)}
    ax.set_gid(pid)
    ax.set_title(p.get("title", ""), loc="left", pad=10)
    fmt = p.get("format", ".4g")
    for j, (name, style, group) in enumerate(series):
        for k, m in enumerate(group):
            m.update(panel=pid, kind=kind, id=f"{pid}-s{j+1}-r{m['row']}", ordinal=k+1,
                     xunit=p.get("xunit", ""), yunit=p.get("yunit", ""), valueunit=p.get("valueunit", ""))
            mapping.append(m)
    if kind == "heatmap":
        yvals = list(dict.fromkeys(m["y"] for m in marks))
        require(len({(m["x"], m["y"]) for m in marks}) == len(marks), "热图同一格有多个值")
        values = [m["value"] for m in marks]
        low, high = p.get("vmin", min(values)), p.get("vmax", max(values))
        require(low < high and low <= min(values) and max(values) <= high, "请提供覆盖所有值的非退化 vmin/vmax")
        from matplotlib.cm import ScalarMappable
        from matplotlib.patches import Rectangle
        scale = ScalarMappable(norm=colors.Normalize(low, high), cmap=p.get("cmap", "viridis"))
        if len(marks) < len(xvals)*len(yvals):
            audit["warnings"].append(pid+" 热图空白为无记录，未补零")
        for m in marks:
            i, j = xindex[m["x"]], yvals.index(m["y"])
            rgba = scale.to_rgba(m["value"])
            m.update(color=to_hex(rgba), plot_x=i, plot_y=j, vmin=low, vmax=high)
            ax.add_patch(Rectangle((i-.5, j-.5), 1, 1, facecolor=rgba, edgecolor="none", gid=m["id"]))
            label = decorate(m, fmt, p.get("show_values", True))
            if label:
                ink = "black" if np.dot(rgba[:3], [.299, .587, .114]) > .55 else "white"
                ax.text(i, j, label, ha="center", va="center", color=ink, gid=m["id"]+"-label")
        ax.set_xlim(-.5, len(xvals)-.5)
        ax.set_ylim(len(yvals)-.5, -.5)
        ax.set_yticks(range(len(yvals)), yvals)
        bar = ax.figure.colorbar(scale, ax=ax, label=axis_title(p, "value", p["value"]))
        if bar.solids is not None:
            bar.solids.set_rasterized(False)
    elif kind == "pie":
        require(all(m["y"] >= 0 for m in marks) and sum(m["y"] for m in marks) > 0, "扇区要求非负且总和大于零")
        require(len(palette) >= len(marks), "请扩充 palette，每个扇区单独用色")
        total = sum(m["y"] for m in marks)
        weights = {m["x"]: m for m in marks}
        marks = [weights[x] for x in xvals]
        labels = [m["x"] + "\n" + format(m["y"]/total, ".1%") + " " +
                  decorate(m, fmt, p.get("show_values", False)) for m in marks]
        wedges, _ = ax.pie([m["y"]/total for m in marks], labels=labels, colors=palette, startangle=90)
        for w, m in zip(wedges, marks):
            w.set_gid(m["id"])
            angle = w.theta2-w.theta1
            require(abs(angle-360*m["y"]/total) < .001, f"{m['id']} 扇区角度误差")
            m.update(angle_deg=float(angle), color=to_hex(w.get_facecolor()))
        ax.set_xlabel(axis_title(p, "y", p["y"]))
        return
    else:
        for a in ("x", "y"):
            scale = p.get(a+"scale", "linear")
            require(scale in ("linear", "log"), "仅支持 linear 或 log")
            if scale == "log":
                require(kind != "bar" and not (a == "x" and cat), "柱形图及分类轴不使用 log")
                require(all((m.get("low", m["y"]) if a == "y" else m["x"]) > 0 for m in marks),
                        f"{a} 对数坐标包含非正值或误差下限")
            getattr(ax, "set_"+a+"scale")(scale)
            if scale == "log":
                from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter
                axis = getattr(ax, a+"axis")
                axis.set_major_locator(LogLocator(base=10, subs=(1,2,5)))
                axis.set_major_formatter(FuncFormatter(lambda v, _: format(v,".6g")))
                axis.set_minor_formatter(NullFormatter())
        handles = []
        seen_colors = set()
        for j, (name, style, group) in enumerate(series):
            color = style.get("color", palette[j % len(palette)])
            require(to_hex(color) not in seen_colors, "系列颜色重复，请提供唯一的 color 或扩充 palette")
            seen_colors.add(to_hex(color))
            width = .78 / len(series)
            dx = width * (j - (len(series)-1)/2) if kind == "bar" else 0
            x = [(xindex[m["x"]] if cat else m["x"])+dx for m in group]
            y = [m["y"] for m in group]
            marker = style.get("marker", ["o", "s", "^", "D", "v", "P", "X", "h"][j % 8])
            sid = f"{pid}-s{j+1}"
            if kind == "bar":
                plots = ax.bar(x, y, width*.91, color=color, label=name)
                handles.append(plots)
            else:
                from matplotlib.lines import Line2D
                ls = style.get("linestyle", "-") if kind == "line" else "none"
                if kind == "line":
                    ax.plot(x, y, color=color, ls=ls, lw=p.get("line_width", 1.5), gid=sid+"-line")
                    if x != sorted(x):
                        audit["warnings"].append(sid+" 按原始记录顺序连线，x 未递增，请核对")
                handles.append(Line2D([], [], color=color, marker=marker, ls=ls, label=name))
                plots = [ax.plot([xx], [yy], color=color, marker=marker, ls="none",
                                 ms=p.get("marker_size", 5), zorder=3)[0] for xx, yy in zip(x, y)]
            if "minus" in group[0]:
                e = ax.errorbar(x, y, yerr=[[m[k] for m in group] for k in ("minus", "plus")],
                                color="#253244" if kind == "bar" else color, fmt="none",
                                elinewidth=1, capsize=3, zorder=4)
                e.lines[2][0].set_gid(sid+"-errors")
            for artist, m, xx in zip(plots, group, x):
                artist.set_gid(m["id"])
                m.update(color=to_hex(color), plot_x=xx, plot_y=m["y"])
                if "minus" in m:
                    m["error_id"] = sid+"-errors"
                label = decorate(m, fmt, p.get("show_values", False))
                if label:
                    negative = kind == "bar" and m["y"] < 0
                    ax.annotate(label, (xx, m.get("low" if negative else "high", m["y"])),
                                (0, -5 if negative else 5), textcoords="offset points",
                                ha="center", va="top" if negative else "bottom", gid=m["id"]+"-label")
        if p.get("legend", len(handles) > 1):
            legend = ax.legend(handles=handles, labels=[s[0] for s in series], frameon=False,
                               loc=p.get("legend_loc", "upper left"), bbox_to_anchor=p.get("legend_anchor", (1.01, 1)))
            legend.set_gid(pid+"-legend")
            require([t.get_text() for t in legend.get_texts()] == [s[0] for s in series], "图例不一致")
        ax.margins(y=.22 if any(decorate(m, fmt, p.get("show_values")) for m in marks) else .09)
        ax.set_axisbelow(True)
        ax.grid(axis="y", color="#DDE3EA", lw=.6)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for a in ("x", "y"):
            if a+"lim" in p:
                lo, hi = p[a+"lim"]
                require(lo < hi and not (a == "x" and cat), "范围须递增，分类轴由 order 控制")
                bounds = ([v for m in marks for v in (m.get("low", m["y"]), m.get("high", m["y"]))] +
                          ([0] if kind == "bar" else [])) if a == "y" else [m["x"] for m in marks]
                require(lo <= min(bounds) and max(bounds) <= hi, f"{a}lim 截断数据、误差或零基线")
                getattr(ax, "set_"+a+"lim")(lo, hi)
    if cat:
        rot = p.get("rotation", 30 if max(map(len, xvals)) * len(xvals) > 38 else 0)
        ax.set_xticks(range(len(xvals)), xvals, rotation=rot, ha="right" if rot else "center")
    ax.set_xlabel(axis_title(p, "x", p["x"]))
    ycols = list(dict.fromkeys(m["y_field"] for m in marks))
    require(len(ycols) == 1 or "ylabel" in p, "多 y 字段请指定共同 ylabel 并确认单位")
    ax.set_ylabel(axis_title(p, "y", ycols[0]))


def check_layout(fig, audit):
    from matplotlib.text import Text
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    labels, hidden = [], set()
    for ax in fig.axes:
        for axis in (ax.xaxis, ax.yaxis):
            lo,hi = sorted(axis.get_view_interval())
            for tick in axis.get_major_ticks() + axis.get_minor_ticks():
                if not ax.axison or not axis.get_visible() or not lo <= tick.get_loc() <= hi:
                    hidden.update((tick.label1, tick.label2))
    for t in fig.findobj(Text):
        if t in hidden or not t.get_visible() or not t.get_text().strip():
            continue
        box = t.get_window_extent(renderer)
        if box.width > 0 and box.height > 0:
            labels.append((t.get_text(), box))
    for i, (name, b) in enumerate(labels):
        require(b.x0 >= -1 and b.y0 >= -1 and b.x1 <= fig.bbox.width+1 and b.y1 <= fig.bbox.height+1,
                f"标注 {name!r} 越界，请加大 size_mm、旋转或换行")
        for other, c in labels[:i]:
            if min(b.x1,c.x1)-max(b.x0,c.x0) > 2 and min(b.y1,c.y1)-max(b.y0,c.y0) > 2:
                audit["warnings"].append(f"文字框可能重叠 {name!r} / {other!r}")
                if len(audit["warnings"]) > 25:
                    return


def svg_check(svg, axes, mapping):
    import numpy as np
    def fill(element):
        style = element.get("style", "").lower()
        color = re.search(r"(?:^|;)\s*fill\s*:\s*([^;]+)", style)
        return color[1].strip() if color else element.get("fill","#000000")
    root = ET.fromstring(svg)
    require(not any(r"\mathdefault" in "".join(e.itertext()) for e in root.findall(".//{*}text")),
            "刻度包含未渲染的数学标记，请检查对应坐标轴")
    lookup = {e.get("id"): e for e in root.iter() if e.get("id")}
    paths = {}
    for m in mapping:
        gid = m["id"]
        node = lookup[gid]
        if m["kind"] == "pie":
            require(fill(node.find(".//{*}path")) == m["color"], f"{gid} 扇区颜色不符")
            continue
        ax = axes[m["panel"]]
        def point(x, y):
            a, b = ax.transData.transform((x, y))
            return np.array([a, ax.figure.bbox.height-b]) * 72 / ax.figure.dpi
        def xy(path):
            return np.array([float(s) for s in re.findall(NUM, path.get("d"))]).reshape(-1, 2)
        x, y = m["plot_x"], m["plot_y"]
        if m["kind"] in ("bar", "heatmap"):
            path = node.find(".//{*}path")
            coords = xy(path)
            require(m["color"] == fill(path), f"{gid} 填充色不符")
            if m["kind"] == "bar":
                require(abs(coords[0,1] - point(x, 0)[1]) < .01, f"{gid} 基线不符")
                actual = np.array([coords[:2,0].mean(), coords[2,1]])
            else:
                actual = coords[:4].mean(axis=0)
        else:
            use = node.find(".//{*}use")
            actual = np.array([float(use.get(k)) for k in ("x","y")])
            require(m["color"] == fill(use) or m["color"] in use.get("style","").lower(), f"{gid} 标记色不符")
        delta = float(np.max(np.abs(actual - point(x, y))))
        if m.get("error_id"):
            eid = m["error_id"]
            if eid not in paths:
                paths[eid] = lookup[eid].findall(".//{*}path")
            ends = xy(paths[eid][m["ordinal"]-1])
            delta = max(delta, float(np.max(np.abs(ends - [point(x, m["low"]), point(x, m["high"])]))))
        require(delta < .01, f"{gid} 导出的几何位置不符，偏差 {delta:.4g} pt")
        m.update(svg_x_pt=float(actual[0]), svg_y_pt=float(actual[1]), max_delta_pt=delta)


def plot(cfg, base, out, audit):
    import matplotlib as mpl
    mpl.use("Agg")
    import matplotlib.pyplot as plt
    import warnings
    audit["versions"]["matplotlib"] = mpl.__version__
    panels = [{**cfg, **p} for p in cfg.get("panels", [{}])]
    prepared = [prepare(p, base, audit) for p in panels]
    chars = [cfg.get("suptitle", ""), cfg.get("note", "")]
    for p, (_, _, series) in zip(panels, prepared):
        chars.extend(str(p.get(k, "")) for k in ("title", "x", "y", "value", "xlabel", "ylabel", "valuelabel",
                                                 "xunit", "yunit", "valueunit"))
        chars.extend(str(m.get(k, "")) for _, _, group in series for m in group for k in ("x","y","series","label","n"))
    family = choose_font(cfg, chars, base, audit)
    mpl.rcParams.update({"font.family": [family], "font.size": cfg.get("font_size", 10), "axes.unicode_minus": False,
                         "text.parse_math": False, "svg.fonttype": "none", "pdf.fonttype": 42, "svg.hashsalt": "data-chart",
                         "axes.linewidth": .8, "axes.edgecolor": "#344050", "text.color": "#192633", "path.simplify": False})
    cols = cfg.get("cols", min(2, len(panels)))
    require(1 <= cols <= len(panels), "请检查 panels 与 cols")
    rows = math.ceil(len(panels)/cols)
    w, h = cfg.get("size_mm", [160*cols, 105*rows])
    require(w > 0 and h > 0 and w*h*(audit["dpi"]/25.4)**2 < 100000000, "请检查尺寸，单幅 PNG 限 1 亿像素")
    audit["size_mm"] = [w,h]
    fig, axs = plt.subplots(rows, cols, figsize=(w/25.4, h/25.4), layout="constrained", squeeze=False)
    mapping, axes = [], {}
    for i, (p, data, ax) in enumerate(zip(panels, prepared, axs.flat), 1):
        pid = "panel-"+str(i)
        axes[pid] = ax
        render_panel(ax, p, data, pid, audit, mapping)
    for ax in list(axs.flat)[len(panels):]:
        fig.delaxes(ax)
    if cfg.get("suptitle"):
        fig.suptitle(cfg["suptitle"])
    if cfg.get("note"):
        fig.supxlabel(cfg["note"], fontsize=cfg.get("font_size",10)*.9)
    elif any(m.get("error_type") or m.get("label") for m in mapping):
        audit["warnings"].append("请在图注或 note 中解释误差线或标记，核对来源")
    with warnings.catch_warnings(record=True) as reports:
        warnings.simplefilter("always", UserWarning)
        check_layout(fig, audit)
        fig.set_layout_engine("none")
        audit["panels"] = {
            pid: dict(title=ax.get_title(loc="left"), xlabel=ax.get_xlabel(), ylabel=ax.get_ylabel(),
                      xlim=list(map(float, ax.get_xlim())), ylim=list(map(float, ax.get_ylim())),
                      xscale=ax.get_xscale(), yscale=ax.get_yscale(),
                      legend=[t.get_text() for t in ax.legend_.get_texts()] if ax.legend_ else [])
            for pid, ax in axes.items()}
        for ext in (".svg", ".pdf", ".png"):
            fig.savefig(out(ext), dpi=audit["dpi"], transparent=cfg.get("transparent", False))
        for msg in dict.fromkeys(str(r.message) for r in reports if issubclass(r.category, UserWarning)):
            require("Glyph " not in msg and "constrained_layout not applied" not in msg, msg)
            audit["warnings"].append(msg)
    svg = out(".svg").read_bytes()
    svg_check(svg, axes, mapping)
    for pid in axes:
        g = f'<g id="{pid}"'.encode()
        svg = svg.replace(g, g + f' xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" inkscape:groupmode="layer" inkscape:label="{pid}"'.encode(), 1)
    out(".svg").write_bytes(svg)
    plt.close(fig)
    audit.update(renderer="Matplotlib", mapped_marks=len(mapping),
                 max_delta_pt=max((m["max_delta_pt"] for m in mapping if "max_delta_pt" in m), default=None))
    with out(".map.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for m in mapping for k in m)))
        writer.writeheader()
        writer.writerows(mapping)


TAG = re.compile(rb"""<(?:[^"'<>]|"[^"]*"|'[^']*')+>""")
ATTR = re.compile(rb"""([^\s=/>]+)\s*=\s*(["'])(.*?)\2""", re.S)


def nodes(raw):
    """Locate tags in the original UTF-8 byte stream. Never reserialize the source document."""
    text = raw.decode("utf-8-sig")
    require(not re.search(r"<!ENTITY|<\?xml-stylesheet|@import\b", text, re.I), "不接受实体声明或外部样式表")
    parser = expat.ParserCreate()
    stack, found = [], []
    parser.ExternalEntityRefHandler = lambda *args: 0
    def enter(name, attrs):
        tag = name.split(":")[-1]
        require(tag.lower() not in ("script","foreignobject","iframe","object","embed"), f"请先核查元素 {tag}")
        for k,v in attrs.items():
            require(not k.lower().startswith("on") and k.lower() != "xml:base", f"不接受属性 {k}")
            if k.split(":")[-1].lower() in ("href", "src"):
                require(v.strip().lower().startswith(("#","data:image/png;base64,","data:image/jpeg;base64,")),
                        "源文件含外链，请先在工作副本嵌入经核实的本地素材")
        start = parser.CurrentByteIndex
        header = TAG.match(raw, start)
        require(header, "无法定位标签")
        node = dict(index=len(found), tag=tag, attrs=attrs, start=start, head_end=header.end(),
                    self_close=header.group().endswith(b"/>"), text="", leaf=True)
        if stack:
            stack[-1]["leaf"] = False
        stack.append(node)
        found.append(node)
    def leave(name):
        node = stack.pop()
        node["close"] = parser.CurrentByteIndex
    def chars(value):
        if stack and stack[-1]["tag"] in ("text","tspan","title","desc","style"):
            stack[-1]["text"] += value
    parser.StartElementHandler, parser.EndElementHandler, parser.CharacterDataHandler = enter, leave, chars
    parser.Parse(raw, True)
    require(found and found[0]["tag"] == "svg", "输入不是 SVG")
    ids = [n["attrs"]["id"] for n in found if n["attrs"].get("id")]
    require(len(set(ids)) == len(ids), "存在重复 SVG id，请先核查")
    for n in found:
        values = list(n["attrs"].values()) + ([n["text"]] if n["tag"] == "style" else [])
        for v in values:
            require(not re.search(r"""url\s*\(\s*['"]?(?![#\s'"])""", v, re.I), "不支持外链 URL")
    return found


def edit_svg(raw, edits, audit):
    original = nodes(raw)
    patches, changes = [], []
    for edit in edits:
        selector = [k for k in ("id","index","match") if k in edit]
        require(len(selector) == 1, "一次修改只能用 id、index 或 match 中的一项定位")
        key = selector[0]
        hits = [n for n in original if {"id":n["attrs"].get("id"),"index":n["index"],
                                        "match":n["text"] if n["leaf"] else None}[key] == edit[key]]
        require(len(hits) == 1, f"定位 {key}={edit[key]!r} 命中 {len(hits)} 项，请用 --inspect")
        n = hits[0]
        attrs = n["attrs"]
        target = edit.get("bind",{}).get("target", "")
        if target in ("bar_x","bar_y"):
            require(n["tag"] == "rect", "柱高/柱宽绑定仅适用于原图 rect")
        if target in ("cx","cy"):
            require(n["tag"] in ("circle","ellipse"), "中心绑定仅适用于 circle 或 ellipse")
        before = {}
        for k, expected in edit.get("expect", {}).items():
            actual = n["text"] if k == "text" else attrs.get(k)
            require(actual == expected, f"源版本不符，{key}={edit[key]} 的 {k} 实为 {actual!r}")
        a, b, c = n["start"], n["head_end"], n["close"]
        updates = dict(edit.get("set", {}))
        if "style" in edit:
            require("style" not in updates, "style 修改重复")
            style = attrs.get("style","")
            for prop, val in edit["style"].items():
                require(re.fullmatch(r"[\w-]+", prop) and ";" not in str(val), "请逐项设置 style 属性")
                pattern = re.compile(r"((?:^|;)\s*"+re.escape(prop)+r"\s*:\s*)[^;]*", re.I)
                if pattern.search(style):
                    style = pattern.sub(lambda match: match[1]+str(val), style)
                else:
                    style += (";" if style and not style.rstrip().endswith(";") else "") + prop+":"+str(val)
            updates["style"] = style
        require(updates or "text" in edit or "append" in edit, "缺少修改内容")
        loc = {m[1].decode(): m.span(3) for m in ATTR.finditer(raw, a, b)}
        extra = []
        for k, v in updates.items():
            require(k != "id" and re.fullmatch(r"[A-Za-z_][\w:.-]*", k), f"不能改此属性 {k}")
            if k != "style" and re.search(r"(?:^|;)\s*"+re.escape(k)+r"\s*:", attrs.get("style","")):
                raise ValueError(f"{k} 被内联样式覆盖，请用 style 字典修改")
            before[k] = attrs.get(k)
            encoded = escape(str(v), {'"':"&quot;", "'":"&apos;"}).encode()
            if k in loc:
                patches.append((*loc[k], encoded))
            else:
                require(k not in attrs, f"无法定位属性 {k}")
                extra.append(b" "+k.encode()+b'="'+encoded+b'"')
        if extra:
            pos = b - (2 if n["self_close"] else 1)
            patches.append((pos, pos, b"".join(extra)))
        if "text" in edit:
            require(n["tag"] in ("text","tspan","desc","title") and n["leaf"] and not n["self_close"] and b"<" not in raw[b:c],
                    "text 仅替换无子元素的纯文本，请逐一定位 tspan")
            before["text"] = n["text"]
            patches.append((b, c, escape(str(edit["text"])).encode()))
        if "append" in edit:
            require(n["tag"] in ("svg","g","defs") and not n["self_close"], "append 只支持有闭标签的 svg、g 或 defs")
            patches.append((c, c, edit["append"].encode()))
        changes.append(dict(index=n["index"], id=attrs.get("id"), tag=n["tag"], before=before, request=edit))
    cursor, pieces, kept = 0, [], 0
    for start, end, repl in sorted(patches, key=lambda x: x[0]):
        require(start >= cursor, "修改区间重叠，请合并同一元素的修改")
        pieces.extend((raw[cursor:start], repl))
        kept += start-cursor
        cursor = end
    patched = b"".join(pieces+[raw[cursor:]])
    checked = nodes(patched)
    require(not edits or raw != patched, "修改没有产生任何变化")
    audit.update(changes=changes, original_bytes=len(raw), unchanged_bytes=kept+len(raw)-cursor,
                 original_nodes=len(original), final_nodes=len(checked), patches=len(patches))
    return patched


def resolve_edits(cfg, base, audit):
    """Bind an existing text or rectangle to a source cell, in local SVG user units."""
    edits = cfg.get("edits", [])
    if not any("bind" in e for e in edits):
        return edits
    sid, records = table(cfg, base, audit)
    data = dict(records)
    resolved = []
    for item in edits:
        if "bind" not in item:
            resolved.append(item)
            continue
        ref = item["bind"]
        row, col = ref["row"], ref["column"]
        require(row in data and data[row].get(col), f"绑定源单元格缺失，第 {row} 行 {col}")
        value = data[row][col]
        target = ref.get("target", "text")
        edit = dict(item, resolved=dict(source=sid, row=row, column=col, raw=value))
        if target == "text":
            require("text" not in item, "text 与绑定重复")
            shown = format(number(value,col), ref["format"]) if "format" in ref else value
            edit["text"] = ref.get("prefix","")+shown+ref.get("suffix","")
        else:
            require(target in ("bar_y","bar_x","cx","cy","x","y"), "bind.target 仅支持 text、bar_y、bar_x、cx、cy、x、y")
            d0,d1 = map(float, ref["domain"])
            s0,s1 = map(float, ref["range"])
            require(d0 != d1 and s0 != s1 and all(map(math.isfinite,[d0,d1,s0,s1])), "标定范围退化")
            def transform(x):
                f = (x-d0)/(d1-d0)
                require(0 <= f <= 1, f"第 {row} 行 {col} 或基线超出原坐标轴")
                return s0+f*(s1-s0)
            pos = transform(number(value,col))
            if target.startswith("bar_"):
                zero = transform(number(ref.get("baseline",0), "baseline"))
                attrs = {target[-1]:min(pos,zero), "height" if target == "bar_y" else "width":abs(pos-zero)}
            else:
                attrs = {target:pos}
            current = edit.get("set", {})
            require(not set(attrs).intersection(current), "绑定与手工属性修改冲突")
            edit["set"] = {**current, **{k:format(v, ".12g") for k,v in attrs.items()}}
        resolved.append(edit)
    return resolved


def export_svg(cfg, base, out, audit):
    source = (base/cfg["svg"]).resolve()
    raw = source.read_bytes()
    audit["sources"].append(dict(source=1,file=str(source),sha256=digest(raw)))
    require(cfg.get("sha256", digest(raw)) == digest(raw), "SVG 与指定来源哈希不符")
    patched = edit_svg(raw, resolve_edits(cfg, base, audit), audit)
    out(".svg").write_bytes(patched)
    dpi = audit["dpi"]
    failures = []
    for engine in ([cfg["renderer"]] if cfg.get("renderer") else ["inkscape","cairosvg","fitz"]):
        try:
            if engine == "inkscape":
                program = shutil.which("inkscape")
                if not program:
                    continue
                for ext in (".pdf",".png"):
                    proc = subprocess.run([program, str(out(".svg")), "--export-area-page", "--export-dpi="+str(dpi),
                                           "--export-filename="+str(out(ext))], timeout=90, capture_output=True)
                    require(proc.returncode == 0, proc.stderr.decode(errors="replace")[-500:])
                    if proc.stderr:
                        audit["warnings"].append(proc.stderr.decode(errors="replace")[-500:])
            elif engine == "cairosvg":
                import cairosvg
                audit["versions"]["cairosvg"] = cairosvg.__version__
                cairosvg.svg2pdf(bytestring=patched, write_to=str(out(".pdf")), dpi=96)
                cairosvg.svg2png(bytestring=patched, write_to=str(out(".png")), dpi=96, scale=dpi/96)
                from PIL import Image
                with Image.open(out(".png")) as im:
                    im.load()
                    im.save(out(".png"), dpi=(dpi,dpi))
            elif engine == "fitz":
                import fitz
                with fitz.open(stream=patched, filetype="svg") as doc:
                    out(".pdf").write_bytes(doc.convert_to_pdf())
                    doc[0].get_pixmap(dpi=dpi,alpha=True).save(str(out(".png")))
                audit["warnings"].append("使用 PyMuPDF 兼容渲染，请重点核查 CSS、尺寸与字体")
            else:
                raise ValueError("renderer 仅支持 inkscape、cairosvg、fitz")
            require(all(out(k).is_file() and out(k).stat().st_size for k in (".pdf",".png")), "未导出 PDF 或 PNG")
            audit.update(renderer=engine, renderer_failures=failures)
            return
        except Exception as exc:
            failures.append(f"{engine}: {exc}")
    raise RuntimeError("渲染不可用 " + " / ".join(failures))


def check_files(out, audit):
    from PIL import Image
    root = ET.parse(out(".svg")).getroot()
    audit["svg"] = dict(text=len(root.findall(".//{*}text")), groups=len(root.findall(".//{*}g")),
                        images=len(root.findall(".//{*}image")), width=root.get("width"), height=root.get("height"),
                        viewBox=root.get("viewBox"))
    if not audit["svg"]["text"]:
        audit["warnings"].append("SVG 中无可编辑 text，请核查是否已转曲")
    with Image.open(out(".png")) as im:
        im.load()
        require(im.format == "PNG", "PNG 解码失败")
        pixels = list(im.size)
        audit["png"] = dict(pixels=pixels, mode=im.mode, dpi=im.info.get("dpi"),
                            icc=bool(im.info.get("icc_profile")), has_alpha="A" in im.getbands())
        if not im.info.get("dpi") or any(abs(v-audit["dpi"]) > 1 for v in im.info["dpi"]):
            audit["warnings"].append("PNG 分辨率元数据缺失或与目标不符")
    require(out(".pdf").read_bytes().startswith(b"%PDF-"), "PDF 文件头错误")
    try:
        import fitz
    except ImportError:
        audit["warnings"].append("未装 PyMuPDF，PDF 仅检查文件头，请另行打开复核")
        return
    with fitz.open(str(out(".pdf"))) as pdf:
        require(len(pdf)==1, "应导出一页 PDF")
        page = pdf[0]
        pt = [page.rect.width, page.rect.height]
        fonts = [dict(name=item[3], type=item[2], embedded=bool(item[0] and pdf.extract_font(item[0])[3]))
                 for item in page.get_fonts()]
        page.get_pixmap(matrix=fitz.Matrix(.3,.3))
        audit["pdf"] = dict(size_mm=[v*25.4/72 for v in pt], fonts=fonts, rendered=True)
        if (audit["svg"]["text"] and not fonts) or not all(f["embedded"] for f in fonts):
            audit["warnings"].append("未确认所有 PDF 字体嵌入")
        if any(abs(v*audit["dpi"]/72-px)>2 for v,px in zip(pt,pixels)):
            audit["warnings"].append("PDF 和 PNG 物理尺寸不一致")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path, nargs="?", help="JSON 配置，路径相对配置文件")
    parser.add_argument("prefix", type=Path, nargs="?", default=Path("/app/work/figure"), help="输出前缀，不带扩展名")
    parser.add_argument("--inspect", type=Path, help="列出 SVG 可定位元素，不改源文件")
    parser.add_argument("--labels", action="store_true", help="检查时只列出文字")
    args = parser.parse_args()
    if args.inspect:
        for n in nodes(args.inspect.read_bytes()):
            if args.labels and n["tag"] not in ("text","tspan","title","desc"):
                continue
            print(json.dumps({k:n[k] for k in ("index","tag","attrs","text")}, ensure_ascii=False))
        return
    if not args.spec:
        parser.error("请提供 JSON 配置或 --inspect source.svg")
    cfg = json.loads(args.spec.read_text(encoding="utf-8-sig"))
    base = args.spec.resolve().parent
    prefix = args.prefix.resolve()
    prefix.parent.mkdir(parents=True, exist_ok=True)
    audit = dict(versions=dict(chart=VERSION, python=platform.python_version()), sources=[], warnings=[],
                 dpi=cfg.get("dpi",300), spec=str(args.spec.resolve()), case_id=cfg.get("case_id"),
                 provenance=cfg.get("provenance", []), manual_checks=cfg.get("manual_checks", []))
    require(isinstance(audit["dpi"], int) and audit["dpi"] > 0, "dpi 应为正整数")
    ext = [".svg",".png",".pdf",".spec.json",".audit.json"] + ([] if "svg" in cfg else [".map.csv"])
    dest = lambda k: prefix.parent/(prefix.name+k)
    protect = {args.spec.resolve(), Path(__file__).resolve()}
    for item in [cfg]+cfg.get("panels", []):
        for k in ("data","svg","font_file"):
            if item.get(k):
                path = (base/item[k]).resolve()
                protect.add(path)
                item[k] = str(path)
    require(not any(dest(k).resolve() in protect or dest(k).is_symlink() for k in ext), "输出与输入冲突，请换前缀")
    with tempfile.TemporaryDirectory(dir=prefix.parent) as work:
        out = lambda k: Path(work)/("draft"+k)
        write_json(out(".spec.json"), cfg)
        if "svg" in cfg:
            export_svg(cfg,base,out,audit)
        else:
            plot(cfg,base,out,audit)
        check_files(out,audit)
        audit["files"] = {dest(k).name:digest(out(k).read_bytes()) for k in ext if k != ".audit.json"}
        audit["status"] = "needs_review" if audit["warnings"] else "rendered"
        write_json(out(".audit.json"), audit)
        for k in ext:
            os.replace(out(k), dest(k))
    print(dump(dict(prefix=str(prefix), status=audit["status"], warnings=audit["warnings"], files=list(audit["files"]))))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        sys.exit(f"chart.py {type(error).__name__} {error}")
