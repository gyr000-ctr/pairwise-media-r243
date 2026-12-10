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

/// LSB 优先的连续位流读取器：只持有载荷切片与栈上位缓冲，全程零堆分配。
///
/// 缓冲不足时优先一次补 4 字节；靠近载荷末端（剩不足 4 字节）逐字节补，
/// 因此在任意长度的合法载荷上都不会越界。构造时保证载荷恰含 `64*w` 位，
/// 取用次数也恰为 64 次，末端数据必然够用；`take` 中的 `get` 兜底仅作防御，
/// 保证即使遇到构造异常的缓冲也不 panic。
struct BitReader<'a> {
    buf: &'a [u8],
    acc: u64,
    bits: u32,
}

impl<'a> BitReader<'a> {
    #[inline]
    fn new(buf: &'a [u8]) -> Self {
        Self { buf, acc: 0, bits: 0 }
    }

    /// 取出低位在前的 w 位（1..=32），其余位整体向低位移动。
    #[inline]
    fn take(&mut self, w: u32) -> u32 {
        if self.bits < w {
            if self.buf.len() >= 4 {
                let word = u32::from_le_bytes([self.buf[0], self.buf[1], self.buf[2], self.buf[3]]);
                self.acc |= (word as u64) << self.bits;
                self.bits += 32;
                self.buf = &self.buf[4..];
            } else {
                let mut n = 0usize;
                while self.bits < w {
                    // 合法载荷下此处一定有字节；unwrap_or 纯为防御性不 panic。
                    let byte = self.buf.get(n).copied().unwrap_or(0);
                    self.acc |= (byte as u64) << self.bits;
                    self.bits += 8;
                    n += 1;
                }
                self.buf = &self.buf[n..];
            }
        }
        let v = (self.acc & ((1u64 << w) - 1)) as u32;
        self.acc >>= w;
        self.bits -= w;
        v
    }
}

/// 解码一块，更新块内取值和 `bsum`、块内位置加权和 `bpos = Σ v*k`（k 从 0 起）
/// 与全局最大值。全部运算在栈上完成，索引均由前置长度检查或切片迭代器担保。
#[inline]
fn decode_block(payload: &[u8], w: u32, max_value: &mut u32) -> (u64, u64) {
    let mut bsum = 0u64;
    let mut bpos = 0u64;
    let mut put = |k: u64, v: u32| {
        bsum += v as u64;
        bpos += (v as u64) * k;
        if v > *max_value {
            *max_value = v;
        }
    };
    match w {
        // 位宽 0：64 个取值全为 0，载荷为空。
        0 => {}
        // 8/16/32 位宽下每个取值恰好对齐 1/2/4 字节，直接按小端定长解包。
        8 => {
            for (k, &byte) in payload.iter().enumerate() {
                put(k as u64, byte as u32);
            }
        }
        16 => {
            for (k, c) in payload.chunks_exact(2).enumerate() {
                put(k as u64, u16::from_le_bytes([c[0], c[1]]) as u32);
            }
        }
        32 => {
            for (k, c) in payload.chunks_exact(4).enumerate() {
                put(k as u64, u32::from_le_bytes([c[0], c[1], c[2], c[3]]));
            }
        }
        // 其余位宽（1..=31 的非 8 倍数）走通用 LSB 位流读取器。
        _ => {
            let mut rd = BitReader::new(payload);
            for k in 0..VALUES_PER_BLOCK as u64 {
                put(k, rd.take(w));
            }
        }
    }
    (bsum, bpos)
}

/// 逐项返回批量位流的统计量与加权得分；错误码见 Code。
///
/// 与现状实现/朴素参照逐字节同构地走查格式，错误检查顺序一致，因此五类致命
/// 错误返回同一编号；不做任何堆分配，也不会 panic。位置加权和按 i128 整数
/// 精确累加，最后一次性套用 `偏置 * 取值数 + 步长 * 位置加权和`，与整数精确
/// 参照同一个表达式求值。
pub fn scan_pack(data: &[u8]) -> Result<Report, Code> {
    let (m, bias, step) = header(data)?;
    let mut off = 32usize;

    let mut value_sum = 0u64;
    let mut max_value = 0u32;
    let mut digest = 0u32;
    // 全局位置加权和：Σ v * 全局序号（从 0 起），i128 容纳全部合法规模。
    let mut pos_sum = 0i128;
    let mut base = 0i128;

    for _b in 0..m {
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
        let payload = &data[off..off + need];
        off += need;

        let (bsum, bpos) = decode_block(payload, w, &mut max_value);
        value_sum += bsum;
        digest ^= block_mix(w, bsum);
        // 块内序号 k 对应全局序号 base+k：Σ v*(base+k) = base*bsum + bpos。
        pos_sum += base * (bsum as i128) + (bpos as i128);
        base += VALUES_PER_BLOCK as i128;
    }

    let extra = data.len() - off;
    if extra >= 8 {
        return Err(Code::LengthMismatch);
    }

    let values = (m * VALUES_PER_BLOCK) as u64;
    let score = bias * (values as f64) + step * (pos_sum as f64);
    Ok(Report {
        blocks: m as u64,
        values,
        value_sum,
        max_value,
        digest,
        residues: extra as u64,
        score,
    })
}
