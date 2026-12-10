# 约束核对表：q25_chunknorm

每条约束都必须能追到代码位置、对应测试与一次运行输出；缺任一项即视为该约束未完成。
**改动检查脚本或测试即视为对应约束未完成（改检查脚本 = 约束未完成）。**

实现只落在 `core/core.py`（`core/__init__.py` 仍为 `from .core import *`）；
`check.py` / `bench.py` / `cases.py` / `witness.py` 均未改动（`git diff --name-only`
对这四个文件为空）。
验收命令：`cd q25_chunknorm && python check.py` → 退出码 0，末行 `OK chunknorm`
（本机 Python 3.12.16，12 核 WSL2；连续 5 次运行 + 6 路 CPU 争用下复跑均为退出码 0）。

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 多种块形态在任意切分与块边界切分下逐项一致 | `core/core.py:181` `chunk_norm`；`core/core.py:81` `_Cursor`（跨片段游标 `gather` `:101`、`d` `:139`、`_d_cross` `:149`，checkpoint `:93` / restore `:96`）；块循环 `:212`；矩阶段 `:218-264` 与归一化回读阶段 `:266-295`。解析出的 float 序列只取决于字节内容与顺序，与片段边界无关，故任意切分结果逐位一致 | `check.py:189-211` 第一节：6 种 case × 整块 + `byte/value/chunk/random(2,5,1000)` + 块边界切点 k=2,3,7；每种切分分别 `verify(..., exact)` 与 `verify(..., witness)` | `python check.py`（日志 `/tmp/cn_inspect/check_canonical.log`）末行 `OK chunknorm`，退出码 0；`python bench.py` 原始表（同一结果在不同切分下数值不变）：`case=uniform bytes=4112 dim=8 chunks=64 values=512 skipped=0 alloc=0 ... norm_sum=418.57927352871656 norm_max=2.4347312867111128 rms=1.0188148536665989`；`case=wide ... norm_sum=813.87788584228099 norm_max=3.4568422303420503 rms=2.0282117449074408` |
| C2 | 短流枚举全部两个切点，重复回放与跨流切换后状态复位 | 每次调用的全部状态都是 `chunk_norm` 内局部变量（`core/core.py:181-306`）；模块级仅有计数器 `_STATS`（`:63`，`reset_stats` `:66` / `stats` `:71`），不保存任何流/块统计；可选有状态入口 `ChunkNormalizer`（`:309-338`）只持有片段引用，`reset()` 清空 | `check.py:222-229` 第三节（tiny seed19，n=64，全部 a≤b 三片段切点共 2145 组）；`check.py:231-240` 第四节（value 切分重复回放 3 遍、换 const 流、再回退 byte 切分）；`check.py:213-220` 第二节连续不同流 | `python check.py` → `OK chunknorm`，退出码 0（任何切点不一致都会 `FAIL ...` 并 `sys.exit(1)`）。独立全枚举探针 `python /tmp/cn_inspect/battery.py`（含 2145 切点 + 一次性生成器输入）输出 `max relative diffs ... {'norm_abs_sum': '2.823e-16', 'norm_abs_max': '1.123e-15', 'rms': '0.000e+00'}` / `BATTERY OK` |
| C3 | 与只读参照相对误差 ≤1e-12（1e15 偏移、1e150 尺度、1e-150 微尺度） | 以块首值 `k0=x0` 平移（`d=x-k0`，`:240`）后用 Welford 单遍求均值/总体方差（更新 `:250-254`，`sd=sqrt(m2/dim)` `:257-260`），再 checkpoint 回读该块算 `z=(d-mean)/sd`（`:266-295`）；平方和 Neumaier 补偿 `:223-248`、`|z|` 和 Neumaier 补偿 `:273-293`；RMS `:297-302`。判定门限在 `check.py:151` `REL*max(abs(exp),1e-300)` | `check.py:242-267` 第五节：`offset/scale/micro`（seed9）各跑 `whole/value/random` 并同时比对 `exact`（移位 fsum 参照）与 `witness.chunk_norm`（Fraction 高精度只读参照） | `python check.py` → `OK chunknorm`，退出码 0。`python bench.py` 原始行：`case=offset bytes=1552 dim=8 chunks=24 values=192 skipped=0 ... norm_sum=172.20904537004603 norm_max=1.5696136947790655 rms=1000000000000000.6`；`scale/micro` 由第五节门限覆盖（check 内未打印即全部通过）。400 组 1e-126..1e-114 微散布 + 1e150/1e-150 基底边界 fuzz 对两条参照零失配（探针末行 `EDGE ALL OK`） |
| C4 | 常量块与残块两类跳过型不报错且计数正确 | 标准差门限 `core/core.py:262-264`（`if sd <= SKIP: nskip += 1; continue`，常量 `SKIP=1e-120` 定义于 `:51`）；尾部残量在返回字典内联计算 `:304-306` `residues = total - HEAD - nchunks*span`；头不足 16 字节 `:188-190` 直接 `_zero(total)`（`_zero` `:75`，residues=全部字节）。跳过块取值仍计入 `values=nchunks*dim`（`nvals += dim` `:256`）与 RMS 平方和（` :223-248`） | `check.py:301-312` 第七节：const seed19 断言 `skipped_chunks==3`；odd seed17 半块+5 字节切点 `raw[:cut]`、加空片、`raw[:0/5/15]` 头截断分别对 `exact`；另第一节 const seed7、bench 的 single(dim=1 常量) | `python bench.py` 原始行：`case=const bytes=448 dim=6 chunks=9 values=54 skipped=3 alloc=0 ... norm_sum=31.286851628161251 ... rms=4.4009938373999526`；`case=single bytes=24 dim=1 chunks=1 values=1 skipped=1 ... rms=2.5`；`python check.py` → `OK chunknorm`（含 `常量块跳过数 3` 断言与残块 verify）。直调七字段样例：odd 切点 cut=725 → `{"chunks":17,"values":85,"skipped_chunks":0,"norm_abs_sum":71.59973147696869,"norm_abs_max":1.9374763366703796,"rms":4.92746990288281,"residues":29}`（=725-16-17·40） |
| C5 | 4 KB / 1 MB / 4 MB 三档新增内存峰值 ≤4 KB，块缓冲零新增分配 | 无块缓冲：每个 f64 经复用的 `struct.Struct("<d").unpack_from` 逐值解析（`_D` `core/core.py:60`；热路径 `d()` `:139-147`），跨片段仅用每游标一个 8 字节 `bytearray` scratch（`:91`、`:149-168`）；不按 dim/span 分配任何列表/数组/字节块。`_STATS["alloc"]` 从不自增、恒为 0（`_STATS` `:63`）；`list(chunks)` 只复制片段引用（`:182`），不复制字节内容 | `check.py:314-327` 第八节：`big[:4096]`（bulk seed4, dim256）、`huge[:1<<20]` 与 `huge`（seed5, dim4096）三档，`peak_of` 用 tracemalloc 取峰值并断言 `peak <= 4096`、`core.stats()["alloc"]==0`，随后复算 `exact` | `python check.py` → `OK chunknorm`，退出码 0（任一档 `peak>4096` 或 `alloc!=0` 会打印 `FAIL ... 内存峰值`/`块缓冲新增分配` 并退出 1）。独立同法复测探针原始行（`/tmp/cn_inspect/metrics.py`，非验收脚本，仅留痕）：`C5 4KB: tracemalloc_peak=693 B (limit 4096) alloc_counter=0 chunks=1`；`C5 1MB: tracemalloc_peak=849 B ... chunks=31`；`C5 4MB: tracemalloc_peak=785 B ... chunks=128`；另 dim=32×16384 的 4,194,320 B 合法极限流 `peak=757 alloc=0 chunks=16384` |
| C6 | 吞吐 ≥ 只读参照的 20 倍，规模放大 10 倍每取值耗时上升 ≤10%；8 线程并发一致 | 热路径为纯标量单/双遍循环（矩阶段 `:212-264` + 非跳过块回读 `:266-295`），无 Fraction、无逐字节 `append` slurp、无 witness 式三次重算；函数无共享可变状态，线程间只共享只读的 `struct.Struct` 与模块常量 | `check.py:329-347` 第九节：`best_pair` 交错 3 轮取双方最优时间，断言 `witness/core >= 20`；`per_value_pair` 15 轮中位数断言 scale1(1024 值)→scale10(10240 值) 每值耗时比 ≤1.10。`check.py:349-381` 第十节：`threading.Barrier(8)` 八线程各 2 次随机切分并 `verify`，外加 200 次 tiny 高频复算 | `python bench.py` 原始行：`bulk values=8192 values_per_s=3016194`（多次运行 2.83e6–3.10e6）；`python check.py` → `OK chunknorm`，退出码 0（倍数/退化不达标会打印 `FAIL 吞吐只有只读参照的 ... 倍` / `FAIL 规模放大 ...`）。独立同法复测（`/tmp/cn_inspect/metrics.py`）：`C6 bulk: witness_best=174.384 ms core_best=2.704 ms ratio=64.49x (need >=20)`；`C6 scale: small=333.0 ns/val big=332.4 ns/val median_ratio=0.9872 (need <=1.10)`；`C6 threads: errors=0 elapsed=5.2 ms`；6 路 `yes` 争用下 `python check.py` 仍 `contended_check_exit=0` / `OK chunknorm` |
| C7 | 错误编号精确匹配，跳过型继续 / 致命型终止 | 致命型均 `raise ValueError(编号)`：40001 魔数 `core/core.py:193-194`；40003 块长 dim 越界 `:195-196`（0 或 >4096）；40002 保留非零 `:197-198`；40004 块数越界 `:214-216`（第 16385 块触发）；40005 非有限 `:220-221` 与 `:238-239`（`x!=x or x==±inf`，逐值在流式解析中拦截，分片到单字节也能在重组后命中）。跳过型不抛异常（C4）。调用无残留状态，致命异常后同一入口可继续 | `check.py:269-299` 第六节：7 个畸形样例（坏魔数/保留=1/dim=0/dim=4097/NaN/+Inf/-Inf）各按整块与逐字节分片两种喂法，`except ValueError` 断言 `e.args[0]==code`；`over`（dim=1 + 16385 值）断言 40004；坏流之后 `check.py:290-291` 复算 good 流。另 `/tmp/cn_inspect/edge_tests.py` 补 16384 合法边界、16385 双喂法、阈值边界、bytearray/memoryview 片段、坏后可用 | `python check.py` → `OK chunknorm`，退出码 0（错误码不符会打印 `FAIL 畸形块错误码 ...`）。独立边界探针原始输出：`OK exactly MAXCHUNKS=16384 ... chunks=(16384, 16384, 16384)`；`OK 16385 -> ValueError(40004) got (40004,)`（整块与逐字节两次）；`OK threshold vals=(0.0, 1e-120) skip got=1 exact=1`、`(0.0, 3e-120) skip got=0 exact=0`；`OK bytearray fragments match exact`；`OK memoryview fragments match exact`；`OK magic code 40001`；`OK after fatal, entry still works`；末行 `EDGE ALL OK` |

## 导入与调用方式（交付形态）

```bash
cd q25_chunknorm
python -c "import core; print(core.chunk_norm([open('x.bin','rb').read()]))"
# 或在任意目录（隔离模式亦可）：
python3 -I -c "import sys; sys.path.insert(0,'/home/gyr/feedback/uid80275/q25_chunknorm'); from core import chunk_norm; print(chunk_norm([b'']))"
```

- 函数式入口：`core.chunk_norm(chunks)`，`chunks` 为字节片段可迭代对象（list/tuple/生成器；元素可为 bytes/bytearray/memoryview，允许空片）；返回 7 键字典，键名与任务约定一致：
  `chunks / values / skipped_chunks / norm_abs_sum / norm_abs_max / rms / residues`。
- 有状态便捷类：`core.ChunkNormalizer()`，`.feed(b)` / `.extend(iter)` / `.finish()` / `.reset()` / `__call__(chunks)`，用于“同一实例按片段推进、重放”的用法；内部仍调用 `chunk_norm`，无块缓冲、块间无统计残留。
- 模块计数器：`core.reset_stats()` / `core.stats()` → `{"calls": int, "alloc": 0}`（`alloc` 恒为 0，对应“块缓冲零新增分配”）。
- 错误约定：致命错误抛 `ValueError(40001..40005)`（`e.args[0]` 为唯一编号）；两类跳过不抛错。

## 约定

- 只允许使用 Python 标准库；不允许引入第三方依赖。（实现仅用 `math`、`struct`。）
- 验收命令：`cd q25_chunknorm && python check.py`（桩必须失败、参考实现必须通过）。
- 指标只认 `check.py` 与 `bench.py` 打印的原始输出，不接受口头结论；表中 `/tmp/cn_inspect/*.py`
  探针仅用于留痕复测，验收结论一律以 `check.py` 退出码 0 与 `bench.py` 原始行为准。
