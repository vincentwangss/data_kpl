"""
concept_sector_provider.py
概念板块数据提供者 — 纯开盘啦 KPL API + KPL_CACHE 数据库

数据来源：
  - KPL_CACHE.db（来自 App 的 SQLite 数据库）：926 个概念板块 name-ID 映射
  - GetTrendIncremental（apphwshhq）：板块日内实时行情，计算涨跌幅作为强度
  - GetGPCPHBTS_Tag/ZhiShuRanking（apphwshhq）：板块成分股列表（2026/05 Frida 抓包发现）
  - GetParentPlateCode/ZhiShuL2Data：板块父级分类
  - BKFenShiZhiBo/ConceptionPoint：板块异动实时信息

使用方法：
  from concept_sector_provider import ConceptSectorKPLProvider
  from kpl_api import KPLApi

  provider = ConceptSectorKPLProvider(KPLApi())
  sectors = provider.get_sector_list()          # 全量 926 板块
  top = provider.get_top_sectors(top_n=20)     # 涨跌幅 TOP20
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from kpl_api import KPLApi

logger = logging.getLogger(__name__)

# 默认 KPL_CACHE.db 路径（相对于项目根目录）
DEFAULT_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "KPL_CACHE.db")
DEFAULT_CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "concept_cache")

# Frida 提取的全量板块成分股数据（925 个板块, 42230 条记录）
SECTOR_STOCKS_JSON = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "data", "sector_stocks.json")


class ConceptSectorKPLProvider:
    """
    概念板块数据提供者 — 纯开盘啦 API + KPL_CACHE 数据库 + Frida 提取数据。

    数据来源：
      - KPL_CACHE.db: 926 个概念板块 name-ID 映射
      - data/sector_stocks.json: Frida 提取的全量 925 板块成分股（42230 条记录）
      - GetTrendIncremental: 板块日内实时行情（计算涨跌幅）
      - GetGPCPHBTS_Tag: 板块成分股 API（在线查询）

    核心能力：
      1. get_sector_list()       → 全量概念板块列表（926 个活跃板块）
      2. get_sector_strength()   → 单板块实时涨跌幅（GetTrendIncremental）
      3. get_top_sectors()       → 全板块涨跌幅排名（带本地缓存）
      4. get_sector_stocks()     → 板块成分股（JSON 缓存 + API 回退）
    """

    def __init__(
        self,
        api: KPLApi,
        db_path: str = DEFAULT_DB_PATH,
        cache_dir: str = DEFAULT_CACHE_DIR,
        sector_stocks_json: str = SECTOR_STOCKS_JSON,
    ):
        self.api = api
        self.db_path = db_path
        self.cache_dir = cache_dir
        self.sector_stocks_json = sector_stocks_json
        os.makedirs(self.cache_dir, exist_ok=True)

        self._sectors: Optional[Dict[int, dict]] = None
        self._sector_stocks_cache: Optional[Dict[str, Dict]] = None
        self._strength_cache: Dict[int, dict] = {}  # sid -> strength
        self._strength_ts: float = 0  # last strength fetch timestamp

    # ------------------------------------------------------------
    # 1. 全量概念板块列表
    # ------------------------------------------------------------

    def get_sector_list(self, force_refresh: bool = False) -> Dict[int, dict]:
        """
        获取全量活跃概念板块列表。

        缓存策略：
          - 优先从本地 JSON 缓存加载
          - 无缓存 / force_refresh → 从 KPL_CACHE.db 加载
          - 数据库也不存在 → 回退到内置的精选 70 个板块

        Returns:
            {801001: {"name": "芯片", "label_type": 1}, ...}
        """
        if self._sectors is not None and not force_refresh:
            return self._sectors

        # 尝试从 JSON 缓存加载
        cache_file = os.path.join(self.cache_dir, "sector_list.json")
        if not force_refresh and os.path.exists(cache_file):
            try:
                with open(cache_file, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                self._sectors = {int(k): v for k, v in raw.items()}
                logger.info(f"从缓存加载 {len(self._sectors)} 个概念板块")
                return self._sectors
            except Exception as e:
                logger.warning(f"缓存加载失败: {e}")

        # 从 KPL_CACHE.db 加载
        if os.path.exists(self.db_path):
            try:
                self._sectors = self._load_from_db(self.db_path)
                # 保存缓存
                with open(cache_file, "w", encoding="utf-8") as f:
                    json.dump({str(k): v for k, v in self._sectors.items()},
                              f, ensure_ascii=False, indent=2)
                logger.info(f"从数据库加载 {len(self._sectors)} 个概念板块")
                return self._sectors
            except Exception as e:
                logger.warning(f"数据库加载失败: {e}")

        # 回退到内置精选
        from kpl_sentiment import CONCEPT_SECTORS
        self._sectors = {sid: {"name": name, "label_type": 1}
                         for sid, name in CONCEPT_SECTORS.items()}
        logger.warning(f"回退到内置精选 {len(self._sectors)} 个板块")
        return self._sectors

    def _load_from_db(self, db_path: str) -> Dict[int, dict]:
        """从 KPL_CACHE.db 加载全量概念板块"""
        db = sqlite3.connect(db_path)
        db.row_factory = sqlite3.Row
        rows = db.execute(
            "SELECT ID, NAME, LABEL_TYPE FROM STOCK WHERE TYPE=1 AND IGNORE=0 ORDER BY ID"
        ).fetchall()
        db.close()

        sectors = {}
        for r in rows:
            sid_str = (r["ID"] or "").strip()
            if sid_str.isdigit():
                sid = int(sid_str)
                sectors[sid] = {
                    "name": r["NAME"],
                    "label_type": r["LABEL_TYPE"],
                }
        return sectors

    def get_sector_name(self, sector_id: int) -> str:
        """根据 ID 获取板块名称"""
        sectors = self.get_sector_list()
        info = sectors.get(sector_id)
        return info["name"] if info else f"s{sector_id}"

    # ------------------------------------------------------------
    # 2. 单板块实时强度（GetTrendIncremental）
    # ------------------------------------------------------------

    def get_sector_strength(self, sector_id: int) -> Optional[dict]:
        """
        获取某板块实时强度（涨跌幅）。

        通过 GetTrendIncremental 获取板块指数日内价量数据，计算涨跌幅。

        Returns:
            {id, name, chg_pct, preclose, last, high, volume} 或 None
        """
        name = self.get_sector_name(sector_id)
        try:
            r = self.api._post("GetTrendIncremental", "ZhiShuL2Data",
                               host_key="market",
                               extra={"StockID": str(sector_id), "Day": ""})
            if r.get("errcode") == "0" and r.get("trend"):
                trend = r["trend"]
                if trend and len(trend) > 0:
                    last = trend[-1][1]
                    pre = r.get("preclose_px", 0)
                    if pre and pre > 0:
                        chg = round((last - pre) / pre * 100, 2)
                        if abs(chg) < 50:  # 过滤异常数据
                            return {
                                "id": sector_id,
                                "name": name,
                                "chg_pct": chg,
                                "preclose": pre,
                                "last": last,
                                "high": r.get("hprice", 0),
                                "volume": r.get("sum_volume", 0),
                            }
        except Exception as e:
            logger.debug(f"获取板块强度失败 {sector_id}({name}): {e}")
        return None

    # ------------------------------------------------------------
    # 3. 全板块强度排名（耗时操作，建议配合缓存）
    # ------------------------------------------------------------

    def get_top_sectors(
        self,
        top_n: int = 20,
        use_cache: bool = True,
        cache_seconds: int = 300,
    ) -> List[dict]:
        """
        全量活跃概念板块涨跌幅排名。

        遍历所有 926 个概念板块调用 GetTrendIncremental（耗时约 2-3 分钟）。
        强烈建议启用缓存避免重复扫描。

        Args:
            top_n: 返回前 N 名（负数返回倒数）
            use_cache: 是否使用结果缓存
            cache_seconds: 缓存有效期（默认 5 分钟）

        Returns:
            [{id, name, chg_pct, preclose, last}, ...] 按涨跌幅降序
        """
        now = time.time()

        # 检查缓存
        if use_cache and self._strength_cache and (now - self._strength_ts) < cache_seconds:
            results = list(self._strength_cache.values())
            results.sort(key=lambda x: -x["chg_pct"])
            if top_n > 0:
                return results[:top_n]
            return results[top_n:]  # 负数 = 倒数

        sectors = self.get_sector_list()
        results = []
        count = 0
        total = len(sectors)

        for sid in sectors:
            strength = self.get_sector_strength(sid)
            if strength:
                self._strength_cache[sid] = strength
                results.append(strength)
            count += 1
            if count % 100 == 0:
                logger.info(f"板块扫描进度: {count}/{total}")

        self._strength_ts = now
        results.sort(key=lambda x: -x["chg_pct"])

        # 保存今日快照
        self._save_daily_snapshot(results)

        if top_n > 0:
            return results[:top_n]
        return results[top_n:]

    # ------------------------------------------------------------
    # 4. 板块成分股（Frida JSON 缓存 + API 回退）
    # ------------------------------------------------------------

    def _load_sector_stocks_from_json(self) -> Dict[str, Dict]:
        """
        从 Frida 提取的 data/sector_stocks.json 加载全量板块成分股。

        Returns:
            {"801001": {"name": "芯片", "stocks": ["002918", ...], "count": 100}, ...}
        """
        if self._sector_stocks_cache is not None:
            return self._sector_stocks_cache

        path = self.sector_stocks_json
        if not os.path.exists(path):
            logger.warning(f"板块成分股 JSON 不存在: {path}")
            self._sector_stocks_cache = {}
            return self._sector_stocks_cache

        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            self._sector_stocks_cache = raw
            logger.info(f"从 JSON 加载 {len(raw)} 个板块的成分股数据")
            return self._sector_stocks_cache
        except Exception as e:
            logger.warning(f"加载板块成分股 JSON 失败: {e}")
            self._sector_stocks_cache = {}
            return self._sector_stocks_cache

    def get_sector_stocks(self, sector_id: int, use_cache: bool = True) -> List[dict]:
        """
        获取某概念板块的成分股列表。

        数据来源优先级：
          1. Frida 提取的 JSON 缓存（data/sector_stocks.json，全天候可用）
          2. GetGPCPHBTS_Tag API 实时查询（仅交易时段有效）

        Args:
            sector_id: 概念板块 ID
            use_cache: 是否优先使用 JSON 缓存

        Returns:
            [{"code": "002918", "name": "...", ...}, ...] 或空列表
        """
        # 优先从 JSON 缓存加载
        if use_cache:
            cache = self._load_sector_stocks_from_json()
            sid_str = str(sector_id)
            if sid_str in cache:
                entry = cache[sid_str]
                codes = entry.get("stocks", [])
                name = entry.get("name", "")
                return [{"code": c, "name": name} for c in codes]

        # 回退到 API 实时查询
        try:
            r = self.api.get_sector_stocks(str(sector_id))
            if r.get("errcode") == "0":
                return r.get("List", [])
            else:
                logger.debug(f"get_sector_stocks({sector_id}): err={r.get('errcode')}")
                return []
        except Exception as e:
            logger.debug(f"get_sector_stocks({sector_id}): {e}")
            return []

    def get_stock_sectors(self, stock_code: str) -> List[str]:
        """
        查询个股所属的概念板块名称列表。

        使用 Frida JSON 缓存反向查找，高效可靠。
        实时场景建议用 PHBList 获取个股所属板块。

        Args:
            stock_code: 股票代码（如 "600000"）

        Returns:
            所属概念板块名称列表
        """
        # 优先使用 JSON 缓存反向查找
        cache = self._load_sector_stocks_from_json()
        if cache:
            sectors = self.get_sector_list()
            result = []
            for sid_str, entry in cache.items():
                if any(c.startswith(stock_code) for c in entry.get("stocks", [])):
                    info = sectors.get(int(sid_str))
                    if info:
                        result.append(info["name"])
            return result

        # 回退到 API 遍历
        sectors = self.get_sector_list()
        result = []
        for sid in sectors:
            stocks = self.get_sector_stocks(sid, use_cache=False)
            for s in stocks:
                if str(s.get("code", "")).startswith(stock_code):
                    result.append(sectors[sid]["name"])
                    break
        return result

    # ------------------------------------------------------------
    # 内部：快照存档
    # ------------------------------------------------------------

    def _save_daily_snapshot(self, results: List[dict]):
        """保存每日板块强度快照到 CSV（历史积累）"""
        try:
            today = datetime.now().strftime("%Y-%m-%d")
            snapshot_dir = os.path.join(self.cache_dir, "daily")
            os.makedirs(snapshot_dir, exist_ok=True)
            snap_file = os.path.join(snapshot_dir, f"{today}.csv")

            import csv
            file_exists = os.path.exists(snap_file)
            with open(snap_file, "a", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=["id", "name", "chg_pct", "preclose", "last", "volume", "ts"])
                if not file_exists:
                    writer.writeheader()
                ts = datetime.now().strftime("%H:%M:%S")
                for r in results:
                    r["ts"] = ts
                    writer.writerow(r)
        except Exception as e:
            logger.debug(f"保存快照失败: {e}")


# ------------------------------------------------------------
# 便捷工具：打印板块排行
# ------------------------------------------------------------

def print_top_sectors(provider: ConceptSectorKPLProvider, top_n: int = 20):
    """打印概念板块涨跌幅排行"""
    sectors = provider.get_sector_list()
    print(f"全量概念板块: {len(sectors)} 个")
    print(f"正在扫描强度排名（扫描 {len(sectors)} 个板块，约需 2-3 分钟）...")

    top = provider.get_top_sectors(top_n=top_n, use_cache=False)

    print(f"\n  ── 概念板块涨幅 TOP {top_n} ──")
    for i, s in enumerate(top, 1):
        arrow = "↑" if s["chg_pct"] > 0 else "↓" if s["chg_pct"] < 0 else "─"
        print(f"    {i:2d}. {s['name']:>10s}  {s['chg_pct']:+6.2f}% {arrow}")


# ------------------------------------------------------------
# 快捷入口：增量扫描（只扫最近新增的未命名板块）
# ------------------------------------------------------------

def update_named_sectors_from_db(db_path: str = DEFAULT_DB_PATH):
    """
    从 KPL_CACHE.db 提取全量板块名单，更新到 kpl_sentiment.py 的 CONCEPT_SECTORS。
    仅用于对照，不做自动修改。
    """
    if not os.path.exists(db_path):
        print(f"数据库不存在: {db_path}")
        return

    provider = ConceptSectorKPLProvider.__new__(ConceptSectorKPLProvider)
    sectors = provider._load_from_db(db_path)

    # 与现有的对比
    from kpl_sentiment import CONCEPT_SECTORS
    existing_ids = set(CONCEPT_SECTORS.keys())
    db_ids = set(sectors.keys())

    new_ids = db_ids - existing_ids
    removed_ids = existing_ids - db_ids

    print(f"现有精选: {len(existing_ids)} 个")
    print(f"数据库全量: {len(db_ids)} 个")
    print(f"新增: {len(new_ids)} 个")
    print(f"移除: {len(removed_ids)} 个")

    if new_ids:
        print("\n新增板块（按 ID 排序）:")
        for sid in sorted(new_ids)[:30]:
            print(f"  {sid}: {sectors[sid]['name']}")

    if removed_ids:
        print(f"\n数据库中不存在的板块（可能已停用）:")
        for sid in sorted(removed_ids)[:10]:
            print(f"  {sid}: {CONCEPT_SECTORS.get(sid, '?')}")


# ------------------------------------------------------------
# 命令行入口
# ------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    parser = argparse.ArgumentParser(description="概念板块数据提供者工具")
    parser.add_argument("--top", type=int, default=20, help="显示 TOP N 板块")
    parser.add_argument("--scan", action="store_true", help="全量扫描板块强度")
    parser.add_argument("--sid", type=int, help="查询单个板块强度")
    parser.add_argument("--list", action="store_true", help="列出全量板块")
    parser.add_argument("--compare-db", action="store_true",
                        help="对比数据库全量板块与精选板块差距")
    args = parser.parse_args()

    api = KPLApi()
    provider = ConceptSectorKPLProvider(api)

    if args.list:
        sectors = provider.get_sector_list()
        print(f"全量概念板块: {len(sectors)} 个")
        for sid in sorted(sectors.keys()):
            info = sectors[sid]
            print(f"  {sid} {info['name']}")

    elif args.sid:
        strength = provider.get_sector_strength(args.sid)
        if strength:
            print(f"{strength['name']} ({strength['id']})")
            print(f"  涨跌幅: {strength['chg_pct']:+.2f}%")
            print(f"  最新价: {strength['last']}")
            print(f"  昨收:   {strength['preclose']}")
        else:
            print(f"无法获取板块 {args.sid} 数据")

    elif args.scan:
        print_top_sectors(provider, top_n=args.top)

    elif args.compare_db:
        update_named_sectors_from_db()

    else:
        # 默认：列出概要
        sectors = provider.get_sector_list()
        print(f"概念板块总数: {len(sectors)}")
        print(f"ID 范围: {min(sectors.keys())} ~ {max(sectors.keys())}")
        print()
        print("使用 --list 查看全量")
        print("使用 --scan 扫描强度排名")
        print("使用 --sid 801001 查询单个板块")
