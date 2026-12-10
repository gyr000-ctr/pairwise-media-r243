
"""梯度分片构造（按种子生成；验收侧另有未公开的畸形构造）。

分片布局（小端）：
  [0:4]   魔数 u32 = 0x47535031
  [4:8]   分片编号 u32，取值 0..4095
  [8:12]  条目数 u32，取值 1..65536
  [12:20] 保留 u64，必须为 0
  随后 条目数 条：索引 u32（0..65535）| 取值 f64，共 12 字节

多个分片首尾相接构成一条流，流可以被任意切块，条目边界可能落在块中间。
返回 (字节串, 分片起始偏移列表)。
"""
import random
import struct

MAGIC = 0x47535031
MAXSHARD = 4096
MAXENTRIES = 65536
MAXIDX = 65536
HEAD = 20


def shard(ident, pairs, reserved=0, magic=MAGIC, count=None, idx=None):
    """拼一个分片；count/idx/reserved 可覆盖，用于畸形构造。"""
    n = len(pairs) if count is None else count
    out = [struct.pack("<IIIQ", magic, ident, n, reserved)]
    for i, (j, v) in enumerate(pairs):
        out.append(struct.pack("<Id", idx[i] if idx else j, v))
    return b"".join(out)


def _join(parts):
    out = b"".join(parts)
    marks = []
    at = 0
    for p in parts:
        marks.append(at)
        at += len(p)
    marks.append(at)
    return out, marks


def stream(case="uniform", seed=7):
    """返回 (字节串, 分片起始偏移列表)。"""
    rnd = random.Random(seed)
    parts = []
    if case == "empty":
        return b"", [0]
    if case == "tiny":
        parts.append(shard(0, [(0, 1.5), (3, -2.25), (7, 0.5)]))
        parts.append(shard(1, [(3, 0.25), (9, 4.0), (0, -1.5)]))
        return _join(parts)
    if case == "single":
        parts.append(shard(0, [(5, 2.5)]))
        return _join(parts)
    if case == "dup":
        for s in range(3):
            pairs = [(11, 1.0 if i % 2 else -1.0) for i in range(512)]
            parts.append(shard(s, pairs))
    elif case == "uniform":
        for s in range(8):
            pairs = [(rnd.randrange(1024), rnd.gauss(0.0, 1.0)) for _ in range(64)]
            parts.append(shard(s, pairs))
    elif case == "overlap":
        for s in range(4):
            pairs = [(rnd.randrange(32), rnd.gauss(0.0, 1.0)) for _ in range(256)]
            parts.append(shard(s, pairs))
    elif case == "offset":
        for s in range(4):
            pairs = [(rnd.randrange(64), 1e15 + rnd.gauss(0.0, 0.5))
                     for _ in range(256)]
            parts.append(shard(s, pairs))
    elif case == "scale":
        for s in range(3):
            pairs = [(rnd.randrange(48), rnd.gauss(0.0, 1.0) * 1e150)
                     for _ in range(128)]
            parts.append(shard(s, pairs))
    elif case == "cancel":
        for s in range(4):
            pairs = []
            for i in range(128):
                j = i % 16
                pairs.append((j, 1e9 + (i % 63) - 31 + (j - 8) * 0.25))
            parts.append(shard(s, pairs))
    elif case == "subnormal":
        for s in range(2):
            pairs = [(rnd.randrange(16), 5e-324 * (1 + i % 9)) for i in range(96)]
            parts.append(shard(s, pairs))
    elif case == "bulk":
        for s in range(32):
            pairs = [(rnd.randrange(4096), rnd.gauss(0.0, 1.0)) for _ in range(1024)]
            parts.append(shard(s, pairs))
    elif case == "bulk10":
        for s in range(320):
            pairs = [(rnd.randrange(4096), rnd.gauss(0.0, 1.0)) for _ in range(1024)]
            parts.append(shard(s, pairs))
    elif case == "scale1":
        for s in range(4):
            pairs = [(rnd.randrange(4096), rnd.gauss(0.0, 1.0)) for _ in range(256)]
            parts.append(shard(s, pairs))
    elif case == "scale10":
        for s in range(40):
            pairs = [(rnd.randrange(4096), rnd.gauss(0.0, 1.0)) for _ in range(256)]
            parts.append(shard(s, pairs))
    elif case == "big":
        for s in range(8):
            pairs = [(rnd.randrange(8192), rnd.gauss(0.0, 1.0)) for _ in range(8192)]
            parts.append(shard(s, pairs))
    elif case == "huge":
        for s in range(64):
            pairs = [(rnd.randrange(65536), 0.5 if s % 2 else -0.25)
                     for _ in range(8192)]
            parts.append(shard(s, pairs))
    else:
        raise ValueError(case)
    return _join(parts)


def split(data, mode="whole", seed=7, k=2, step=12):
    """把字节串切成片段列表（whole / byte / entry / random）。"""
    n = len(data)
    if mode == "whole":
        return [data]
    if mode == "byte":
        return [data[i:i + 1] for i in range(n)] or [b""]
    if mode == "entry":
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
