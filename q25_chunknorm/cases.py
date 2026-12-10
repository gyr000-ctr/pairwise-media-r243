
"""按块归一化语料构造（按种子生成；验收侧另有未公开的畸形构造）。

流头 16 字节（小端）：魔数 u32 = 0x43484E32，每块取值个数 u32（1..4096），
保留 u64 必须为 0。随后每 8 字节一个小端 f64，每 每块取值个数 个取值算一块。
流可以被任意切块，取值边界可能落在块中间。返回 (字节串, 块起始偏移列表)。
"""
import random
import struct

MAGIC = 0x43484E32
MAXDIM = 4096
MAXCHUNKS = 16384
HEAD = 16


def header(dim, reserved=0, magic=MAGIC):
    return struct.pack("<IIQ", magic, dim, reserved)


def _sym(dim, scale):
    """均值和为零的对称取值。"""
    return [((-1.0) ** i) * (1.0 + (i * 7) % 5) * scale for i in range(dim)]


def stream(case="uniform", seed=7):
    """返回 (字节串, 块起始偏移列表)。"""
    rnd = random.Random(seed)
    if case == "empty":
        return b"", [0]
    parts = []
    if case == "single":
        dim = 1
        parts = [header(dim), struct.pack("<d", 2.5)]
    elif case == "tiny":
        dim = 3
        parts = [header(dim)]
        for k in range(2):
            parts.append(struct.pack("<3d", 1.0 + k, 2.0, -0.5))
    elif case == "uniform":
        dim = 8
        parts = [header(dim)]
        for _k in range(64):
            parts.append(struct.pack("<8d", *[rnd.gauss(0.0, 1.0) for _ in range(dim)]))
    elif case == "wide":
        dim = 64
        parts = [header(dim)]
        for _k in range(16):
            parts.append(struct.pack("<64d", *[rnd.gauss(0.0, 2.0) for _ in range(dim)]))
    elif case == "odd":
        dim = 5
        parts = [header(dim)]
        for k in range(33):
            parts.append(struct.pack("<5d", *[(rnd.gauss(0.0, 1.0) + k * 0.5)
                                              for _ in range(dim)]))
    elif case == "offset":
        dim = 8
        parts = [header(dim)]
        for k in range(24):
            vals = [1e15 + x for x in _sym(dim, 1.0 + k % 4)]
            parts.append(struct.pack("<8d", *vals))
    elif case == "scale":
        dim = 8
        parts = [header(dim)]
        for k in range(4):
            vals = [1e150 + x for x in _sym(dim, 1e147 * (1 + k))]
            parts.append(struct.pack("<8d", *vals))
    elif case == "micro":
        dim = 6
        parts = [header(dim)]
        for k in range(6):
            vals = _sym(dim, 1e-150 * (1 + k))
            parts.append(struct.pack("<6d", *vals))
    elif case == "const":
        dim = 6
        parts = [header(dim)]
        for k in range(9):
            row = [rnd.gauss(0.0, 1.0) for _ in range(dim)]
            if k % 3 == 0:
                row = [7.5] * dim
            parts.append(struct.pack("<6d", *row))
    elif case == "numeric":
        dim = 4
        parts = [header(dim)]
        vals = (1e16, -1e16, 1e150, -1e150)
        parts.append(struct.pack("<4d", *vals))
        vals = (1e-150, -1e-150, 3.5, -3.5)
        parts.append(struct.pack("<4d", *vals))
        vals = (0.0, 0.0, 0.0, 0.0)
        parts.append(struct.pack("<4d", *vals))
    elif case == "bulk":
        dim = 256
        parts = [header(dim)]
        for _k in range(32):
            parts.append(struct.pack("<256d",
                                     *[rnd.gauss(0.0, 1.0) for _ in range(dim)]))
    elif case == "bulk10":
        dim = 256
        parts = [header(dim)]
        for _k in range(320):
            parts.append(struct.pack("<256d",
                                     *[rnd.gauss(0.0, 1.0) for _ in range(dim)]))
    elif case == "scale1":
        dim = 256
        parts = [header(dim)]
        for _k in range(4):
            parts.append(struct.pack("<256d",
                                     *[rnd.gauss(0.0, 1.0) for _ in range(dim)]))
    elif case == "scale10":
        dim = 256
        parts = [header(dim)]
        for _k in range(40):
            parts.append(struct.pack("<256d",
                                     *[rnd.gauss(0.0, 1.0) for _ in range(dim)]))
    elif case == "huge":
        dim = 4096
        parts = [header(dim)]
        for k in range(128):
            parts.append(struct.pack("<4096d",
                                     *[0.5 - (k % 5) * 0.25] * dim))
    else:
        raise ValueError(case)
    out = b"".join(parts)
    step = dim * 8
    marks = [HEAD + i * step for i in range((len(out) - HEAD) // step + 1)]
    return out, marks


def split(data, mode="whole", seed=7, k=2, dim=8):
    """把字节串切成片段列表（whole / byte / value / chunk / random）。"""
    n = len(data)
    if mode == "whole":
        return [data]
    if mode == "byte":
        return [data[i:i + 1] for i in range(n)] or [b""]
    if mode == "value":
        return [data[i:i + 8] for i in range(0, n, 8)] or [b""]
    if mode == "chunk":
        step = dim * 8
        head = data[:HEAD]
        rest = data[HEAD:]
        return [head] + [rest[i:i + step] for i in range(0, len(rest), step)]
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
