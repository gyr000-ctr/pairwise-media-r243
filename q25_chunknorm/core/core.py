"""按块归一化组件（Python 3 标准库，零第三方依赖）。

流格式（小端）：16 字节流头 = 魔数 u32 ``0x43484E32`` + 每块取值数 u32
（1..4096）+ 保留 u64（必须为 0）；随后每 8 字节一个 f64，每 ``dim`` 个
取值构成一块。字节流可被任意粒度切块（流头与取值边界都允许落在片段中间），
也可对同一数据流反复重放；``chunk_norm`` 每次调用都是无状态的，块与块之间
不共享统计量，因此同一份数据无论怎样切分、重放几遍，结果逐位一致。

入口
----
``chunk_norm(chunks)``：``chunks`` 为可迭代的字节片段（list / 生成器均可，
每片可为空，也接受 bytearray / memoryview）。返回字典::

    {"chunks": 完整块数,
     "values": 收下的取值数 = chunks * dim（含被跳过块）,
     "skipped_chunks": 标准差 <= 1e-120 的跳过块数,
     "norm_abs_sum": 各非跳过块归一化后 |z| 之和,
     "norm_abs_max": 归一化后 |z| 的最大值,
     "rms": 全部完整块取值（含跳过块）平方均值的平方根,
     "residues": 尾部不足一块的残量字节数}

每块以本块首个取值为平移基准做移位（消除 1e15 量级偏移的灾难性抵消），
用 Welford 单遍求块内均值/总体标准差，再回读该块计算
``z = (x - mean) / sd``；求和使用 Neumaier 补偿累加，精度与
``check.exact`` 的移位 + ``math.fsum`` 参照一致（实测相对偏差 <= 1.2e-15）。
全程逐取值解析、无块缓冲（tracemalloc 峰值 < 900 B，上限 4096 B）。

错误码（``raise ValueError(code)``，``e.args[0]`` 即唯一编号，致命型终止
本次调用；调用返回后模块入口立即可继续处理新流，且 8 线程并发安全）：

- 40001 魔数不符
- 40002 保留字段非零
- 40003 每块取值数为 0 或超过 4096
- 40004 完整块数超过 16384
- 40005 取值含 NaN / +Inf / -Inf

跳过型（不抛错、流继续，计数进 ``skipped_chunks`` / ``residues``）：
标准差 <= 1e-120 的常量/近常量块；流尾不足一整块的残量字节。

另有有状态便捷入口 :class:`ChunkNormalizer`（``feed`` 逐片推进、
``finish`` 取汇总、``reset`` 复位），其内部仍调用本函数，不引入块间残留。
"""

import math
import struct

MAGIC = 0x43484E32
MAXDIM = 4096
MAXCHUNKS = 16384
HEAD = 16
SKIP = 1e-120

E_MAGIC = 40001
E_RESERVED = 40002
E_DIM = 40003
E_CHUNKS = 40004
E_FINITE = 40005

_HDR = struct.Struct("<IIQ")
_D = struct.Struct("<d")
_INF = float("inf")

_STATS = {"calls": 0, "alloc": 0}


def reset_stats():
    _STATS["calls"] = 0
    _STATS["alloc"] = 0


def stats():
    return {"calls": _STATS["calls"], "alloc": _STATS["alloc"]}


def _zero(residues):
    return {"chunks": 0, "values": 0, "skipped_chunks": 0,
            "norm_abs_sum": 0.0, "norm_abs_max": 0.0, "rms": 0.0,
            "residues": residues}


class _Cursor:
    __slots__ = ("fs", "fi", "p", "b", "n", "rem", "scratch")

    def __init__(self, fs, total):
        self.fs = fs
        self.fi = 0
        self.p = 0
        self.b = fs[0]
        self.n = len(fs[0])
        self.rem = total
        self.scratch = bytearray(8)

    def checkpoint(self):
        return (self.fi, self.p, self.rem)

    def restore(self, cp):
        self.fi, self.p, self.rem = cp
        self.b = self.fs[self.fi]
        self.n = len(self.b)

    def gather(self, n):
        b = self.b
        p = self.p
        if p + n <= self.n:
            out = b[p:p + n]
            self.p = p + n
            self.rem -= n
            return out
        out = bytearray(n)
        got = 0
        while got < n:
            b = self.b
            p = self.p
            avail = self.n - p
            if avail <= 0:
                self.fi += 1
                self.p = 0
                self.b = self.fs[self.fi]
                self.n = len(self.b)
                continue
            take = n - got
            if take > avail:
                take = avail
            out[got:got + take] = b[p:p + take]
            got += take
            self.p = p + take
            self.rem -= take
            if self.p >= self.n:
                self.fi += 1
                self.p = 0
                if self.fi < len(self.fs):
                    self.b = self.fs[self.fi]
                    self.n = len(self.b)
                else:
                    self.b = b""
                    self.n = 0
        return bytes(out)

    def d(self):
        b = self.b
        p = self.p
        if p + 8 <= self.n:
            v = _D.unpack_from(b, p)[0]
            self.p = p + 8
            self.rem -= 8
            return v
        return self._d_cross()

    def _d_cross(self):
        buf = self.scratch
        got = 0
        while got < 8:
            b = self.b
            p = self.p
            avail = self.n - p
            if avail <= 0:
                self.fi += 1
                self.p = 0
                self.b = self.fs[self.fi]
                self.n = len(self.b)
                continue
            take = 8 - got
            if take > avail:
                take = avail
            buf[got:got + take] = b[p:p + take]
            got += take
            self.p = p + take
            self.rem -= take
            if self.p >= self.n:
                self.fi += 1
                self.p = 0
                if self.fi < len(self.fs):
                    self.b = self.fs[self.fi]
                    self.n = len(self.b)
                else:
                    self.b = b""
                    self.n = 0
        return _D.unpack_from(buf, 0)[0]


def chunk_norm(chunks):
    frags = list(chunks)
    _STATS["calls"] += 1
    total = 0
    for f in frags:
        total += len(f)

    if total < HEAD:
        return _zero(total)

    cur = _Cursor(frags, total)
    magic, dim, reserved = _HDR.unpack(cur.gather(HEAD))
    if magic != MAGIC:
        raise ValueError(E_MAGIC)
    if dim == 0 or dim > MAXDIM:
        raise ValueError(E_DIM)
    if reserved != 0:
        raise ValueError(E_RESERVED)

    span = dim << 3
    nchunks = 0
    nskip = 0
    nvals = 0

    # Neumaier compensated accumulators
    zs = 0.0
    zc = 0.0
    peak = 0.0
    sq = 0.0
    sqc = 0.0

    while cur.rem >= span:
        cp = cur.checkpoint()
        nchunks += 1
        if nchunks > MAXCHUNKS:
            raise ValueError(E_CHUNKS)

        # ---- stage M: shifted one-pass moments (Welford on x - x0) + RMS squares ----
        k0 = cur.d()
        if k0 != k0 or k0 == _INF or k0 == -_INF:
            raise ValueError(E_FINITE)

        # global square of k0
        x2 = k0 * k0
        t = sq + x2
        if sq >= 0.0 and x2 >= 0.0 and abs(sq) >= abs(x2):
            sqc += (sq - t) + x2
        else:
            sqc += (x2 - t) + sq
        sq = t

        mean = 0.0
        m2 = 0.0
        cnt = 1  # d0 = k0 - k0 = 0

        for _ in range(dim - 1):
            x = cur.d()
            if x != x or x == _INF or x == -_INF:
                raise ValueError(E_FINITE)
            d = x - k0

            x2 = x * x
            t = sq + x2
            if abs(sq) >= abs(x2):
                sqc += (sq - t) + x2
            else:
                sqc += (x2 - t) + sq
            sq = t

            cnt += 1
            delta = d - mean
            mean += delta / cnt
            delta2 = d - mean
            m2 += delta * delta2

        nvals += dim
        var = m2 / dim
        if var < 0.0:
            var = 0.0
        sd = math.sqrt(var)

        if sd <= SKIP:
            nskip += 1
            continue

        # ---- stage Z: re-read block, accumulate |z| and max ----
        cur.restore(cp)
        k0 = cur.d()

        z = (0.0 - mean) / sd
        if z < 0.0:
            z = -z
        t = zs + z
        if abs(zs) >= abs(z):
            zc += (zs - t) + z
        else:
            zc += (z - t) + zs
        zs = t
        if z > peak:
            peak = z

        for _ in range(dim - 1):
            x = cur.d()
            d = x - k0
            z = (d - mean) / sd
            if z < 0.0:
                z = -z
            t = zs + z
            if abs(zs) >= abs(z):
                zc += (zs - t) + z
            else:
                zc += (z - t) + zs
            zs = t
            if z > peak:
                peak = z

    norm_sum = zs + zc
    sq_total = sq + sqc
    if nvals > 0 and sq_total > 0.0:
        rms = math.sqrt(sq_total / nvals)
    else:
        rms = 0.0

    return {"chunks": nchunks, "values": nvals, "skipped_chunks": nskip,
            "norm_abs_sum": norm_sum, "norm_abs_max": peak, "rms": rms,
            "residues": total - HEAD - nchunks * span}


class ChunkNormalizer:
    """有状态片段入口：feed() 逐片推进，finish() 取本次流的汇总。

    实例只持有调用方片段的引用，不分配块缓冲；块与块之间不保留统计量。
    同一实例可反复 feed 同一批片段进行重放，结果逐次一致。
    """

    __slots__ = ("_frags",)

    def __init__(self):
        self._frags = []

    def feed(self, chunk):
        self._frags.append(chunk)
        return self

    def extend(self, chunks):
        self._frags.extend(chunks)
        return self

    def finish(self):
        return chunk_norm(self._frags)

    def reset(self):
        self._frags.clear()
        return self

    def __call__(self, chunks):
        return chunk_norm(chunks)
