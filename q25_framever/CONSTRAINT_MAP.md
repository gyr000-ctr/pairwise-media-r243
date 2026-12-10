# 约束核对表：q25_framever

每条约束都必须能追到代码位置、对应测试与一次运行输出；缺任一项即视为该约束未完成。
**改动检查脚本或测试即视为对应约束未完成（改检查脚本 = 约束未完成）。**

实现交付于 `core/core.py`（`core/__init__.py` 经 `from .core import *` 导出
`audit / reset_stats / stats / FrameAuditor`）。验收命令 `cd q25_framever && python check.py`
在最终代码上连续 3 次退出码 0、末行 `OK framever`（日志：`/tmp/framever_work/check_final{1,2,3}.log`）。
`check.py / cases.py / bench.py / witness.py` 均未修改（`git status` 仅 `M q25_framever/core/core.py`）。

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 三种版本、版本宽与长度宽混排、大端长度字段在任意切分下逐项一致 | 帧布局解析与校验顺序：`core/core.py:218-252`（快路径：魔数→w→版本→高位→s→hl→长度端序→40005→decl）；跨片段慢状态机 `core/core.py:307-396`、`core/core.py:345-367`；统一入口 `audit` `core/core.py:464-485`、片段推进 `feed` `core/core.py:170-199` | `check.py:199-212`（v1/v2/v3/mixed/wide × whole/byte/pairs/random2/5/1000 + 帧边界 cuts k=2,3,7，分别比对 `exact` `check.py:82-139` 与只读 `witness.audit`）；补充差分 `/tmp/framever_work/fastslow.py`（400 条流，帧组快路径 vs 逐字节慢路径逐字段相等） | `cd q25_framever && python check.py` → 退出 0，末行 `OK framever`。`python bench.py` 原始行：`case=v1 bytes=773 frames=24 valid=24 ... digest=a9e901f4`；`case=v3 bytes=543 frames=18 valid=18 ... digest=d40853e8`（v3 长度大端）；`case=mixed bytes=828 frames=28 valid=28 ... digest=be01fe1a`。差分脚本：`fast/slow differential done, fails = 0`；模糊：`python3 -I /tmp/framever_work/fuzz.py` → `CHECKS=680 FAILS=0` |
| C2 | 短流枚举全部两个切点，帧乱序重放与两轮回放结果一致 | 每次 `audit` 新建独立 `FrameAuditor`（`core/core.py:474`）；每帧完成后帧级状态全量复位 `_complete_frame` `core/core.py:448-461`；摘要为异或累积（`core/core.py:276` 快 / `:445` 慢），求和为与顺序无关的精确部分和 `_PreciseSum` `core/core.py:75-105` | `check.py:222-228`（tiny 长 77，枚举全部 `a<=b` 三片段切点共 3081 次）；`check.py:231-239`（6 次 shuffle 帧单元 + `units+units` 两轮回放比对 `exact(raw+raw)`）；并发段后的复算 `check.py:374-379` | `python check.py` 三次均 `OK framever`（任一切点/乱序不符会 `FAIL ... sys.exit(1)`）。模糊脚本含 40 组 shuffle/two-round：`CHECKS=680 FAILS=0`；长寿命实例连喂 20 条流累积账与逐条 `exact` 的 XOR/求和一致（同次 fuzz 内） |
| C3 | 与只读参照相对误差 ≤1e-12，校验摘要与字节数精确相等 | 求和 `_PreciseSum.add/value` `core/core.py:89-105`（Shewchuk two-sum 部分表 + 末尾 `math.fsum`，与 `math.fsum(全部取值)` 同舍入）；摘要 `digest ^= ck` 并在 `result` 掩码 `core/core.py:294-304`；内容字节 `length-8` `core/core.py:275` 与 `:444` | 容差比对 `check.py:142-153`（`REL=1e-12`，分母 `max(\|exp\|,1e-300)`）；病态数值 `check.py:242-246`（1e16/1/-1e16、±5e-324、±1e150、3.5、-0.0、0.1 × whole/byte/random，同时比 `exact` 与 `witness`）；独立精度 fuzz `/tmp/framever_work/psum_fuzz.py`（7012 条有限可和随机/对抗序列） | `python bench.py`：`case=numeric bytes=299 frames=10 valid=10 bad=0 skipped=0 staging=0 ms=0.013 sum=4.5999999999999996 digest=9a4bf90c`（与 `exact` 同值，check 通过）。精度 fuzz：`OK checked=7012 worst_rel=0.000e+00 bitdiff=0 maxpartials=46`；对抗序列 `[1e16,1.0,-1e16,0.1]` 得 `1.1000000000000001`，与 `math.fsum` 逐位相同 |
| C4 | 坏校验和、载荷不足 8 字节、取值非有限三类跳过型不报错且计数正确 | 分类顺序严格为 校验和→长度→有限性：快路径 `core/core.py:264-277`，慢路径 `core/core.py:428-446`；跳过只增 `bad/skipped` 后照常复位续扫（`feed` 循环 `core/core.py:189-198`） | `check.py:273-296`（badck 断言 `bad==1, valid_frames==3`；short 断言 `skipped==1, valid==1`；nanf 同；`badck+mixed` 混合）；官方证据脚本 `/tmp/framever_work/evidence_c4c7.py` | `python3 -I /tmp/framever_work/evidence_c4c7.py` 原始行：`bad-checksum stream: {'frames': 4, 'valid_frames': 3, 'content_bytes': 6, 'digest': 1589557876, 'value_sum': 13.0, 'skipped': 0, 'bad': 1}`；`short-payload stream: {'frames': 2, 'valid_frames': 1, 'content_bytes': 1, 'digest': 2795553673, 'value_sum': 2.0, 'skipped': 1, 'bad': 0}`；`non-finite stream    : {'frames': 2, 'valid_frames': 1, ..., 'skipped': 1, 'bad': 0}`。`python check.py` → `OK framever` |
| C5 | 4 KB / 1 MB / 4 MB 三档新增内存峰值与暂存峰值 ≤4 KB | 有界暂存：头部 `bytearray _hb` 至多 24 B（最大头 `16+4+4`，`core/core.py:152,313-326`），取值 `_val8` 至多 8 B（`:164,:390,:409-417`）；载荷校验和走 zlib 增量/单次 memoryview 零拷贝切片（`:260-262` 快、`:403-407` 慢），不 join 全流、不复制载荷；暂存峰值自报 `staging_peak` 并入 `stats()`（`:323-324,:416-417,:483-484`） | 资源档 `check.py:306-321`：`peak_of` 用 `tracemalloc` 测单次 `core.audit([blob])` 新增峰值并断言 `peak<=4096`、`stats()["staging"]<=4096`、`bytes==len(blob)`、`frames==got["frames"]`；测量脚本 `/tmp/framever_work/metrics.py`（复用 `check.peak_of`） | `python3 -I /tmp/framever_work/metrics.py` 原始行：`4KB        len=    4096 peak=  1533 B (limit 4096) staging=  20 bytes=4096 frames_stat=7 got_frames=7`；`1MB-slice  len=   68781 peak=  1461 B (limit 4096) staging=   0 bytes=68781 frames_stat=128 got_frames=128`；`4MB-huge   len= 4379992 peak=  1525 B (limit 4096) staging=   0 bytes=4379992 frames_stat=8192 got_frames=8192`。加严项：2.10 MB（含两个 1 MB 载荷帧）`peak=1485 B`；300 KB 逐字节切分 `peak=1441 B staging=20`。三次 `check.py` 均通过该断言 |
| C6 | 吞吐 ≥ 只读参照的 20 倍，规模放大 10 倍每帧耗时上升 ≤10%；8 线程并发一致 | 帧边界紧索引快路径 `_scan_fast` `core/core.py:201-287`（每帧仅一次 zlib + 一次 `struct.unpack_from`，无逐阶段方法编排）；统计计数器用锁保护 `_STATS_LOCK`（`core/core.py:56,61-72,480-484`），审计状态全部为调用内局部对象 | 性能闸 `check.py:323-345`（`best_pair` 交错取最小，`ratio=tb/tn>=20`；`per_frame_pair` 32 帧 shape vs 320 帧 scale，15 轮每帧比中位数 `r10<=1.10`）；稳定性 `check.py:347-379`（`Barrier(8)` 八线程各 2 轮随机切分 + 主线程复算 + 200 次高频调用）；`bench.py` 全量指标 | `python3 -I /tmp/framever_work/perf_exact.py`（与 check 同方法）原始行：`RATIO_GATE witness_best=4.8988ms core_best=0.1426ms ratio=34.36x (need >=20)`；`SCALE_GATE n_small=32 n_big=320 small=1035.0 ns/f big=999.4 ns/f median_ratio=0.9535 (need <=1.10)`；连续 3 次探针 ratio 分别 33.35/34.39/34.36。`python bench.py`：`bulk bytes=68781 frames=128 bytes_per_s=529283920` / `done`。`python check.py` 连续 3 次 `OK framever`（含八线程并发段，失败会 `fail("并发不一致...")` 退出） |
| C7 | 错误编号精确匹配，跳过型继续 / 致命型终止 | 五个唯一编号常量 `core/core.py:49-53`；快路径抛出点 `:222(40001)、:225/:231(40002)、:235(40003)、:238(40004)、:251(40005)`，慢路径镜像抛出 `:348/:351/:359/:362/:365/:381`，均为 `raise ValueError(编号)`；致命异常直接穿出 `audit`（`:474-478` 无捕获）终止本次调用；40006/40007 不抛出仅记账并继续循环 | 畸形矩阵 `check.py:248-271`（8 组畸形 × `[chunk]` 与逐字节切分，断言 `ValueError.args[0]==code`，随后 `core.audit(split(good,"byte"))` 复算）；跳过续流 `check.py:273-296`；变异码等价 fuzz 3000 组 `/tmp/framever_work/fuzz.py`（整包 vs `check.exact` 码、整包 vs 逐字节码三者一致） | `python3 -I /tmp/framever_work/evidence_c4c7.py` 原始行（16/16 OK）：`code=40001 whole -> ValueError(40001) OK`、`code=40001 byte  -> ValueError(40001) OK`；`code=40002 ...`（w=3 / vb=9 / vb=0 三处）；`code=40003 whole/byte -> ValueError(40003) OK`（w=2 hi=1 与 w=4 hi=1）；`code=40004 ... -> ValueError(40004) OK`；`code=40005 whole/byte -> ValueError(40005) OK`。变异 fuzz 汇总 `CHECKS=680 FAILS=0`（含 3000 次变异码比对，无 MUT 行）。官方 `python check.py` → `OK framever` |

## 复现实验命令

```bash
cd /home/gyr/feedback/uid80272/q25_framever
python check.py                 # 总验收：功能/精度/资源/边界/性能/稳定性 + bench，末行必须 OK framever
python bench.py                 # 七案例 + bulk 吞吐原始指标
python3 -I /tmp/framever_work/evidence_c4c7.py   # C4/C7 编号与跳过账目原始输出
python3 -I /tmp/framever_work/perf_exact.py      # C6 倍数与 10x 规模比（check 同款计时）
python3 -I /tmp/framever_work/metrics.py         # C5 tracemalloc 峰值 / staging / 倍数
python3 -I /tmp/framever_work/fuzz.py            # 680 项报告比对 + 3000 组变异错误码等价
python3 -I /tmp/framever_work/fastslow.py        # 快路径 vs 逐字节慢路径 400 流差分
```

## 约定

- 只允许使用 Python 标准库；不允许引入第三方依赖。实现仅 `import math / struct / threading / zlib`。
- 验收命令：`cd q25_framever && python check.py`（桩必须失败、参考实现必须通过）。
  桩状态下基线运行确认为 `NotImplementedError`（`core/core.py` 旧 `audit` 直接 raise）。
- 指标只认 `check.py` 与 `bench.py` 打印的原始输出，不接受口头结论。
- 独立 fuzz/测量脚本放在仓库外 `/tmp/framever_work/`，不污染交付目录；仓库内仅改动
  `core/core.py` 与本核对表，`check.py / cases.py / bench.py / witness.py` 保持原样。
