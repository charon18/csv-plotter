#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成两份示例 CSV，用来试工具、也用来测「乱一点的表」能不能读。

    python3 make_sample.py

产出（就放在本文件旁边）:
    sample_data.csv        正常表：utf-8(BOM)、逗号分隔、中文表头、120 行
    sample_messy_gbk.csv   故意乱来：GBK 编码、分号分隔、前面 2 行说明文字
"""

import math
import os
import random

HERE = os.path.dirname(os.path.abspath(__file__))
random.seed(7)


def main() -> None:
    rows = []
    for t in range(0, 120):
        f = t / 119.0
        v = 4.20 - 0.55 * f - 0.06 * math.exp(-((t - 62) / 9.0) ** 2)  # 中段有个压降
        i = 0.80 + 0.45 * math.exp(-t / 28.0)
        p = v * i
        temp = 25.0 + 15.0 * f ** 1.6
        eff = 93.0 - 7.0 * f ** 2
        rows.append((
            t,
            round(v + random.uniform(-0.004, 0.004), 3),
            round(i + random.uniform(-0.006, 0.006), 3),
            round(p + random.uniform(-0.01, 0.01), 3),
            round(temp + random.uniform(-0.2, 0.2), 2),
            round(eff + random.uniform(-0.15, 0.15), 2),
        ))

    header = "时间(s),电压(V),电流(A),功率(W),温度(℃),效率(%)"
    p1 = os.path.join(HERE, "sample_data.csv")
    with open(p1, "w", encoding="utf-8-sig", newline="") as fh:
        fh.write(header + "\n")
        for r in rows:
            fh.write(",".join(str(x) for x in r) + "\n")

    # 另一份：GBK + 分号 + 说明行，用来验证「自动探测编码/分隔符/跳过前言行」
    p2 = os.path.join(HERE, "sample_messy_gbk.csv")
    with open(p2, "w", encoding="gbk", newline="") as fh:
        fh.write("实验编号;A-2026-1130\n")
        fh.write("备注;这段是说明文字，不是数据\n")
        fh.write("时间(s);电压(V);电流(A);温度(℃)\n")
        for r in rows[::4]:
            fh.write(f"{r[0]};{r[1]};{r[2]};{r[4]}\n")

    print(f"写出 {p1}  ({os.path.getsize(p1)} 字节)")
    print(f"写出 {p2}  ({os.path.getsize(p2)} 字节)")


if __name__ == "__main__":
    main()
