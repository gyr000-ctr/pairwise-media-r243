
"""公开检查：功能 / 精度 / 资源 / 边界 / 性能 / 稳定性，与两条参照同时比对。"""
import gc
import math
import random
import struct
import sys
import threading
import time
import tracemalloc
from fractions import Fraction

import cases
import core
import witness

REL = 1e-12
MEM_MAX = 4096
ACCEL = 20.0
DROP = 0.10
MAGIC = 0x43484E32
MAXDIM = 4096
MAXCHUNKS = 16384
HEAD = 16
SKIP = 1e-120
INF = float("inf")
KEYS = ("chunks", "values", "skipped_chunks", "residues")
FKEYS = ("norm_abs_sum", "norm_abs_max", "rms")


def fail(msg):
    print("FAIL %s" % msg)
    sys.exit(1)


def best_pair(a, b, reps=3):
    gc.disable()
    try:
        ta = float("inf")
        tb = float("inf")
        for _ in range(reps):
            t0 = time.perf_counter()
            a()
            dt = time.perf_counter() - t0
            if dt < ta:
                ta = dt
            t0 = time.perf_counter()
            b()
            dt = time.perf_counter() - t0
            if dt < tb:
                tb = dt
        return ta, tb
    finally:
        gc.enable()


def per_value_pair(small, big, n_small, n_big, reps=15):
    """同一轮内先后各测一次，取各轮「每项耗时之比」的中位数，抵消机器抖动。"""
    gc.disable()
    try:
        ratios = []
        ta = float("inf")
        tb = float("inf")
        for _ in range(reps):
            t0 = time.perf_counter()
            small()
            a = time.perf_counter() - t0
            t0 = time.perf_counter()
            big()
            b = time.perf_counter() - t0
            if a < ta:
                ta = a
            if b < tb:
                tb = b
            if a > 0.0 and b > 0.0:
                ratios.append((b / n_big) / (a / n_small))
        ratios.sort()
        med = ratios[len(ratios) // 2] if ratios else float("inf")
        return ta / n_small, tb / n_big, med
    finally:
        gc.enable()


def exact(blob):
    """第二条参照：整块随机访问、逐块移位后 fsum 求矩（不流式、无块缓冲）。"""
    L = len(blob)
    if L < HEAD:
        return {"chunks": 0, "values": 0, "skipped_chunks": 0,
                "norm_abs_sum": 0.0, "norm_abs_max": 0.0, "rms": 0.0,
                "residues": L}
    if int.from_bytes(blob[0:4], "little") != MAGIC:
        raise ValueError(40001)
    dim = int.from_bytes(blob[4:8], "little")
    if dim == 0 or dim > MAXDIM:
        raise ValueError(40003)
    if any(blob[8:16]):
        raise ValueError(40002)
    span = dim * 8
    at = HEAD
    chunks = 0
    skipped = 0
    zs = []
    peak = 0.0
    sq = []
    while at + span <= L:
        row = list(struct.unpack_from("<%dd" % dim, blob, at))
        at += span
        chunks += 1
        if chunks > MAXCHUNKS:
            raise ValueError(40004)
        for x in row:
            if x != x or x == INF or x == -INF:
                raise ValueError(40005)
            sq.append(x * x)
        k0 = row[0]
        devs = [x - k0 for x in row]
        mu = math.fsum(devs) / dim
        var = math.fsum([(d - mu) * (d - mu) for d in devs]) / dim
        if var < 0.0:
            var = 0.0
        sd = math.sqrt(var)
        if sd <= SKIP:
            skipped += 1
            continue
        for d in devs:
            z = (d - mu) / sd
            if z < 0.0:
                z = -z
            zs.append(z)
            if z > peak:
                peak = z
    values = chunks * dim
    total = math.fsum(sq)
    rms = math.sqrt(total / values) if values > 0 and total > 0.0 else 0.0
    return {"chunks": chunks, "values": values, "skipped_chunks": skipped,
            "norm_abs_sum": math.fsum(zs), "norm_abs_max": peak, "rms": rms,
            "residues": L - at}


def verify(got, exp, tag):
    if not isinstance(got, dict):
        fail("%s 返回值不是字典" % tag)
    for k in KEYS:
        if got.get(k) != exp[k]:
            fail("%s %s=%r 期望 %r" % (tag, k, got.get(k), exp[k]))
    for k in FKEYS:
        try:
            g = float(got.get(k))
        except (TypeError, ValueError):
            fail("%s %s 不是数值" % (tag, k))
        if abs(g - exp[k]) > REL * max(abs(exp[k]), 1e-300):
            fail("%s %s=%r 期望 %r" % (tag, k, g, exp[k]))


def run(parts):
    pulled = {"n": 0}

    def feed():
        for p in parts:
            pulled["n"] += 1
            yield p

    got = core.chunk_norm(feed())
    if pulled["n"] > len(parts):
        fail("片段被重复消费")
    return got


def both(blob, parts, tag):
    exp = exact(blob)
    verify(run(parts), exp, tag + "/整块参照")
    verify(run(parts), witness.chunk_norm(parts), tag + "/只读参照")


def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    r = fn()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, peak


def dim_of(blob):
    return int.from_bytes(blob[4:8], "little") if len(blob) >= 16 else 8


def main():
    # 一、功能：多种块形态 × 任意切分
    for case in ("single", "tiny", "uniform", "wide", "odd", "const"):
        raw, marks = cases.stream(case, 7)
        dim = dim_of(raw)
        exp = exact(raw)
        ref = witness.chunk_norm([raw])
        verify(core.chunk_norm([raw]), exp, case + "/整块")
        verify(core.chunk_norm([raw]), ref, case + "/只读参照")
        for mode, k in (("byte", 0), ("value", 0), ("chunk", 0),
                        ("random", 2), ("random", 5), ("random", 1000)):
            parts = cases.split(raw, mode, seed=k + 3, k=k, dim=dim)
            verify(core.chunk_norm(parts), exp, "%s/%s%d" % (case, mode, k))
            verify(core.chunk_norm(parts), ref, "%s/%s%d" % (case, mode, k))
        for k in (2, 3, 7):
            n = len(marks) - 1
            cuts = [marks[(n * j) // k] for j in range(1, k)]
            parts = []
            prev = 0
            for c in cuts:
                parts.append(raw[prev:c])
                prev = c
            parts.append(raw[prev:])
            verify(core.chunk_norm(parts), exp, "%s/块边界%d" % (case, k))

    # 二、形态矩阵：同一实例连续处理不同流，切换后状态复位
    for case in ("uniform", "wide", "odd", "const", "single"):
        raw, _m = cases.stream(case, 13)
        dim = dim_of(raw)
        exp = exact(raw)
        verify(core.chunk_norm(cases.split(raw, "whole")), exp, case + "/连续1")
        verify(core.chunk_norm(cases.split(raw, "value", dim=dim)), exp,
               case + "/连续2")

    # 三、任意切分等价：短流枚举全部两个切点
    raw, _m = cases.stream("tiny", 19)
    exp = exact(raw)
    n = len(raw)
    for a in range(n + 1):
        for b in range(a, n + 1):
            verify(core.chunk_norm([raw[:a], raw[a:b], raw[b:]]), exp,
                   "切点(%d,%d)" % (a, b))

    # 四、重复回放与跨流切换
    raw, _m = cases.stream("uniform", 23)
    exp = exact(raw)
    parts = cases.split(raw, "value", dim=dim_of(raw))
    for _ in range(3):
        verify(core.chunk_norm(parts), exp, "片段重复回放")
    other, _m2 = cases.stream("const", 27)
    verify(core.chunk_norm([raw]), exp, "换流前")
    verify(core.chunk_norm([other]), exact(other), "换流后")
    verify(core.chunk_norm(cases.split(raw, "byte")), exp, "换流回退")

    # 五、精度：1e15 偏移、1e150 尺度、1e-150 微尺度
    for case in ("offset", "scale", "micro"):
        raw, _m = cases.stream(case, 9)
        dim = dim_of(raw)
        exp = exact(raw)
        sds = []
        at = HEAD
        span = dim * 8
        while at + span <= len(raw):
            row = list(struct.unpack_from("<%dd" % dim, raw, at))
            at += span
            tot = Fraction(0)
            for x in row:
                tot += Fraction(x)
            mu = tot / dim
            dev = Fraction(0)
            for x in row:
                d = Fraction(x) - mu
                dev += d * d
            sds.append(math.sqrt(float(dev / dim)))
        if not sds:
            fail("%s 没有完整块" % case)
        for mode in ("whole", "value", "random"):
            parts = cases.split(raw, mode, seed=3, k=4, dim=dim)
            verify(core.chunk_norm(parts), exp, "%s/%s" % (case, mode))
        verify(core.chunk_norm([raw]), witness.chunk_norm([raw]), case + "/只读参照")

    # 六、边界与畸形：致命型逐类唯一编号
    good = cases.stream("tiny", 5)[0]
    bad = [
        (40001, cases.header(4, magic=0x1234) + struct.pack("<4d", 1, 2, 3, 4)),
        (40002, cases.header(4, reserved=1) + struct.pack("<4d", 1, 2, 3, 4)),
        (40003, cases.header(0) + struct.pack("<4d", 1, 2, 3, 4)),
        (40003, cases.header(MAXDIM + 1) + struct.pack("<4d", 1, 2, 3, 4)),
        (40005, cases.header(2) + struct.pack("<2d", 1.0, float("nan"))),
        (40005, cases.header(2) + struct.pack("<2d", float("inf"), 1.0)),
        (40005, cases.header(2) + struct.pack("<2d", float("-inf"), 1.0)),
    ]
    for code, chunk in bad:
        for parts in ([chunk], [chunk[i:i + 1] for i in range(len(chunk))]):
            try:
                core.chunk_norm(parts)
                fail("畸形块 %d 未报错" % code)
            except ValueError as e:
                if not e.args or e.args[0] != code:
                    fail("畸形块错误码 %r 期望 %d" % (e.args[:1], code))
            except Exception as e:  # noqa: BLE001
                fail("畸形块抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))
    verify(core.chunk_norm(cases.split(good, "value", dim=dim_of(good))), exact(good),
           "坏流之后复算")
    over = (cases.header(1)
            + struct.pack("<d", 1.0) * (MAXCHUNKS + 1))
    try:
        core.chunk_norm([over])
        fail("块数越界未报错")
    except ValueError as e:
        if not e.args or e.args[0] != 40004:
            fail("块数越界错误码 %r 期望 40004" % (e.args[:1],))

    # 七、跳过型：常量块与残块都不终止
    const = cases.stream("const", 19)[0]
    got = core.chunk_norm([const])
    verify(got, exact(const), "常量块")
    if got["skipped_chunks"] != 3:
        fail("常量块跳过数 %r 期望 3" % (got["skipped_chunks"],))
    raw, marks = cases.stream("odd", 17)
    cut = marks[len(marks) // 2] + 3 * 8 + 5
    verify(core.chunk_norm([raw[:cut]]), exact(raw[:cut]), "残块丢弃")
    verify(core.chunk_norm([raw[:cut], b""]), exact(raw[:cut]), "残块丢弃带空片")
    for size in (0, 5, 15):
        verify(core.chunk_norm([raw[:size]]), exact(raw[:size]), "头截断%d" % size)

    # 八、资源：4 KB / 1 MB / 4 MB 三档
    big = cases.stream("bulk", 4)[0]
    huge = cases.stream("huge", 5)[0]
    for name, blob in (("4KB", big[:4096]), ("1MB", huge[:1 << 20]), ("4MB", huge)):
        core.reset_stats()
        got, peak = peak_of(lambda: core.chunk_norm([blob]))
        st = core.stats()
        if peak > MEM_MAX:
            fail("%s 单次调用新增内存峰值 %d 字节超过 %d" % (name, peak, MEM_MAX))
        if st.get("alloc", 0) != 0:
            fail("%s 块缓冲新增分配 %r 次" % (name, st.get("alloc")))
        if got["chunks"] <= 0:
            fail("%s 没有完整块" % name)
        verify(got, exact(blob), name + "/复算")

    # 九、性能：与只读参照比吞吐，且规模放大 10 倍后不退化
    small, _m = cases.stream("scale1", 12)
    bigp, _m2 = cases.stream("scale10", 12)
    bulk, _m3 = cases.stream("bulk", 12)
    tb, tn = best_pair(lambda: witness.chunk_norm([bulk]),
                       lambda: core.chunk_norm([bulk]))
    verify(core.chunk_norm([bulk]), exact(bulk), "性能档")
    ratio = tb / max(tn, 1e-9)
    if ratio < ACCEL:
        fail("吞吐只有只读参照的 %.2f 倍（参照 %.1f ms，当前 %.3f ms）"
             % (ratio, tb * 1e3, tn * 1e3))
    core.chunk_norm([small])
    core.chunk_norm([bigp])
    t_small, t_big, r10 = per_value_pair(lambda: core.chunk_norm([small]),
                                        lambda: core.chunk_norm([bigp]),
                                        4 * 256, 40 * 256)
    if r10 > 1.0 + DROP:
        fail("规模放大 10 倍后每取值耗时中位比 %.3f（小档 %.1f ns，大档 %.1f ns，上限 %.0f%%）"
             % (r10, t_small * 1e9, t_big * 1e9, DROP * 100))

    # 十、稳定性：八线程并发一致，连续高频调用不退化
    docs = []
    for case in ("uniform", "wide", "odd", "const"):
        raw, _m = cases.stream(case, 41)
        docs.append((raw, dim_of(raw), exact(raw)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                raw, dim, exp = docs[(k + r) % len(docs)]
                verify(core.chunk_norm(cases.split(raw, "random", seed=k + 1, k=7,
                                                   dim=dim)), exp, "并发%d" % k)
        except SystemExit:
            errors.append("线程 %d 断言失败" % k)
        except Exception as e:  # noqa: BLE001
            errors.append("线程 %d 抛 %r" % (k, e))

    threads = [threading.Thread(target=work, args=(k,)) for k in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if errors:
        fail("并发不一致: " + errors[0])
    for raw, dim, exp in docs:
        verify(core.chunk_norm(cases.split(raw, "value", dim=dim)), exp, "并发后复算")
    hot, _m = cases.stream("tiny", 31)
    exp = exact(hot)
    for _ in range(200):
        verify(core.chunk_norm([hot]), exp, "高频调用")

    # 十一、工具链
    import bench
    bench.main()
    print("OK chunknorm")
    sys.exit(0)


if __name__ == "__main__":
    main()
