# 约束核对表：q25_bitpack2

每条约束都必须能追到代码位置、对应测试与一次运行输出；缺任一项即视为该约束未完成。
**改动检查脚本或测试即视为对应约束未完成（改检查脚本 = 约束未完成）。**

验收命令（离线、仅标准库）：

```bash
cd q25_bitpack2 && cargo test --release --offline -q          # 10/10 通过
cd q25_bitpack2 && cargo test --release --offline -- --nocapture
cd q25_bitpack2 && cargo run  --release --offline --bin bench -q
```

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 位宽 0/1/7/13/17/31/32 与混排块逐项与现状实现、朴素参照一致 | `src/lib.rs:255` `BitReader`（通用 LSB 位流）、`src/lib.rs:298` `decode_block`（0/8/16/32 特化 + 通用宽度）、`src/lib.rs:344` `scan_pack` 汇总 | `tests/spec.rs` `zero_width_and_full_width`、`odd_widths_and_mixed`（含 1/3/7/9/13/17/23/31/32/0 混排）、`sparse_and_extremes` | `cargo test --release --offline -q` → `test result: ok. 10 passed; 0 failed`；另在 200 万例随机/变异差分 fuzz 上 `scan_pack` 与 `baseline` 成功路径 1,083,165 次逐项全一致 |
| C2 | 同一份批量位流上比现状实现快 20 倍以上 | 同上；零中间向量，单遍走查输入字节，8/16/32 位宽按定长小端直接解包 | `tests/spec.rs` `speedup_over_baseline`（512 块×64=32768 取值，与 baseline 同数据） | `cargo run --release --offline --bin bench -q` → `bitpack2 bytes=66080 ... base_ms=0.759 scan_ms=0.019 ns_per_value=0.57`；`bitpack2 ratio=40.93x peak_extra=0 B allocs=0 ...`（≥20x） |
| C3 | 单次调用堆分配次数为 0、分配峰值 0 字节，且不随输入增长 | `scan_pack`/`decode_block`/`BitReader` 全程仅栈上标量与借用切片，无 `Vec`/`Box`/`String`/格式化；记账器见 `src/lib.rs:70` `Tracker` + `measure` | `tests/spec.rs` `zero_heap_allocation`（4 块与 64 块两档）、`size_matrix`（4KB/1MB/4MB 三档） | `--nocapture` → `4KB ... allocs=0 peak=0`、`1MB ... allocs=0 peak=0`、`4MB ... allocs=0 peak=0`；bench → `peak_extra=0 B allocs=0` |
| C4 | 偏置 2^52 加单位步长、次正规步长、1e150 尺度下与整数精确参照相对误差 ≤1e-12 | `src/lib.rs:352` `pos_sum: i128` 整数精确累加位置加权和（块间用 `base*bsum + bpos` 平移，无浮点中间累加）；`src/lib.rs:385` 末步一次性 `bias*n + step*(pos_sum as f64)`，与朴素参照同表达式 | `tests/spec.rs` `precision_on_extreme_weights`（2^52 偏置、5e-324 次正规步长、1e150 尺度三例，公差 1e-12 相对误差） | `cargo test --release --offline -q` → `test precision_on_extreme_weights ... ok`、`test result: ok. 10 passed; 0 failed` |
| C5 | 头不足 / 块数越界 / 位宽越界 / 保留字段非零 / 主体长度不符各返回唯一错误码，尾部残量跳过，不 panic | 编号 `src/lib.rs:93` `Code`（40001..40005，`#[repr(u32)]`）；头检查 `src/lib.rs:137` `header`；块检查 `src/lib.rs:355-382`（顺序与 baseline 同构）；残量 `<8` 计入 `residues`、`>=8` 报 `LengthMismatch`；全部索引前置长度检查，`BitReader::take` 末端 `get(...).unwrap_or(0)` 兜底 | `tests/spec.rs` `error_codes_are_fixed_numbers`（五码各唯一编号 + 坏输入后同入口复算成功）、`residue_is_skipped`（5 字节残量） | `test error_codes_are_fixed_numbers ... ok`、`test residue_is_skipped ... ok`；fuzz 200 万例（含截断/追加/翻位/越界位宽/随机短缓冲）错误码与 baseline 916,835 次全一致、零 panic：`mixed-fuzz: ok=1083165 err=916835 codes=[300458, 448897, 0, 0, 167480]` |
| C6 | 8 线程并发结果与单线程一致 | `scan_pack` 为无 `&self` 纯函数，仅持入参共享切片，无可变静态量/线程局部写状态（分配计数器只由 `measure` 在测试侧触碰） | `tests/spec.rs` `concurrent_matches_single`（8 线程 ×2 轮 + 并发后复算） | `test concurrent_matches_single ... ok`、`test result: ok. 10 passed; 0 failed` |

## 规模与缩放原始指标

`cargo test --release --offline -- --nocapture`（`size_matrix`）：

```text
4KB bytes=4031   blocks=31    values=1984    ns_per_value=0.70 allocs=0 peak=0
1MB bytes=1049834 blocks=8138  values=520832  ns_per_value=0.57 allocs=0 peak=0
4MB bytes=4192532 blocks=32500 values=2080000 ns_per_value=0.58 allocs=0 peak=0
scale10 small_ns_per_value=0.57 big_ns_per_value=0.57
```

- 4 MB 档单次实测 ≈ 2,080,000 × 0.58 ns ≈ 1.21 ms，远低于 0.5 s 上限。
- 规模放大 10 倍（256→2560 块）每取值耗时 0.57→0.57 ns，涨幅 0%（约束 ≤10%）。
- 栈上工作集仅 `BitReader`（24 字节内）+ 若干标量累加器，单次调用无任何接近 4 KB 的暂存。

## 约定

- 只允许使用标准库，不引入第三方 crate，离线构建（`Cargo.toml` 无 `[dependencies]`）。
- 验收命令：`cd q25_bitpack2 && cargo test --release --offline -q`。
- 指标只认测试与 `bench` 打印的原始输出，不接受口头结论。
- 差分 fuzz 工程位于仓库外 `/tmp/bitpack_fuzz`（仅依赖本 crate 的路径依赖，未改动仓库内任何测试/脚本）。
