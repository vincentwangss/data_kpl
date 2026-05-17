"""
kpl_monitor.py
盘中实时监控：每分钟拉取开盘啦情绪数据，推送异动告警。

监控指标：
  - 情绪分变化（sentiment_score）
  - 涨停/跌停家数突变
  - 封板率骤降
  - 板块强度反转
  - 热门股涨停原因
"""
import logging
import os
import sys
import time
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kpl_sentiment import KPLSentimentProvider, KPLApi, Direction

try:
    from concept_sector_provider import ConceptSectorKPLProvider
    _HAS_CONCEPT_PROVIDER = True
except ImportError:
    ConceptSectorKPLProvider = None  # type: ignore
    _HAS_CONCEPT_PROVIDER = False

logging.basicConfig(level=logging.WARNING)
logger = logging.getLogger(__name__)


class SentimentMonitor:
    """盘中情绪监控器"""

    def __init__(self, interval_sec: int = 60, show_concept: bool = False,
                 use_db: bool = False):
        self.interval = interval_sec
        self.show_concept = show_concept
        self.use_db = use_db
        self.concept_counter = 0
        self.provider = KPLSentimentProvider(KPLApi())
        self.concept_provider = None
        if use_db and _HAS_CONCEPT_PROVIDER:
            try:
                self.concept_provider = ConceptSectorKPLProvider(KPLApi())
            except Exception as e:
                print(f"  概念板块数据库加载失败: {e}")

        # 上一次快照
        self.prev = {}
        self.prev_sectors = {}

    def is_trading_time(self) -> bool:
        """检查是否在交易时段"""
        now = datetime.now()
        if now.weekday() >= 5:  # 周六日
            return False
        t = now.hour * 100 + now.minute
        # 上午 9:30-11:30，下午 13:00-15:00
        if 930 <= t <= 1130:
            return True
        if 1300 <= t <= 1500:
            return True
        return False

    def check_alerts(self, sentiment, signals) -> list:
        """检查是否有异动，返回告警列表"""
        alerts = []
        if not sentiment:
            return alerts

        score = sentiment.sentiment_score
        lu = sentiment.limit_up
        ld = sentiment.limit_down
        fb = sentiment.fengban_rate

        prev_score = self.prev.get("score")
        prev_lu = self.prev.get("limit_up")
        prev_fb = self.prev.get("fengban_rate")

        # 情绪分突变 (>0.15)
        if prev_score is not None and abs(score - prev_score) > 0.15:
            direction = "好转" if score > prev_score else "恶化"
            alerts.append(f"情绪{direction}: {prev_score:+.3f} → {score:+.3f}")

        # 涨停家数激增 (>10家)
        if prev_lu is not None and abs(lu - prev_lu) >= 10:
            direction = "增加" if lu > prev_lu else "减少"
            alerts.append(f"涨停{direction}: {prev_lu} → {lu}")

        # 封板率骤降 (>10%)
        if prev_fb is not None and prev_fb - fb > 10:
            alerts.append(f"封板率骤降: {prev_fb:.1f}% → {fb:.1f}% (炸板增多)")

        # 赚钱效应转负
        if prev_score is not None and prev_score > 0 and score < 0:
            alerts.append(f"情绪转负! {prev_score:+.3f} → {score:+.3f}")

        # 跌停异常增多
        prev_ld = self.prev.get("limit_down")
        if prev_ld is not None and ld - prev_ld >= 5:
            alerts.append(f"跌停激增: {prev_ld} → {ld}")

        self.prev = {"score": score, "limit_up": lu, "limit_down": ld,
                      "fengban_rate": fb, "time": datetime.now()}
        return alerts

    def print_snapshot(self, sentiment, signals, alerts, concept_top=None):
        """打印当前快照"""
        now = datetime.now()
        d = sentiment.to_dict() if sentiment else {}

        # 标题行
        score_str = f"{d.get('sentiment_score', 0):+.3f}"
        risk = d.get("risk_level", "?")
        lu = d.get("limit_up", 0)
        ld = d.get("limit_down", 0)
        fb = d.get("fengban_rate", 0)

        line = (f"[{now:%H:%M:%S}] 情绪={score_str} 风险={risk}  "
                f"涨停={lu} 跌停={ld} 封板率={fb:.1f}%")

        if alerts:
            line += " ⚠ " + " | ".join(alerts)

        print(line)

        # 概念板块 TOP5
        if concept_top:
            parts = [f"{s['name']}{s['chg_pct']:+.1f}%" for s in concept_top[:5]]
            print(f"  ├ 概念: {' | '.join(parts)}")

        # 板块 TOP3 (来自 BaceFaceList)
        sectors = sentiment.top_sectors[:3] if sentiment else []
        if sectors:
            parts = [f"{s.name}{s.change_pct:+.1f}%" for s in sectors]
            print(f"  ├ 板块: {' | '.join(parts)}")

        # 热门股（所属板块 + 涨停原因）
        stocks = sentiment.hot_stocks[:2] if sentiment else []
        if stocks:
            parts = []
            for stk in stocks:
                info = f"{stk.name}({stk.sector})"
                if stk.reasons:
                    info += f" {'/'.join(stk.reasons[:2])}"
                parts.append(info)
            print(f"  └ 热门: {' | '.join(parts)}")

    def run_once(self):
        """执行一次采集"""
        try:
            sentiment = self.provider.get_sentiment()
            signals = self.provider.fetch(["IF", "IH", "IC", "IM"])
            alerts = self.check_alerts(sentiment, signals)

            # 概念板块强度（每5轮刷新一次）
            concept_top = []
            if self.show_concept:
                if self.concept_counter == 0:
                    # 首次运行强制刷新
                    try:
                        if self.concept_provider is not None:
                            concept_data = self.concept_provider.get_top_sectors(top_n=20, use_cache=True)
                        else:
                            concept_data = self.provider.fetch_concept_sector_strengths()
                        self._cached_concept = concept_data
                    except Exception:
                        concept_data = []
                else:
                    concept_data = getattr(self, '_cached_concept', [])
                self.concept_counter = (self.concept_counter + 1) % 5
                concept_top = concept_data[:5] if concept_data else []

            self.print_snapshot(sentiment, signals, alerts, concept_top)
            return True
        except Exception as e:
            print(f"[{datetime.now():%H:%M:%S}] 采集失败: {e}")
            return False

    def run(self):
        """持续监控"""
        print("=" * 60)
        print(f"  开盘啦盘中监控 启动 @ {datetime.now():%Y-%m-%d}")
        print(f"  采集间隔: {self.interval}s")
        print("=" * 60)

        while True:
            now = datetime.now()
            if self.is_trading_time():
                self.run_once()
            else:
                # 非交易时段，低频检查
                if now.minute % 15 == 0 and now.second < 10:
                    print(f"[{now:%H:%M}] 非交易时段，等待开盘...")

            time.sleep(self.interval)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="开盘啦盘中情绪监控")
    parser.add_argument("--interval", type=int, default=60,
                        help="采集间隔（秒）")
    parser.add_argument("--once", action="store_true",
                        help="单次运行，不循环")
    parser.add_argument("--concept", action="store_true",
                        help="显示概念板块强度（每5轮刷新）")
    parser.add_argument("--use-db", action="store_true",
                        help="使用 KPL_CACHE.db 全量 926 个概念板块")
    args = parser.parse_args()

    monitor = SentimentMonitor(interval_sec=args.interval, show_concept=args.concept,
                                use_db=args.use_db)

    if args.once:
        monitor.run_once()
        print()
        # 再输出当前信号
        provider = KPLSentimentProvider(KPLApi())
        sigs = provider.fetch(["IF", "IH", "IC", "IM"])
        for p in ["IF", "IH", "IC", "IM"]:
            s = sigs[p]
            arrow = {Direction.LONG: "↑", Direction.SHORT: "↓", Direction.FLAT: "─"}.get(s.direction, "?")
            print(f"  {p} {arrow} {s.direction.name:>5s}  conf={s.confidence:.2f}  [{s.source}]")
    else:
        try:
            monitor.run()
        except KeyboardInterrupt:
            print(f"\n[{datetime.now():%H:%M:%S}] 监控已停止")
