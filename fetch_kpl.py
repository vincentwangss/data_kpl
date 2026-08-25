#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
fetch_kpl.py — 拉取 tushare「开盘啦」题材与成分股数据 (kpl_concept / kpl_concept_cons)

数据说明
--------
- kpl_concept      开盘啦题材列表        (ts_code, name, hot_num, ...)
- kpl_concept_cons 开盘啦题材成分股      (ts_code, name, con_code, con_name, trade_date, hot_num, desc)
- 单次调用最多返回 3000 条, 且按 trade_date 单独查会被截断,
  因此本脚本按「交易日 × 概念」双重循环逐日拉取全量, 保证每个交易日的数据完整。

用法
----
    python fetch_kpl.py --days 10                      # 最近 10 个交易日全量
    python fetch_kpl.py --start 20260801 --end 20260825
    python fetch_kpl.py --date 20260825                # 单日
    python fetch_kpl.py --days 30 --delay 0.3          # 调整请求间隔(限速用)

输出
----
    data/concepts.csv                  题材列表(按 ts_code 去重)
    data/daily/concept_cons_YYYYMMDD.csv   每个交易日的完整成分快照
    data/concept_cons_full.csv         合并后的完整成分表(全量)
"""

import argparse
import os
import sys
import time

import pandas as pd
import tushare as ts

# ── 常量 ──────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
DAILY_DIR = os.path.join(DATA_DIR, "daily")

CONS_FIELDS = "ts_code,name,con_code,con_name,trade_date,hot_num,desc"
CONCEPT_FIELDS = "ts_code,name,hot_num,new_hot_num,up_num,down_num,flat_num,limit_up_num,limit_down_num"
RATE_LIMIT_KEYWORDS = ("每分钟", "频率", "limit", "limit", "rate", "too many")

# 交易日区间、请求间隔
DELAY_DEFAULT = 0.2        # 两次请求之间间隔(秒), 5000 积分约 500 次/分钟
RATE_SLEEP = 60            # 触发限速后等待秒数
MAX_RETRY = 4              # 单次调用最大重试次数


def ensure_dirs():
    os.makedirs(DAILY_DIR, exist_ok=True)


def get_pro():
    """返回 tushare pro 客户端。token 优先取环境变量 TUSHARE_TOKEN, 否则用已保存的。"""
    token = os.environ.get("TUSHARE_TOKEN")
    if token:
        ts.set_token(token)
    return ts.pro_api()


def fetch_concepts(pro):
    """拉取题材列表并按 ts_code 去重。"""
    df = pro.kpl_concept(fields=CONCEPT_FIELDS)
    if df is None or df.empty:
        raise RuntimeError("kpl_concept 返回空")
    # kpl_concept 返回的行里有大量重复 ts_code, 按 ts_code 去重, 保留第一行
    df = df.drop_duplicates(subset=["ts_code"]).reset_index(drop=True)
    # 只保留实际存在的列
    keep = [c for c in ["ts_code", "name", "hot_num", "new_hot_num",
                        "up_num", "down_num", "flat_num",
                        "limit_up_num", "limit_down_num"] if c in df.columns]
    return df[keep]


def trading_days(pro, start, end):
    """返回区间内实际交易日列表(YYYYMMDD)。"""
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end, is_open="1")
    if cal is None or cal.empty:
        raise RuntimeError(f"区间 {start}-{end} 无交易日")
    return sorted(cal["cal_date"].tolist())


def call_kpl_cons(pro, trade_date, ts_code):
    """调用 kpl_concept_cons, 带重试与限速处理。返回 DataFrame 或空 DataFrame。"""
    for attempt in range(1, MAX_RETRY + 1):
        try:
            df = pro.kpl_concept_cons(trade_date=trade_date, ts_code=ts_code,
                                      fields=CONS_FIELDS)
            return df if df is not None else pd.DataFrame()
        except Exception as e:
            msg = str(e)
            # 把 GBK 乱码消息转成可读文本, 便于判断限速
            try:
                msg = msg.encode("gbk", errors="replace").decode("utf-8", errors="replace")
            except Exception:
                pass
            if any(k in msg for k in RATE_LIMIT_KEYWORDS):
                print(f"    [限速] 等待 {RATE_SLEEP}s 后重试 ({attempt}/{MAX_RETRY})", flush=True)
                time.sleep(RATE_SLEEP)
                continue
            if "没有该接口权限" in msg or "积分" in msg:
                raise
            # 网络类错误: 短退避重试
            print(f"    [重试 {attempt}/{MAX_RETRY}] {msg[:100]}", flush=True)
            time.sleep(2 * attempt)
    raise RuntimeError(f"重试 {MAX_RETRY} 次仍失败: ts_code={ts_code} date={trade_date}")


def fetch_one_day(pro, trade_date, concepts):
    """拉取某交易日全部概念的成分, 返回拼接后的 DataFrame。"""
    frames = []
    for i, row in enumerate(concepts.itertuples(), 1):
        ts_code = row.ts_code
        df = call_kpl_cons(pro, trade_date, ts_code)
        if not df.empty:
            frames.append(df)
        if i % 50 == 0:
            print(f"    [{trade_date}] 概念 {i}/{len(concepts)} ...", flush=True)
        time.sleep(DELAY_DEFAULT)
    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True)
    out = out.drop_duplicates(subset=["ts_code", "con_code", "trade_date"])
    return out


def save_day(trade_date, df):
    """把单日数据写入 data/daily/ (先写临时文件再改名, 防止中断产生半个文件)。"""
    path = os.path.join(DAILY_DIR, f"concept_cons_{trade_date}.csv")
    tmp = path + ".tmp"
    df.to_csv(tmp, index=False, encoding="utf-8-sig")
    os.replace(tmp, path)
    return path


def merge_all():
    """把 data/daily/ 下所有单日文件合并成 concept_cons_full.csv。"""
    files = sorted(f for f in os.listdir(DAILY_DIR) if f.endswith(".csv"))
    if not files:
        return None
    frames = [pd.read_csv(os.path.join(DAILY_DIR, f)) for f in files]
    full = pd.concat(frames, ignore_index=True)
    full = full.drop_duplicates(subset=["ts_code", "con_code", "trade_date"])
    # trade_date 保持字符串, 避免读回时被转成整数丢前导零
    full["trade_date"] = full["trade_date"].astype(str).str.zfill(8)
    full = full.sort_values(["trade_date", "ts_code", "con_code"]).reset_index(drop=True)
    out = os.path.join(DATA_DIR, "concept_cons_full.csv")
    full.to_csv(out, index=False, encoding="utf-8-sig")
    return out, full


def parse_dates(args):
    if args.date:
        return args.date, args.date
    if args.start and args.end:
        return args.start, args.end
    # 默认最近 N 个交易日: 用 trade_cal 往前推
    end = args.end or time.strftime("%Y%m%d")
    # 粗略往前推 2x N 天覆盖周末节假日
    cal = get_pro().trade_cal(exchange="SSE", is_open="1")
    # 直接取最近 N 个交易日更稳妥
    cal = cal[cal["cal_date"] <= end].sort_values("cal_date", ascending=False)
    days = cal["cal_date"].head(args.days).tolist()
    return days[-1], end


def main():
    parser = argparse.ArgumentParser(description="拉取 tushare 开盘啦题材成分股全量数据")
    parser.add_argument("--date", help="单日 YYYYMMDD")
    parser.add_argument("--start", help="起始日 YYYYMMDD")
    parser.add_argument("--end", help="结束日 YYYYMMDD")
    parser.add_argument("--days", type=int, default=10, help="默认拉取最近 N 个交易日(默认 10)")
    parser.add_argument("--delay", type=float, default=DELAY_DEFAULT, help="请求间隔秒(默认 0.2)")
    args = parser.parse_args()

    ensure_dirs()
    pro = get_pro()

    # 1. 题材列表
    print("① 拉取题材列表 kpl_concept ...", flush=True)
    concepts = fetch_concepts(pro)
    concepts.to_csv(os.path.join(DATA_DIR, "concepts.csv"), index=False, encoding="utf-8-sig")
    print(f"   题材数: {len(concepts)}")

    # 2. 交易日
    start, end = parse_dates(args)
    days = trading_days(pro, start, end)
    print(f"② 交易日区间 {start}~{end}, 共 {len(days)} 个交易日")

    # 3. 逐日拉取
    for d in days:
        final = os.path.join(DAILY_DIR, f"concept_cons_{d}.csv")
        if os.path.exists(final):
            n = len(pd.read_csv(final))
            print(f"⏭  跳过已存在 {d} ({n} 行)", flush=True)
            continue
        print(f"③ 拉取 {d} ...", flush=True)
        df = fetch_one_day(pro, d, concepts)
        path = save_day(d, df)
        print(f"   ✓ {d} -> {len(df)} 行  {path}", flush=True)

    # 4. 合并
    merged = merge_all()
    if merged:
        out, full = merged
        print(f"\n✅ 合并完成: {out}  共 {len(full)} 行, {full['trade_date'].nunique()} 个交易日, {full['ts_code'].nunique()} 个题材, {full['con_code'].nunique()} 只股票")


if __name__ == "__main__":
    sys.exit(main())
