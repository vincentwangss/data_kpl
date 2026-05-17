"""
开盘啦 App 数据接口封装 (KPLApi)

基于 Frida SSL 抓包 + Fiddler 逆向得到，共 50+ 个接口。

使用前需要先获取自己的 Token 和 UserID（已内置默认值）。

API 架构（2026/05 发现）：
  - apphwhq.longhuvip.com   → 市场情绪/指数 (GetInfo 无需签名)
  - apphwshhq.longhuvip.com → 行情数据 (无需 ClientSign)
  - applhb.longhuvip.com    → 龙虎榜/个股数据 (无需签名)
  - applog.longhuvip.com    → 统计/埋点 (需 ClientSign)
  - apparticle.longhuvip.com → 资讯
  - appuser.longhuvip.com   → 用户相关
"""

import requests
import time
import logging
import urllib3
from typing import Optional, Dict, Any, List

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logger = logging.getLogger(__name__)

# API 端点
HOSTS = {
    "sentiment": "https://apphwhq.longhuvip.com/w1/api/index.php",       # 市场情绪
    "market":    "https://apphwshhq.longhuvip.com/w1/api/index.php",     # 行情数据
    "lhb":       "https://applhb.longhuvip.com/w1/api/index.php",        # 龙虎榜
    "log":       "https://applog.longhuvip.com/w1/api/index.php",        # 统计
    "article":   "https://apparticle.longhuvip.com/w1/api/index.php",    # 资讯
    "user":      "https://appuser.longhuvip.com/index.php",              # 用户
    "history":   "https://apphis.longhuvip.com/w1/api/index.php",        # 历史 K 线 (2026/05 发现)
}

DEFAULT_HEADERS = {
    "Content-Type": "application/x-www-form-urlencoded; charset=utf-8",
    "User-Agent": "Dalvik/2.1.0 (Linux; U; Android 9; M461Q Build/PQ3A.190605.11261621)",
    "Accept": "*/*",
    "Accept-Language": "zh-Hans-CN;q=1.0",
    "Accept-Encoding": "gzip",
    "Connection": "keep-alive",
}

DEFAULT_DEVICE_ID = "e09aecc6-82fc-390d-b228-21e22e0afb5e"


class KPLApi:
    """开盘啦数据接口封装"""

    def __init__(
        self,
        token: str = "3f062023c8e8d2c3df9c1851ac52ea86",
        userid: str = "649780",
        version: str = "5.23.0.4",
        device_id: str = DEFAULT_DEVICE_ID,
    ):
        self.token = token
        self.userid = userid
        self.version = version
        self.device_id = device_id
        self.session = requests.Session()
        self.session.headers.update(DEFAULT_HEADERS)

    # ------------------------------------------------------------
    # 基础请求
    # ------------------------------------------------------------
    def _post(
        self,
        a: str,
        c: str,
        host_key: str = "sentiment",
        apiv: str = "w44",
        extra: Optional[dict] = None,
    ) -> Dict[str, Any]:
        data = {
            "PhoneOSNew": "1",
            "DeviceID": self.device_id,
            "Token": self.token,
            "UserID": self.userid,
            "VerSion": self.version,
            "a": a,
            "c": c,
            "apiv": apiv,
        }
        if extra:
            data.update(extra)
        url = HOSTS.get(host_key, HOSTS["sentiment"])
        try:
            resp = self.session.post(url, data=data, timeout=15, verify=False)
            resp.encoding = "utf-8"
            return resp.json()
        except Exception as e:
            logger.error(f"KPLApi request failed (host={host_key}, a={a}, c={c}): {e}")
            return {"code": -1, "msg": str(e)}

    def set_auth(self, token: str, userid: str):
        self.token = token
        self.userid = userid
    def set_auth(self, token: str, userid: str):
        self.token = token
        self.userid = userid

    # ------------------------------------------------------------
    # 1. 市场情绪 (apphwhq.longhuvip.com - sentiment)
    # ------------------------------------------------------------
    def get_index_info(self) -> Dict:
        """首页行情数据 (含涨停/跌停/板块强度等)"""
        return self._post("GetInfo", "Index", host_key="sentiment",
                          extra={"View": "2,4,5,7,10"})

    def change_statistics(self) -> Dict:
        """市场情绪指标（实时）— 需要 sign 参数"""
        return self._post("change_statistics", "Index", host_key="sentiment")

    def disk_review(self, day: str) -> Dict:
        """市场情绪值 — 需要 sign 参数"""
        return self._post("DiskReview", "Index", host_key="sentiment", extra={"Day": day})

    def stock_feng_KData(self) -> Dict:
        """赚钱效应 — 需要 sign 参数"""
        return self._post("stock_feng_KData", "Stock", host_key="sentiment")

    # ...等等，以上非 GetInfo 接口需要 sign 签名，当前无法使用

    # ------------------------------------------------------------
    # 2. 龙虎榜 (applhb.longhuvip.com - 无需签名)
    # ------------------------------------------------------------
    def get_stock_list_lhb(self, st: int = 0) -> List[Dict]:
        """龙虎榜股票列表 (已验证可用)"""
        result = self._post("GetStockList", "LongHuBang", host_key="lhb",
                            extra={"st": str(st)})
        return result.get("list", [])

    def module_switch(self) -> Dict:
        """模块开关配置 (已验证可用)"""
        return self._post("ModuleSwitch", "System", host_key="lhb")

    def user_list_new(self) -> Dict:
        """用户列表"""
        return self._post("UserListNew", "Comments", host_key="lhb")

    def user_news3(self) -> Dict:
        """用户资讯"""
        return self._post("UserNews3", "UserInfo", host_key="lhb", extra={"st": "1"})

    def app_news(self) -> Dict:
        """App 资讯"""
        return self._post("AppNews", "UserInfo", host_key="lhb", extra={"st": "1"})

    def info_gr(self) -> Dict:
        """主题信息"""
        return self._post("InfoGR", "Theme", host_key="lhb")

    # ------------------------------------------------------------
    # 3. 行情 (apphwshhq.longhuvip.com - market)
    # ------------------------------------------------------------
    def get_xian_huo_list(self) -> Dict:
        """期货/现货列表"""
        return self._post("GetXianHuoList", "X", host_key="market")

    def l2_date_show_hid(self) -> Dict:
        """L2 数据显示/隐藏"""
        return self._post("L2DateShowHid", "Admin", host_key="market")

    def update_state(self) -> Dict:
        """自选股状态更新"""
        return self._post("UpdateState", "UserSelectStock", host_key="market")

    # ------------------------------------------------------------
    # 3b. 概念板块详情 (apphwshhq - 2026/05 Frida 抓包发现)
    # ------------------------------------------------------------
    def get_sector_stocks(self, sector_id: str, day: str = "") -> Dict:
        """
        获取概念板块成分股列表（Frida 验证: PlateID 参数名）。

        Frida 抓包发现该接口参数为 PlateID, 无 Day/tag 默认值。
        设置 day 参数可获取历史某日的成分股列表（通过页面日期选择器触发）。

        Returns:
            {List: [{code, name, pct_chg, ...}], ttag, errcode}
        """
        extra = {"PlateID": sector_id}
        if day:
            extra["Day"] = day
        return self._post("GetGPCPHBTS_Tag", "ZhiShuRanking", host_key="market",
                          extra=extra)

    def get_sector_detail(self, sector_id: str) -> Dict:
        """获取板块详情信息 (PlateID, Date 参数, Frida 验证)"""
        return self._post("GetPlate_Info_QJ", "ZhiShuRanking", host_key="market",
                          extra={"PlateID": sector_id, "Date": ""})

    def get_sector_parent(self, sector_id: str) -> Dict:
        """获取板块的父级分类"""
        return self._post("GetParentPlateCode", "ZhiShuL2Data", host_key="market",
                          extra={"StockID": sector_id})

    def get_sector_sub_plates(self, sector_id: str) -> Dict:
        """获取板块的子板块 (PlateID 参数, Frida 验证)"""
        return self._post("SonPlate_Info", "ZhiShuRanking", host_key="market",
                          extra={"PlateID": sector_id})

    def get_sector_volume_trend(self, sector_id: str) -> Dict:
        """板块量价趋势数据"""
        return self._post("GetVolTurIncremental", "ZhiShuL2Data", host_key="market",
                          extra={"StockID": sector_id, "Day": ""})

    def get_sector_live(self, sector_id: str) -> Dict:
        """板块实时动态 (PlateID, Date 参数, Frida 验证)"""
        return self._post("BKFenShiZhiBo", "ConceptionPoint", host_key="market",
                          extra={"PlateID": sector_id, "Date": ""})

    def get_sector_info_bkr(self, sector_id: str) -> Dict:
        """板块题材信息 (ZSCode 参数, Frida 验证)"""
        return self._post("InfoBKR", "Theme", host_key="lhb",
                          extra={"ZSCode": sector_id})

    def get_market_dashboard(self) -> Dict:
        """
        市场仪表盘（涨停委买、竞价打板、盘面力度等）。

        返回:
            JJZTWM: 涨停委买排行 [{stock_code, name, amount, pct}]
            JJYDBK: 竞价打板数据
            JJYDGG: 竞价异动个股
            PZLD:   盘面力度实时消息
        """
        return self._post("ModuleVersatile", "HomeDingPan", host_key="market")

    def get_article_title(self, stock_id: str) -> Dict:
        """获取文章标题配置"""
        return self._post("GetArtTitle", "Index", host_key="market",
                          extra={"StockID": stock_id})

    # ------------------------------------------------------------
    # 4. 其他 (applog / apparticle / appuser)
    # ------------------------------------------------------------
    def user_login(self) -> Dict:
        """用户登录统计 (需 ClientSign)"""
        return self._post("UserLogin", "DataStatistics", host_key="log",
                          extra={"PhoneOS": "1", "ClientSign": "d27b6af2156ca9ad1b50e4ff4a6a582a"})

    def cal_user_page(self) -> Dict:
        """用户页面统计"""
        return self._post("CalUserPage", "DataBat", host_key="log")

    def get_focus_msg(self) -> Dict:
        """关注消息"""
        return self._post("GetFocusMsg", "For", host_key="article")

    # ------------------------------------------------------------
    # 遗留端点 (apphwhq - 未验证，可能需要 sign)
    # ------------------------------------------------------------
    def da_ban_list(self) -> Dict:
        return self._post("da_ban_list", "Stock", host_key="sentiment")

    def get_hot_phb(self) -> Dict:
        return self._post("get_hot_phb", "Stock", host_key="sentiment")

    def real_ranking_info_hy(self) -> Dict:
        return self._post("real_ranking_info", "HY", host_key="sentiment")

    def northbound_fundsB(self) -> Dict:
        return self._post("northbound_fundsB", "Stock", host_key="sentiment")

    def get_pian_lizhi_index(self) -> Dict:
        return self._post("get_pian_lizhi_index", "Stock", host_key="sentiment")


if __name__ == "__main__":
    import json

    logging.basicConfig(level=logging.INFO)

    api = KPLApi()

    print("=" * 60)
    print("开盘啦 KPLApi 测试工具")
    print("=" * 60)
    print()

    token = input("请输入 Token（回车跳过则使用模拟数据）: ").strip()
    userid = input("请输入 UserID（回车跳过）: ").strip()

    if token and userid:
        api.set_auth(token, userid)
        print("\n--- 测试：获取首页行情 ---")
        result = api.get_index_info()
        print(json.dumps(result, ensure_ascii=False, indent=2)[:2000])

        print("\n--- 测试：市场情绪 ---")
        result = api.change_statistics()
        print(json.dumps(result, ensure_ascii=False, indent=2)[:2000])
    else:
        print("\n[提示] 未配置 Token/UserID，无法获取真实数据。")
        print()
        print("获取方式：")
        print("  1. 下载夜神/MuMu 安卓模拟器")
        print("  2. 安装 Fiddler/Charles，配置 SSL 证书")
        print("  3. 模拟器设置代理到电脑 IP:8888")
        print("  4. 打开开盘啦 App 登录并操作")
        print("  5. 在 Fiddler 中搜索 'apphwhq.longhuvip.com'")
        print("  6. 在 POST 请求的 Form Data 中找到 Token 和 UserID")
        print()
        print("然后在代码中初始化：")
        print('  api = KPLApi(token="你的Token", userid="你的UserID")')
        print('  # 或')
        print('  api.set_auth("你的Token", "你的UserID")')
