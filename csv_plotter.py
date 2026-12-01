#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
CSV 自由绘图台  (csv_plotter.py)
=================================

一个「打开任意 CSV → 按表头选 X/Y → 逐条线改名换色 → 想画哪条点哪条」的桌面小工具。
纯 Python + matplotlib + tkinter，不联网、不装服务，一个文件就是全部。

用法
----
    python3 csv_plotter.py                      # 打开空窗口，再点「打开 CSV…」
    python3 csv_plotter.py data.csv             # 直接载入
    python3 csv_plotter.py --selftest data.csv --out /tmp/plot.png     # 无窗口自检
    python3 csv_plotter.py --ui-selftest data.csv --out /tmp/ui.png    # 建界面但不进事件循环

代码结构（按下面的分隔线找）
---------------------------
    1. 常量与通用小工具
    2. 读取层：任意 CSV → DataFrame（编码/分隔符/前言行自动探测）
    3. 取值层：某一列到底是数字 / 日期 / 文字
    4. 绘图层：build_figure()  —— 纯 matplotlib，不依赖 tkinter，可单独测
    5. 状态与配置文件
    6. 界面层：App（tkinter）
    7. 自检与入口
"""

from __future__ import annotations

import io
import json
import math
import os
import re
import sys
import warnings
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
import matplotlib
import matplotlib.dates as mdates
from matplotlib import font_manager
from matplotlib.colors import is_color_like
from matplotlib.figure import Figure

try:  # tkinter 在有些精简发行版里要单独装 python3-tk
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    from tkinter import font as tkfont

    _HAS_TK = True
except Exception:  # pragma: no cover
    _HAS_TK = False

try:
    from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
except Exception:  # pragma: no cover
    FigureCanvasTkAgg = None
    NavigationToolbar2Tk = None


# ======================================================================
# 1. 常量与通用小工具
# ======================================================================

APP_TITLE = "CSV 自由绘图台"
APP_VERSION = "1.0.0"

# 默认配色（够区分 10 条线；每条线都能在界面里改成任意颜色）
PALETTE = [
    "#2E6FD9", "#E8590C", "#2F9E44", "#C2255C", "#7048E8",
    "#F08C00", "#0C8599", "#5F3DC4", "#D6336C", "#495057",
]

LINESTYLES: List[Tuple[str, str]] = [
    ("实线", "-"), ("虚线", "--"), ("点划线", "-."), ("点线", ":"),
]
MARKERS: List[Tuple[str, str]] = [
    ("无", ""), ("圆点", "o"), ("方块", "s"), ("三角", "^"),
    ("倒三角", "v"), ("叉号", "x"), ("钻石", "D"),
]
ENCODINGS: List[Tuple[str, str]] = [
    ("自动检测", "auto"), ("UTF-8", "utf-8"), ("UTF-8(BOM)", "utf-8-sig"),
    ("GB18030(中文)", "gb18030"), ("Big5(繁体)", "big5"), ("Latin-1", "latin-1"),
]
SEPARATORS: List[Tuple[str, str]] = [
    ("自动检测", "auto"), ("逗号  ,", ","), ("分号  ;", ";"),
    ("制表符 Tab", "\t"), ("竖线  |", "|"), ("空格", " "),
]
SCALES: List[Tuple[str, str]] = [("线性", "linear"), ("对数", "log")]
LEGEND_LOCS: List[Tuple[str, str]] = [
    ("自动(不挡线)", "best"), ("右上", "upper right"), ("左上", "upper left"),
    ("右下", "lower right"), ("左下", "lower left"), ("右侧外", "center left"),
    ("不显示", "none"),
]

# matplotlib 里能用的中文字体名。Noto CJK 是 .ttc 合体字，matplotlib 只登记
# 第一个字面（JP），但它包含简体字形，中文显示正常 —— 这条是 xtime 项目踩过的坑。
CJK_CANDIDATES = [
    "Noto Sans CJK SC", "Noto Sans CJK JP", "Source Han Sans SC",
    "WenQuanYi Zen Hei", "WenQuanYi Micro Hei", "Microsoft YaHei",
    "SimHei", "PingFang SC", "Arial Unicode MS",
]

_CONFIG_VERSION = 1


def apply_rc(font_size: float = 11.0) -> Optional[str]:
    """设置全局 rcParams：中文字体、负号、字号。返回实际选中的字体名。"""
    names = {f.name for f in font_manager.fontManager.ttflist}
    picked = next((n for n in CJK_CANDIDATES if n in names), None)
    fallback = list(matplotlib.rcParams.get("font.sans-serif", []))
    if picked:
        matplotlib.rcParams["font.sans-serif"] = [picked] + [f for f in fallback if f != picked]
    matplotlib.rcParams["axes.unicode_minus"] = False  # 负号用 ASCII，避免方块
    matplotlib.rcParams.update({
        "font.size": float(font_size),
        "axes.titlesize": float(font_size) + 2,
        "axes.labelsize": float(font_size),
        "xtick.labelsize": float(font_size) - 1,
        "ytick.labelsize": float(font_size) - 1,
        "legend.fontsize": float(font_size) - 1,
        "figure.facecolor": "white",
        "axes.facecolor": "white",
        "figure.max_open_warning": 0,
    })
    return picked


def _to_float(text: Any, default: Optional[float] = None) -> Optional[float]:
    """把界面上的字符串转成 float；空字符串/非法值返回 default。"""
    if text is None:
        return default
    s = str(text).strip()
    if not s:
        return default
    try:
        v = float(s)
    except ValueError:
        return default
    return v if math.isfinite(v) else default


def _to_int(text: Any, default: int, lo: int = -10**9, hi: int = 10**9) -> int:
    v = _to_float(text, None)
    if v is None:
        return default
    return int(max(lo, min(hi, round(v))))


def _fmt_cell(v: Any, maxlen: int = 28) -> str:
    """预览表格里一个单元格的显示文本。"""
    if v is None:
        return ""
    try:
        if isinstance(v, float) and math.isnan(v):
            return ""
    except Exception:
        pass
    if isinstance(v, (np.floating, np.integer)):
        v = v.item()
    if isinstance(v, float):
        if v == 0:
            return "0"
        if abs(v) >= 1e5 or abs(v) < 1e-3:
            return f"{v:.4g}"
        return f"{v:.6g}"
    s = str(v)
    return s if len(s) <= maxlen else s[: maxlen - 1] + "…"


def _safe_name(s: str) -> str:
    return re.sub(r"[\\/:*?\"<>|]+", "_", s).strip() or "plot"


# ======================================================================
# 2. 读取层：任意 CSV → DataFrame
# ======================================================================

_DECODE_ORDER = ["utf-8-sig", "utf-8", "gb18030", "big5", "cp1252", "latin-1"]


def _decode(path: str, encoding: str = "auto") -> Tuple[str, str]:
    """把文件读成文本，返回 (文本, 实际编码)。

    先按 utf-8 系试，失败再试中文编码。都失败就 latin-1（永不失败）。
    """
    with open(path, "rb") as fh:
        raw = fh.read()
    if encoding and encoding != "auto":
        try:
            return raw.decode(encoding), encoding
        except (UnicodeDecodeError, LookupError):
            pass  # 用户手选的编码不对 → 退回自动
    for enc in _DECODE_ORDER:
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace"), "latin-1"


def _sniff_sep(text: str) -> str:
    """猜分隔符：哪种字符在每行里出现次数的「众数一致度」最高，就是它。"""
    lines = [ln for ln in text.splitlines() if ln.strip()][:40]
    if not lines:
        return ","
    best, best_score = ",", -1.0
    for sep in (",", ";", "\t", "|"):
        counts = [ln.count(sep) for ln in lines]
        if max(counts) == 0:
            continue
        mode, mode_n = Counter(counts).most_common(1)[0]
        if mode == 0:
            continue
        consistency = mode_n / len(counts)
        # 一致度为主，字段数略作加分（避免把正文里的逗号当分隔符）
        score = consistency * 10 + min(mode, 12) * 0.05
        if score > best_score:
            best, best_score = sep, score
    return best


def _leading_skip(text: str, sep: str) -> int:
    """CSV 前面常有几行说明文字。找到第一行「字段数 = 众数字段数」的行，前面全跳过。"""
    if sep == " ":
        counter = lambda ln: len(ln.split()) - 1  # noqa: E731
    else:
        counter = lambda ln: ln.count(sep)  # noqa: E731
    counts: List[int] = []
    for ln in text.splitlines()[:200]:
        if ln.strip():
            counts.append(counter(ln))
    if not counts:
        return 0
    mode = Counter(counts[:60]).most_common(1)[0][0]
    if mode <= 0:
        return 0
    for i, c in enumerate(counts):
        if c == mode:
            return i
    return 0


def _clean_columns(cols: Sequence[Any]) -> List[str]:
    """列名去空白、去 BOM；空名/Unnamed 换成「列N」；重名加后缀。"""
    out: List[str] = []
    seen: Dict[str, int] = {}
    for i, c in enumerate(cols):
        name = str(c).replace("\ufeff", "").strip()
        if not name or name.lower().startswith("unnamed"):
            name = f"列{i + 1}"
        if name in seen:
            seen[name] += 1
            name = f"{name} ({seen[name]})"
        else:
            seen[name] = 1
        out.append(name)
    return out


def load_csv(
    path: str,
    encoding: str = "auto",
    sep: str = "auto",
    has_header: bool = True,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """读一个 CSV/TSV/TXT，返回 (DataFrame, 元信息)。

    元信息里记录实际用的编码、分隔符、跳过的前言行数，界面会显示出来。
    """
    text, enc = _decode(path, encoding)
    if not text.strip():
        raise ValueError("文件是空的")

    sep_used = _sniff_sep(text) if sep in (None, "", "auto") else sep
    skip = _leading_skip(text, sep_used)

    read_sep = r"\s+" if sep_used == " " else sep_used
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        df = pd.read_csv(
            io.StringIO(text),
            sep=read_sep,
            header=0 if has_header else None,
            skiprows=skip,
            engine="python",
            skip_blank_lines=True,
            on_bad_lines="skip",
        )

    if df.shape[1] < 2:
        raise ValueError(
            f"只解析出 {df.shape[1]} 列（分隔符={sep_used!r}）。"
            "请在「读取选项」里手动指定分隔符或编码后重试。"
        )

    if not has_header:
        df.columns = [f"列{i + 1}" for i in range(df.shape[1])]
    df.columns = _clean_columns(list(df.columns))

    # 丢掉整列/整行都空的（常见于表格末尾的逗号）
    df = df.dropna(axis=1, how="all").dropna(axis=0, how="all")
    df = df.reset_index(drop=True)

    meta = {
        "encoding": enc,
        "sep": sep_used,
        "sep_label": {",": "逗号 ,", ";": "分号 ;", "\t": "制表符 Tab",
                      "|": "竖线 |", " ": "空格"}.get(sep_used, repr(sep_used)),
        "skip": skip,
        "rows": int(df.shape[0]),
        "cols": int(df.shape[1]),
        "bytes": os.path.getsize(path),
    }
    return df, meta


# ======================================================================
# 3. 取值层：列 → 数字 / 日期 / 文字
# ======================================================================

def _to_datetime(s: pd.Series) -> pd.Series:
    try:
        return pd.to_datetime(s, errors="coerce", format="mixed")
    except TypeError:  # pandas < 2.0
        return pd.to_datetime(s, errors="coerce")


def column_kind(s: pd.Series) -> str:
    """判断一列适合当什么轴：'num' 数字 / 'dt' 日期时间 / 'cat' 文字类别。"""
    if pd.api.types.is_numeric_dtype(s):
        return "num"
    if pd.api.types.is_datetime64_any_dtype(s):
        return "dt"
    n_valid = int(s.notna().sum())
    if n_valid == 0:
        return "cat"
    if int(pd.to_numeric(s, errors="coerce").notna().sum()) >= 0.95 * n_valid:
        return "num"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        dt = _to_datetime(s)
    if int(dt.notna().sum()) >= 0.95 * n_valid:
        return "dt"
    return "cat"


def is_plottable(s: pd.Series) -> bool:
    """这一列至少能转出 1 个数字 → 可以当 Y 轴。"""
    if pd.api.types.is_numeric_dtype(s):
        return True
    return bool(pd.to_numeric(s, errors="coerce").notna().any())


def x_values(df: pd.DataFrame, col: str) -> Tuple[str, pd.Series, Optional[List[str]]]:
    """取 X 轴序列。返回 (类型, 序列, 类别标签或 None)。

    文字列会被映射成 0,1,2… 的等距位置，标签保留原文字。
    """
    s = df[col]
    kind = column_kind(s)
    if kind == "num":
        return "num", pd.to_numeric(s, errors="coerce"), None
    if kind == "dt":
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return "dt", _to_datetime(s), None
    text = s.astype(str).where(s.notna(), other=None)
    order = list(dict.fromkeys([v for v in text.tolist() if v is not None]))
    codes = pd.Series(pd.Categorical(text, categories=order).codes, index=s.index).astype(float)
    codes[codes < 0] = np.nan
    return "cat", codes, order


# ======================================================================
# 4. 状态与绘图层
# ======================================================================

@dataclass
class Curve:
    """一条曲线 = 数据里的一列 + 它自己的显示方式。"""
    y: str
    label: str = ""
    color: str = "#2E6FD9"
    ls: str = "-"
    lw: float = 1.8
    marker: str = ""
    axis: str = "left"        # left / right（右轴）
    visible: bool = True
    scale: float = 1.0        # 显示值 = 原值 * scale + offset
    offset: float = 0.0

    def display_label(self) -> str:
        return self.label.strip() or self.y


@dataclass
class PlotState:
    """整张图的全部可变设置。配置文件就是它的 JSON。"""
    x_col: str = ""
    curves: List[Curve] = field(default_factory=list)

    title: str = ""
    xlabel: str = ""
    ylabel: str = ""
    ylabel2: str = ""

    logx: bool = False
    logy: bool = False
    logy2: bool = False
    grid: bool = True
    grid_minor: bool = False
    legend_loc: str = "best"
    legend_ncol: int = 1
    font_size: float = 11.0

    xmin: Optional[float] = None
    xmax: Optional[float] = None
    ymin: Optional[float] = None
    ymax: Optional[float] = None

    sort_x: bool = True
    max_points: int = 0       # 0 = 不抽稀


def build_figure(fig: Figure, df: Optional[pd.DataFrame], st: PlotState) -> List[str]:
    """把状态画到 fig 上（整页重建）。返回给人看的警告列表。

    这一层不认识 tkinter，所以可以脱离界面单独测试 —— 见 --selftest。
    """
    warns: List[str] = []
    apply_rc(st.font_size)
    fig.clear()

    visible = [c for c in st.curves if c.visible]
    has_right = any(c.axis == "right" for c in visible)

    ax = fig.add_subplot(111)
    fig.subplots_adjust(
        left=0.09,
        right=0.90 if has_right else 0.965,
        top=0.915 if (st.title or "").strip() else 0.95,
        bottom=0.15,
    )

    # ---- 空状态：给一句提示，而不是一片空白 ----
    if df is None or not st.x_col:
        ax.set_axis_off()
        ax.text(0.5, 0.5, "① 打开一个 CSV     ② 在「曲线」页选 X 轴、添加曲线",
                ha="center", va="center", transform=ax.transAxes,
                color="#8a8a8a", fontsize=st.font_size + 1)
        return warns
    if not visible:
        ax.set_axis_off()
        ax.text(0.5, 0.5, "曲线列表里还没有勾选任何线\n在左边「曲线」页添加 Y 列即可",
                ha="center", va="center", transform=ax.transAxes,
                color="#8a8a8a", fontsize=st.font_size + 1)
        return warns

    if st.x_col not in df.columns:
        ax.set_axis_off()
        ax.text(0.5, 0.5, f"X 列「{st.x_col}」不在当前数据里，请重新选一个",
                ha="center", va="center", transform=ax.transAxes,
                color="#c0392b", fontsize=st.font_size + 1)
        return warns

    kind, xv, cats = x_values(df, st.x_col)

    # ---- 逐条画线 ----
    ax2 = None
    right_colors: List[str] = []
    for c in visible:
        if c.axis == "right" and ax2 is None:
            ax2 = ax.twinx()
        target = ax2 if c.axis == "right" else ax
        if c.axis == "right":
            right_colors.append(c.color)
        try:
            yv = pd.to_numeric(df[c.y], errors="coerce") * float(c.scale) + float(c.offset)
            mask = xv.notna() & yv.notna()
            xs, ys = xv[mask], yv[mask]
            if kind in ("num", "dt") and st.sort_x:
                order = np.argsort(xs.to_numpy())
                xs, ys = xs.iloc[order], ys.iloc[order]
            if st.max_points and len(xs) > st.max_points:
                step = int(math.ceil(len(xs) / float(st.max_points)))
                xs, ys = xs.iloc[::step], ys.iloc[::step]
            if len(xs) == 0:
                warns.append(f"「{c.y}」没有可画的数值，已跳过")
                continue
            target.plot(
                xs.to_numpy() if kind != "dt" else xs,
                ys.to_numpy(),
                color=c.color,
                linestyle=c.ls,
                linewidth=float(c.lw),
                marker=c.marker or None,
                markersize=4.0,
                label=c.display_label(),
                zorder=3,
            )
        except Exception as exc:  # 单条线出错不能拖垮整张图
            warns.append(f"「{c.y}」画不出来：{exc}")

    # ---- X 轴类型各自的收尾 ----
    if kind == "cat" and cats:
        n = len(cats)
        if n <= 40:
            ax.set_xticks(range(n))
            ax.set_xticklabels(cats, rotation=30, ha="right",
                               fontsize=max(6.0, st.font_size - 2))
        else:
            warns.append(f"X 轴有 {n} 个不同取值，已省略文字标签")
    elif kind == "dt":
        loc = mdates.AutoDateLocator()
        ax.xaxis.set_major_locator(loc)
        ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(loc))
        for lab in ax.get_xticklabels():
            lab.set_rotation(0)

    # ---- 对数轴 ----
    if st.logx and kind == "cat":
        warns.append("文字型 X 轴不能取对数，已按线性显示")
    elif st.logx:
        ax.set_xscale("log")
    if st.logy:
        ax.set_yscale("log")
        # 对数轴遇到 <=0 的数会静默丢掉这些点，这里提前提醒（别用 np.nanmin 的 initial=nan，
        # 那会让结果恒为 nan、警告永远不触发）
        for c in visible:
            if c.axis != "left" or c.y not in df.columns:
                continue
            arr = pd.to_numeric(df[c.y], errors="coerce").to_numpy(dtype=float)
            arr = arr[np.isfinite(arr)]
            if arr.size and float(arr.min()) <= 0:
                warns.append(f"「{c.y}」里有 <=0 的值，落在对数 Y 轴上不会显示")
                break
    if ax2 is not None and st.logy2:
        ax2.set_yscale("log")

    # ---- 标题与轴标签 ----
    if (st.title or "").strip():
        ax.set_title(st.title.strip(), pad=10)
    ax.set_xlabel(st.xlabel.strip() or st.x_col)
    ax.set_ylabel(st.ylabel.strip())
    if ax2 is not None:
        ax2.set_ylabel(st.ylabel2.strip())
        ax2.grid(False)
        ax2.spines["right"].set_visible(True)
        if len(set(right_colors)) == 1:  # 只有一组右轴线时，右轴刻度跟着它变色
            ax2.tick_params(axis="y", colors=right_colors[0])
            ax2.yaxis.label.set_color(right_colors[0])
            ax2.spines["right"].set_color(right_colors[0])
    else:
        ax.spines["right"].set_visible(False)
    ax.spines["top"].set_visible(False)

    # ---- 网格 ----
    if st.grid:
        ax.grid(True, which="major", linestyle="--", linewidth=0.6,
                color="#cfcfcf", alpha=0.9)
    if st.grid_minor:
        ax.minorticks_on()
        ax.grid(True, which="minor", linestyle=":", linewidth=0.4,
                color="#e3e3e3", alpha=0.9)

    # ---- 手填的坐标范围 ----
    if kind != "cat":
        if st.xmin is not None or st.xmax is not None:
            ax.set_xlim(left=st.xmin, right=st.xmax)
    else:
        if st.xmin is not None or st.xmax is not None:
            warns.append("文字型 X 轴不支持手填范围，已忽略")
    if st.ymin is not None or st.ymax is not None:
        ax.set_ylim(bottom=st.ymin, top=st.ymax)

    # ---- 图例（左轴 + 右轴的线合在一个图例里） ----
    if st.legend_loc != "none":
        handles, labels = ax.get_legend_handles_labels()
        if ax2 is not None:
            h2, l2 = ax2.get_legend_handles_labels()
            handles, labels = handles + h2, labels + l2
        if handles:
            loc = st.legend_loc
            kw: Dict[str, Any] = {"loc": loc, "framealpha": 0.9}
            if loc == "center left":
                kw["bbox_to_anchor"] = (1.005, 0.5)
                kw["loc"] = "center left"
            else:
                kw["ncol"] = max(1, int(st.legend_ncol))
            ax.legend(handles, labels, **kw)

    ax.margins(x=0.01)
    return warns


# ======================================================================
# 5. 配置文件（JSON）
# ======================================================================

def state_to_dict(st: PlotState) -> Dict[str, Any]:
    return asdict(st)


def state_from_dict(d: Dict[str, Any]) -> PlotState:
    """从配置恢复状态；不认识的键忽略，坏数据退回默认值。"""
    st = PlotState()
    for key, val in (d or {}).items():
        if key == "curves":
            curves: List[Curve] = []
            for cd in val or []:
                if not isinstance(cd, dict) or not cd.get("y"):
                    continue
                known = {f for f in Curve.__dataclass_fields__}
                curves.append(Curve(**{k: v for k, v in cd.items() if k in known}))
            st.curves = curves
        elif hasattr(st, key):
            try:
                setattr(st, key, val)
            except Exception:
                pass
    return st


# ======================================================================
# 6. 界面层
# ======================================================================

class App:
    """整个窗口。所有交互最终都落到 self.st（PlotState），再调 redraw()。"""

    def __init__(self, root: "tk.Tk", path: Optional[str] = None):
        self.root = root
        self.df: Optional[pd.DataFrame] = None
        self.meta: Dict[str, Any] = {}
        self.path: str = ""
        self.st = PlotState()

        self._sel: Optional[int] = None      # 当前选中的曲线下标
        self._guard = False                  # 程序改控件时，屏蔽回调
        self._redraw_job: Optional[str] = None
        self._auto_xlabel = True
        self._auto_ylabel = True

        self._build_style()
        self._build_vars()
        self._build_ui()
        self._bind_keys()
        apply_rc()

        if path:
            self.open_path(path, reset_state=True)
        else:
            self.redraw()

    # ---------------- 样式 ----------------
    def _build_style(self) -> None:
        style = ttk.Style()
        for theme in ("clam", "default"):
            try:
                style.theme_use(theme)
                break
            except tk.TclError:
                continue
        try:
            base = tkfont.nametofont("TkDefaultFont")
            base.configure(size=10)
            tkfont.nametofont("TkTextFont").configure(size=10)
            tkfont.nametofont("TkHeadingFont").configure(size=10)
        except Exception:
            pass
        style.configure("Treeview", rowheight=23)
        style.configure("Treeview.Heading", font=("", 10, "bold"))
        style.configure("TButton", padding=(8, 4))
        style.configure("Small.TButton", padding=(4, 2))
        style.configure("Hint.TLabel", foreground="#777777")
        style.configure("Warn.TLabel", foreground="#b35c00")

    # ---------------- 变量 ----------------
    def _build_vars(self) -> None:
        self.var_file = tk.StringVar(value="（尚未打开文件）")
        self.var_info = tk.StringVar(value="—")
        self.var_status = tk.StringVar(value="就绪")

        self.var_enc = tk.StringVar(value=ENCODINGS[0][0])
        self.var_sep = tk.StringVar(value=SEPARATORS[0][0])
        self.var_header = tk.BooleanVar(value=True)

        self.var_x = tk.StringVar()
        self.var_title = tk.StringVar()
        self.var_xlabel = tk.StringVar()
        self.var_ylabel = tk.StringVar()
        self.var_y2label = tk.StringVar()
        self.var_xscale = tk.StringVar(value=SCALES[0][0])
        self.var_yscale = tk.StringVar(value=SCALES[0][0])
        self.var_y2scale = tk.StringVar(value=SCALES[0][0])
        self.var_grid = tk.BooleanVar(value=True)
        self.var_grid_minor = tk.BooleanVar(value=False)
        self.var_legend = tk.StringVar(value=LEGEND_LOCS[0][0])
        self.var_legend_ncol = tk.StringVar(value="1")
        self.var_font = tk.StringVar(value="11")
        self.var_xmin = tk.StringVar()
        self.var_xmax = tk.StringVar()
        self.var_ymin = tk.StringVar()
        self.var_ymax = tk.StringVar()
        self.var_sort = tk.BooleanVar(value=True)
        self.var_maxpts = tk.StringVar(value="0")
        self.var_auto = tk.BooleanVar(value=True)
        self.var_dpi = tk.StringVar(value="300")

        # 曲线属性面板
        self.var_p_name = tk.StringVar()
        self.var_p_color = tk.StringVar(value=PALETTE[0])
        self.var_p_ls = tk.StringVar(value=LINESTYLES[0][0])
        self.var_p_lw = tk.StringVar(value="1.8")
        self.var_p_marker = tk.StringVar(value=MARKERS[0][0])
        self.var_p_axis = tk.StringVar(value="left")
        self.var_p_visible = tk.BooleanVar(value=True)
        self.var_p_scale = tk.StringVar(value="1")
        self.var_p_offset = tk.StringVar(value="0")

        # 显示类变量改动 → 自动收集 + 重绘
        for var in (self.var_title, self.var_xlabel, self.var_ylabel, self.var_y2label,
                    self.var_xmin, self.var_xmax, self.var_ymin, self.var_ymax,
                    self.var_font, self.var_maxpts, self.var_legend_ncol):
            var.trace_add("write", self._on_display_var)
        self.var_p_name.trace_add("write", self._on_panel_name)

    # ---------------- 界面骨架 ----------------
    def _build_ui(self) -> None:
        self.root.title(f"{APP_TITLE}  v{APP_VERSION}")
        self.root.geometry("1580x940")
        self.root.minsize(1080, 680)

        top = ttk.Frame(self.root, padding=(10, 8, 10, 2))
        top.pack(side=tk.TOP, fill=tk.X)
        ttk.Button(top, text="打开 CSV…", command=self.on_open).pack(side=tk.LEFT)
        ttk.Button(top, text="重新读取", command=self.on_reload).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Separator(top, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=10)
        ttk.Button(top, text="导出图片…", command=self.on_export).pack(side=tk.LEFT)
        ttk.Button(top, text="保存配置…", command=self.on_save_config).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(top, text="载入配置…", command=self.on_load_config).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(top, text="重绘 F5", command=self.force_redraw).pack(side=tk.LEFT, padx=(6, 0))
        self.file_lbl = ttk.Label(top, textvariable=self.var_file, style="Hint.TLabel")
        self.file_lbl.pack(side=tk.LEFT, padx=12, fill=tk.X, expand=True)

        pw = ttk.Panedwindow(self.root, orient=tk.HORIZONTAL)
        pw.pack(fill=tk.BOTH, expand=True, padx=10, pady=(6, 0))
        left = ttk.Frame(pw, width=432)
        right = ttk.Frame(pw)
        pw.add(left, weight=0)
        pw.add(right, weight=1)

        self.nb = ttk.Notebook(left)
        self.nb.pack(fill=tk.BOTH, expand=True)
        self._tab_data()
        self._tab_curves()
        self._tab_display()

        # 右边：画布 + 工具栏
        self.fig = Figure(figsize=(8.6, 6.4), dpi=100)
        self.canvas = FigureCanvasTkAgg(self.fig, master=right)
        self.toolbar = NavigationToolbar2Tk(self.canvas, right, pack_toolbar=False)
        self.toolbar.update()
        self.toolbar.pack(side=tk.BOTTOM, fill=tk.X)
        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)

        bottom = ttk.Frame(self.root, padding=(10, 2, 10, 6))
        bottom.pack(side=tk.BOTTOM, fill=tk.X)
        # 先 pack 右边提示：否则会被 expand=True 的状态栏挤掉半截
        ttk.Label(bottom, text="滚轮缩放 / 拖动平移：上方工具栏 ⋯  Ctrl+O 打开  Ctrl+E 导出",
                  style="Hint.TLabel").pack(side=tk.RIGHT, padx=(12, 0))
        ttk.Label(bottom, textvariable=self.var_status, anchor="w").pack(
            side=tk.LEFT, fill=tk.X, expand=True)

    # ---------------- 标签页 1：数据 ----------------
    def _tab_data(self) -> None:
        tab = ttk.Frame(self.nb, padding=10)
        self.nb.add(tab, text=" 数据 ")

        box = ttk.LabelFrame(tab, text="文件", padding=8)
        box.pack(fill=tk.X)
        ttk.Entry(box, textvariable=self.var_file, state="readonly").pack(fill=tk.X)
        rowi = ttk.Frame(box)
        rowi.pack(fill=tk.X, pady=(6, 0))
        ttk.Button(rowi, text="打开 CSV…", command=self.on_open).pack(side=tk.LEFT)
        ttk.Button(rowi, text="重新读取", command=self.on_reload).pack(side=tk.LEFT, padx=6)
        ttk.Label(rowi, textvariable=self.var_info, style="Hint.TLabel").pack(
            side=tk.LEFT, padx=8)

        opt = ttk.LabelFrame(tab, text="读取选项（读错了才需要动）", padding=8)
        opt.pack(fill=tk.X, pady=8)
        grid = ttk.Frame(opt)
        grid.pack(fill=tk.X)
        ttk.Label(grid, text="编码").grid(row=0, column=0, sticky="w")
        ttk.Combobox(grid, textvariable=self.var_enc, state="readonly", width=14,
                     values=[x[0] for x in ENCODINGS]).grid(row=0, column=1, sticky="w", padx=(4, 14))
        ttk.Label(grid, text="分隔符").grid(row=0, column=2, sticky="w")
        ttk.Combobox(grid, textvariable=self.var_sep, state="readonly", width=12,
                     values=[x[0] for x in SEPARATORS]).grid(row=0, column=3, sticky="w", padx=(4, 0))
        ttk.Checkbutton(opt, text="第一行是表头（列名）", variable=self.var_header).pack(
            anchor="w", pady=(6, 0))

        prev = ttk.LabelFrame(tab, text="数据预览（前 12 行 / 前 8 列，可横向滚动）", padding=6)
        prev.pack(fill=tk.BOTH, expand=True)
        self.preview = ttk.Treeview(prev, show="headings", height=12)
        ys = ttk.Scrollbar(prev, orient=tk.VERTICAL, command=self.preview.yview)
        xs = ttk.Scrollbar(prev, orient=tk.HORIZONTAL, command=self.preview.xview)
        self.preview.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.preview.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        prev.rowconfigure(0, weight=1)
        prev.columnconfigure(0, weight=1)

    # ---------------- 标签页 2：曲线 ----------------
    def _tab_curves(self) -> None:
        tab = ttk.Frame(self.nb, padding=10)
        self.nb.add(tab, text=" 曲线 ")

        # ① X 轴
        bx = ttk.LabelFrame(tab, text="① 横轴（X 列）", padding=8)
        bx.pack(fill=tk.X)
        self.cmb_x = ttk.Combobox(bx, textvariable=self.var_x, state="readonly")
        self.cmb_x.pack(fill=tk.X)
        self.cmb_x.bind("<<ComboboxSelected>>", lambda e: self.on_x_changed())
        ttk.Label(bx, text="数字、日期、文字都行；文字按出现顺序等距排开",
                  style="Hint.TLabel").pack(anchor="w", pady=(4, 0))

        # ② 加曲线
        by = ttk.LabelFrame(tab, text="② 添加曲线（可多选，按住 Ctrl/Shift）", padding=8)
        by.pack(fill=tk.BOTH, expand=True, pady=8)
        wrap = ttk.Frame(by)
        wrap.pack(fill=tk.BOTH, expand=True)
        self.lst_y = tk.Listbox(wrap, selectmode=tk.EXTENDED, height=7,
                                exportselection=False, activestyle="none")
        sy = ttk.Scrollbar(wrap, orient=tk.VERTICAL, command=self.lst_y.yview)
        self.lst_y.configure(yscrollcommand=sy.set)
        self.lst_y.grid(row=0, column=0, sticky="nsew")
        sy.grid(row=0, column=1, sticky="ns")
        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)
        self.lst_y.bind("<Double-Button-1>", lambda e: self.on_add_selected())

        row = ttk.Frame(by)
        row.pack(fill=tk.X, pady=(6, 0))
        ttk.Button(row, text="添加选中的列 →", command=self.on_add_selected).pack(side=tk.LEFT)
        ttk.Button(row, text="添加全部数值列", command=self.on_add_all_numeric).pack(
            side=tk.LEFT, padx=6)

        # ③ 曲线列表
        bc = ttk.LabelFrame(tab, text="③ 曲线列表（双击 = 显示/隐藏）", padding=8)
        bc.pack(fill=tk.BOTH, expand=True)
        cols = ("vis", "label", "y", "axis", "color", "style")
        self.tree = ttk.Treeview(bc, columns=cols, show="headings", height=6,
                                 selectmode="browse")
        for key, text, width, anchor in (
            ("vis", "显示", 44, "center"),
            ("label", "图例名称", 130, "w"),
            ("y", "数据列", 110, "w"),
            ("axis", "轴", 40, "center"),
            ("color", "颜色", 74, "center"),
            ("style", "线型/线宽", 78, "w"),
        ):
            self.tree.heading(key, text=text)
            self.tree.column(key, width=width, anchor=anchor,
                             stretch=(key in ("label", "y")))
        ts = ttk.Scrollbar(bc, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=ts.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        ts.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.on_select_curve())
        self.tree.bind("<Double-Button-1>", lambda e: self.on_toggle_visible())

        row2 = ttk.Frame(tab)
        row2.pack(fill=tk.X, pady=(6, 0))
        for text, cmd in (("↑ 上移", self.on_move_up), ("↓ 下移", self.on_move_down),
                          ("删除", self.on_delete_curve), ("显示/隐藏", self.on_toggle_visible)):
            ttk.Button(row2, text=text, command=cmd, style="Small.TButton").pack(
                side=tk.LEFT, padx=(0, 4))

        # ④ 曲线属性
        bp = ttk.LabelFrame(tab, text="④ 选中曲线的属性", padding=8)
        bp.pack(fill=tk.X, pady=(8, 0))
        g = ttk.Frame(bp)
        g.pack(fill=tk.X)
        ttk.Label(g, text="图例名称").grid(row=0, column=0, sticky="w", pady=2)
        ttk.Entry(g, textvariable=self.var_p_name).grid(
            row=0, column=1, columnspan=3, sticky="ew", padx=4, pady=2)

        ttk.Label(g, text="颜色").grid(row=1, column=0, sticky="w", pady=2)
        self.cmb_color = ttk.Combobox(g, textvariable=self.var_p_color, width=12,
                                      values=PALETTE + ["#000000", "#ffffff", "#7f7f7f"])
        self.cmb_color.grid(row=1, column=1, sticky="w", padx=4, pady=2)
        self.cmb_color.bind("<<ComboboxSelected>>", lambda e: self.apply_panel())
        self.cmb_color.bind("<Return>", lambda e: self.apply_panel())

        ttk.Label(g, text="线型").grid(row=1, column=2, sticky="w", padx=(8, 0))
        ttk.Combobox(g, textvariable=self.var_p_ls, width=8, state="readonly",
                     values=[x[0] for x in LINESTYLES]).grid(row=1, column=3, sticky="w", pady=2)

        ttk.Label(g, text="线宽").grid(row=2, column=0, sticky="w", pady=2)
        ttk.Spinbox(g, from_=0.5, to=8.0, increment=0.2, width=8,
                    textvariable=self.var_p_lw).grid(row=2, column=1, sticky="w", padx=4, pady=2)
        ttk.Label(g, text="标记").grid(row=2, column=2, sticky="w", padx=(8, 0))
        ttk.Combobox(g, textvariable=self.var_p_marker, width=8, state="readonly",
                     values=[x[0] for x in MARKERS]).grid(row=2, column=3, sticky="w", pady=2)

        ttk.Label(g, text="坐标轴").grid(row=3, column=0, sticky="w", pady=2)
        axrow = ttk.Frame(g)
        axrow.grid(row=3, column=1, sticky="w", padx=4, pady=2)
        ttk.Radiobutton(axrow, text="左", value="left", variable=self.var_p_axis,
                        command=self.apply_panel).pack(side=tk.LEFT)
        ttk.Radiobutton(axrow, text="右", value="right", variable=self.var_p_axis,
                        command=self.apply_panel).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Checkbutton(g, text="显示", variable=self.var_p_visible,
                        command=self.apply_panel).grid(row=3, column=2, columnspan=2,
                                                       sticky="w", padx=(8, 0))

        ttk.Label(g, text="缩放 ×").grid(row=4, column=0, sticky="w", pady=2)
        ttk.Entry(g, textvariable=self.var_p_scale, width=10).grid(
            row=4, column=1, sticky="w", padx=4, pady=2)
        ttk.Label(g, text="偏移 +").grid(row=4, column=2, sticky="w", padx=(8, 0))
        ttk.Entry(g, textvariable=self.var_p_offset, width=10).grid(
            row=4, column=3, sticky="w", pady=2)

        brow = ttk.Frame(bp)
        brow.pack(fill=tk.X, pady=(6, 0))
        ttk.Button(brow, text="应用修改", command=self.apply_panel).pack(side=tk.LEFT)
        ttk.Label(brow, text="名称边打边生效；其它改完按回车或点这里",
                  style="Hint.TLabel").pack(side=tk.LEFT, padx=8)
        # 这几个变量无论是点控件还是被代码改（例如测试、载入配置）都要立刻生效；
        # _load_panel 灌值时走 _guard，不会触发
        for var in (self.var_p_ls, self.var_p_marker, self.var_p_axis, self.var_p_visible):
            var.trace_add("write", self._on_panel_combo)
        for var in (self.var_p_lw, self.var_p_scale, self.var_p_offset):
            var.trace_add("write", self._on_panel_number)

        g.columnconfigure(1, weight=1)
        g.columnconfigure(3, weight=1)

    # ---------------- 标签页 3：显示 ----------------
    def _tab_display(self) -> None:
        tab = ttk.Frame(self.nb, padding=10)
        self.nb.add(tab, text=" 显示 ")

        bt = ttk.LabelFrame(tab, text="标题与轴标签（X 留空 = 用列名；Y 留空 = 不显示）", padding=8)
        bt.pack(fill=tk.X)
        for i, (text, var) in enumerate((("标题", self.var_title),
                                         ("X 轴", self.var_xlabel),
                                         ("左 Y 轴", self.var_ylabel),
                                         ("右 Y 轴", self.var_y2label))):
            ttk.Label(bt, text=text).grid(row=i, column=0, sticky="w", pady=2)
            ttk.Entry(bt, textvariable=var).grid(row=i, column=1, sticky="ew", padx=4, pady=2)
        bt.columnconfigure(1, weight=1)

        bs = ttk.LabelFrame(tab, text="刻度与网格", padding=8)
        bs.pack(fill=tk.X, pady=8)
        ttk.Label(bs, text="X 轴").grid(row=0, column=0, sticky="w")
        ttk.Combobox(bs, textvariable=self.var_xscale, state="readonly", width=8,
                     values=[x[0] for x in SCALES]).grid(row=0, column=1, sticky="w", padx=4)
        ttk.Label(bs, text="Y 轴").grid(row=0, column=2, sticky="w", padx=(10, 0))
        ttk.Combobox(bs, textvariable=self.var_yscale, state="readonly", width=8,
                     values=[x[0] for x in SCALES]).grid(row=0, column=3, sticky="w", padx=4)
        ttk.Label(bs, text="右 Y 轴").grid(row=0, column=4, sticky="w", padx=(10, 0))
        ttk.Combobox(bs, textvariable=self.var_y2scale, state="readonly", width=8,
                     values=[x[0] for x in SCALES]).grid(row=0, column=5, sticky="w", padx=4)
        ttk.Checkbutton(bs, text="网格", variable=self.var_grid).grid(
            row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Checkbutton(bs, text="次网格", variable=self.var_grid_minor).grid(
            row=1, column=1, sticky="w", pady=(6, 0))
        ttk.Checkbutton(bs, text="曲线按 X 排序", variable=self.var_sort).grid(
            row=1, column=2, columnspan=2, sticky="w", pady=(6, 0))
        for var in (self.var_xscale, self.var_yscale, self.var_y2scale):
            var.trace_add("write", self._on_display_var)
        self.var_grid.trace_add("write", self._on_display_var)
        self.var_grid_minor.trace_add("write", self._on_display_var)
        self.var_sort.trace_add("write", self._on_display_var)

        bl = ttk.LabelFrame(tab, text="图例与字体", padding=8)
        bl.pack(fill=tk.X)
        ttk.Label(bl, text="位置").grid(row=0, column=0, sticky="w")
        ttk.Combobox(bl, textvariable=self.var_legend, state="readonly", width=14,
                     values=[x[0] for x in LEGEND_LOCS]).grid(row=0, column=1, sticky="w", padx=4)
        ttk.Label(bl, text="列数").grid(row=0, column=2, sticky="w", padx=(10, 0))
        ttk.Spinbox(bl, from_=1, to=4, width=5, textvariable=self.var_legend_ncol).grid(
            row=0, column=3, sticky="w", padx=4)
        ttk.Label(bl, text="字号").grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Spinbox(bl, from_=6, to=26, increment=1, width=5,
                    textvariable=self.var_font).grid(row=1, column=1, sticky="w", padx=4,
                                                     pady=(6, 0))
        self.var_legend.trace_add("write", self._on_display_var)

        br = ttk.LabelFrame(tab, text="坐标范围（留空 = 自动）", padding=8)
        br.pack(fill=tk.X, pady=8)
        for row, (name, v1, v2) in enumerate((("X", self.var_xmin, self.var_xmax),
                                              ("Y", self.var_ymin, self.var_ymax))):
            ttk.Label(br, text=name).grid(row=row, column=0, sticky="w", pady=2)
            ttk.Entry(br, textvariable=v1, width=11).grid(row=row, column=1, padx=4, pady=2)
            ttk.Label(br, text="至").grid(row=row, column=2)
            ttk.Entry(br, textvariable=v2, width=11).grid(row=row, column=3, padx=4, pady=2)

        bm = ttk.LabelFrame(tab, text="性能与输出", padding=8)
        bm.pack(fill=tk.X)
        ttk.Label(bm, text="最多画点").grid(row=0, column=0, sticky="w")
        ttk.Spinbox(bm, from_=0, to=10_000_000, increment=10000, width=10,
                    textvariable=self.var_maxpts).grid(row=0, column=1, sticky="w", padx=4)
        ttk.Label(bm, text="0 = 全部（几十万点以上建议填 200000）",
                  style="Hint.TLabel").grid(row=0, column=2, columnspan=2, sticky="w")
        ttk.Label(bm, text="导出 DPI").grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Combobox(bm, textvariable=self.var_dpi, state="readonly", width=8,
                     values=["96", "150", "300", "600"]).grid(row=1, column=1, sticky="w",
                                                              padx=4, pady=(6, 0))
        ttk.Checkbutton(bm, text="改动后自动重绘", variable=self.var_auto).grid(
            row=2, column=0, columnspan=3, sticky="w", pady=(6, 0))
        row = ttk.Frame(bm)
        row.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        ttk.Button(row, text="导出图片…", command=self.on_export).pack(side=tk.LEFT)
        ttk.Button(row, text="保存配置…", command=self.on_save_config).pack(
            side=tk.LEFT, padx=6)
        ttk.Button(row, text="载入配置…", command=self.on_load_config).pack(side=tk.LEFT)

    # ---------------- 快捷键 ----------------
    def _bind_keys(self) -> None:
        self.root.bind("<Control-o>", lambda e: self.on_open())
        self.root.bind("<Control-e>", lambda e: self.on_export())
        self.root.bind("<Control-s>", lambda e: self.on_save_config())
        self.root.bind("<F5>", lambda e: self.force_redraw())
        self.tree.bind("<Delete>", lambda e: self.on_delete_curve())

    # ---------------- 读文件 ----------------
    def _enc_value(self) -> str:
        return dict(ENCODINGS).get(self.var_enc.get(), "auto")

    def _sep_value(self) -> str:
        return dict(SEPARATORS).get(self.var_sep.get(), "auto")

    def on_open(self) -> None:
        path = filedialog.askopenfilename(
            parent=self.root,  # 必须给 parent，否则 WSLg 下对话框会跑到主窗口后面并卡住
            title="选择 CSV 文件",
            filetypes=[("表格文件", "*.csv *.tsv *.txt *.dat"), ("所有文件", "*.*")],
        )
        if not path:
            self.root.lift()
            return
        self.open_path(path, reset_state=True)
        self.root.lift()  # 对话框关掉后把主窗口提回前台

    def on_reload(self) -> None:
        if not self.path:
            messagebox.showinfo("还没有文件", "先打开一个 CSV。", parent=self.root)
            return
        self.open_path(self.path, reset_state=False)

    def open_path(self, path: str, reset_state: bool = True) -> None:
        prev_x = self.st.x_col
        prev_curves = list(self.st.curves)
        try:
            df, meta = load_csv(
                path,
                encoding=self._enc_value(),
                sep=self._sep_value(),
                has_header=bool(self.var_header.get()),
            )
        except Exception as exc:
            messagebox.showerror("读取失败", f"{path}\n\n{exc}", parent=self.root)
            self.status(f"读取失败：{exc}")
            self.root.lift()
            return

        self.df, self.meta, self.path = df, meta, path
        self.var_file.set(os.path.basename(path))
        self.file_lbl.configure(text=os.path.basename(path))
        self.var_info.set(
            f"{meta['rows']} 行 × {meta['cols']} 列 · {meta['encoding']} · "
            f"分隔符 {meta['sep_label']}"
        )
        self._refresh_preview()
        self._refresh_columns()

        if reset_state:
            self._init_state_for_data()
        else:
            self._restore_state_after_reload(prev_x, prev_curves)

        self._pull_display()
        self.refresh_curve_tree()
        self.redraw()
        self.status(f"已载入 {os.path.basename(path)}：{meta['rows']} 行 × {meta['cols']} 列")

    def _init_state_for_data(self) -> None:
        """新文件：猜一个 X 列，自动加最多 2 条曲线，让窗口别空着。"""
        cols = list(self.df.columns)
        kind = {c: column_kind(self.df[c]) for c in cols}
        numeric = [c for c in cols if is_plottable(self.df[c])]

        # X 优先挑名字像时间的数值列，其次第一个数值列，最后第一列
        guess = None
        for c in cols:
            if kind[c] == "num" and re.search(
                    r"(time|时间|date|日期|timestamp|second|sec|秒|index|序号)", c, re.I):
                guess = c
                break
        if guess is None:
            guess = next((c for c in cols if kind[c] == "num"), cols[0])

        st = PlotState()
        st.x_col = guess
        st.sort_x = True
        for c in numeric:
            if c == guess:
                continue
            if len(st.curves) >= 2:
                break
            st.curves.append(Curve(y=c, label=c, color=PALETTE[len(st.curves)]))

        st.xlabel = guess
        self.st = st                    # 先挂上去：_suggest_ylabel() 读的是 self.st
        self._auto_xlabel = True
        self._auto_ylabel = True
        st.ylabel = self._suggest_ylabel()
        self._sel = 0 if st.curves else None
        self._sync_vars_from_state()

    def _restore_state_after_reload(self, prev_x: str, prev_curves: List[Curve]) -> None:
        """重新读取同一个文件：尽量保留用户已经设好的曲线与标签。"""
        cols = set(self.df.columns)
        if prev_x in cols:
            self.st.x_col = prev_x
        elif not self.st.x_col or self.st.x_col not in cols:
            self._init_state_for_data()
            return
        self.st.curves = [c for c in prev_curves if c.y in cols]
        for c in self.st.curves:
            if not c.label:
                c.label = c.y
        self._sel = min(self._sel or 0, len(self.st.curves) - 1) if self.st.curves else None

    def _suggest_ylabel(self) -> str:
        vis = [c for c in self.st.curves if c.visible]
        if len(vis) == 1:
            return vis[0].y
        return "数值" if vis else ""

    # ---------------- 刷新控件 ----------------
    def _refresh_preview(self) -> None:
        t = self.preview
        t.delete(*t.get_children())
        if self.df is None:
            t.configure(columns=())
            return
        cols = list(self.df.columns)[:8]
        t.configure(columns=cols)
        for c in cols:
            t.heading(c, text=c)
            t.column(c, width=84, anchor="w", stretch=False)
        for _, row in self.df.head(12).iterrows():
            t.insert("", "end", values=[_fmt_cell(row[c]) for c in cols])

    def _refresh_columns(self) -> None:
        if self.df is None:
            return
        cols = list(self.df.columns)
        self._cols_sig = (tuple(map(str, cols)), self.st.x_col)
        self.cmb_x.configure(values=cols)
        if self.st.x_col in cols:
            self.var_x.set(self.st.x_col)
        self.lst_y.delete(0, tk.END)
        for c in cols:
            if c == self.st.x_col:
                continue
            suffix = "" if is_plottable(self.df[c]) else "  ·非数值"
            self.lst_y.insert(tk.END, f"{c}{suffix}")

    def _maybe_refresh_columns(self) -> None:
        """只有列集合或 X 轴变了才重建候选列表——否则每次重绘都会清掉用户正在选的多选项。"""
        if self.df is None:
            return
        sig = (tuple(map(str, self.df.columns)), self.st.x_col)
        if sig != getattr(self, "_cols_sig", None):
            self._refresh_columns()

    def _sync_vars_from_state(self) -> None:
        self._guard = True
        try:
            self.var_x.set(self.st.x_col)
            self.var_title.set(self.st.title)
            self.var_xlabel.set(self.st.xlabel)
            self.var_ylabel.set(self.st.ylabel)
            self.var_y2label.set(self.st.ylabel2)
            self.var_xscale.set(dict((v, k) for k, v in SCALES)[self.st.logx and "log" or "linear"])
            self.var_yscale.set("对数" if self.st.logy else "线性")
            self.var_y2scale.set("对数" if self.st.logy2 else "线性")
            self.var_grid.set(self.st.grid)
            self.var_grid_minor.set(self.st.grid_minor)
            self.var_legend.set(dict((v, k) for k, v in LEGEND_LOCS)[self.st.legend_loc]
                                if self.st.legend_loc in dict(LEGEND_LOCS).values() else "自动(不挡线)")
            self.var_legend_ncol.set(str(self.st.legend_ncol))
            self.var_font.set(f"{self.st.font_size:g}")
            self.var_xmin.set("" if self.st.xmin is None else f"{self.st.xmin:g}")
            self.var_xmax.set("" if self.st.xmax is None else f"{self.st.xmax:g}")
            self.var_ymin.set("" if self.st.ymin is None else f"{self.st.ymin:g}")
            self.var_ymax.set("" if self.st.ymax is None else f"{self.st.ymax:g}")
            self.var_sort.set(self.st.sort_x)
            self.var_maxpts.set(str(self.st.max_points))
        finally:
            self._guard = False
        self._refresh_columns()

    def refresh_curve_tree(self, keep_sel: bool = True) -> None:
        t = self.tree
        t.delete(*t.get_children())
        for i, c in enumerate(self.st.curves):
            t.insert("", "end", iid=str(i), values=self._curve_row(c))
        if keep_sel and self._sel is not None and 0 <= self._sel < len(self.st.curves):
            t.selection_set(str(self._sel))
            t.focus(str(self._sel))
        else:
            self._sel = None
        self._load_panel()

    def _curve_row(self, c: Curve) -> Tuple[str, ...]:
        ls_label = dict((v, k) for k, v in LINESTYLES).get(c.ls, c.ls)
        return (
            "●" if c.visible else "○",
            c.display_label(),
            c.y,
            "右" if c.axis == "right" else "左",
            c.color,
            f"{ls_label} {c.lw:g}",
        )

    def _load_panel(self) -> None:
        """把选中的曲线灌进属性面板（用 _guard 防止触发回调）。"""
        c = self._current_curve()
        self._guard = True
        try:
            if c is None:
                self.var_p_name.set("")
                self.var_p_color.set(PALETTE[0])
                self.var_p_ls.set(LINESTYLES[0][0])
                self.var_p_lw.set("1.8")
                self.var_p_marker.set(MARKERS[0][0])
                self.var_p_axis.set("left")
                self.var_p_visible.set(True)
                self.var_p_scale.set("1")
                self.var_p_offset.set("0")
            else:
                self.var_p_name.set(c.label)
                self.var_p_color.set(c.color)
                self.var_p_ls.set(dict((v, k) for k, v in LINESTYLES).get(c.ls, "实线"))
                self.var_p_lw.set(f"{c.lw:g}")
                self.var_p_marker.set(
                    dict((v, k) for k, v in MARKERS).get(c.marker, "无"))
                self.var_p_axis.set(c.axis)
                self.var_p_visible.set(c.visible)
                self.var_p_scale.set(f"{c.scale:g}")
                self.var_p_offset.set(f"{c.offset:g}")
        finally:
            self._guard = False

    def _current_curve(self) -> Optional[Curve]:
        if self._sel is None or not (0 <= self._sel < len(self.st.curves)):
            return None
        return self.st.curves[self._sel]

    # ---------------- 状态同步 ----------------
    def _on_display_var(self, *args: Any) -> None:
        if self._guard:
            return
        # 用户手改了这些标签 → 不再自动覆盖
        if args and args[0] == str(self.var_xlabel):
            self._auto_xlabel = False
        if args and args[0] == str(self.var_ylabel):
            self._auto_ylabel = False
        self._pull_display()
        self.schedule()

    def _pull_display(self) -> None:
        st = self.st
        st.title = self.var_title.get().strip()
        st.xlabel = self.var_xlabel.get().strip()
        st.ylabel = self.var_ylabel.get().strip()
        st.ylabel2 = self.var_y2label.get().strip()
        st.logx = dict(SCALES).get(self.var_xscale.get(), "linear") == "log"
        st.logy = dict(SCALES).get(self.var_yscale.get(), "linear") == "log"
        st.logy2 = dict(SCALES).get(self.var_y2scale.get(), "linear") == "log"
        st.grid = bool(self.var_grid.get())
        st.grid_minor = bool(self.var_grid_minor.get())
        st.legend_loc = dict(LEGEND_LOCS).get(self.var_legend.get(), "best")
        st.legend_ncol = _to_int(self.var_legend_ncol.get(), 1, 1, 4)
        st.font_size = float(_to_int(self.var_font.get(), 11, 6, 26))
        st.sort_x = bool(self.var_sort.get())
        st.max_points = _to_int(self.var_maxpts.get(), 0, 0, 10 ** 8)
        st.xmin = _to_float(self.var_xmin.get(), None)
        st.xmax = _to_float(self.var_xmax.get(), None)
        st.ymin = _to_float(self.var_ymin.get(), None)
        st.ymax = _to_float(self.var_ymax.get(), None)
        if self.var_x.get():
            st.x_col = self.var_x.get()

    # ---------------- 曲线操作 ----------------
    def on_x_changed(self) -> None:
        st = self.st
        st.x_col = self.var_x.get()
        # X 变了，原来那条 X 自己的曲线就没意义了
        before = len(st.curves)
        st.curves = [c for c in st.curves if c.y != st.x_col]
        if len(st.curves) != before:
            self._sel = min(self._sel or 0, len(st.curves) - 1) if st.curves else None
        if self._auto_xlabel:
            self._guard = True
            self.var_xlabel.set(st.x_col)
            self._guard = False
            st.xlabel = st.x_col
        self._refresh_columns()
        self.refresh_curve_tree()
        self.schedule()

    def on_add_selected(self) -> None:
        if self.df is None:
            self.status("先打开一个 CSV")
            return
        picks = [self.lst_y.get(i) for i in self.lst_y.curselection()]
        self._add_curves([p.split("  ·非数值")[0] for p in picks])

    def on_add_all_numeric(self) -> None:
        if self.df is None:
            self.status("先打开一个 CSV")
            return
        self._add_curves([c for c in self.df.columns
                          if c != self.st.x_col and is_plottable(self.df[c])])

    def _add_curves(self, cols: Sequence[str]) -> None:
        if not cols:
            self.status("先在列表里选几列（Ctrl/Shift 可多选）")
            return
        existing = {c.y for c in self.st.curves}
        added = 0
        for col in cols:
            if not col or col in existing or col == self.st.x_col:
                continue
            self.st.curves.append(Curve(
                y=col, label=col, color=PALETTE[len(self.st.curves) % len(PALETTE)]))
            existing.add(col)
            added += 1
        if added == 0:
            self.status("这些列已经在曲线列表里了")
            return
        if self._sel is None:
            self._sel = len(self.st.curves) - added
        if self._auto_ylabel:
            self._guard = True
            self.var_ylabel.set(self._suggest_ylabel())
            self._guard = False
            self.st.ylabel = self.var_ylabel.get()
        self.refresh_curve_tree()
        self.schedule()
        self.status(f"添加了 {added} 条曲线")

    def on_select_curve(self) -> None:
        sel = self.tree.selection()
        self._sel = int(sel[0]) if sel else None
        self._load_panel()

    def on_toggle_visible(self) -> None:
        c = self._current_curve()
        if c is None:
            return
        c.visible = not c.visible
        self.refresh_curve_tree()
        self.schedule()

    def on_move_up(self) -> None:
        i = self._sel
        if i is None or i <= 0:
            return
        cs = self.st.curves
        cs[i - 1], cs[i] = cs[i], cs[i - 1]
        self._sel = i - 1
        self.refresh_curve_tree()
        self.schedule()

    def on_move_down(self) -> None:
        i = self._sel
        if i is None or i >= len(self.st.curves) - 1:
            return
        cs = self.st.curves
        cs[i + 1], cs[i] = cs[i], cs[i + 1]
        self._sel = i + 1
        self.refresh_curve_tree()
        self.schedule()

    def on_delete_curve(self) -> None:
        i = self._sel
        if i is None:
            return
        del self.st.curves[i]
        self._sel = min(i, len(self.st.curves) - 1) if self.st.curves else None
        if self._auto_ylabel:
            self._guard = True
            self.var_ylabel.set(self._suggest_ylabel())
            self._guard = False
            self.st.ylabel = self.var_ylabel.get()
        self.refresh_curve_tree()
        self.schedule()

    # ---------------- 属性面板 ----------------
    def _on_panel_name(self, *args: Any) -> None:
        if self._guard:
            return
        c = self._current_curve()
        if c is None:
            return
        c.label = self.var_p_name.get()
        i = self._sel
        if i is not None:
            self.tree.item(str(i), values=self._curve_row(c))
        self.schedule()

    def _on_panel_combo(self, *args: Any) -> None:
        if not self._guard:
            self.apply_panel()

    def _on_panel_number(self, *args: Any) -> None:
        if not self._guard:
            self.apply_panel()

    def apply_panel(self) -> None:
        c = self._current_curve()
        if c is None:
            return
        color = self.var_p_color.get().strip()
        if not is_color_like(color):
            self.status(f"颜色 {color!r} 不认识，保留原色（可写 #RRGGBB）")
            color = c.color
            self._guard = True
            self.var_p_color.set(color)
            self._guard = False
        c.color = color
        c.ls = dict(LINESTYLES).get(self.var_p_ls.get(), "-")
        c.marker = dict(MARKERS).get(self.var_p_marker.get(), "")
        c.lw = float(_to_float(self.var_p_lw.get(), c.lw) or c.lw)
        c.axis = "right" if self.var_p_axis.get() == "right" else "left"
        c.visible = bool(self.var_p_visible.get())
        c.scale = float(_to_float(self.var_p_scale.get(), 1.0) or 1.0)
        c.offset = float(_to_float(self.var_p_offset.get(), 0.0) or 0.0)
        c.label = self.var_p_name.get()
        # 只改这一行的显示，不重建整棵树：重建会让输入框里的光标跳到末尾、打断中文输入
        i = self._sel
        if i is not None:
            self.tree.item(str(i), values=self._curve_row(c))
        self.schedule()

    # ---------------- 重绘 ----------------
    def schedule(self, delay: int = 70) -> None:
        if not self.var_auto.get():
            return
        if self._redraw_job is not None:
            try:
                self.root.after_cancel(self._redraw_job)
            except Exception:
                pass
        self._redraw_job = self.root.after(delay, self.redraw)

    def force_redraw(self) -> None:
        self._redraw_job = None
        self.redraw()

    def redraw(self) -> None:
        self._redraw_job = None
        self._pull_display()
        try:
            warns = build_figure(self.fig, self.df, self.st)
        except Exception as exc:  # 兜底：画崩了也别让窗口死掉
            self.status(f"绘图出错：{exc}")
            raise
        self.canvas.draw_idle()
        self._maybe_refresh_columns()
        if warns:
            self.status(" · ".join(warns[:3]) + (" …" if len(warns) > 3 else ""))
        else:
            self.status(f"就绪 · {len(self.st.curves)} 条曲线"
                        + (f" · {self.meta.get('rows')} 行" if self.meta else ""))

    def status(self, text: str) -> None:
        self.var_status.set(text)

    # ---------------- 导出 / 配置 ----------------
    def on_export(self) -> None:
        stem = os.path.splitext(os.path.basename(self.path or "plot"))[0]
        path = filedialog.asksaveasfilename(
            parent=self.root, title="导出图片",
            defaultextension=".png",
            initialfile=f"{_safe_name(stem)}.png",
            filetypes=[("PNG 图片", "*.png"), ("SVG 矢量图", "*.svg"), ("PDF", "*.pdf")],
        )
        if not path:
            self.root.lift()
            return
        dpi = _to_int(self.var_dpi.get(), 300, 72, 1200)
        try:
            # 导出时若点了 SVG/PDF，dpi 对矢量无意义，但传了也无害
            self.fig.savefig(path, dpi=dpi, bbox_inches="tight", facecolor="white")
            self.status(f"已导出：{path}")
        except Exception as exc:
            messagebox.showerror("导出失败", str(exc), parent=self.root)
        self.root.lift()

    def on_save_config(self) -> None:
        self._pull_display()
        stem = os.path.splitext(os.path.basename(self.path or "plot"))[0]
        path = filedialog.asksaveasfilename(
            parent=self.root, title="保存绘图配置", defaultextension=".json",
            initialfile=f"{_safe_name(stem)}.csvplot.json",
            filetypes=[("绘图配置", "*.json")],
        )
        if not path:
            self.root.lift()
            return
        data = {
            "version": _CONFIG_VERSION,
            "source": self.path,
            "read": {
                "encoding": self._enc_value(),
                "sep": self._sep_value(),
                "has_header": bool(self.var_header.get()),
            },
            "state": state_to_dict(self.st),
        }
        try:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
            self.status(f"配置已保存：{path}")
        except Exception as exc:
            messagebox.showerror("保存失败", str(exc), parent=self.root)
        self.root.lift()

    def on_load_config(self) -> None:
        path = filedialog.askopenfilename(
            parent=self.root, title="载入绘图配置",
            filetypes=[("绘图配置", "*.json"), ("所有文件", "*.*")],
        )
        if not path:
            self.root.lift()
            return
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception as exc:
            messagebox.showerror("读取失败", str(exc), parent=self.root)
            self.root.lift()
            return

        read = data.get("read", {})
        self._guard = True
        try:
            rev_enc = {v: k for k, v in ENCODINGS}
            rev_sep = {v: k for k, v in SEPARATORS}
            self.var_enc.set(rev_enc.get(read.get("encoding", "auto"), ENCODINGS[0][0]))
            self.var_sep.set(rev_sep.get(read.get("sep", "auto"), SEPARATORS[0][0]))
            self.var_header.set(bool(read.get("has_header", True)))
        finally:
            self._guard = False

        src = data.get("source") or ""
        if src and os.path.exists(src):
            self.open_path(src, reset_state=False)
        elif not self.path:
            messagebox.showwarning(
                "缺数据文件",
                f"配置里记录的 CSV 不存在：\n{src}\n\n请先用「打开 CSV…」载入数据。",
                parent=self.root,
            )
        self.st = state_from_dict(data.get("state", {}))
        self._sel = 0 if self.st.curves else None
        self._sync_vars_from_state()
        self.refresh_curve_tree()
        self.redraw()
        self.status("配置已载入")
        self.root.lift()


# ======================================================================
# 7. 自检与入口
# ======================================================================

def _arg_value(argv: Sequence[str], flag: str) -> Optional[str]:
    if flag in argv:
        i = argv.index(flag)
        if i + 1 < len(argv):
            return argv[i + 1]
    return None


def run_selftest(csv_path: str, out_png: str) -> int:
    """不建窗口，走一遍「读 → 配 → 画 → 存」，用于确认数据和绘图没问题。"""
    df, meta = load_csv(csv_path)
    numeric = [c for c in df.columns if is_plottable(df[c])]
    st = PlotState(x_col=numeric[0] if numeric else df.columns[0])
    ys = [c for c in numeric if c != st.x_col][:3]
    for i, y in enumerate(ys):
        st.curves.append(Curve(y=y, label=y, color=PALETTE[i],
                               axis="right" if i == 2 and len(ys) > 2 else "left"))
    st.title = "CSV 自由绘图台 · 自检"
    st.xlabel = st.x_col
    st.ylabel = ys[0] if ys else ""
    if len(ys) > 2:
        st.ylabel2 = ys[2]
    fig = Figure(figsize=(10, 6), dpi=110)
    warns = build_figure(fig, df, st)
    fig.savefig(out_png, dpi=110, bbox_inches="tight", facecolor="white")
    picked = apply_rc()
    print(json.dumps({
        "ok": True,
        "rows": meta["rows"],
        "cols": meta["cols"],
        "encoding": meta["encoding"],
        "sep": meta["sep_label"],
        "skip_lines": meta["skip"],
        "numeric_columns": numeric,
        "curves": [c.y for c in st.curves],
        "font": picked,
        "warnings": warns,
        "out": out_png,
    }, ensure_ascii=False))
    return 0


def run_ui_selftest(csv_path: str, out_png: str) -> int:
    """建真的 Tk 窗口（但不进事件循环），确认控件树能建起来、能画、能存。"""
    if not _HAS_TK:
        print("tkinter 不可用", file=sys.stderr)
        return 2
    root = tk.Tk()
    root.withdraw()
    app = App(root, csv_path)
    root.update_idletasks()
    root.update()
    app.redraw()
    root.update()
    app.fig.savefig(out_png, dpi=110, bbox_inches="tight", facecolor="white")
    print(json.dumps({
        "ok": True,
        "axes": len(app.fig.axes),
        "curves": len(app.st.curves),
        "x_col": app.st.x_col,
        "tree_rows": len(app.tree.get_children()),
        "preview_cols": len(app.preview["columns"]),
        "out": out_png,
    }, ensure_ascii=False))
    root.destroy()
    return 0


def main(argv: Sequence[str]) -> int:
    args = list(argv)
    if "--selftest" in args:
        src = _arg_value(args, "--selftest")
        out = _arg_value(args, "--out") or "/tmp/csv_plotter_selftest.png"
        if not src:
            print("用法: csv_plotter.py --selftest data.csv [--out x.png]", file=sys.stderr)
            return 2
        return run_selftest(src, out)
    if "--ui-selftest" in args:
        src = _arg_value(args, "--ui-selftest")
        out = _arg_value(args, "--out") or "/tmp/csv_plotter_ui.png"
        if not src:
            print("用法: csv_plotter.py --ui-selftest data.csv [--out x.png]", file=sys.stderr)
            return 2
        return run_ui_selftest(src, out)

    if not _HAS_TK:
        print("缺少 tkinter：Ubuntu 上执行  sudo apt install python3-tk", file=sys.stderr)
        return 2
    if FigureCanvasTkAgg is None:
        print("缺少 matplotlib 的 Tk 后端（需要 matplotlib 与 tkinter 都装好）", file=sys.stderr)
        return 2

    tab = _arg_value(args, "--tab")
    skip = {tab} if tab else set()
    plain = [a for a in args[1:] if not a.startswith("-") and a not in skip]
    root = tk.Tk()
    app = App(root, plain[0] if plain else None)
    if tab:  # --tab curves / display：启动时停在某个标签页（截图、演示用）
        idx = {"data": 0, "curves": 1, "display": 2}.get(tab.lower())
        if idx is not None:
            app.nb.select(idx)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
