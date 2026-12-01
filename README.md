# CSV 自由绘图台（csv_plotter）

一个单文件、纯 Python 的 CSV 绘图小工具：**随便丢一个 CSV 进来，按表头挑 X/Y，一条线一条线地起名、调色、分左右轴**，画完直接导出图片 / 存成配置下次再打开。

- 界面：tkinter（Tk）+ matplotlib
- 运行环境：Linux（本机是 WSL2 Ubuntu-22.04，带 WSLg 图形）
- 依赖：`pandas`、`matplotlib`（tkinter 是系统自带）
- 一个文件 `csv_plotter.py` 就是全部，没有服务、没有网络、没有数据库

---

## 1. 三步跑起来

```bash
cd ~/csv-plotter            # WSL 里的运行目录
python3 csv_plotter.py                    # 直接开窗口，再从界面里打开 CSV
python3 csv_plotter.py 数据.csv            # 顺手把文件带上
python3 csv_plotter.py 数据.csv --out out.png   # 不开窗口，只出一张图
python3 csv_plotter.py 数据.csv --tab curves    # 启动就停在「曲线」页（演示/截图用）
```

没装依赖的话（一般不用，本机已经装好）：

```bash
pip3 install --user pandas matplotlib
```

生成一份示例数据（中文表头、120 行，含 GBK 脏数据版）：

```bash
python3 make_sample.py
```

---

## 2. 它到底能干什么（对照需求）

| 你要的 | 在哪 |
|---|---|
| 输入任意 CSV | 顶栏「打开 CSV…」；编码（自动/UTF-8/GBK…）、分隔符（自动/逗号/分号/Tab）、有无表头都能改，改完点「重新读取」 |
| 按表头选横坐标轴 | 「曲线」页 ① 的 X 下拉框，列出文件里所有列；文字列、日期列也能当 X（会按等距/日期刻度画） |
| 按表头选纵坐标轴 | ② 的候选列表里多选（Ctrl/Shift），点「添加所选」，或者「全部数值列」一把加进去 |
| 自由设置线名称 | ④ 选中一条曲线 → 改「图例名称」，边打边生效，图例立刻变 |
| 多条线画在同一个坐标上 | 默认就都画在同一张图、同一根左轴上 |
| 自由控制显示 | 每条曲线单独开关（○/●）、颜色、线型、线宽、点标记、缩放×、偏移+；左右两条 Y 轴可以混着来 |
| 图本身的样子 | 「显示」页：标题、X/Y 轴标签、右轴标签、线性/对数、网格、次网格、图例位置与列数、字号、坐标范围、「按 X 排序」、超大文件抽稀（>N 点等距抽样） |
| 存下来下次再用 | 顶栏「保存配置…」把 文件路径 + 读取参数 + 全部设置 存成 `.csvplot.json`；「载入配置…」一键还原（文件挪了位置会让你重新选） |
| 出图 | 「导出图片…」支持 PNG / SVG / PDF，可选 96/150/300/600 DPI |

快捷键：`Ctrl+O` 打开、`Ctrl+E` 导出图片、`Ctrl+S` 保存配置、`F5` 强制重绘、曲线表里 `Delete` 删除。

---

## 3. 界面怎么用（从上到下就是思考顺序）

**左边三个标签页**

- **数据**：文件信息、读取参数（编码/分隔符/有无表头）、前 12 行预览。
- **曲线**（主战场）
  1. 选 X 轴（换 X 会自动把「以旧 X 为 Y」的那条线去掉，避免自己画自己）
  2. Y 候选列表 → 加进下面的曲线表（重复的会自动跳过；非数值列标着 `·非数值` 也能加，画出来是空线）
  3. 曲线表 6 列：显示 ○/●、图例名称、数据列、左/右轴、颜色、线型线宽；↑↓ 调顺序、删除、双击切换显示
  4. 选中曲线的属性面板：名称（即时）、颜色（可写 `#RRGGBB`）、线型、线宽、标记、左/右轴、缩放、偏移
- **显示**：标题/轴标签/对数/网格/图例/字号/坐标范围/排序/抽稀/导出 DPI/自动重绘开关。

**右边**是图本身，底下带 matplotlib 自带工具条（缩放、平移、保存、回到原位）。

---

## 4. 代码长什么样（改之前先读这节）

文件按 7 段排，从上往下：

```
1 文件头 / 导入 / 常量（PALETTE 调色板、LINESTYLES、MARKERS、ENCODINGS、SEPARATORS、SCALES…）
2 读取层      _decode  _sniff_sep  _leading_skip  load_csv
3 取值层      column_kind  is_plottable  x_values
4 绘图层      Curve  PlotState  build_figure  state_to_dict / state_from_dict
5 界面 App    __init__  _build_vars  _build_ui  _tab_data/_tab_curves/_tab_display
              open_path  _init_state_for_data  _refresh_*  _pull_display
              on_x_changed  _add_curves  on_*  apply_panel  redraw
6 自检/命令行  run_selftest  run_ui_selftest  main
7 入口        if __name__ == "__main__"
```

两条最重要的约定：

1. **所有可变状态都在 `PlotState` 里**，控件只是它的投影。
   用户改控件 → 回调里改 `self.st` → `schedule()`（70ms 防抖）→ `redraw()`；
   `redraw()` 先 `_pull_display()` 把「显示」页的控件收回状态，再 `build_figure(fig, df, st)` 整张图重画。
2. **`build_figure` 是纯函数**：只读 `df` 和 `st`，不改界面、不弹窗，返回一串警告文字。
   所以它既能给界面用，也能在命令行里无头出图（`--selftest` 就是这么干的）。

想加功能时改哪里：

| 想做的事 | 改这里 |
|---|---|
| 改配色/线型/标记候选 | 文件头 `PALETTE` / `LINESTYLES` / `MARKERS` |
| 加一种读取方式（如 Excel） | `load_csv()`；界面里在「数据」页加按钮，走 `open_path()` 同一套后续处理 |
| 加一个「显示」开关（比如画网格底色） | `PlotState` 加字段 + `_tab_display` 加控件 + `_pull_display` 收值 + `build_figure` 用上 |
| 让 X 轴支持「分类分组」 | `x_values()` 改这一处就行，三种 X 类型（数值/日期/文字）都在里面分流 |
| 加一种导出（比如 CSV 摘要） | `on_export()` 旁边加一个回调 |

---

## 5. 自检 / 回归（改完必跑）

```bash
# 1) 无头出一张图（不需要图形界面），两种格式都要过
python3 csv_plotter.py --selftest sample_data.csv       --out /tmp/a.png
python3 csv_plotter.py --selftest sample_messy_gbk.csv  --out /tmp/b.png

# 2) 控件树自检：真的建窗口、读文件、画图、存图（要有 DISPLAY）
python3 csv_plotter.py --ui-selftest sample_data.csv --out /tmp/ui.png

# 3) 交互回归：程序化把界面点一遍（改 X / 加线 / 改名 / 换右轴 / 配置 round-trip / 删除）
python3 t_smoke.py sample_data.csv
```

`t_smoke.py` 任何一步不对就 `assert` 炸出来，改代码前先跑一遍确认基线是绿的。

---

## 6. 已知的坑（别再踩）

| 现象 | 原因 / 做法 |
|---|---|
| 中文变成方框 | matplotlib 只认到 `Noto Sans CJK JP`（.ttc 合体字只登记第一个字面）；`apply_rc()` 里就是这么设的，别改成 `Noto Sans CJK SC` |
| 负号成了方框 | `axes.unicode_minus = False`，同理别删 |
| 读进来是乱码 / 一整列塞进一个字段 | 「数据」页把编码、分隔符从「自动」手动指一下再「重新读取」；带说明前言的 CSV 会自动跳过前几行 |
| 图例挡住了线 | 「显示」页图例位置选「自动(不挡线)」 |
| 某个 Y 只有 1 个取值 | 图上会写「只有 1 个取值」而不是空白，正常现象 |
| 对数轴少了一段点 | 数据里有 <=0 的值，对数轴画不出来，状态栏会提示 |
| 文件从 Windows 复制到 WSL 后跑的是旧版 | 两边是手工双副本：改完要 `cp *.py ~/csv-plotter/`（`tools/run_selftest.sh` 里已带） |

---

## 7. 目录

```
csv_plotter.py        主程序（单文件）
make_sample.py        生成示例数据 sample_data.csv / sample_messy_gbk.csv
t_smoke.py            交互回归脚本（程序化点界面）
sample_data.csv       示例：utf-8-sig + 逗号 + 中文表头
sample_messy_gbk.csv  示例：GBK + 分号 + 前两行说明
screenshot.png        界面截图
tools/                WSL 环境检查、字体探针、同步+自检脚本
```

---

## 8. 还能往哪长

- 多文件叠加（把第二个 CSV 当新数据集画进同一张图，颜色/透明度区分）
- 曲线表里直接双击单元格改名（现在是选中后在属性面板改）
- 误差线 / 填充区间（CSV 里多给两列 y_low/y_high）
- 「预设风格」：把一套 `PlotState` 存进 `presets/`，下拉一键套用
- 导出时把「文件名 + 时间 + 行数」烧成角标水印
