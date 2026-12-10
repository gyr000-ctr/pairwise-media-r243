use std::time::Instant;

use q25_bitpack2::{baseline, measure, scan_pack, VALUES_PER_BLOCK};

fn pack<F>(blocks: usize, w: u32, bias: f64, step: f64, mut fill: F) -> Vec<u8>
where
    F: FnMut(usize, usize) -> u32,
{
    let mut out = Vec::new();
    out.extend_from_slice(&(blocks as u32).to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes());
    out.extend_from_slice(&bias.to_le_bytes());
    out.extend_from_slice(&step.to_le_bytes());
    out.extend_from_slice(&0u64.to_le_bytes());
    let mask = if w == 0 {
        0
    } else if w >= 32 {
        0xFFFF_FFFF
    } else {
        (1u32 << w) - 1
    };
    for _b in 0..blocks {
        out.push(w as u8);
        let nbytes = 8 * w as usize;
        let start = out.len();
        out.resize(start + nbytes, 0u8);
        for k in 0..VALUES_PER_BLOCK {
            let v = fill(_b, k) & mask;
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

fn xorshift(state: &mut u64) -> u64 {
    let mut x = *state;
    x ^= x << 13;
    x ^= x >> 7;
    x ^= x << 17;
    *state = x;
    x
}

fn main() {
    let blocks = 512usize;
    let width = 16u32;
    let mut st = 0x9E37_79B9u64 | 1;
    let data = pack(blocks, width, 0.5, 0.25, move |_b, _k| {
        (xorshift(&mut st) & 0xFFFF) as u32
    });

    let t0 = Instant::now();
    let base = baseline(&data).unwrap();
    let tb = t0.elapsed().as_secs_f64();

    let mut tn = f64::INFINITY;
    let mut peak = 0usize;
    let mut allocs = 0u64;
    for _ in 0..5 {
        let t0 = Instant::now();
        let (rep, mem) = measure(|| scan_pack(&data).unwrap());
        let dt = t0.elapsed().as_secs_f64();
        if dt < tn {
            tn = dt;
        }
        peak = mem.peak;
        allocs = mem.allocs;
        std::hint::black_box(rep);
    }
    println!(
        "bitpack2 bytes={} blocks={} values={} base_ms={:.3} scan_ms={:.3} ns_per_value={:.2}",
        data.len(),
        blocks,
        blocks * VALUES_PER_BLOCK,
        tb * 1e3,
        tn * 1e3,
        tn * 1e9 / ((blocks * VALUES_PER_BLOCK) as f64)
    );
    println!(
        "bitpack2 ratio={:.2}x peak_extra={} B allocs={} value_sum={} score={:.17e}",
        tb / tn.max(1e-9),
        peak,
        allocs,
        base.value_sum,
        base.score
    );
}
