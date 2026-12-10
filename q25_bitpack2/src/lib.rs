//! 位打包批量解码：现状实现与待提速的高频调用段入口。
//!
//! 批量位流布局（小端）：32 字节头（块数 u32、保留 u32、偏置 f64、步长 f64、
//! 保留 u64），随后 块数 个块：每块 1 字节位宽 w（0..32），随后 8*w 字节载荷。
//! 载荷是一个连续位流，第 k 个取值占第 k*w 到 (k+1)*w 位，低位在前，每块固定
//! 64 个取值。
//!
//! `scan_pack` 逐项交出：块数、取值数、取值之和、取值最大值、各块混合值的异或、
//! 尾部残量字节数，以及加权得分 `偏置 * 取值数 + 步长 * 位置加权和`；位置加权和
//! 是每个取值乘以其全局序号（从 0 起）之和，按整数精确累加。

use std::alloc::{GlobalAlloc, Layout, System};
use std::cell::Cell;

// ---- 堆分配观测：记录本线程的新增峰值与分配次数 ----

thread_local! {
    static LIVE: Cell<isize> = const { Cell::new(0) };
    static PEAK: Cell<isize> = const { Cell::new(0) };
    static ALLOCS: Cell<u64> = const { Cell::new(0) };
}

pub struct Tracker;

unsafe impl GlobalAlloc for Tracker {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        let p = System.alloc(layout);
        if !p.is_null() {
            count();
            bump(layout.size() as isize);
        }
        p
    }

    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        System.dealloc(ptr, layout);
        shrink(layout.size() as isize);
    }

    unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, new_size: usize) -> *mut u8 {
        let p = System.realloc(ptr, layout, new_size);
        if !p.is_null() {
            count();
            bump(new_size as isize - layout.size() as isize);
        }
        p
    }
}

fn count() {
    let _ = ALLOCS.try_with(|c| c.set(c.get() + 1));
}

fn bump(d: isize) {
    let _ = LIVE.try_with(|live| {
        let n = live.get() + d;
        live.set(n);
        let _ = PEAK.try_with(|peak| {
            if n > peak.get() {
                peak.set(n);
            }
        });
    });
}

fn shrink(d: isize) {
    let _ = LIVE.try_with(|live| live.set(live.get() - d));
}

#[global_allocator]
static GLOBAL: Tracker = Tracker;

/// 一次调用的分配记账。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Mem {
    pub peak: usize,
    pub allocs: u64,
}

/// 在闭包执行期间记录本线程的新增分配峰值与分配次数。
pub fn measure<R>(f: impl FnOnce() -> R) -> (R, Mem) {
    let base = LIVE.with(|c| c.get());
    PEAK.with(|p| p.set(base));
    ALLOCS.with(|c| c.set(0));
    let r = f();
    let peak = PEAK.with(|p| p.get());
    let allocs = ALLOCS.with(|c| c.get());
    (r, Mem { peak: (peak - base).max(0) as usize, allocs })
}

// ---- 错误码 ----

#[repr(u32)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Code {
    /// 头部不足 32 字节。
    HeaderTooShort = 40001,
    /// 块数为 0 或超过 65536。
    BadBlocks = 40002,
    /// 某块的位宽超过 32。
    WidthOutOfRange = 40003,
    /// 头部的 flags 或保留字段非零。
    ReservedNotZero = 40004,
    /// 主体字节数与声明不符（块载荷不足，或多出 8 字节以上）。
    LengthMismatch = 40005,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Report {
    pub blocks: u64,
    pub values: u64,
    pub value_sum: u64,
    pub max_value: u32,
    pub digest: u32,
    pub residues: u64,
    pub score: f64,
}

pub const MAX_BLOCKS: usize = 65_536;
pub const MAX_WIDTH: u32 = 32;
pub const VALUES_PER_BLOCK: usize = 64;

/// 字混合值：`digest` 是各块 `block_mix` 的异或。
pub fn mix(w: u64) -> u32 {
    let mut x = w ^ (w >> 33);
    x = x.wrapping_mul(0xff51_afd7_ed55_8ccd);
    x ^= x >> 33;
    x = x.wrapping_mul(0xc4ce_b9fe_1a85_ec53);
    ((x ^ (x >> 33)) & 0xFFFF_FFFF) as u32
}

/// 一块的混合值：由该块的位宽与该块取值之和合成。
pub fn block_mix(width: u32, sum: u64) -> u32 {
    mix((sum << 6) | (width as u64))
}

fn header(data: &[u8]) -> Result<(usize, f64, f64), Code> {
    if data.len() < 32 {
        return Err(Code::HeaderTooShort);
    }
    let m = u32::from_le_bytes([data[0], data[1], data[2], data[3]]) as usize;
    let flags = u32::from_le_bytes([data[4], data[5], data[6], data[7]]);
    if m == 0 || m > MAX_BLOCKS {
        return Err(Code::BadBlocks);
    }
    if flags != 0 {
        return Err(Code::ReservedNotZero);
    }
    for k in 24..32 {
        if data[k] != 0 {
            return Err(Code::ReservedNotZero);
        }
    }
    let bias = f64::from_le_bytes([
        data[8], data[9], data[10], data[11], data[12], data[13], data[14], data[15],
    ]);
    let step = f64::from_le_bytes([
        data[16], data[17], data[18], data[19], data[20], data[21], data[22], data[23],
    ]);
    Ok((m, bias, step))
}

fn bit_at(body: &[u8], pos: usize) -> bool {
    (body[pos >> 3] >> (pos & 7)) & 1 == 1
}

/// 现状实现：把每块的位流摊成逐位表，每个取值再切出自己的那一段装进新向量，
/// 取值、权重、混合值分三个向量摊开，最后二次归集。
pub fn baseline(data: &[u8]) -> Result<Report, Code> {
    let (m, bias, step) = header(data)?;
    let mut off = 32usize;
    let mut bits: Vec<u8> = Vec::new();
    let mut vals: Vec<u32> = Vec::new();
    let mut weights: Vec<f64> = Vec::new();
    let mut mixes: Vec<u32> = Vec::new();
    for b in 0..m {
        if off + 1 > data.len() {
            return Err(Code::LengthMismatch);
        }
        let w = data[off] as u32;
        if w > MAX_WIDTH {
            return Err(Code::WidthOutOfRange);
        }
        off += 1;
        let need = 8 * w as usize;
        if off + need > data.len() {
            return Err(Code::LengthMismatch);
        }
        let body = &data[off..off + need];
        off += need;
        bits.clear();
        for pos in 0..(VALUES_PER_BLOCK * w as usize) {
            bits.push(bit_at(body, pos) as u8);
        }
        let mut bsum = 0u64;
        for k in 0..VALUES_PER_BLOCK {
            let seg: Vec<u8> = bits[k * w as usize..(k + 1) * w as usize].to_vec();
            let mut v = 0u32;
            for (i, flag) in seg.iter().enumerate() {
                if *flag != 0 {
                    v |= 1u32 << i;
                }
            }
            bsum += v as u64;
            vals.push(v);
            weights.push(bias + step * ((v as f64) * ((b * VALUES_PER_BLOCK + k) as f64)));
        }
        mixes.push(block_mix(w, bsum));
    }
    let extra = data.len() - off;
    if extra >= 8 {
        return Err(Code::LengthMismatch);
    }
    let mut value_sum = 0u64;
    let mut max_value = 0u32;
    for &v in vals.iter() {
        value_sum += v as u64;
        if v > max_value {
            max_value = v;
        }
    }
    let mut digest = 0u32;
    for &d in mixes.iter() {
        digest ^= d;
    }
    let mut acc = 0.0f64;
    let mut comp = 0.0f64;
    for &wt in weights.iter() {
        let t = acc + wt;
        if acc.abs() >= wt.abs() {
            comp += (acc - t) + wt;
        } else {
            comp += (wt - t) + acc;
        }
        acc = t;
    }
    Ok(Report {
        blocks: m as u64,
        values: (m * VALUES_PER_BLOCK) as u64,
        value_sum,
        max_value,
        digest,
        residues: extra as u64,
        score: acc + comp,
    })
}

// ---- 待实现 ----

/// 逐项返回批量位流的统计量与加权得分；错误码见 Code。
pub fn scan_pack(data: &[u8]) -> Result<Report, Code> {
    todo!()
}
