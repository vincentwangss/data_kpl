"""
kpl_sentiment.py
开盘啦市场情绪分析工具

基于 GetInfo 接口的行情数据，提取市场情绪指标并生成方向信号。
可独立使用（看市场情绪快照），也可作为 DirectionProvider 对接方向信号系统。

增强功能：板块强度分析、涨停原因跟踪、个股所属板块
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from kpl_api import KPLApi
from direction_signal import (
    Direction, DirectionProvider, DirectionSignal,
)

# 可选：概念板块数据提供者（通过 KPL_CACHE.db 加载全量 926 板块）
try:
    from concept_sector_provider import ConceptSectorKPLProvider
    _HAS_CONCEPT_PROVIDER = True
except ImportError:
    ConceptSectorKPLProvider = None  # type: ignore
    _HAS_CONCEPT_PROVIDER = False

logger = logging.getLogger(__name__)

# 开盘啦概念板块 ID → 名称映射（精选页展示的概念题材）
CONCEPT_SECTORS: Dict[int, str] = {
    801001: "芯片", 801002: "军工", 801003: "5G", 801004: "云计算",
    801005: "新能源", 801006: "新能源汽车", 801007: "医药", 801008: "消费电子",
    801009: "光伏", 801010: "锂电池", 801011: "风电", 801012: "储能",
    801013: "氢能源", 801014: "特高压", 801015: "智能电网",
    801016: "充电桩", 801017: "稀土", 801018: "黄金", 801019: "航运",
    801020: "军工信息化", 801022: "机器人", 801023: "AI", 801024: "大数据",
    801031: "文化传媒", 801051: "跨境电商", 801059: "字节概念",
    801118: "工业母机", 801119: "工业互联网",
    801159: "机器人概念", 801195: "券商概念", 801199: "汽车零部件",
    801235: "化工", 801273: "股权转让", 801301: "体育产业",
    801314: "ST板块", 801409: "氢氟酸", 801511: "新型工业化",
    801512: "工业4.0", 801526: "固态电池", 801589: "无人机",
    801602: "一体化压铸", 801631: "次新股", 801657: "减速器",
    801697: "光伏设备", 801784: "有机硅", 801821: "数据中心",
    801825: "液冷服务器", 801894: "低空经济", 801906: "数字水印",
    801907: "元宇宙", 801918: "数据要素", 801926: "减肥药",
    801927: "AI医疗", 801928: "智能驾驶", 801934: "PEEK材料",
    801948: "核聚变", 801960: "合成生物", 801968: "商业航天",
    801019: "物流", 801047: "钠电池", 801075: "自主可控",
    801114: "外贸", 801122: "壳资源", 801128: "国产软件",
    801132: "粤港澳", 801342: "超高清视频", 801439: "网红经济",
    801576: "石墨化", 801920: "硫化物", 801932: "海洋经济",
    803014: "海峡两岸",
}

# 申万行业板块 ID → 名称映射（行业页使用 881xxx 系列）
SHENWAN_SECTORS: Dict[int, str] = {
    881101: '种植业', 881102: '林业', 881103: '渔业', 881104: '畜牧业',
    881105: '饲料', 881106: '农产品加工', 881107: '农业综合',
    881108: '化学原料', 881109: '化学制品', 881110: '化学纤维',
    881111: '塑料', 881112: '橡胶', 881113: '钢铁', 881114: '有色金属',
    881115: '金属新材料', 881116: '非金属材料', 881117: '通用设备',
    881118: '专用设备', 881119: '仪器仪表', 881120: '金属制品',
    881121: '运输设备', 881122: '电气设备', 881123: '电子制造',
    881124: '半导体', 881125: '光学光电子', 881126: '汽车零部件',
    881127: '汽车服务', 881128: '汽车整车', 881129: '计算机设备',
    881130: '计算机应用', 881131: '白色家电', 881132: '视听器材',
    881133: '饮料制造', 881134: '食品加工', 881135: '纺织制造',
    881136: '服装家纺', 881137: '造纸', 881138: '包装印刷',
    881139: '轻工制品', 881140: '化学制药', 881141: '中药',
    881142: '生物制品', 881143: '医疗器械', 881144: '医药商业',
    881145: '电力', 881146: '燃气', 881147: '水务', 881148: '环保',
    881149: '建筑装饰', 881150: '建筑材料', 881151: '房地产',
    881152: '零售', 881153: '贸易', 881154: '酒店', 881155: '餐饮',
    881156: '旅游', 881157: '银行', 881158: '保险', 881159: '证券',
    881160: '多元金融', 881161: '物流', 881162: '航空运输',
    881163: '铁路运输', 881164: '高速公路', 881165: '港口',
    881166: '航运', 881167: '公交', 881168: '传媒', 881169: '通信服务',
    881170: '通信设备', 881171: '自动化设备', 881172: '电子化学品',
    881173: '小家电', 881174: '厨卫电器', 881175: '家电零部件',
    881176: '摩托车', 881177: '军工装备', 881178: '军工电子',
    881179: '煤炭开采', 881180: '石油加工', 881181: '石油开采',
    881182: '油服工程', 881263: '能源金属', 881264: '航空装备',
    881265: '塑料制品', 881266: '化学原料药', 881267: '医美',
    881268: '工程机械', 881269: '电池', 881270: '能源设备',
    881271: '环境治理', 881272: '专业服务', 881273: '广告营销',
    881274: '影视院线', 881275: '教育', 881276: '互联网电商',
    881277: '电机', 881278: '纺织服装', 881279: '食品饮料',
    881280: '商贸零售', 881281: '社服', 881282: '建筑建材',
    881283: '医药健康', 881284: '环保设备',
}

# 开盘啦概念板块ID → 对应指数的映射
SECTOR_TO_INDEX: Dict[int, str] = {
    # 大金融/蓝筹 → IH (上证50)
    801192: "IH",   # 银行
    801194: "IH",   # 保险
    801409: "IH",   # 银行 (同801192?)
    801159: "IH",   # 机器人概念 (也可能是IC)
    801235: "IH",   # 白酒
    801198: "IH",   # 证券
    # 科技/成长 → IC/IM (中证500/1000)
    801001: "IC",   # 芯片
    801002: "IC",   # 军工
    801003: "IC",   # 科技
    801005: "IC",   # 新能源
    801006: "IC",   # 新能源汽车
    801007: "IC",   # 医药生物
    801008: "IC",   # 消费电子
    # 周期/其他 → IF (沪深300)
    801010: "IF",   # 有色
    801015: "IF",   # 化工
    801017: "IF",   # 钢铁
    801020: "IF",   # 建筑
    801030: "IF",   # 房地产
    801031: "IF",   # 交通运输
    801040: "IF",   # 非银金融
    801041: "IF",   # 建材
}

# 涨停原因分类
REASON_CATEGORY = {
    1: "连板",      # 连板信息
    2: "题材/驱动",  # 核心题材驱动
    3: "公告",       # 公司公告
    4: "公告补充",   # 公告相关补充
    5: "行业利好",   # 行业政策利好
}


@dataclass
class HotStock:
    """热门股票（含板块和涨停原因）"""
    code: str
    name: str
    price_change_pct: float = 0.0
    sector: str = ""                # 所属板块
    lianban_info: str = ""          # 连板信息（如"8板7"）
    reasons: List[str] = field(default_factory=list)  # 涨停原因列表
    index_bias: str = ""            # 倾向的指数（IH/IF/IC/IM）

    @property
    def is_limit_up(self) -> bool:
        return abs(self.price_change_pct - 10.0) < 1.0 or \
               abs(self.price_change_pct - 20.0) < 1.0

    def __str__(self):
        base = f"{self.code} {self.name} ({self.sector}) {self.price_change_pct:+.1f}%"
        if self.lianban_info:
            base += f" [{self.lianban_info}]"
        if self.reasons:
            base += f" {'/'.join(self.reasons[:2])}"
        return base


@dataclass
class SectorStrength:
    """板块强度"""
    name: str
    change_pct: float       # 涨幅%
    sector_id: int = 0
    index_bias: str = ""    # 倾向的指数

    def __str__(self):
        return f"{self.name} {self.change_pct:+.1f}% → {self.index_bias}"


@dataclass
class MarketSentiment:
    """市场情绪快照"""
    timestamp: datetime = field(default_factory=datetime.now)

    # 涨停数据
    limit_up: int = 0            # 涨停家数
    limit_down: int = 0          # 跌停家数
    fengban_rate: float = 0.0    # 封板率 %
    zhangting_effect: float = 0.0  # 赚钱效应
    yesterday_limit_up: float = 0.0  # 昨日涨停表现 %

    # 上涨/下跌
    up_count: int = 0            # 上涨家数
    down_count: int = 0          # 下跌家数

    # 四大板块强度
    top_sectors: List[SectorStrength] = field(default_factory=list)

    # 热门个股（含板块和涨停原因）
    hot_stocks: List[HotStock] = field(default_factory=list)

    # 涨跌风向标
    top_gainers: List[HotStock] = field(default_factory=list)
    top_losers: List[HotStock] = field(default_factory=list)

    # 严重异动
    abnormal_stocks: List[HotStock] = field(default_factory=list)

    # 板块明细（完整列表）
    all_sectors: List[SectorStrength] = field(default_factory=list)

    @property
    def sentiment_score(self) -> float:
        """综合情绪得分 [-1, 1]，正=乐观，负=悲观"""
        if self.limit_up + self.limit_down == 0:
            return 0.0
        up_down_ratio = (self.limit_up - self.limit_down) / (self.limit_up + self.limit_down + 1)
        effect_score = self.zhangting_effect / 100.0
        fenban = (self.fengban_rate - 50) / 50.0 if self.fengban_rate > 0 else 0
        return (up_down_ratio * 0.4 + effect_score * 0.3 + fenban * 0.3)

    @property
    def risk_level(self) -> str:
        """风险等级: high/mid/low"""
        score = self.sentiment_score
        if score > 0.3:
            return "low"
        elif score < -0.3:
            return "high"
        return "mid"

    def sector_bias_summary(self) -> Dict[str, float]:
        """各指数倾向的板块强度汇总"""
        bias = {"IH": 0.0, "IF": 0.0, "IC": 0.0, "IM": 0.0}
        for sec in self.top_sectors:
            idx = sec.index_bias or "IF"
            bias[idx] = bias.get(idx, 0) + sec.change_pct
        return bias

    def dominant_theme(self) -> str:
        """市场主线题材（从热门个股原因中提取）"""
        theme_counter: Dict[str, int] = {}
        for stock in self.hot_stocks:
            for reason in stock.reasons:
                theme_counter[reason] = theme_counter.get(reason, 0) + 1
        sorted_themes = sorted(theme_counter.items(), key=lambda x: -x[1])
        if sorted_themes:
            return sorted_themes[0][0]
        return ""

    def to_dict(self) -> dict:
        return {
            "time": self.timestamp.strftime("%H:%M"),
            "date": self.timestamp.strftime("%Y-%m-%d"),
            "limit_up": self.limit_up,
            "limit_down": self.limit_down,
            "fengban_rate": self.fengban_rate,
            "zhangting_effect": self.zhangting_effect,
            "up_count": self.up_count,
            "down_count": self.down_count,
            "sentiment_score": round(self.sentiment_score, 3),
            "risk_level": self.risk_level,
            "sector_bias": self.sector_bias_summary(),
            "dominant_theme": self.dominant_theme(),
            "top_sectors": [f"{s.name} {s.change_pct:+.1f}%" for s in self.top_sectors[:5]],
            "hot_stocks": [str(s) for s in self.hot_stocks[:5]],
            "top_gainers": [str(s) for s in self.top_gainers[:3]],
            "top_losers": [str(s) for s in self.top_losers[:3]],
        }


# ------------------------------------------------------------------
# 开盘啦情绪提供者
# ------------------------------------------------------------------

class KPLSentimentProvider(DirectionProvider):
    """
    基于开盘啦市场情绪的方向信号提供者。

    根据市场情绪数据和板块强度，生成 IF/IH/IC/IM 的方向信号：
      - IH：关注大金融/消费板块（银行、保险、白酒）
      - IF：跟随整体市场情绪 + 周期板块
      - IC：关注科技/成长板块（芯片、军工、新能源）
      - IM：高风险偏好，需要最强的信号
    """

    def __init__(self, api: Optional[KPLApi] = None):
        self.api = api or KPLApi()

    def fetch(self, products: List[str]) -> Dict[str, DirectionSignal]:
        try:
            raw = self.api.get_index_info()
            sentiment = self._parse(raw)
            return self._to_signals(products, sentiment, raw)
        except Exception as e:
            logger.error(f"[KPL] 获取情绪数据失败: {e}")
            return {p: DirectionSignal(p, Direction.FLAT, 0.0, "kpl_error")
                    for p in products}

    def get_sentiment(self) -> Optional[MarketSentiment]:
        """获取市场情绪快照（独立使用）"""
        try:
            raw = self.api.get_index_info()
            return self._parse(raw)
        except Exception as e:
            logger.error(f"[KPL] 获取情绪失败: {e}")
            return None

    def fetch_all_sector_strengths(self) -> List[dict]:
        """
        扫描全部申万行业板块（881101-881284），返回涨幅排行。

        Returns:
            [{id, name, chg_pct, preclose, last}, ...] 按涨幅降序
        """
        sectors = []
        for sid in range(881101, 881285):
            try:
                r = self.api._post('GetTrendIncremental', 'ZhiShuL2Data',
                                   host_key='market',
                                   extra={'StockID': str(sid), 'Day': ''})
                if r.get('errcode') == '0' and r.get('trend'):
                    trend = r['trend']
                    if trend and len(trend) > 0:
                        last = trend[-1][1]
                        pre = r['preclose_px']
                        chg = round((last - pre) / pre * 100, 2)
                        sectors.append({
                            'id': sid,
                            'name': SHENWAN_SECTORS.get(sid, f"s{sid}"),
                            'chg_pct': chg,
                            'preclose': pre,
                            'last': last,
                            'high': r.get('hprice', 0),
                        })
            except Exception:
                continue
        sectors.sort(key=lambda x: -x['chg_pct'])
        return sectors

    def fetch_concept_sector_strengths(self, full_scan: bool = False,
                                         provider: Optional['ConceptSectorKPLProvider'] = None) -> List[dict]:
        """
        扫描概念板块强度。

        Args:
            full_scan: True=扫描全部 932 个概念板块ID，False=仅扫描已知名称的
            provider: ConceptSectorKPLProvider 实例（全量 926 板块）

        Returns:
            [{id, name, chg_pct, preclose, last}, ...] 按涨幅降序
        """
        if provider is not None:
            # 使用 KPL_CACHE.db 全量板块数据
            return provider.get_top_sectors(top_n=0, use_cache=False)

        if full_scan:
            sector_ids = range(801001, 803029)
        else:
            sector_ids = list(CONCEPT_SECTORS.keys())

        sectors = []
        for sid in sector_ids:
            try:
                r = self.api._post('GetTrendIncremental', 'ZhiShuL2Data',
                                   host_key='market',
                                   extra={'StockID': str(sid), 'Day': ''})
                if r.get('errcode') == '0' and r.get('trend'):
                    trend = r['trend']
                    if trend and len(trend) > 0:
                        last = trend[-1][1]
                        pre = r['preclose_px']
                        if pre and pre > 0:
                            chg = round((last - pre) / pre * 100, 2)
                            if abs(chg) < 50:  # filter out bad data
                                name = CONCEPT_SECTORS.get(sid, f"s{sid}")
                                sectors.append({
                                    'id': sid,
                                    'name': name,
                                    'chg_pct': chg,
                                    'preclose': pre,
                                    'last': last,
                                })
            except Exception:
                continue
        sectors.sort(key=lambda x: -x['chg_pct'])
        return sectors

    # ------------------------------------------------------------------

    def _parse_phb_stock(self, item: list) -> Optional[HotStock]:
        """解析 PHBList 中的热门股票"""
        try:
            code = str(item[0])
            name = str(item[1])
            pct = float(item[2]) if len(item) > 2 else 0.0
            sector = str(item[5]) if len(item) > 5 and item[5] else ""
            lianban = str(item[4]) if len(item) > 4 and item[4] else ""

            # 解析涨停原因（格式: "原因;分类|原因;分类"）
            reasons = []
            if len(item) > 6 and item[6]:
                for part in str(item[6]).split("|"):
                    parts = part.split(";")
                    if parts:
                        reasons.append(parts[0])

            # 判断指数倾向
            bias = self._sector_to_index(sector)

            return HotStock(
                code=code, name=name, price_change_pct=pct,
                sector=sector, lianban_info=lianban,
                reasons=reasons, index_bias=bias,
            )
        except (ValueError, IndexError) as e:
            logger.debug(f"解析 PHB 股票失败: {item} - {e}")
            return None

    def _sector_to_index(self, sector_name: str) -> str:
        """板块名 → 对应指数"""
        mapping = {
            "银行": "IH", "保险": "IH", "白酒": "IH", "证券": "IF",
            "房地产": "IF", "建筑": "IF", "钢铁": "IF", "有色": "IF",
            "化工": "IF", "煤炭": "IF", "石油": "IF",
            "芯片": "IC", "军工": "IC", "科技": "IC",
            "新能源": "IC", "新能源汽车": "IC", "消费电子": "IC",
            "医药": "IF", "医疗": "IF",
            "机器人": "IC", "人工智能": "IC", "AI": "IC",
            "半导体": "IC", "软件": "IC", "通信": "IC",
            "电力": "IF", "公用事业": "IF",
            "消费": "IF", "食品饮料": "IF",
        }
        for key, idx in mapping.items():
            if key in sector_name:
                return idx
        return "IF"  # 默认归到 IF

    def _parse(self, raw: dict) -> MarketSentiment:
        daban = raw.get("DaBanList", {})

        s = MarketSentiment(
            timestamp=datetime.now(),
            limit_up=int(daban.get("tZhangTing", 0)),
            limit_down=int(daban.get("tDieTing", 0)),
            fengban_rate=float(daban.get("tFengBan", 0)),
            zhangting_effect=float(daban.get("ZHQD", 0)),
            yesterday_limit_up=float(daban.get("ZRZTJ", 0)),
            up_count=int(daban.get("SZJS", 0)),
            down_count=int(daban.get("XDJS", 0)),
        )

        # 板块强度排行
        bace_face = raw.get("BaceFaceList", [])
        for item in bace_face:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                try:
                    name = str(item[0])
                    pct = float(item[1])
                    sid = int(item[2]) if len(item) > 2 else 0
                    bias = SECTOR_TO_INDEX.get(sid, self._sector_to_index(name))
                    sec = SectorStrength(name=name, change_pct=pct,
                                         sector_id=sid, index_bias=bias)
                    s.top_sectors.append(sec)
                    s.all_sectors.append(sec)
                except (ValueError, TypeError):
                    continue

        # 热门个股（含板块、涨停原因）
        phb = raw.get("PHBList", [])
        for item in phb:
            stock = self._parse_phb_stock(item)
            if stock:
                s.hot_stocks.append(stock)

        # 涨跌风向标
        cwv = raw.get("CWeatherVaneList", {})
        for key in ["SZ", "XD"]:
            items = cwv.get(key, [])
            for item in items:
                if isinstance(item, (list, tuple)) and len(item) >= 3:
                    try:
                        code = str(item[0])
                        name = str(item[1])
                        pct = float(item[2])
                        reason = str(item[3]) if len(item) > 3 and item[3] else ""
                        stock = HotStock(
                            code=code, name=name, price_change_pct=pct,
                            reasons=[reason] if reason else [],
                        )
                        if key == "SZ":
                            s.top_gainers.append(stock)
                        else:
                            s.top_losers.append(stock)
                    except (ValueError, IndexError):
                        continue

        # 严重异动
        plz = raw.get("PLZList", [])
        for item in plz:
            if isinstance(item, (list, tuple)) and len(item) >= 3:
                try:
                    stock = HotStock(
                        code=str(item[0]),
                        name=str(item[1]),
                        price_change_pct=float(item[7]) if len(item) > 7 else 0,
                        reasons=[str(item[3])] if len(item) > 3 and item[3] else [],
                    )
                    s.abnormal_stocks.append(stock)
                except (ValueError, IndexError):
                    continue

        return s

    def _to_signals(self, products: List[str],
                    sentiment: MarketSentiment,
                    raw: dict) -> Dict[str, DirectionSignal]:
        score = sentiment.sentiment_score
        sector_bias = sentiment.sector_bias_summary()
        theme = sentiment.dominant_theme()
        result = {}

        for product in products:
            if product == "IF":
                d, conf, reason = self._if_signal(score, sentiment, sector_bias, theme)
            elif product == "IH":
                d, conf, reason = self._ih_signal(score, sentiment, sector_bias, theme)
            elif product == "IC":
                d, conf, reason = self._ic_signal(score, sentiment, sector_bias, theme)
            elif product == "IM":
                d, conf, reason = self._im_signal(score, sentiment, sector_bias, theme)
            else:
                d, conf, reason = Direction.FLAT, 0.0, "unknown_product"

            result[product] = DirectionSignal(
                product=product,
                direction=d,
                confidence=conf,
                source=f"kpl:{reason}",
                metadata={
                    "sentiment_score": score,
                    "sector_bias": sector_bias,
                    "dominant_theme": theme,
                    "limit_up": sentiment.limit_up,
                    "limit_down": sentiment.limit_down,
                },
            )
        return result

    def _sector_score(self, bias_map: Dict[str, float], product: str) -> float:
        """获取某指数的板块偏多得分"""
        return bias_map.get(product, 0.0)

    def _if_signal(self, score: float, s: MarketSentiment,
                   bias: Dict[str, float], theme: str
                   ) -> Tuple[Direction, float, str]:
        """沪深300：跟随整体情绪 + 周期板块强度"""
        sector_adj = self._sector_score(bias, "IF") * 0.05  # 板块微调
        adj = score + sector_adj
        if adj > 0.2:
            return Direction.LONG, min(adj, 0.8), f"情绪{score:.2f}+IF板块{bias.get('IF',0):.1f}"
        elif adj < -0.2:
            return Direction.SHORT, min(abs(adj), 0.7), f"情绪{score:.2f}+IF板块{bias.get('IF',0):.1f}"
        return Direction.FLAT, 0.3, f"中性{score:.2f}"

    def _ih_signal(self, score: float, s: MarketSentiment,
                   bias: Dict[str, float], theme: str
                   ) -> Tuple[Direction, float, str]:
        """上证50：IH板块（银行保险白酒）强度加成，否则偏保守"""
        ih_bias = self._sector_score(bias, "IH")
        # 如果IH板块强势，可以逆势做多
        if ih_bias > 2.0:
            return Direction.LONG, min(0.6 + ih_bias * 0.02, 0.8), f"IH板块强{ih_bias:+.1f}"
        if score > 0.35:
            return Direction.LONG, min(score * 0.9, 0.7), f"偏多{score:.2f}"
        elif score < -0.15:
            return Direction.SHORT, min(abs(score) * 0.8, 0.6), f"偏空{score:.2f}"
        return Direction.FLAT, 0.2, f"中性{score:.2f}"

    def _ic_signal(self, score: float, s: MarketSentiment,
                   bias: Dict[str, float], theme: str
                   ) -> Tuple[Direction, float, str]:
        """中证500：科技/成长板块强度敏感"""
        ic_bias = self._sector_score(bias, "IC")
        adj = score + ic_bias * 0.08
        up_down_raw = (s.limit_up - s.limit_down) / max(s.limit_up + s.limit_down, 1)
        if (adj > 0.1 or ic_bias > 1.0) and up_down_raw > 0:
            return Direction.LONG, min(adj + 0.2, 0.8), f"情绪{score:.2f}+IC板块{ic_bias:+.1f}"
        elif adj < -0.2:
            return Direction.SHORT, min(abs(adj), 0.65), f"偏空{score:.2f}"
        return Direction.FLAT, 0.3, f"中性{score:.2f}"

    def _im_signal(self, score: float, s: MarketSentiment,
                   bias: Dict[str, float], theme: str
                   ) -> Tuple[Direction, float, str]:
        """中证1000：高风险偏好，需要最强的情绪+题材配合"""
        # IM对IC板块强度敏感（中证1000比中证500更偏小盘成长）
        im_bias = self._sector_score(bias, "IC")
        theme_boost = 0.1 if theme in ("芯片", "AI", "人工智能", "机器人", "新能源") else 0
        adj = score + im_bias * 0.1 + theme_boost
        if adj > 0.35:
            return Direction.LONG, min(adj, 0.75), f"情绪{score:.2f}+题材{theme}"
        elif adj < -0.25:
            return Direction.SHORT, min(abs(adj) * 0.9, 0.7), f"偏空{score:.2f}"
        return Direction.FLAT, 0.25, f"中性{score:.2f}"


# ------------------------------------------------------------------
# 快捷入口
# ------------------------------------------------------------------

def print_sentiment_report(use_db: bool = False):
    """打印市场情绪报告（含板块和涨停原因）"""
    import json
    api = KPLApi()
    provider = KPLSentimentProvider(api)
    sentiment = provider.get_sentiment()

    # 初始化 DB provider
    concept_provider = None
    if use_db and _HAS_CONCEPT_PROVIDER:
        try:
            concept_provider = ConceptSectorKPLProvider(api)
            sectors = concept_provider.get_sector_list()
            print(f"  概念板块数据库: {len(sectors)} 个（KPL_CACHE）")
        except Exception as e:
            print(f"  概念板块数据库加载失败: {e}")

    if not sentiment:
        print("[KPL] 无法获取市场数据")
        return

    d = sentiment.to_dict()

    print("=" * 56)
    print(f"  开盘啦市场情绪报告 @ {datetime.now():%Y-%m-%d %H:%M}")
    print("=" * 56)
    print(f"  综合情绪: {d['sentiment_score']:+.3f}  |  风险: {d['risk_level']}")
    print(f"  涨停: {d['limit_up']:>3d}  跌停: {d['limit_down']:>3d}  "
          f"封板率: {d['fengban_rate']:.1f}%")
    print(f"  赚钱效应: {d['zhangting_effect']:.1f}  主线题材: {d['dominant_theme']}")
    print()

    # 板块强度
    print(f"  ── 板块强度 ──")
    for sec in sentiment.top_sectors[:6]:
        arrow = "↑" if sec.change_pct > 0 else "↓"
        print(f"    {sec.name:>8s}  {sec.change_pct:+.1f}% {arrow}  → {sec.index_bias}")

    print()
    print(f"  ── 热门个股（板块 + 涨停原因）──")
    for i, stock in enumerate(sentiment.hot_stocks[:5], 1):
        print(f"    {i}. {stock}")

    print()
    print(f"  ── 风向标 ──")
    for g in sentiment.top_gainers[:3]:
        print(f"    ↑ {g.name} {g.price_change_pct:+.1f}%  [{','.join(g.reasons[:2])}]")
    for l in sentiment.top_losers[:3]:
        print(f"    ↓ {l.name} {l.price_change_pct:+.1f}%  [{','.join(l.reasons[:2])}]")

    print()
    print(f"  ── 严重异动 {len(sentiment.abnormal_stocks)} 只 ──")
    for stk in sentiment.abnormal_stocks[:3]:
        print(f"    {stk.code} {stk.name}  {'/'.join(stk.reasons[:1])}")

    # 方向信号
    signals = provider.fetch(["IF", "IH", "IC", "IM"])
    sec_bias = sentiment.sector_bias_summary()
    print(f"\n  ── 方向信号（板块倾向: {sec_bias}）──")
    for p in ["IF", "IH", "IC", "IM"]:
        sig = signals.get(p)
        if sig:
            arrow = {Direction.LONG: "↑", Direction.SHORT: "↓", Direction.FLAT: "─"}.get(
                sig.direction, "?")
            print(f"    {p} {arrow} {sig.direction.name:>5s}  "
                  f"conf={sig.confidence:.2f}  [{sig.source}]")

    # 概念板块强度扫描
    label = "概念板块强度（全量）" if concept_provider else "概念板块强度（精选）"
    print(f"\n  ── {label} ──")
    print(f"  正在扫描...")
    if concept_provider:
        concept_sec = provider.fetch_concept_sector_strengths(provider=concept_provider)
    else:
        concept_sec = provider.fetch_concept_sector_strengths()
    up = sum(1 for s in concept_sec if s['chg_pct'] > 0)
    dn = sum(1 for s in concept_sec if s['chg_pct'] < 0)
    print(f"  上涨: {up}  下跌: {dn}  总数: {len(concept_sec)}")
    print(f"  涨幅 TOP 15:")
    for i, s in enumerate(concept_sec[:15], 1):
        arrow = "↑" if s['chg_pct'] > 0 else "↓" if s['chg_pct'] < 0 else "─"
        print(f"    {i:2d}. {s['name']:>10s}  {s['chg_pct']:+6.2f}% {arrow}")
    print(f"  跌幅 TOP 5:")
    for i, s in enumerate(concept_sec[-5:], 1):
        print(f"    {i:2d}. {s['name']:>10s}  {s['chg_pct']:+6.2f}%")

    # 申万行业板块强度扫描（可选，较慢）
    print(f"\n  ── 申万行业板块强度（184个行业）──")
    print(f"  正在获取...")
    all_sec = provider.fetch_all_sector_strengths()
    up2 = sum(1 for s in all_sec if s['chg_pct'] > 0)
    dn2 = sum(1 for s in all_sec if s['chg_pct'] < 0)
    print(f"  上涨: {up2}  下跌: {dn2}  总数: {len(all_sec)}")
    print(f"  涨幅 TOP 10:")
    for i, s in enumerate(all_sec[:10], 1):
        print(f"    {i:2d}. {s['name']:>8s}  {s['chg_pct']:+6.2f}%")
    print(f"  跌幅 TOP 5:")
    for i, s in enumerate(all_sec[-5:], 1):
        print(f"    {i:2d}. {s['name']:>8s}  {s['chg_pct']:+6.2f}%")
    print("=" * 56)


if __name__ == "__main__":
    import argparse
    logging.basicConfig(level=logging.INFO)

    parser = argparse.ArgumentParser(description="开盘啦市场情绪分析")
    parser.add_argument("--full-scan", action="store_true",
                        help="全量扫描932个概念板块（较慢）")
    parser.add_argument("--use-db", type=str, nargs="?", const="KPL_CACHE.db",
                        help="使用 KPL_CACHE.db 全量概念板块（926个）")
    args = parser.parse_args()

    use_db_path = args.use_db

    if args.full_scan:
        if use_db_path and _HAS_CONCEPT_PROVIDER:
            concept_provider = ConceptSectorKPLProvider(KPLApi())
            print("使用 KPL_CACHE.db 全量概念板块扫描...")
            results = concept_provider.get_top_sectors(top_n=0, use_cache=False)
        else:
            api = KPLSentimentProvider(KPLApi())
            print("全量扫描概念板块...这需要2-3分钟")
            results = api.fetch_concept_sector_strengths(full_scan=True)
        print(f"\n共 {len(results)} 个活跃概念板块")
        print("\n涨幅 TOP 20:")
        for i, s in enumerate(results[:20], 1):
            arrow = "↑" if s['chg_pct'] > 0 else "↓" if s['chg_pct'] < 0 else "─"
            name = s['name'] if not s['name'].startswith('s') else f"[{s['id']}]"
            print(f"  {i:2d}. {name:>12s}  {s['chg_pct']:+6.2f}% {arrow}")
        print("\n跌幅 TOP 10:")
        for i, s in enumerate(results[-10:], 1):
            name = s['name'] if not s['name'].startswith('s') else f"[{s['id']}]"
            print(f"  {i:2d}. {name:>12s}  {s['chg_pct']:+6.2f}%")
    else:
        print_sentiment_report(use_db=(use_db_path is not None))
