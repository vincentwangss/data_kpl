#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
fetch_kpl.py — 拉取 tushare「开盘啦」题材与成分股全量历史数据 (kpl_concept / kpl_concept_cons)

数据形态
--------
- kpl_concept(trade_date=X)       每日题材全集(每个交易日的概念列表是变化的, 不可用当前快照代替)
- kpl_concept_cons(trade_date, ts_code)   某交易日某题材的成分股
- 单次调用最多 3000 条, 按 trade_date 单查会被截断, 故按「交易日 × 当日概念」逐概念拉取保证完整。

用法
----
    python fetch_kpl.py --days 10                      # 最近 10 个交易日
    python fetch_kpl.py --start 20241014 --end 20260825   # 指定区间(全量历史)
    python fetch_kpl.py --date 20260825                # 单日
    python fetch_kpl.py --start 20241014 --workers 8 --rate 7   # 调并行/限速

输出
----
    data/daily/concepts_YYYYMMDD.csv          每日题材列表
    data/daily/concept_cons_YYYYMMDD.csv      每日完整成分快照
    data/concepts.csv                         全部题材列表(合并去重)
    data/concept_cons_full.csv                完整成分表(全量)
"""

import argparse
import glob
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd
import tushare as ts

# ── 常量 ──────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
DAILY_DIR = os.path.join(DATA_DIR, "daily")

CONS_FIELDS = "ts_code,name,con_code,con_name,trade_date,hot_num,desc"
CONCEPT_FIELDS = "ts_code,name,hot_num,new_hot_num,up_num,down_num,flat_num,limit_up_num,limit_down_num"
RATE_LIMIT_KEYWORDS = ("每分钟", "频率", "访问该接口", "rate limit", "too many")
RATE_SLEEP = 60            # 触发限速后等待秒数
MAX_RETRY = 5              # 单次调用最大重试次数
DELAY_DEFAULT = 0.15       # 单线程下两次请求间隔
RATE_DEFAULT = 7.0         # 全局限速: 每秒调用次数(实测 ~432/min 未触发, 上限约 500/min)
WORKERS_DEFAULT = 8


def ensure_dirs():
    os.makedirs(DAILY_DIR, exist_ok=True)


def get_pro():
    token = os.environ.get("TUSHARE_TOKEN")
    if token:
        ts.set_token(token)
    return ts.pro_api()


# ── 全局限速器(线程安全) ──────────────────────────────
class RateLimiter:
    def __init__(self, rate):
        self.min_interval = 1.0 / rate if rate > 0 else 0.0
        self.lock = threading.Lock()
        self.last = 0.0

    def wait(self):
        if self.min_interval <= 0:
            return
        with self.lock:
            now = time.time()
            gap = self.min_interval - (now - self.last)
            if gap > 0:
                time.sleep(gap)
                now = time.time()
            self.last = now


def decode_err(e):
    msg = str(e)
    try:
        msg = msg.encode("gbk", errors="replace").decode("utf-8", errors="replace")
    except Exception:
        pass
    return msg


def call_kpl(pro, limiter, api, **kwargs):
    """调用带重试与限速处理的通用函数。"""
    for attempt in range(1, MAX_RETRY + 1):
        limiter.wait()
        try:
            fn = getattr(pro, api)
            df = fn(**kwargs)
            return df if df is not None else pd.DataFrame()
        except Exception as e:
            msg = decode_err(e)
            if any(k in msg for k in RATE_LIMIT_KEYWORDS):
                print(f"    [限速] 等待 {RATE_SLEEP}s 重试 ({attempt}/{MAX_RETRY})", flush=True)
                time.sleep(RATE_SLEEP)
                continue
            if "没有该接口权限" in msg or "积分" in msg:
                raise
            print(f"    [重试 {attempt}/{MAX_RETRY}] {api} {msg[:90]}", flush=True)
            time.sleep(1.5 * attempt)
    raise RuntimeError(f"{api} 重试 {MAX_RETRY} 次仍失败: {kwargs}")


def trading_days(pro, limiter, start, end):
    cal = call_kpl(pro, limiter, "trade_cal", exchange="SSE", start_date=start, end_date=end, is_open="1")
    if cal is None or cal.empty:
        raise RuntimeError(f"区间 {start}-{end} 无交易日")
    return sorted(cal["cal_date"].tolist())


def fetch_day_concepts(pro, limiter, trade_date):
    """某交易日的题材全集。"""
    df = call_kpl(pro, limiter, "kpl_concept", trade_date=trade_date, fields=CONCEPT_FIELDS)
    if df is None or df.empty:
        return pd.DataFrame(columns=["ts_code", "name"])
    df = df.drop_duplicates(subset=["ts_code"]).reset_index(drop=True)
    keep = [c for c in ["ts_code", "name", "hot_num", "new_hot_num", "up_num",
                        "down_num", "flat_num", "limit_up_num", "limit_down_num"]
            if c in df.columns]
    return df[keep]


def fetch_one_concept(pro, limiter, trade_date, ts_code):
    df = call_kpl(pro, limiter, "kpl_concept_cons", trade_date=trade_date, ts_code=ts_code,
                  fields=CONS_FIELDS)
    if df is None or df.empty:
        return pd.DataFrame(columns=["ts_code", "name", "con_code", "con_name",
                                     "trade_date", "hot_num", "desc"])
    return df


def fetch_one_day(pro, limiter, trade_date, concepts, workers):
    """并行拉取某交易日全部概念的成分。返回 (概念列表, 成分表)。"""
    frames = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {ex.submit(fetch_one_concept, pro, limiter, trade_date, row.ts_code): row.ts_code
                   for row in concepts.itertuples()}
        done = 0
        for fut in as_completed(futures):
            done += 1
            try:
                df = fut.result()
                if not df.empty:
                    frames.append(df)
            except Exception as e:
                print(f"    [{trade_date}] {futures[fut]} 最终失败: {decode_err(e)[:80]}", flush=True)
            if done % 100 == 0:
                print(f"    [{trade_date}] 概念 {done}/{len(concepts)} ...", flush=True)
    if not frames:
        return pd.DataFrame(columns=["ts_code", "name", "con_code", "con_name",
                                     "trade_date", "hot_num", "desc"])
    out = pd.concat(frames, ignore_index=True)
    out = out.drop_duplicates(subset=["ts_code", "con_code", "trade_date"])
    return out


def save_csv(path, df):
    tmp = path + ".tmp"
    df.to_csv(tmp, index=False, encoding="utf-8-sig")
    os.replace(tmp, path)
    return path


def load_union():
    """从 data/daily/concepts_*.csv 构建概念全集 {ts_code: name}。"""
    union = {}
    for f in sorted(glob.glob(os.path.join(DAILY_DIR, "concepts_*.csv"))):
        try:
            df = pd.read_csv(f)
            for _, r in df.iterrows():
                code = r.get("ts_code")
                if pd.notna(code):
                    name = r.get("name")
                    union[str(code)] = str(name) if pd.notna(name) else str(code)
        except Exception:
            pass
    return union


def load_day_concepts(pro, limiter, trade_date):
    """读某日概念列表文件, 不存在则实时拉取并保存。"""
    path = os.path.join(DAILY_DIR, f"concepts_{trade_date}.csv")
    if os.path.exists(path):
        return pd.read_csv(path)
    concepts = fetch_day_concepts(pro, limiter, trade_date)
    save_csv(path, concepts)
    return concepts


def union_to_df(union):
    return pd.DataFrame({"ts_code": list(union.keys()), "name": list(union.values())})


def scan_all_concepts(pro, limiter, days):
    """扫描所有交易日的概念列表, 保存文件, 返回并集与空洞日列表。"""
    union = load_union()
    gap_days = []
    for i, d in enumerate(days, 1):
        concepts = fetch_day_concepts(pro, limiter, d)
        save_csv(os.path.join(DAILY_DIR, f"concepts_{d}.csv"), concepts)
        for _, r in concepts.iterrows():
            union[r["ts_code"]] = r.get("name", r["ts_code"]) if pd.notna(r.get("name")) else r["ts_code"]
        if concepts.empty:
            gap_days.append(d)
        print(f"[scan {i}/{len(days)}] {d}: {len(concepts)} 题材" + ("  ← 空洞日(成分需并集兜底)" if concepts.empty else ""), flush=True)
    print(f"\n✅ 扫描完成: 共 {len(union)} 个唯一题材, {len(gap_days)} 个空洞日: {gap_days}")
    return union


def merge_all():
    """合并 data/daily/ 下所有单日文件。按年份拆分输出(单文件超 100MB 会被 GitHub 拒收)。"""
    files = sorted(f for f in os.listdir(DAILY_DIR) if f.startswith("concept_cons_") and f.endswith(".csv"))
    if not files:
        return None

    # 合并题材列表
    concept_files = sorted(f for f in os.listdir(DAILY_DIR) if f.startswith("concepts_") and f.endswith(".csv"))
    if concept_files:
        cframes = [pd.read_csv(os.path.join(DAILY_DIR, f)) for f in concept_files]
        cdf = pd.concat(cframes, ignore_index=True).drop_duplicates(subset=["ts_code"]).reset_index(drop=True)
        save_csv(os.path.join(DATA_DIR, "concepts.csv"), cdf)

    frames = [pd.read_csv(os.path.join(DAILY_DIR, f)) for f in files]
    full = pd.concat(frames, ignore_index=True)
    full = full.drop_duplicates(subset=["ts_code", "con_code", "trade_date"])
    full["trade_date"] = full["trade_date"].astype(str).str.zfill(8)
    full = full.sort_values(["trade_date", "ts_code", "con_code"]).reset_index(drop=True)

    # 按季度拆分, 避免单文件 >100MB (GitHub 单文件上限)
    full["_qk"] = full["trade_date"].str[:4] + "Q" + ((full["trade_date"].str[4:6].astype(int) - 1) // 3 + 1).astype(str)
    keys = sorted(full["_qk"].unique())
    outs = []
    for k in keys:
        part = full[full["_qk"] == k].drop(columns="_qk").reset_index(drop=True)
        out = os.path.join(DATA_DIR, f"concept_cons_{k}.csv")
        save_csv(out, part)
        outs.append(out)
    return outs, full


def parse_dates(args):
    if args.date:
        return args.date, args.date
    if args.start and args.end:
        return args.start, args.end
    end = args.end or time.strftime("%Y%m%d")
    pro = get_pro()
    limiter = RateLimiter(RATE_DEFAULT)
    cal = call_kpl(pro, limiter, "trade_cal", exchange="SSE", is_open="1")
    cal = cal[cal["cal_date"] <= end].sort_values("cal_date", ascending=False)
    days = cal["cal_date"].head(args.days).tolist()
    return days[-1], end


def main():
    parser = argparse.ArgumentParser(description="拉取 tushare 开盘啦题材成分股全量历史数据")
    parser.add_argument("--date", help="单日 YYYYMMDD")
    parser.add_argument("--start", help="起始日 YYYYMMDD")
    parser.add_argument("--end", help="结束日 YYYYMMDD")
    parser.add_argument("--days", type=int, default=10, help="默认拉取最近 N 个交易日(默认 10)")
    parser.add_argument("--workers", type=int, default=WORKERS_DEFAULT, help="并行线程数(默认 8)")
    parser.add_argument("--rate", type=float, default=RATE_DEFAULT, help="全局限速 次/秒(默认 7)")
    parser.add_argument("--scan", action="store_true", help="只扫描每日概念列表并构建并集, 不拉成分")
    args = parser.parse_args()

    ensure_dirs()
    pro = get_pro()
    limiter = RateLimiter(args.rate)

    start, end = parse_dates(args)
    days = trading_days(pro, limiter, start, end)

    if args.scan:
        scan_all_concepts(pro, limiter, days)
        return

    print(f"① 交易日区间 {start}~{end}, 共 {len(days)} 个交易日 (workers={args.workers}, rate={args.rate}/s)")

    # 概念并集: 用于概念列表为空的空洞日兜底
    union = load_union()
    total_cons = 0
    for i, d in enumerate(days, 1):
        final = os.path.join(DAILY_DIR, f"concept_cons_{d}.csv")
        if os.path.exists(final):
            n = len(pd.read_csv(final))
            print(f"⏭  [{i}/{len(days)}] 跳过已存在 {d} ({n} 行)", flush=True)
            continue

        # 1) 当日概念全集(文件优先, 实时拉取兜底)
        concepts = load_day_concepts(pro, limiter, d)
        using_union = concepts.empty
        if using_union:
            concepts = union_to_df(union)
            print(f"② [{i}/{len(days)}] {d}: 概念列表为空, 用并集 {len(concepts)} 个题材兜底", flush=True)
        else:
            for _, r in concepts.iterrows():
                union[r["ts_code"]] = r.get("name", r["ts_code"]) if pd.notna(r.get("name")) else r["ts_code"]
            print(f"② [{i}/{len(days)}] {d}: {len(concepts)} 个题材, 开始拉成分 ...", flush=True)

        # 2) 并行拉成分
        df = fetch_one_day(pro, limiter, d, concepts, args.workers)
        save_csv(final, df)
        total_cons += len(df)
        # 成分数据里也可能带出并集之外的概念, 补充进并集
        if not df.empty:
            for _, r in df[["ts_code", "name"]].drop_duplicates().iterrows():
                union[r["ts_code"]] = r["name"] if pd.notna(r["name"]) else r["ts_code"]
        print(f"   ✓ {d} -> {len(df)} 行  {final}", flush=True)

    merged = merge_all()
    if merged:
        out, full = merged
        print(f"\n✅ 合并完成: {out}")
        print(f"   共 {len(full)} 行 | {full['trade_date'].nunique()} 个交易日 | "
              f"{full['ts_code'].nunique()} 个题材 | {full['con_code'].nunique()} 只股票")


if __name__ == "__main__":
    sys.exit(main())
