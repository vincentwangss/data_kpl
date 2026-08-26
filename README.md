# data_kpl

Tushare **开盘啦 (KaiPanLa) 题材与成分股**数据拉取与存储。

## 数据源

- `kpl_concept` — 开盘啦题材列表 (`ts_code` 形如 `000111.KP`)
- `kpl_concept_cons` — 开盘啦题材成分股 (需 **5000 积分**; 单次调用最多 3000 条)

接口文档: https://tushare.pro/document/2?doc_id=351

## 用法

```bash
pip install -r requirements.txt

# 1) 扫描每日概念列表, 构建概念并集(先跑一次, 数据更完整)
python fetch_kpl.py --start 20241014 --end 20260825 --scan

# 2) 拉取成分(支持断点续传, 重复跑自动跳过已完成日期)
python fetch_kpl.py --days 10                      # 最近 10 个交易日
python fetch_kpl.py --start 20241014 --end 20260825   # 全量历史
python fetch_kpl.py --date 20260825                # 单日
python fetch_kpl.py --start 20241014 --workers 8 --rate 8   # 调并行/限速
```

Token 设置(二选一):

```bash
export TUSHARE_TOKEN=<你的token>    # 环境变量优先
# 或
python -c "import tushare as ts; ts.set_token('<你的token>')"   # 持久化保存
```

## 输出

| 文件 | 说明 |
|---|---|
| `data/concepts.csv` | 全部题材列表(合并去重, ~350 个) |
| `data/daily/concepts_YYYYMMDD.csv` | 每个交易日的题材列表(用 `kpl_concept(trade_date=)` 获取) |
| `data/daily/concept_cons_YYYYMMDD.csv` | 每个交易日的完整成分快照 |
| `data/concept_cons_YYYYMM.csv` | 按月合并的完整成分表(如 `concept_cons_202507.csv`)。按月拆分是因为 GitHub 单文件上限 100MB, 全量合并表(4.2M行)会超限 |

月度合并表字段:
`ts_code`(题材代码)、`name`(题材名)、`con_code`(股票代码)、`con_name`(股票名)、
`trade_date`(交易日期)、`hot_num`(人气值)、`desc`(描述)。

## 说明

- 每个交易日按「交易日 × 当日概念」双重循环拉取, 保证单日成分数据完整(不受 3000 条/次上限截断)。
- **必须用每日概念列表**(`kpl_concept(trade_date=)`)而非当前快照——每日概念全集是变化的
  (从 2024 年的 ~165 个到 2026 年的 ~250 个), 用快照会漏掉约 40% 数据。
- **空洞日兜底**: 个别交易日 `kpl_concept` 返回空(如 20241015~18、20251028), 但成分数据其实存在,
  脚本会用全量概念并集兜底拉取, 不丢数据。
- 多线程并行 + 全局限速(默认 8 次/秒, 实测 ~430 次/分钟未触发限速)。
- 单日文件先写临时文件再改名, 中断重跑会自动跳过已完成日期。
- 已内置限速检测: 触发"每分钟"频率限制时自动等待 60s 重试。
