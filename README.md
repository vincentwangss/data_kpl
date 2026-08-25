# data_kpl

Tushare **开盘啦 (KaiPanLa) 题材与成分股**数据拉取与存储。

## 数据源

- `kpl_concept` — 开盘啦题材列表 (`ts_code` 形如 `000111.KP`)
- `kpl_concept_cons` — 开盘啦题材成分股 (需 **5000 积分**; 单次调用最多 3000 条)

接口文档: https://tushare.pro/document/2?doc_id=351

## 用法

```bash
pip install -r requirements.txt

python fetch_kpl.py --days 10                      # 最近 10 个交易日全量
python fetch_kpl.py --start 20260801 --end 20260825
python fetch_kpl.py --date 20260825                # 单日
python fetch_kpl.py --days 30 --delay 0.3          # 调整请求间隔(限速)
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
| `data/concepts.csv` | 题材列表(按 `ts_code` 去重) |
| `data/daily/concept_cons_YYYYMMDD.csv` | 每个交易日的完整成分快照 |
| `data/concept_cons_full.csv` | 合并后的完整成分表(全量) |

`concept_cons_full.csv` 字段:
`ts_code`(题材代码)、`name`(题材名)、`con_code`(股票代码)、`con_name`(股票名)、
`trade_date`(交易日期)、`hot_num`(人气值)、`desc`(描述)。

## 说明

- 每个交易日按「交易日 × 概念」双重循环拉取, 保证单日成分数据完整(不受 3000 条/次上限截断)。
- 单日文件先写临时文件再改名, 中断重跑会自动跳过已完成日期。
- 已内置限速检测: 触发"每分钟"频率限制时自动等待 60s 重试。
