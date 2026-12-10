
"""帧流构造（按种子生成；验收侧另有未公开的畸形构造）。

帧布局（小端）：
  [0:2]    魔数 u16 = 0x5AA5
  [2]      版本字段宽度 w，取值 1 / 2 / 4
  [3:3+w]  版本号：低字节 1..3，其余字节必须为 0
  [3+w]    长度字段宽度 s，取值 1 / 2 / 4
  版本 1：长度（小端 u(8s) 位）| 序号 u32 | 载荷 adler32 u32      头部 12+w+s 字节
  版本 2：长度（小端 u(8s) 位）| 时间戳 u32 | 序号 u32 | 载荷 crc32 u32
                                                                  头部 16+w+s 字节
  版本 3：长度（大端 u(8s) 位）| 载荷 crc32 u32                    头部 8+w+s 字节

载荷前 8 字节是一个 f64 取值，其余为内容字节。w 与 s 各自独立，同一流里可以逐帧
不同。返回 (字节串, 帧起始偏移列表)。
"""
import random
import struct
import zlib

MAGIC = 0x5AA5
MAXPAY = 1 << 20
WIDTHS = (1, 2, 4)
VERW = {1: 1, 2: 2, 3: 4}
LENW = {1: 1, 2: 2, 3: 4}


def raw_frame(ver, payload, seq=0, ts=0, w=None, s=None, magic=MAGIC, hi=0,
              vb=None, plen=None, ck=None):
    """拼一帧；w/s/vb/hi/plen/ck 可单独覆盖，用于宽度混排与畸形构造。"""
    w = VERW[ver] if w is None else w
    s = LENW[ver] if s is None else s
    n = len(payload) if plen is None else plen
    head = struct.pack("<H", magic) + bytes([w, ver if vb is None else vb])
    head += bytes([hi]) * (w - 1) + bytes([s])
    head += int(n).to_bytes(s, "big" if ver == 3 else "little")
    if ver == 1:
        c = (zlib.adler32(payload) & 0xFFFFFFFF) if ck is None else (ck & 0xFFFFFFFF)
        head += struct.pack("<II", seq, c)
    elif ver == 2:
        c = (zlib.crc32(payload) & 0xFFFFFFFF) if ck is None else (ck & 0xFFFFFFFF)
        head += struct.pack("<III", ts, seq, c)
    else:
        c = (zlib.crc32(payload) & 0xFFFFFFFF) if ck is None else (ck & 0xFFFFFFFF)
        head += struct.pack("<I", c)
    return head + payload


def frame(ver, value, content=b"", seq=0, ts=0, **kw):
    return raw_frame(ver, struct.pack("<d", value) + content, seq, ts, **kw)


def _join(parts):
    out = b"".join(parts)
    marks = []
    at = 0
    for p in parts:
        marks.append(at)
        at += len(p)
    marks.append(at)
    return out, marks


def stream(case="mixed", seed=7):
    """返回 (字节串, 帧起始偏移列表)。"""
    rnd = random.Random(seed)
    parts = []
    if case == "empty":
        return b"", [0]
    if case == "tiny":
        for i in range(3):
            parts.append(frame((1, 2, 3)[i], 1.5 - i, bytes([7 + i]), i, w=None))
        return _join(parts)
    if case == "v1":
        for i in range(24):
            w = WIDTHS[i % 3]
            s = WIDTHS[(i + 1) % 3]
            parts.append(frame(1, rnd.uniform(-2.0, 2.0),
                               bytes([65 + i % 26]) * (1 + i % 17), i, w=w, s=s))
    elif case == "v2":
        for i in range(18):
            w = WIDTHS[(i + 2) % 3]
            s = WIDTHS[i % 3]
            parts.append(frame(2, rnd.gauss(0.0, 1.0),
                               bytes([97 + i % 26]) * (1 + i % 29), i, 1000 + i,
                               w=w, s=s))
    elif case == "v3":
        for i in range(18):
            w = WIDTHS[i % 3]
            s = WIDTHS[(i + 2) % 3]
            parts.append(frame(3, rnd.uniform(-5.0, 5.0),
                               bytes([48 + i % 10]) * (1 + i % 31), i, w=w, s=s))
    elif case == "mixed":
        for g in range(4):
            for i in range(7):
                ver = (1, 2, 3, 2)[(g + i) % 4]
                w = WIDTHS[(g + i) % 3]
                s = WIDTHS[(g + 2 * i) % 3]
                parts.append(frame(ver, rnd.gauss(0.0, 1.0),
                                   bytes([33 + (i * 7 + j) % 90
                                          for j in range(1 + i % 40)]),
                                   i, 500 + i, w=w, s=s))
    elif case == "wide":
        for i in range(16):
            parts.append(frame((1, 2, 3)[i % 3], float(i) * 0.5,
                               bytes([12 + i]) * (2 + i % 11), i, 7 + i, w=4, s=4))
    elif case == "numeric":
        vals = (1e16, 1.0, -1e16, 5e-324, -5e-324, 1e150, -1e150, 3.5, -0.0, 0.1)
        for i, v in enumerate(vals):
            parts.append(frame((1, 2, 3)[i % 3], v,
                               bytes([(i + 1) * 3]) * (1 + i), i, i, w=None))
    elif case == "long":
        for i in range(6):
            parts.append(frame((1, 2, 3)[i % 3], rnd.uniform(-3.0, 3.0),
                               bytes([(i * 31 + j) & 0xFF for j in range(1024)]),
                               i, i, w=WIDTHS[i % 3], s=4 if i % 2 else 2))
    elif case == "bulk":
        for i in range(128):
            parts.append(frame((1, 2, 3)[i % 3], 0.25 - (i % 5) * 0.5,
                               bytes([i & 0xFF]) * 512, i, i,
                               w=WIDTHS[i % 3], s=2 if i % 2 else 4))
    elif case == "big":
        for i in range(1024):
            parts.append(frame(1 if i % 2 else 2, 0.25, bytes([i & 0xFF]) * 512,
                               i, i, w=1, s=2))
    elif case == "scale":
        for i in range(320):
            parts.append(frame((1, 2, 3)[i % 3], 0.25 - (i % 5) * 0.5,
                               bytes([i & 0xFF]) * 512, i, i,
                               w=WIDTHS[i % 3], s=2 if i % 2 else 4))
    elif case == "huge":
        for i in range(8192):
            parts.append(frame(3 if i % 3 else 2, 0.5 - (i % 7) * 0.25,
                               bytes([i & 0xFF]) * 512, i, i, w=2, s=2))
    else:
        raise ValueError(case)
    return _join(parts)


def split(data, mode="whole", seed=7, k=2):
    """把字节串切成片段列表（whole / byte / pairs / random）。"""
    n = len(data)
    if mode == "whole":
        return [data]
    if mode == "byte":
        return [data[i:i + 1] for i in range(n)] or [b""]
    if mode == "pairs":
        return [data[i:i + 3] for i in range(0, n, 3)] or [b""]
    if mode == "random":
        rnd = random.Random(seed)
        cuts = sorted(rnd.sample(range(1, n), min(k, max(n - 1, 0)))) if n > 1 else []
        out = []
        prev = 0
        for c in cuts:
            out.append(data[prev:c])
            prev = c
        out.append(data[prev:])
        return out
    raise ValueError(mode)
