
"""事件流构造（按种子生成；验收侧另有未公开的畸形构造）。

流头 16 字节（小端）：魔数 u32 = 0x574E3201，窗口跨度 u32（1..2147483648），
保留 u64 必须为 0。随后每 16 字节一个事件：时间戳 u32、序号 u32、取值 f64。
时间戳按 32 位回绕单调不减，流可以被任意切块，事件边界可能落在块中间。
返回 (字节串, 事件起始偏移列表)。
"""
import random
import struct

MAGIC = 0x574E3201
MAXSPAN = 0x80000000
MAXEV = 1048576
HEAD = 16
EV = 16


def header(span, reserved=0, magic=MAGIC):
    return struct.pack("<IIQ", magic, span, reserved)


def event(ts, seq, value):
    return struct.pack("<IId", ts, seq, value)


def stream(case="uniform", seed=7):
    """返回 (字节串, 事件起始偏移列表)。"""
    rnd = random.Random(seed)
    if case == "empty":
        return b"", [0]
    if case == "single":
        parts = [header(10), event(5, 0, 2.5)]
    elif case == "tiny":
        parts = [header(4), event(0, 0, 1.0), event(2, 1, 3.0),
                 event(6, 2, -1.0), event(7, 3, 0.5)]
    elif case == "uniform":
        parts = [header(16)]
        ts = 0
        for i in range(512):
            ts += rnd.randrange(1, 8)
            parts.append(event(ts, i, rnd.gauss(0.0, 1.0)))
    elif case == "wide":
        parts = [header(1 << 30)]
        ts = 0
        for i in range(512):
            ts += rnd.randrange(1, 4)
            parts.append(event(ts, i, rnd.gauss(0.0, 3.0)))
    elif case == "wrap":
        parts = [header(40)]
        ts = 0xFFFFFF00
        for i in range(256):
            ts = (ts + rnd.randrange(1, 9)) & 0xFFFFFFFF
            parts.append(event(ts, i, float(i) * 0.25 - 8.0))
    elif case == "offset":
        parts = [header(32)]
        ts = 0
        for i in range(256):
            ts += 3
            parts.append(event(ts, i, 1e15 + rnd.gauss(0.0, 0.5)))
    elif case == "scale":
        parts = [header(1 << 20)]
        ts = 0
        for i in range(64):
            ts += 5
            parts.append(event(ts, i, rnd.gauss(0.0, 1.0) * 1e150))
    elif case == "micro":
        parts = [header(24)]
        ts = 0
        for i in range(96):
            ts += 2
            parts.append(event(ts, i, rnd.gauss(0.0, 1.0) * 1e-150))
    elif case == "numeric":
        vals = (1e16, 1.0, -1e16, 5e-324, -5e-324, 1e150, -1e150, 3.5, -0.0, 1e-300)
        parts = [header(3)]
        for i, v in enumerate(vals):
            parts.append(event(i * 2, i, v))
    elif case == "bulk":
        parts = [header(32)]
        ts = 0
        for i in range(4096):
            ts += 1 if i % 5 else 33
            parts.append(event(ts, i, 0.25 - (i % 7) * 0.125))
    elif case == "bulk10":
        parts = [header(32)]
        ts = 0
        for i in range(40960):
            ts += 1 if i % 5 else 33
            parts.append(event(ts, i, 0.25 - (i % 7) * 0.125))
    elif case == "scale1":
        parts = [header(32)]
        ts = 0
        for i in range(512):
            ts += 1 if i % 5 else 33
            parts.append(event(ts, i, 0.25 - (i % 7) * 0.125))
    elif case == "scale10":
        parts = [header(32)]
        ts = 0
        for i in range(5120):
            ts += 1 if i % 5 else 33
            parts.append(event(ts, i, 0.25 - (i % 7) * 0.125))
    elif case == "huge":
        parts = [header(64)]
        ts = 0
        for i in range(262144):
            ts += 1
            parts.append(event(ts, i, 0.5 if i % 3 else -0.25))
    else:
        raise ValueError(case)
    out = b"".join(parts)
    marks = [0] + [HEAD + i * EV for i in range((len(parts) - 1))]
    return out, marks


def split(data, mode="whole", seed=7, k=2):
    """把字节串切成片段列表（whole / byte / event / random）。"""
    n = len(data)
    if mode == "whole":
        return [data]
    if mode == "byte":
        return [data[i:i + 1] for i in range(n)] or [b""]
    if mode == "event":
        head = data[:HEAD]
        rest = data[HEAD:]
        return [head] + [rest[i:i + EV] for i in range(0, len(rest), EV)]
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
