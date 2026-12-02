#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
对 XIC / TIC 在指定时间段内的信号强度做积分（峰面积）。

和 xic_from_raw.py 共用同一套读取逻辑（直接读 Thermo .raw），
但只输出积分结果表，不画图。

用法
----
单个文件、单个 m/z、固定时间段：
    python xic_area.py "D:\\data\\sample.raw" --mz 58.83 --start 1.0 --end 2.0

一个文件多个 m/z（只读一次文件）：
    python xic_area.py "D:\\data\\sample.raw" --mz "118.83 390.83 400" --start 0.5 --end 2.5

整个目录的 TIC 积分：
    python xic_area.py "D:\\data\\runs" --tic --start 0.5 --end 2.5 --baseline edge

积分结果的单位是「强度 · 分钟」。--unit s 会额外给一列「强度 · 秒」。
"""

import argparse
import csv
import os
import sys

import numpy as np

import xic_from_raw as core


# ------------------------------------------------------------------ 积分
def _trapezoid(y, x):
    """梯形积分，不依赖 numpy 的 trapz/trapezoid 版本差异。"""
    if len(x) < 2:
        return 0.0
    return float(np.sum((y[1:] + y[:-1]) / 2.0 * np.diff(x)))


def integrate(x, y, method="none"):
    """
    对 y(x) 做积分。

    method 决定基线怎么取：
        none    不减基线，直接对原始强度积分
        min     减去窗口内的最小强度（最常用，能去掉恒定本底）
        edge    减去窗口首尾各若干点的平均值（适合两端都平的峰）
        linear  用首尾两点的连线当斜基线（适合基线有漂移）

    返回 (baseline 值, 减基线后的面积)。低于基线的部分按 0 计，不产生负面积。
    """
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    if len(x) < 2:
        return 0.0, 0.0

    if method == "none":
        base_curve = np.zeros_like(y)
        base_value = 0.0
    elif method == "min":
        base_value = float(np.min(y))
        base_curve = np.full_like(y, base_value)
    elif method == "edge":
        k = max(1, min(3, len(y) // 20 or 1))
        base_value = float(np.mean(np.concatenate([y[:k], y[-k:]])))
        base_curve = np.full_like(y, base_value)
    elif method == "linear":
        x0, x1 = float(x[0]), float(x[-1])
        y0, y1 = float(y[0]), float(y[-1])
        if x1 == x0:
            base_curve = np.full_like(y, y0)
        else:
            base_curve = y0 + (y1 - y0) * (x - x0) / (x1 - x0)
        base_value = float(np.mean(base_curve))
    else:
        raise ValueError(f"未知的基线方式：{method}")

    corrected = y - base_curve
    corrected = np.clip(corrected, 0.0, None)
    return base_value, _trapezoid(corrected, x)


# ------------------------------------------------------------------ 主流程
def process_file(path, args, targets, ms_mode=None):
    """读一次文件，对每个 m/z（或 TIC）积分。返回结果行列表。"""
    readable, tmpdir = core.make_readable_path(path)
    try:
        exp = core.load_experiment(readable, centroid=args.centroid)
    finally:
        core.cleanup(tmpdir)

    hist = core.level_histogram(exp)
    ms_level, level_desc = core.resolve_ms_level(hist, args.ms_level)
    window = (args.start, args.end)

    results = []
    for mz in targets:
        rows = core.extract_trace(
            exp, mz if mz is not None else 0.0, args.tol, args.tol_type,
            "sum", ms_level, window, tic=(mz is None))

        if len(rows) < 2:
            results.append({"file": path, "mz": mz, "error": f"窗口内只有 {len(rows)} 个点"})
            continue

        x = np.array([r["RT_min"] for r in rows], dtype=float)
        y = np.array([r["intensity_sum"] for r in rows], dtype=float)

        base_value, area_min = integrate(x, y, args.baseline)

        results.append({
            "file": path,
            "mz": mz,
            "rt_start": float(x[0]),
            "rt_end": float(x[-1]),
            "n_points": len(x),
            "baseline": base_value,
            "area_min": area_min,               # 强度 · 分钟
            "area_sec": area_min * 60.0,        # 强度 · 秒
            "height": float(np.max(y)),
            "mean": float(np.mean(y)),
            "level_desc": level_desc,
        })
    return results


FIELDS = ["file", "mz", "rt_start", "rt_end", "n_points", "baseline",
          "area_min", "area_sec", "height", "mean"]


def write_summary(rows, path):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            if r.get("error"):
                continue
            w.writerow({k: r.get(k) for k in FIELDS})


def fmt_mz(mz):
    return "TIC" if mz is None else f"{mz:g}"


def main():
    ap = argparse.ArgumentParser(
        description="对 XIC / TIC 在指定时间段内的信号强度积分")
    ap.add_argument("inputs", nargs="+", help=".raw 文件、目录或通配符")
    ap.add_argument("--mz", default=None,
                    help='目标 m/z，可给多个（逗号或空格分隔）：--mz "58.83, 60.02"')
    ap.add_argument("--tic", action="store_true",
                    help="对总离子流积分（不需要 --mz）")
    ap.add_argument("--start", type=float, default=None,
                    help="积分起点（分钟），不填表示从文件开头")
    ap.add_argument("--end", type=float, default=None,
                    help="积分终点（分钟），不填表示到文件结尾")
    ap.add_argument("--baseline", choices=["none", "min", "edge", "linear"],
                    default="min",
                    help="基线方式：none 不减 / min 减窗口最小值（默认）/ "
                         "edge 减首尾均值 / linear 用首尾连线")
    ap.add_argument("--tol", type=float, default=0.01, help="m/z 容差，默认 0.01")
    ap.add_argument("--tol-type", choices=["da", "ppm"], default="da")
    ap.add_argument("--ms-level", default="auto")
    ap.add_argument("--centroid", action="store_true")
    ap.add_argument("--out", default="area_out", help="输出目录（默认 ./area_out）")
    args = ap.parse_args()

    try:
        mz_list = core.parse_mz_list(args.mz)
    except ValueError as e:
        print(f"[错误] {e}", file=sys.stderr)
        return 2

    if args.tic:
        if mz_list:
            print("[提示] 已指定 --tic，--mz 将被忽略", file=sys.stderr)
        targets = [None]
    else:
        if not mz_list:
            print("[错误] 需要 --mz，或加 --tic 对总离子流积分", file=sys.stderr)
            return 2
        targets = mz_list

    # 没填起止就覆盖整个文件
    args.start = 0.0 if args.start is None else args.start
    args.end = 1e9 if args.end is None else args.end
    if args.start >= args.end:
        print("[错误] 积分起点必须小于终点", file=sys.stderr)
        return 2

    try:
        core.load_pyopenms()
    except ImportError as e:
        print(f"[错误] {e}", file=sys.stderr)
        return 2

    files = core.collect_inputs(args.inputs)
    if not files:
        print(f"[错误] 没找到 .raw 文件：{args.inputs}", file=sys.stderr)
        return 2

    os.makedirs(args.out, exist_ok=True)

    win = f"{args.start:g} ~ {args.end:g} min"
    print(f"积分区间：{win}    基线方式：{args.baseline}")
    print(f"{'文件':<34}{'目标':>12}{'点数':>7}{'面积(强度·min)':>18}{'峰高':>12}")
    print("-" * 86)

    all_rows = []
    for path in files:
        try:
            rows = process_file(path, args, targets)
        except Exception as e:
            print(f"[失败] {os.path.basename(path)}: {type(e).__name__}: {e}")
            continue

        for r in rows:
            all_rows.append(r)
            name = os.path.basename(r["file"])
            if r.get("error"):
                print(f"{name:<34}{fmt_mz(r['mz']):>12}{'-':>7}  {r['error']}")
                continue
            print(f"{name:<34}{fmt_mz(r['mz']):>12}{r['n_points']:>7}"
                  f"{r['area_min']:>18,.3f}{r['height']:>12,.1f}")

    good = [r for r in all_rows if not r.get("error")]
    if good:
        out_csv = os.path.join(args.out, "integration_summary.csv")
        write_summary(good, out_csv)
        print(f"\n汇总表 → {out_csv}")
        print(f"共 {len(good)} 条曲线，"
              f"区间 {win}，面积单位：强度·分钟（另附 area_sec 为强度·秒）")
    else:
        print("\n没有成功积分的曲线")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
