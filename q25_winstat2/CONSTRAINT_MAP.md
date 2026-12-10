# 约束核对表：q25_winstat2

每条约束都必须能追到代码位置、对应测试与一次运行输出；缺任一项即视为该约束未完成。
**改动检查脚本或测试即视为对应约束未完成（改检查脚本 = 约束未完成）。**

实现仅改动 `core/core.py`（由桩替换为完整单遍流式实现）；新增 `constraint_evidence.py`
为辅助测量脚本（只用标准库，复刻 `check.py` 的门限测量并打印原始数字，**不参与验收**）。
`check.py` / `cases.py` / `bench.py` / `witness.py` 均未修改（`git status` 可核）。

验收命令（可复现）：

```bash
cd q25_winstat2 && python check.py            # 验收：功能+精度+资源+边界+性能+稳定性，末尾打印 OK winstat2
cd q25_winstat2 && python bench.py            # 指标：各档原始数字与 bulk 吞吐
cd q25_winstat2 && python constraint_evidence.py   # 本核对表全部原始证据（含 20x/10x/内存/错误码/并发）
```

最近一次 `python check.py` 连续 5 次运行均 `exit=0` 且输出 `OK winstat2`；
下面各表的原始行取自 `python check.py`（日志 `/tmp` 外的会话记录）与
`python constraint_evidence.py` 的实际 stdout（完整归档见文末“原始输出归档”）。

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 多种流形态在任意切分与事件边界切分下逐项一致；同数据任意切分/重放结果逐位同一 | `core/core.py:67-256` `window_stats` 单遍消费片段迭代器（只消费一遍）；跨块记录用 ≤15B `carry` 拼接（`core/core.py:213-244`），完整记录直接在原缓冲上 `Struct.unpack_from` 偏移解包、无整段复制（`core/core.py:231-234`）；事件入账 `accept`（`core/core.py:125-170`）；窗闭合出账 `close_window`（`core/core.py:109-123`）。窗口划分只依赖已收下事件的展开时间戳与 `span`，与切块位置无关；每窗状态为局部标量，故各切分路径的运算顺序完全相同 | `check.py:249-269`（第一节：single/tiny/uniform/wide/wrap/numeric 六形态 × whole/byte/event/random(2,5,1000) × 事件边界 k=2,3,7）；`check.py:272-296`（第二、四节：形态矩阵连算、任意切分、同一批片段重复回放 3 遍、换流后复位再切回）；`constraint_evidence.py` C1 段对 10 个语料 × 10 种切分做返回字典 `==` 逐位比对 | `python constraint_evidence.py`：`case=uniform events=512 windows=109 variants=10 bitwise_identical=True`（10 个 case 全部 `True`）；`replay x3 identical: True`。`python check.py`：末尾 `OK winstat2`（5 连跑 exit 0） |
| C2 | 短流枚举全部两个切点，32 位回绕后窗口划分连续、展开时间戳单调 | 回绕判定 `core/core.py:137-145`：`ts < prev` 且 `prev - ts > 0x80000000`（严格大于，恰好 2^31 归 40004）时 `off += 0x100000000`、`prev=ts`，否则 `raise ValueError(40004)`；展开戳 `u = off + ts`（`core/core.py:147`）；切窗条件 `u - w_start > span`（`core/core.py:155-165`），回绕后 `u` 单调、窗口照常连续 | `check.py:279-285`（tiny seed19，`a,b` 全枚举 `range(n+1)` × `range(a,n+1)`，80 字节共 3321 个三片段切法）；`check.py:356-362`（第八节 wrap seed17 逐字节切分，断言 `last_ts >= 2^32` 且 `first_ts < last_ts`）；`constraint_evidence.py` C2 段 | `python constraint_evidence.py`：`exhaustive cuts=3321 (a,b over 80 bytes) all match exact`；`wrap last_ts=4294968203 first_ts=4294967047 crosses_2^32=True monotonic=True byte-split match=True`。另在附加探针中构造“两次回绕”流，`double-wrap first=4294967283 last=4294987396 ...` 与 `exact` 完全相等、逐字节切分亦通过 |
| C3 | 与只读参照相对误差 ≤1e-12（1e15 偏移、1e150 尺度、1e-150 微尺度、回绕档） | 每窗以首值 `k0` 平移偏差 `d = v - w_k0`（`core/core.py:167`，两同量级浮点数相减经 Sterbenz 无损，保住 1e15 档亚整数噪声），对 `d` 做 Welford 在线均值/离差平方和（`core/core.py:168-170`）；窗闭合 `mean_w = w_k0 + w_mean`、`var_w = w_m2 / w_n` 并把负方差夹零（`core/core.py:114-118`）；各窗均值/方差以 Kahan 补偿标量累加（`_kahan_add` `core/core.py:59-65`，调用点 `core/core.py:119-121`），`var_max` 取窗方差最大（`core/core.py:122-123`）。全程 float64 原生运算，微尺度 1e-300 量级平方不溢出/不下溢到 0 | `check.py:299-311`（第五节 offset/scale/micro seed9 × whole/event/random，先对 `check.exact` 两遍 fsum 参照 `verify`，再对 `check.exact_frac` 逐窗 `Fraction` 精确有理数参照核 `var_sum/var_max`；并与 `witness.window_stats` 只读参照比对）；回绕档精度由 C1/C2 的 `exact`+`witness` 双比对覆盖 | `python constraint_evidence.py`（对 `exact_frac` 的最坏相对误差）：`offset ... worst_rel_err_vs_frac=1.156e-16 ... PASS`；`scale ...=1.147e-15 ... PASS`；`micro ...=2.197e-16 ... PASS`（门限 `1e-12`）。`python check.py` 第五节无 FAIL 并走到 `OK winstat2` |
| C4 | 非有限取值与尾部残量两类跳过型不报错且计数正确，流继续、同入口可继续 | 非有限判定先于时间戳/切窗：`if v != v or v == inf or v == -inf: skipped += 1; return`（`core/core.py:129-133`，对应 40006 语义，整条丢弃、不参与窗口划分）；尾部不足 16B 的字节留 `carry`（`core/core.py:236-244`），结束时 `residues=len(carry)`（`core/core.py:256`，对应 40007 语义）；总输入不足 16B（流头都不完整）返回全零账且 `residues=total`（`core/core.py:245-250`）。跳过只改局部计数，循环继续消费后续片段 | `check.py:342-353`（第七节：nan/+inf 混合流断言 `skipped==2 events==2 windows==2`；`blob[:len-6]` 尾部残量与带空片；头截断 0/5/15 字节）；`check.py:339`（坏流之后同入口复算 good 流）；`constraint_evidence.py` C4 段与附加探针“全非有限流 + 残量 3” | `python constraint_evidence.py`：`nonfinite got={'events': 2, 'windows': 2, 'skipped': 2, 'first_ts': 0, 'last_ts': 5, 'residues': 0} match_exact=True`；`tail6 cut residues=10 skipped=1 events=2 match=True; empty-chunk match=True`；`header-trunc sizes 0/5/15 all match zero-account`。附加探针：`PASS all-nonfinite ... skipped=3`、`PASS all-nonfinite+tail3 residues=3` |
| C5 | 4 KB / 1 MB / 4 MB 三档新增内存峰值 ≤4 KB，窗口状态零新增分配 | 窗口状态只有 `w_start/w_n/w_k0/w_mean/w_m2` 等局部标量（`core/core.py:95-107`），不建窗口列表/字典、不保存窗内取值（窗口顺序闭合即出账）；每调用仅一个 ≤16B `hdr`（`core/core.py:75`）与 ≤15B `carry`（`core/core.py:107`），热路径无每事件容器；`_STATS["alloc"]` 从不自增，恒为 0（`core/core.py:22,44-47`）。tracemalloc 实测峰值即本调用存活对象高水位 | `check.py:365-377`（第九节：`bulk[:4096]`、`huge[:1<<20]`、`huge`(4,194,320B≈4MB)，每档先 `core.reset_stats()`，再 `peak_of`（`check.py:238-244` 同款 `tracemalloc.start/reset_peak/get_traced_memory`）断言 `peak <= 4096` 且 `stats()["alloc"]==0`，并 `verify(got, exact(blob))`）；`constraint_evidence.py` C5 段复刻同一测量 | `python constraint_evidence.py`：`4KB bytes=4096 peak=1737 limit=4096 PASS alloc_counter=0 events=255`；`1MB bytes=1048576 peak=1893 ... PASS alloc_counter=0 events=65535`；`4MB bytes=4194320 peak=1893 ... PASS alloc_counter=0 events=262144`。极端探针 12 万事件/79,926 窗（span=1）`peak=2421 alloc=0`。`python check.py` 第九节三档全部通过（5 连跑） |
| C6 | 单核吞吐 ≥ 只读参照 20 倍；规模放大 10 倍每事件耗时涨幅 ≤10%；八线程并发一致 | 热路径为单遍紧凑循环 + 预编译 `struct.Struct("<IId")`（`core/core.py:52-55`，解包点 `core/core.py:231-234`），每事件 O(1) 标量运算、无随规模增长的容器；每次调用状态全部在栈/局部单元，模块级无可变流状态，故多线程并发无共享写（仅 `_STATS["calls"]` 一次计数，不影响结果） | `check.py:380-389`（第十节 `best_pair` 各 3 轮取最小，`ratio=witness_min/core_min >= 20`）；`check.py:390-396`（`per_event_pair` 15 轮配对中位数 `(b/5120)/(a/512) <= 1.10`，small=scale1 512 事件、big=scale10 5120 事件）；`check.py:399-426`（第十一节 `threading.Barrier(8)` 八线程各 2 轮、random 7 切分，逐键 `verify`，外加 200 次高频复算）；`bench.py:9-31` | `python bench.py`：`bulk events=4096 events_per_s=3881155`（另一次 `4108589`），七个 case 行 `alloc=0`。`python constraint_evidence.py`（复刻同门限）：`best-of-3 witness=35.164 ms core=1.062 ms ratio=33.11x (gate>=20) PASS`；`per-event small=250.5 ns big=243.8 ns median_10x_ratio=0.9763 (gate<=1.10) PASS`；`8 threads x2 rounds, random splits: PASS errors=[]`。`python check.py` 第十、十一节通过并打印 `OK winstat2`（连续 5 次） |
| C7 | 错误编号精确匹配（40001-40005 致命唯一编号并终止本次调用；40006/40007 跳过继续） | 40001 魔数 `core/core.py:186-188 与 201-203`；40002 跨度为 0 或 > `0x80000000` `core/core.py:189-191 与 204-206`；40003 保留 u64 非零 `core/core.py:192-194 与 207-209`（流头在“恰好补齐”和“含事件字节”两条路径各校验一次，故逐字节喂入也在第 16 字节立即报错）；40004 小幅回退 `core/core.py:142-145`；40005 收下事件数 > 1048576 `core/core.py:150-152`。全部 `raise ValueError(<code>)`；`window_stats` 每次调用新建全部状态，致命异常展开栈后模块无残留，同一入口可立即处理新流 | `check.py:314-339`（第六节：5 类畸形各自 `[chunk]` 与逐字节切片两种喂法，断言 `ValueError.args[0]` 精确等于编号；`MAXEV+1` 个零事件断言 40005；随后 `verify(core.window_stats(split(good,"event")), exact(good))` 证明坏流后复算）；`constraint_evidence.py` C7 段（whole/bytewise 双喂法 + 坏后继续） | `python constraint_evidence.py`：`code=40001 whole/bytewise raised ValueError(40001) PASS`；40002（span=0 与 MAXSPAN+1）、40003、40004 各 whole/bytewise 均 `PASS`；`code=40005 whole raised ValueError(40005) PASS`；`after fatal, same entry continues: True`。`python check.py` 第六节无 FAIL 并走到 `OK winstat2` |

## 复现与原始输出归档

### 1) 验收（权威命令）

```bash
cd /home/gyr/feedback/uid80274/q25_winstat2 && python check.py
```

原始 stdout（最近一次运行，`exit=0`；同命令连续 5 次结果一致）：

```text
case=single bytes=32 events=1 windows=1 skipped=0 alloc=0 ms=0.008 mean_sum=2.5 var_sum=0 var_max=0 first=5 last=5
case=tiny bytes=80 events=4 windows=2 skipped=0 alloc=0 ms=0.006 mean_sum=1.75 var_sum=1.5625 var_max=1 first=0 last=7
case=uniform bytes=8208 events=512 windows=109 skipped=0 alloc=0 ms=0.133 mean_sum=2.4752635287105891 var_sum=85.468009040471259 var_max=3.8150687096706246 first=4 last=2080
case=wide bytes=8208 events=512 windows=1 skipped=0 alloc=0 ms=0.116 mean_sum=0.18428541104331453 var_sum=7.5896336633480361 var_max=7.5896336633480361 first=2 last=1044
case=wrap bytes=4112 events=256 windows=26 skipped=0 alloc=0 ms=0.071 mean_sum=647.5 var_sum=13.34375 var_max=1.015625 first=4294967048 last=4294968170
case=offset bytes=4112 events=256 windows=24 skipped=0 alloc=0 ms=0.109 mean_sum=24000000000000000 var_sum=5.8137339302112023 var_max=0.71306818181818166 first=3 last=768
case=scale bytes=1040 events=64 windows=1 skipped=0 alloc=0 ms=0.021 mean_sum=1.1997475722995868e+149 var_sum=9.4331202171716298e+299 var_max=9.4331202171716298e+299 first=5 last=320
bulk events=4096 events_per_s=3881155
done
OK winstat2
```

说明：`check.py` 对功能/精度/资源/边界/性能/稳定性任一门限失败都会 `print("FAIL ...")` 并
`sys.exit(1)`；上述输出以 `OK winstat2` 结尾且退出码 0，即 C1-C7 全部通过
（性能倍数与 10x 比值在成功路径不打印数值，其复刻测量见下节）。

### 2) 指标脚本

```bash
cd /home/gyr/feedback/uid80274/q25_winstat2 && python bench.py
```

原始输出（三次运行数值确定，吞吐 best 略有抖动）：

```text
case=single ... ms=0.014 ...
case=tiny ... ms=0.015 mean_sum=1.75 var_sum=1.5625 var_max=1 first=0 last=7
case=uniform ... ms=0.143 mean_sum=2.4752635287105891 var_sum=85.468009040471259 var_max=3.8150687096706246 first=4 last=2080
case=wide ... ms=0.117 mean_sum=0.18428541104331453 var_sum=7.5896336633480361 var_max=7.5896336633480361 first=2 last=1044
case=wrap ... ms=0.067 mean_sum=647.5 var_sum=13.34375 var_max=1.015625 first=4294967048 last=4294968170
case=offset ... ms=0.059 mean_sum=24000000000000000 var_sum=5.8137339302112023 var_max=0.71306818181818166 first=3 last=768
case=scale ... ms=0.016 mean_sum=1.1997475722995868e+149 var_sum=9.4331202171716298e+299 var_max=9.4331202171716298e+299 first=5 last=320
bulk events=4096 events_per_s=4108589
done
```

### 3) 约束证据脚本（复刻 check.py 门限，打印 C1-C7 全部原始数字）

```bash
cd /home/gyr/feedback/uid80274/q25_winstat2 && python constraint_evidence.py
```

完整原始 stdout：

```text
== C1 切分/重放逐位一致（同一 blob 各切分方式返回字典全等） ==
case=single   events=1      windows=1    variants=10 bitwise_identical=True
case=tiny     events=4      windows=2    variants=10 bitwise_identical=True
case=uniform  events=512    windows=109  variants=10 bitwise_identical=True
case=wide     events=512    windows=1    variants=10 bitwise_identical=True
case=wrap     events=256    windows=27   variants=10 bitwise_identical=True
case=numeric  events=10     windows=5    variants=10 bitwise_identical=True
case=offset   events=256    windows=24   variants=10 bitwise_identical=True
case=scale    events=64     windows=1    variants=10 bitwise_identical=True
case=micro    events=96     windows=8    variants=10 bitwise_identical=True
case=bulk     events=4096   windows=820  variants=10 bitwise_identical=True
replay x3 identical: True
== C2 短流全切点枚举 + 回绕连续性 ==
exhaustive cuts=3321 (a,b over 80 bytes) all match exact
wrap last_ts=4294968203 first_ts=4294967047 crosses_2^32=True monotonic=True byte-split match=True
== C3 精度 vs 有理数精确参照 exact_frac ==
case=offset  mean_sum=24000000000000000 var_sum=6.0338613406795227 var_max=0.4801136363636363 worst_rel_err_vs_frac=1.156e-16 limit=1e-12 PASS
case=scale   mean_sum=-1.1885938519026394e+149 var_sum=8.6074642622942317e+299 var_max=8.6074642622942317e+299 worst_rel_err_vs_frac=1.147e-15 limit=1e-12 PASS
case=micro   mean_sum=-9.3479075444588356e-151 var_sum=6.9300428979336761e-300 var_max=1.5093280311541808e-300 worst_rel_err_vs_frac=2.197e-16 limit=1e-12 PASS
== C4 跳过型账目 ==
nonfinite got={'events': 2, 'windows': 2, 'skipped': 2, 'first_ts': 0, 'last_ts': 5, 'residues': 0} match_exact=True (skipped=2 events=2 windows=2)
tail6 cut residues=10 skipped=1 events=2 match=True; empty-chunk match=True
header-trunc sizes 0/5/15 all match zero-account
== C5 内存（复刻 check.peak_of，tracemalloc 峰值阈值 4096） ==
4KB  bytes=4096     peak=1737  limit=4096 PASS alloc_counter=0 events=255
1MB  bytes=1048576  peak=1893  limit=4096 PASS alloc_counter=0 events=65535
4MB  bytes=4194320  peak=1893  limit=4096 PASS alloc_counter=0 events=262144
== C6 性能（复刻 check.best_pair / per_event_pair） ==
best-of-3 witness=35.164 ms core=1.062 ms ratio=33.11x (gate>=20) PASS
per-event small=250.5 ns big=243.8 ns median_10x_ratio=0.9763 (gate<=1.10) PASS
core bulk throughput=3913628 events/s (1.047 ms/call)
== C7 错误编号 ==
code=40001 whole    raised ValueError(40001) PASS
code=40001 bytewise raised ValueError(40001) PASS
code=40002 whole    raised ValueError(40002) PASS
code=40002 bytewise raised ValueError(40002) PASS
code=40002 whole    raised ValueError(40002) PASS
code=40002 bytewise raised ValueError(40002) PASS
code=40003 whole    raised ValueError(40003) PASS
code=40003 bytewise raised ValueError(40003) PASS
code=40004 whole    raised ValueError(40004) PASS
code=40004 bytewise raised ValueError(40004) PASS
code=40005 whole      raised ValueError(40005) PASS
after fatal, same entry continues: True
== 八线程并发一致 ==
8 threads x2 rounds, random splits: PASS errors=[]
EVIDENCE DONE
```

另做过的附加对抗探针（脚本在会话临时目录，结论已并入上表）：12 万事件 / 79,926 窗
（span=1）tracemalloc 峰值 2421B 且三种切分与 `exact` 全等；构造两次 32 位回绕流
展开戳与参照逐值相等；全非有限流（skipped=3、windows=0）与尾部 3 残量账目正确；
span=1 与 span=0x80000000 的“差值恰等于跨度”边界均按严格 `>` 归同窗；
`[]`、`[b""]`、1 字节头截断返回全零账且 residues 正确；`bytearray`/`memoryview`/
混合类型片段与一次性 generator（确认只消费一遍）均通过。

## 约定

- 只允许使用 Python 标准库；不允许引入第三方依赖（实现仅用 `struct`，证据脚本仅用标准库）。
- 验收命令：`cd q25_winstat2 && python check.py`（桩必须失败、参考实现必须通过）。
  初始桩运行确认为 `NotImplementedError`（`core/core.py` 旧 `window_stats` 直接 raise），
  实现后同一命令输出 `OK winstat2`、退出码 0。
- 指标只认 `check.py` 与 `bench.py` 打印的原始输出，不接受口头结论；
  `constraint_evidence.py` 仅把 `check.py` 内部门限的实测数值显式打印出来供本表追溯。
