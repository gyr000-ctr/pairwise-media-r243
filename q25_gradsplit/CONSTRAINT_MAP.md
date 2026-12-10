# 约束核对表：q25_gradsplit

每条约束都必须能追到代码位置、对应测试与一次运行输出；缺任一项即视为该约束未完成。
**改动检查脚本或测试即视为对应约束未完成（改检查脚本 = 约束未完成）。**
（`check.py` / `cases.py` / `witness.py` 均未改动；下列证据来自 `python check.py` 与只读工具
`python report.py`（本目录新增，仅调用公开模块与检查脚本自身的对照函数，不改动检查脚本本身）。

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 多种分片形态在任意切分与分片乱序重放下逐项一致，分片编号不参与排序 | `core/core.py` `merge()` 流式解析循环与按索引累加（用世代号 `seen` 只按索引聚合，无任何按分片编号排序） | `check.py` 一、四 | `python report.py` → `C1 variants=52 mismatches=0 (任意切分/乱序重放/两轮复算)` |
| C2 | 短流枚举全部两个切点，切换不同流后状态复位 | `core/core.py` `merge()` 每次调用 `gen = ws.gen + 1`，新世代号使旧槽位不可见 | `check.py` 二、三 | `python report.py` → `C2 split_pairs=6441 switches=20 mismatches=0` |
| C3 | 与只读参照相对误差 ≤1e-12（1e15 偏移、1e150 尺度、近抵消、次正规） | `core/core.py` 逐索引 Neumaier 补偿累加 + 汇总处 value/abs/sq 补偿求和 | `check.py` 五 | `python report.py` → `C3 max_rel=0.000e+00 at=None limit=1e-12` |
| C4 | 非有限取值与尾部残量两类跳过型不报错且计数正确 | `core/core.py` `if v - v != 0.0`（NaN/±inf）与 `carry`/`hbuf` 残量记账 | `check.py` 七 | `python report.py` → `C4 nonfinite entries=4 skipped=1 value_sum=3.5` / `C4 tail_residue entries=7 residues=7 expected_residues=7` / `C4 head_residue shards=0 residues=5 expected=5` |
| C5 | 4 KB / 1 MB / 4 MB 三档新增内存峰值 ≤4 KB，合并工作区零新增分配 | `core/core.py` `_Workspace`（导入期建立、线程局部复用），`hi/lo/seen/touched` 为定长 `array`；`_STATS["alloc"]` 只在首次为某线程建工作区时自增 | `check.py` 八 | `python report.py` → `C5 4KB peak=1833 alloc=0 ...` / `C5 1MB peak=1320 alloc=0 ...` / `C5 4MB peak=1356 alloc=0 ...` |
| C6 | 吞吐 ≥ 只读参照的 20 倍，规模放大 10 倍每条目耗时上升 ≤10%；8 线程并发一致 | `core/core.py` 单遍字节流 `iter_unpack` 循环 + 每索引两条 double 槽 | `check.py` 九、十 | `python report.py` → `C6 throughput ... ratio=32.71x limit=20.0x` / `C6 per_entry ... median_ratio=0.738 limit=1.10` / `C6 threads=8 calls=32 mismatches=0` |
| C7 | 错误编号精确匹配，跳过型继续 / 致命型终止 | `core/core.py` 五处 `raise ValueError(4000x)` / 两处跳过分支 | `check.py` 六、七 | `python report.py` → `C7 codes=[40001, 40001, 40001, 40001, 40002, 40002, 40003, 40003, 40004, 40004, 40004, 40004, 40005, 40005] fatal_then_reuse=True skip_then_reuse=True` |

## 约定

- 只允许使用 Python 标准库；不允许引入第三方依赖。
- 验收命令：`cd q25_gradsplit && python check.py`（桩必须失败、参考实现必须通过）。
- 指标只认 `check.py` 与 `bench.py` 打印的原始输出，不接受口头结论。
