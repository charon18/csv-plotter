#!/usr/bin/env python3
"""t_smoke.py —— 程序化把界面点一遍，不需要人手点。

跑法（WSL 里，需要 DISPLAY；WSLg 下默认就有）：
    python3 t_smoke.py sample_data.csv

覆盖：打开 CSV → 换 X 轴 → 加曲线 → 改名 → 换右轴 → 改线宽 → 隐藏/显示 →
配置存读 round-trip → 重绘导出 → 上移/删除。任何一步不对就用 assert 炸出来。
"""
import os
import sys
import tempfile
import tkinter as tk

import csv_plotter as C


def main() -> int:
    csv_path = sys.argv[1] if len(sys.argv) > 1 else "sample_data.csv"

    root = tk.Tk()
    root.withdraw()                      # 测试时不弹窗，控件照常构造
    app = C.App(root, None)
    root.update()

    # 1) 打开文件 ------------------------------------------------------
    app.open_path(csv_path)
    root.update()
    assert app.df is not None and len(app.df) > 0, "没读进数据"
    assert app.st.curves, "打开后没自动加曲线"
    default_x = app.st.x_col
    print(f"[1] 载入 OK：{app.meta['rows']} 行 × {app.meta['cols']} 列，"
          f"X={default_x!r}，曲线={[c.y for c in app.st.curves]}")

    # 2) 换 X 轴（X 轴标签要自动跟随）----------------------------------
    target_x = next(c for c in app.df.columns
                    if c != default_x and C.column_kind(app.df[c]) == "num")
    app.var_x.set(target_x)
    app.on_x_changed()
    root.update()
    assert app.st.x_col == target_x, f"X 没切过去：{app.st.x_col!r}"
    assert app.var_xlabel.get() == target_x, "X 轴标签没自动跟随"
    print(f"[2] 换 X 轴 OK：{default_x!r} → {target_x!r}")

    # 3) 从候选里加两条还没画过的数值列 --------------------------------
    before = len(app.st.curves)
    existing = {c.y for c in app.st.curves}
    idxs = [i for i in range(app.lst_y.size())
            if "·非数值" not in app.lst_y.get(i)
            and app.lst_y.get(i).split("  ·非数值")[0] not in existing]
    assert len(idxs) >= 2, f"可加的数值列不够：{idxs}"
    app.lst_y.selection_clear(0, tk.END)
    for i in idxs[:2]:
        app.lst_y.selection_set(i)
    picked = [app.lst_y.get(i) for i in idxs[:2]]
    app.on_add_selected()
    root.update()
    assert len(app.st.curves) == before + 2, (
        f"加曲线没生效：{before} → {len(app.st.curves)}（选了 {picked}）")
    print(f"[3] 加曲线 OK：{before} → {len(app.st.curves)} 条（{picked}）")

    # 4) 选中第二条：改名、换右轴、改线宽 --------------------------------
    app.tree.selection_set("1")
    app.on_select_curve()
    root.update()
    assert app._sel == 1, f"选中行没同步：{app._sel}"
    app.var_p_name.set("我的曲线")
    root.update()
    assert app.st.curves[1].label == "我的曲线", "改名没落到 state"
    app.var_p_lw.set("2.4")
    root.update()
    assert abs(app.st.curves[1].lw - 2.4) < 1e-9, f"线宽没生效：{app.st.curves[1].lw}"
    app.var_p_axis.set("right")
    root.update()
    assert app.st.curves[1].axis == "right", "右轴没生效"
    print("[4] 改名 / 线宽 / 右轴 OK")

    # 5) 隐藏再显示 -----------------------------------------------------
    app.var_p_visible.set(False)
    root.update()
    assert app.st.curves[1].visible is False, "隐藏没生效"
    app.var_p_visible.set(True)
    root.update()
    assert app.st.curves[1].visible is True
    print("[5] 显示开关 OK")

    # 6) 配置存 → 读 round-trip -----------------------------------------
    d = C.state_to_dict(app.st)
    d["read"] = {"encoding": "auto", "sep": "auto", "has_header": True}
    st2 = C.state_from_dict(d)
    assert len(st2.curves) == len(app.st.curves), "配置读回来曲线数量不对"
    assert st2.x_col == target_x, "配置里 X 列丢了"
    assert st2.curves[1].label == "我的曲线", "配置里线名丢了"
    assert st2.curves[1].axis == "right", "配置里左右轴丢了"
    print("[6] 配置 round-trip OK")

    # 7) 重绘 + 存图 -----------------------------------------------------
    app.redraw()
    root.update()
    out = os.path.join(tempfile.gettempdir(), "t_smoke.png")
    app.fig.savefig(out, dpi=120, bbox_inches="tight", facecolor="white")
    assert os.path.getsize(out) > 5000
    print(f"[7] 重绘导出 OK：{out}（{os.path.getsize(out)} bytes）")

    # 8) 修改顺序 + 删除 -------------------------------------------------
    n = len(app.st.curves)
    app.tree.selection_set("0")
    app.on_select_curve()
    app.on_move_down()
    root.update()
    app.tree.selection_set(str(n - 1))
    app.on_select_curve()
    app.on_delete_curve()
    root.update()
    assert len(app.st.curves) == n - 1, f"删除没生效：{len(app.st.curves)}"
    print("[8] 上移 / 删除 OK")

    root.destroy()
    print("\nSMOKE OK —— 所有交互路径都通了")
    return 0


if __name__ == "__main__":
    sys.exit(main())
