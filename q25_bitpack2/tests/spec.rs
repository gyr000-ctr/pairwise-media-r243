use std::time::Instant;

use q25_bitpack2::{
    baseline, block_mix, measure, scan_pack, Code, Report, MAX_BLOCKS, MAX_WIDTH,
    VALUES_PER_BLOCK,
};

// ---- 造批量位流（只给测试与基准脚本用） ----

fn mask_for(w: u32) -> u32 {
    if w == 0 {
        0
    } else if w >= 32 {
        0xFFFF_FFFF
    } else {
        (1u32 << w) - 1
    }
}

fn pack<F>(widths: &[u32], bias: f64, step: f64, mut fill: F) -> Vec<u8>
where
    F: FnMut(usize, usize) -> u32,
{
    let mut out = Vec::new();
    out.extend_from_slice(&(widths.len() as u32).to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes());
    out.extend_from_slice(&bias.to_le_bytes());
    out.extend_from_slice(&step.to_le_bytes());
    out.extend_from_slice(&0u64.to_le_bytes());
    for (b, &w) in widths.iter().enumerate() {
        out.push(w as u8);
        let nbytes = 8 * w as usize;
        let start = out.len();
        out.resize(start + nbytes, 0u8);
        let mask = mask_for(w);
        for k in 0..VALUES_PER_BLOCK {
            let v = fill(b, k) & mask;
            for bit in 0..w as usize {
                if (v >> bit) & 1 == 1 {
                    let pos = k * w as usize + bit;
                    out[start + (pos >> 3)] |= 1 << (pos & 7);
                }
            }
        }
    }
    out
}

fn flat(blocks: usize, w: u32, bias: f64, step: f64, v: u32) -> Vec<u8> {
    let widths = vec![w; blocks];
    pack(&widths, bias, step, move |_b, _k| v)
}

fn xorshift(state: &mut u64) -> u64 {
    let mut x = *state;
    x ^= x << 13;
    x ^= x >> 7;
    x ^= x << 17;
    *state = x;
    x
}

/// 第二参照：逐位取出、逐位拼装，位置加权和按整数精确累加（算法与现状实现不同）。
fn slow_ref(data: &[u8]) -> Result<Report, Code> {
    let m = u32::from_le_bytes([data[0], data[1], data[2], data[3]]) as usize;
    let flags = u32::from_le_bytes([data[4], data[5], data[6], data[7]]);
    let bias = f64::from_le_bytes([
        data[8], data[9], data[10], data[11], data[12], data[13], data[14], data[15],
    ]);
    let step = f64::from_le_bytes([
        data[16], data[17], data[18], data[19], data[20], data[21], data[22], data[23],
    ]);
    assert_eq!(flags, 0);
    let mut off = 32usize;
    let mut value_sum = 0u64;
    let mut max_value = 0u32;
    let mut digest = 0u32;
    let mut pos_sum: i128 = 0;
    for b in 0..m {
        let w = data[off] as u32;
        off += 1;
        let need = 8 * w as usize;
        let body = &data[off..off + need];
        off += need;
        let mut bsum = 0u64;
        for k in 0..VALUES_PER_BLOCK {
            let mut v = 0u32;
            for bit in 0..w as usize {
                let pos = k * w as usize + bit;
                let byte = body[pos >> 3];
                if (byte >> (pos & 7)) & 1 == 1 {
                    v |= 1u32 << bit;
                }
            }
            bsum += v as u64;
            if v > max_value {
                max_value = v;
            }
            pos_sum += (v as i128) * ((b * VALUES_PER_BLOCK + k) as i128);
        }
        value_sum += bsum;
        digest ^= block_mix(w, bsum);
    }
    let residues = data.len() - off;
    Ok(Report {
        blocks: m as u64,
        values: (m * VALUES_PER_BLOCK) as u64,
        value_sum,
        max_value,
        digest,
        residues: residues as u64,
        score: bias * ((m * VALUES_PER_BLOCK) as f64) + step * (pos_sum as f64),
    })
}

fn close(a: f64, b: f64) -> bool {
    (a - b).abs() <= 1e-12 * a.abs().max(b.abs()).max(1e-300)
}

fn same(a: Report, b: Report, tag: &str) {
    assert_eq!(a.blocks, b.blocks, "{} 块数不一致", tag);
    assert_eq!(a.values, b.values, "{} 取值数 {} != {}", tag, a.values, b.values);
    assert_eq!(
        a.value_sum, b.value_sum,
        "{} 取值之和 {} != {}",
        tag, a.value_sum, b.value_sum
    );
    assert_eq!(
        a.max_value, b.max_value,
        "{} 最大值 {} != {}",
        tag, a.max_value, b.max_value
    );
    assert_eq!(a.digest, b.digest, "{} 摘要 {:08x} != {:08x}", tag, a.digest, b.digest);
    assert_eq!(a.residues, b.residues, "{} 残量 {} != {}", tag, a.residues, b.residues);
    assert!(close(a.score, b.score), "{} 得分 {} != {}", tag, a.score, b.score);
}

fn code_of(data: &[u8]) -> u32 {
    match scan_pack(data) {
        Err(c) => c as u32,
        Ok(r) => panic!("期望报错，实际返回 {:?}", r),
    }
}

// ---- 一、功能矩阵 ----

#[test]
fn zero_width_and_full_width() {
    let zero = flat(3, 0, 1.0, 1.0, 0);
    let got = scan_pack(&zero).unwrap();
    assert_eq!(got.blocks, 3);
    assert_eq!(got.values, 192);
    assert_eq!(got.value_sum, 0);
    assert_eq!(got.max_value, 0);
    assert!(close(got.score, 192.0), "全零位宽得分 {}", got.score);
    same(got, slow_ref(&zero).unwrap(), "全零位宽");
    same(got, baseline(&zero).unwrap(), "全零位宽现状");

    let full = flat(2, 32, 1.0, 1.0, 0xFFFF_FFFF);
    let got = scan_pack(&full).unwrap();
    assert_eq!(got.value_sum, (0xFFFF_FFFFu64) * 128);
    assert_eq!(got.max_value, 0xFFFF_FFFF);
    same(got, slow_ref(&full).unwrap(), "满位宽");
    same(got, baseline(&full).unwrap(), "满位宽现状");
}

#[test]
fn odd_widths_and_mixed() {
    let widths = [1u32, 3, 7, 9, 13, 17, 23, 31, 32, 0];
    let mut st = 0x1234_5678u64 | 1;
    let data = pack(&widths, 0.5, 0.25, move |_b, _k| (xorshift(&mut st) & 0xFFFF_FFFF) as u32);
    let got = scan_pack(&data).unwrap();
    assert_eq!(got.blocks, widths.len() as u64);
    same(got, slow_ref(&data).unwrap(), "位宽混排");
    same(got, baseline(&data).unwrap(), "位宽混排现状");
}

#[test]
fn sparse_and_extremes() {
    // 稀疏：每块只有最低位与最高位
    let sparse = pack(&[13u32, 13], 2.0, 0.5, |_b, k| {
        if k % 32 == 0 {
            (1u32 << 12) | 1
        } else {
            0
        }
    });
    same(scan_pack(&sparse).unwrap(), slow_ref(&sparse).unwrap(), "稀疏");
    same(scan_pack(&sparse).unwrap(), baseline(&sparse).unwrap(), "稀疏现状");

    // 单块单取值拓扑：只有第 0 个取值非零
    let one = pack(&[5u32], 0.0, 1.0, |_b, k| if k == 0 { 31 } else { 0 });
    let got = scan_pack(&one).unwrap();
    assert_eq!(got.value_sum, 31);
    assert_eq!(got.max_value, 31);
    assert!(close(got.score, 0.0));
    same(got, slow_ref(&one).unwrap(), "单取值");
}

// ---- 二、错误码 ----

#[test]
fn error_codes_are_fixed_numbers() {
    assert_eq!(Code::HeaderTooShort as u32, 40001);
    assert_eq!(Code::BadBlocks as u32, 40002);
    assert_eq!(Code::WidthOutOfRange as u32, 40003);
    assert_eq!(Code::ReservedNotZero as u32, 40004);
    assert_eq!(Code::LengthMismatch as u32, 40005);

    assert_eq!(code_of(&[]), 40001);
    assert_eq!(code_of(&[0u8; 31]), 40001);

    let good = flat(2, 4, 0.0, 1.0, 3);
    let mut m0 = good.clone();
    m0[0..4].copy_from_slice(&0u32.to_le_bytes());
    assert_eq!(code_of(&m0), 40002);

    let mut mbig = good.clone();
    mbig[0..4].copy_from_slice(&((MAX_BLOCKS as u32) + 1).to_le_bytes());
    assert_eq!(code_of(&mbig), 40002);

    let flags = {
        let mut d = good.clone();
        d[4] = 1;
        d
    };
    assert_eq!(code_of(&flags), 40004);

    let reserved = {
        let mut d = good.clone();
        d[31] = 1;
        d
    };
    assert_eq!(code_of(&reserved), 40004);

    let badw = {
        let mut d = vec![0u8; 32];
        d[0..4].copy_from_slice(&1u32.to_le_bytes());
        d.push((MAX_WIDTH + 1) as u8);
        d
    };
    assert_eq!(code_of(&badw), 40003);

    // 块载荷不足
    let mut short = good.clone();
    short.truncate(short.len() - 5);
    assert_eq!(code_of(&short), 40005);

    // 主体多出 8 字节以上
    let mut extra = good.clone();
    extra.extend_from_slice(&[0u8; 8]);
    assert_eq!(code_of(&extra), 40005);

    // 坏输入之后同一入口仍可用
    assert!(scan_pack(&good).unwrap().values == 128);
}

#[test]
fn residue_is_skipped() {
    let mut data = flat(2, 6, 0.5, 0.5, 17);
    let clean = scan_pack(&data).unwrap();
    data.extend_from_slice(&[1, 2, 3, 4, 5]);
    let got = scan_pack(&data).unwrap();
    assert_eq!(got.residues, 5);
    assert_eq!(got.value_sum, clean.value_sum);
    assert_eq!(got.digest, clean.digest);
    assert_eq!(got.residues, slow_ref(&data).unwrap().residues);
}

// ---- 三、精度 ----

#[test]
fn precision_on_extreme_weights() {
    // 偏置 2^52 加单位步长：逐条累加会把后面的 +k 全部吃掉
    let widths = [11u32; 4];
    let data = pack(&widths, 4_503_599_627_370_496.0, 1.0, |_b, k| {
        (k as u32) % 2048
    });
    let got = scan_pack(&data).unwrap();
    let mut exact = 0i128;
    for b in 0..4usize {
        for k in 0..VALUES_PER_BLOCK {
            exact += (k as i128) * ((b * VALUES_PER_BLOCK + k) as i128);
        }
    }
    let want = 4_503_599_627_370_496.0f64 * 256.0 + exact as f64;
    assert!(close(got.score, want), "偏置位流得分 {} 与精确参照 {} 不一致", got.score, want);

    // 次正规步长
    let sub = pack(&[3u32, 3], 0.0, 5e-324, |_b, k| (k as u32) & 7);
    let got = scan_pack(&sub).unwrap();
    let mut exact = 0i128;
    for b in 0..2usize {
        for k in 0..VALUES_PER_BLOCK {
            exact += ((k as u32 & 7) as i128) * ((b * VALUES_PER_BLOCK + k) as i128);
        }
    }
    assert!(close(got.score, 5e-324 * (exact as f64)), "次正规得分 {}", got.score);

    // 1e150 尺度
    let huge = pack(&[16u32; 3], 1e150, -1e140, |b, k| (((b + 1) * (k + 3)) as u32) << 4);
    same(scan_pack(&huge).unwrap(), slow_ref(&huge).unwrap(), "1e150");
}

// ---- 四、资源：单次调用零堆分配 ----

#[test]
fn zero_heap_allocation() {
    let small = flat(4, 4, 0.5, 0.25, 9);
    let big = flat(64, 16, 0.5, 0.25, 7);
    let (r0, m0) = measure(|| scan_pack(&small).unwrap());
    assert!(r0.blocks == 4);
    assert_eq!(m0.allocs, 0, "小批量堆分配次数 {} 不是 0", m0.allocs);
    assert_eq!(m0.peak, 0, "小批量分配峰值 {} 不是 0", m0.peak);
    let (r1, m1) = measure(|| scan_pack(&big).unwrap());
    assert_eq!(r1.blocks, 64);
    assert_eq!(m1.allocs, 0, "大批量堆分配次数 {} 不是 0", m1.allocs);
    assert_eq!(m1.peak, 0, "大批量分配峰值 {} 不是 0", m1.peak);
}

// ---- 五、吞吐：同一份批量位流上比现状实现快 20 倍以上 ----

#[test]
fn speedup_over_baseline() {
    let widths = [16u32; 512];
    let mut st = 0x9E37_79B9u64 | 1;
    let data = pack(&widths, 0.5, 0.25, move |_b, _k| {
        (xorshift(&mut st) & 0xFFFF) as u32
    });
    let t0 = Instant::now();
    let base = baseline(&data).unwrap();
    let tb = t0.elapsed().as_secs_f64();
    let mut tn = f64::INFINITY;
    let mut got = scan_pack(&data).unwrap();
    for _ in 0..5 {
        let t0 = Instant::now();
        got = scan_pack(&data).unwrap();
        let dt = t0.elapsed().as_secs_f64();
        if dt < tn {
            tn = dt;
        }
    }
    same(got, base, "性能档");
    same(got, slow_ref(&data).unwrap(), "性能档朴素参照");
    assert!(got.value_sum > 100_000, "性能档取值之和太小");
    let ratio = tb / tn.max(1e-9);
    assert!(
        ratio >= 20.0,
        "加速比 {:.2}x 未到 20x（现状 {:.3} ms，当前 {:.3} ms）",
        ratio,
        tb * 1e3,
        tn * 1e3
    );
}

// ---- 六、规模矩阵：约 4 KB / 1 MB / 4 MB 三档 ----

fn per_value_min(data: &[u8], reps: usize) -> f64 {
    let mut best = f64::INFINITY;
    for _ in 0..reps {
        let t0 = Instant::now();
        let rep = scan_pack(data).unwrap();
        let dt = t0.elapsed().as_secs_f64();
        std::hint::black_box(rep);
        let per = dt / (rep.values.max(1) as f64);
        if per < best {
            best = per;
        }
    }
    best
}

#[test]
fn size_matrix() {
    let mut st = 0xDEAD_BEEFu64 | 1;
    let mut fill = move |_b: usize, _k: usize| (xorshift(&mut st) & 0xFFFF) as u32;
    for (name, blocks, width) in [
        ("4KB", 31usize, 16u32),
        ("1MB", 8138usize, 16u32),
        ("4MB", 32500usize, 16u32),
    ] {
        let widths = vec![width; blocks];
        let data = pack(&widths, 0.5, 0.25, &mut fill);
        let t0 = Instant::now();
        let (rep, mem) = measure(|| scan_pack(&data).unwrap());
        let dt = t0.elapsed().as_secs_f64();
        assert!(rep.value_sum > 0, "{} 档取值之和为 0", name);
        assert_eq!(mem.allocs, 0, "{} 档堆分配次数 {} 不是 0", name, mem.allocs);
        assert_eq!(mem.peak, 0, "{} 档分配峰值 {} 不是 0", name, mem.peak);
        assert!(dt < 0.5, "{} 档单次调用耗时 {:.3} ms 过长", name, dt * 1e3);
        println!(
            "{} bytes={} blocks={} values={} ns_per_value={:.2} allocs={} peak={}",
            name,
            data.len(),
            rep.blocks,
            rep.values,
            dt * 1e9 / (rep.values.max(1) as f64),
            mem.allocs,
            mem.peak
        );
    }

    // 规模放大 10 倍：每取值耗时不得上升
    let small = flat(256, 16, 0.5, 0.25, 1234);
    let big = flat(2560, 16, 0.5, 0.25, 1234);
    per_value_min(&small, 3);
    per_value_min(&big, 3);
    let s = per_value_min(&small, 15);
    let b = per_value_min(&big, 15);
    assert!(s > 0.0 && b > 0.0, "每取值耗时测不出来");
    assert!(
        b <= s * 1.1,
        "规模放大 10 倍后每取值耗时从 {:.2} ns 涨到 {:.2} ns",
        s * 1e9,
        b * 1e9
    );
    println!("scale10 small_ns_per_value={:.2} big_ns_per_value={:.2}", s * 1e9, b * 1e9);
}

// ---- 七、并发 ----

#[test]
fn concurrent_matches_single() {
    let blocks: Vec<Vec<u8>> = (0..4u64)
        .map(|k| {
            let mut st = (0x51ED_2701u64 + k) | 1;
            let widths = vec![12u32; 64];
            pack(&widths, 0.25, 0.5, move |_b, _k| {
                (xorshift(&mut st) & 0xFFF) as u32
            })
        })
        .collect();
    let single: Vec<Report> = blocks.iter().map(|d| scan_pack(d).unwrap()).collect();
    let results: Vec<Vec<Report>> = std::thread::scope(|s| {
        let mut handles = Vec::new();
        for k in 0..8usize {
            let blocks = &blocks;
            handles.push(s.spawn(move || {
                let mut got = Vec::new();
                for r in 0..2 {
                    got.push(scan_pack(&blocks[(k + r) % blocks.len()]).unwrap());
                }
                got
            }));
        }
        handles.into_iter().map(|h| h.join().expect("线程 panic")).collect()
    });
    for (k, got) in results.into_iter().enumerate() {
        for (r, rep) in got.iter().enumerate() {
            same(*rep, single[(k + r) % single.len()], &format!("线程 {}", k));
        }
    }
    for (d, exp) in blocks.iter().zip(single.iter()) {
        same(scan_pack(d).unwrap(), *exp, "并发后复算");
    }
}
