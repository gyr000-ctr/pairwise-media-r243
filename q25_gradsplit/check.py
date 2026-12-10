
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
MAGIC = 0x47535031
MAXSHARD = 4096
MAXENTRIES = 65536
MAXIDX = 65536
HEAD = 20
INF = float("inf")
KEYS = ("shards", "entries", "distinct", "dups", "index_sum", "skipped", "residues")
FKEYS = ("value_sum", "abs_sum", "l2", "peak")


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


def per_entry_pair(small, big, n_small, n_big, reps=15):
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
    """第二条参照：整块随机访问、逐索引 math.fsum 合并（不流式、无工作区）。"""
    L = len(blob)
    acc = {}
    shards = 0
    entries = 0
    skipped = 0
    index_sum = 0
    at = 0
    while at + HEAD <= L:
        if int.from_bytes(blob[at:at + 4], "little") != MAGIC:
            raise ValueError(40001)
        ident = int.from_bytes(blob[at + 4:at + 8], "little")
        n = int.from_bytes(blob[at + 8:at + 12], "little")
        if any(blob[at + 12:at + 20]):
            raise ValueError(40002)
        if ident >= MAXSHARD:
            raise ValueError(40003)
        if n == 0 or n > MAXENTRIES:
            raise ValueError(40004)
        shards += 1
        at += HEAD
        k = 0
        short = False
        while k < n:
            if at + 12 > L:
                short = True
                break
            j = int.from_bytes(blob[at:at + 4], "little")
            v = struct.unpack_from("<d", blob, at + 4)[0]
            at += 12
            k += 1
            if j >= MAXIDX:
                raise ValueError(40005)
            entries += 1
            index_sum += j
            if v != v or v == INF or v == -INF:
                skipped += 1
                continue
            acc.setdefault(j, []).append(v)
        if short:
            break
    merged = [math.fsum(g) for _j, g in sorted(acc.items())]
    peak = max([abs(v) for v in merged] or [0.0])
    sq = math.fsum([v * v for v in merged])
    return {"shards": shards, "entries": entries, "distinct": len(merged),
            "dups": entries - len(merged), "index_sum": index_sum,
            "skipped": skipped, "residues": L - at,
            "value_sum": math.fsum(merged),
            "abs_sum": math.fsum([abs(v) for v in merged]),
            "l2": math.sqrt(sq) if sq > 0.0 else 0.0, "peak": peak}


def exact_frac(blob):
    """第三条参照（仅精度档用）：逐索引精确有理数合并后一次取整。"""
    exp = exact(blob)
    L = len(blob)
    acc = {}
    at = 0
    while at + HEAD <= L:
        n = int.from_bytes(blob[at + 8:at + 12], "little")
        at += HEAD
        k = 0
        while k < n:
            if at + 12 > L:
                at = L
                break
            j = int.from_bytes(blob[at:at + 4], "little")
            v = struct.unpack_from("<d", blob, at + 4)[0]
            at += 12
            k += 1
            if v != v or v == INF or v == -INF:
                continue
            acc[j] = acc.get(j, Fraction(0)) + Fraction(v)
        if at >= L and k < n:
            break
    merged = [float(f) for _j, f in sorted(acc.items())]
    exp["value_sum"] = float(sum((f for _j, f in sorted(acc.items())), Fraction(0)))
    exp["abs_sum"] = float(sum((abs(f) for _j, f in sorted(acc.items())), Fraction(0)))
    exp["l2"] = math.sqrt(math.fsum([v * v for v in merged]))
    exp["peak"] = max([abs(v) for v in merged] or [0.0])
    return exp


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

    got = core.merge(feed())
    if pulled["n"] > len(parts):
        fail("片段被重复消费")
    return got


def both(blob, parts, tag):
    exp = exact(blob)
    verify(run(parts), exp, tag + "/整块参照")
    verify(run(parts), witness.merge(parts), tag + "/只读参照")


def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    r = fn()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, peak


def main():
    # 一、功能：多种分片形态 × 任意切分
    for case in ("single", "tiny", "uniform", "overlap", "dup"):
        raw, marks = cases.stream(case, 7)
        exp = exact(raw)
        ref = witness.merge([raw])
        verify(core.merge([raw]), exp, case + "/整块")
        verify(core.merge([raw]), ref, case + "/只读参照")
        for mode, k in (("byte", 0), ("entry", 0), ("random", 2),
                        ("random", 5), ("random", 1000)):
            parts = cases.split(raw, mode, seed=k + 3, k=k)
            verify(core.merge(parts), exp, "%s/%s%d" % (case, mode, k))
            verify(core.merge(parts), ref, "%s/%s%d" % (case, mode, k))
        for k in (2, 3, 7):
            n = len(marks) - 1
            cuts = [marks[(n * j) // k] for j in range(1, k)]
            parts = []
            prev = 0
            for c in cuts:
                parts.append(raw[prev:c])
                prev = c
            parts.append(raw[prev:])
            verify(core.merge(parts), exp, "%s/分片边界%d" % (case, k))

    # 二、形态矩阵：同一实例连续处理不同流，切换后状态复位
    for case in ("uniform", "overlap", "dup", "single", "offset"):
        raw, _m = cases.stream(case, 13)
        exp = exact(raw)
        verify(core.merge(cases.split(raw, "whole")), exp, case + "/连续1")
        verify(core.merge(cases.split(raw, "entry")), exp, case + "/连续2")

    # 三、任意切分等价：短流枚举全部两个切点
    raw, _m = cases.stream("tiny", 19)
    exp = exact(raw)
    n = len(raw)
    for a in range(0, n + 1, 1):
        for b in range(a, n + 1, 1):
            verify(core.merge([raw[:a], raw[a:b], raw[b:]]), exp, "切点(%d,%d)" % (a, b))

    # 四、乱序重放：分片按任意顺序反复回放，标量一致
    raw, marks = cases.stream("overlap", 23)
    exp = exact(raw)
    rnd = random.Random(5)
    units = [raw[marks[j]:marks[j + 1]] for j in range(len(marks) - 1)]
    for _ in range(6):
        order = list(units)
        rnd.shuffle(order)
        verify(core.merge(order), exp, "分片乱序")
    verify(core.merge(units + units), exact(raw + raw), "两轮回放")

    # 五、精度：1e15 偏移、1e150 尺度、近抵消、次正规、全重复
    for case in ("offset", "scale", "cancel", "subnormal", "dup"):
        raw, _m = cases.stream(case, 9)
        exp = exact_frac(raw)
        for mode in ("whole", "entry", "random"):
            parts = cases.split(raw, mode, seed=3, k=4)
            verify(core.merge(parts), exp, "%s/%s" % (case, mode))
        verify(core.merge([raw]), witness.merge([raw]), case + "/只读参照")

    # 六、边界与畸形：致命型逐类唯一编号
    good, _m = cases.stream("tiny", 5)
    pair = [(1, 2.0), (2, 3.0)]
    bad = [
        (40001, cases.shard(0, pair, magic=0x1234)),
        (40001, b"\x00" * 20),
        (40002, cases.shard(0, pair, reserved=1)),
        (40003, cases.shard(MAXSHARD, pair)),
        (40004, cases.shard(0, pair, count=0)),
        (40004, cases.shard(0, pair, count=MAXENTRIES + 1)),
        (40005, cases.shard(0, pair, idx=[1, MAXIDX])),
    ]
    for code, chunk in bad:
        for parts in ([chunk], [chunk[i:i + 1] for i in range(len(chunk))]):
            try:
                core.merge(parts)
                fail("畸形分片 %d 未报错" % code)
            except ValueError as e:
                if not e.args or e.args[0] != code:
                    fail("畸形分片错误码 %r 期望 %d" % (e.args[:1], code))
            except Exception as e:  # noqa: BLE001
                fail("畸形分片抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))
    verify(core.merge(cases.split(good, "entry")), exact(good), "坏分片之后复算")

    # 七、跳过型：非有限取值跳过、残量按已完整记录计账
    blob = (cases.shard(0, [(1, 1.0), (2, 2.0)])
            + cases.shard(1, [(1, float("nan")), (1, 0.5)]))
    got = core.merge([blob])
    verify(got, exact(blob), "非有限取值")
    if got["skipped"] != 1 or got["entries"] != 4:
        fail("非有限取值账目不对: %r" % (got,))
    cut = blob[:len(blob) - 5]
    verify(core.merge([cut]), exact(cut), "尾部残量")
    verify(core.merge([cut, b""]), exact(cut), "尾部残量带空片")
    head5 = blob[:5]
    got = core.merge([head5])
    verify(got, exact(head5), "头部残量")
    if got["residues"] != 5 or got["shards"] != 0:
        fail("头部残量账目不对: %r" % (got,))

    # 八、资源：4 KB / 1 MB / 4 MB 三档
    big = cases.stream("big", 5)[0]
    huge = cases.stream("huge", 6)[0]
    for name, blob in (("4KB", big[:4096]), ("1MB", big[:1 << 20]), ("4MB", huge)):
        core.reset_stats()
        got, peak = peak_of(lambda: core.merge([blob]))
        st = core.stats()
        if peak > MEM_MAX:
            fail("%s 单次调用新增内存峰值 %d 字节超过 %d" % (name, peak, MEM_MAX))
        if st.get("alloc", 0) != 0:
            fail("%s 合并工作区新增分配 %r 次" % (name, st.get("alloc")))
        if got["entries"] <= 0:
            fail("%s 没有条目" % name)
        verify(got, exact(blob), name + "/复算")

    # 九、性能：与只读参照比吞吐，且规模放大 10 倍后不退化
    bulk, _m = cases.stream("bulk", 12)
    exp = exact(bulk)
    tb, tn = best_pair(lambda: witness.merge([bulk]), lambda: core.merge([bulk]))
    verify(core.merge([bulk]), exp, "性能档")
    ratio = tb / max(tn, 1e-9)
    if ratio < ACCEL:
        fail("吞吐只有只读参照的 %.2f 倍（参照 %.1f ms，当前 %.3f ms）"
             % (ratio, tb * 1e3, tn * 1e3))
    small = cases.stream("scale1", 21)[0]
    bigp = cases.stream("scale10", 22)[0]
    core.merge([small])
    core.merge([bigp])
    t_small, t_big, r10 = per_entry_pair(lambda: core.merge([small]),
                                        lambda: core.merge([bigp]),
                                        4 * 256, 40 * 256)
    if r10 > 1.0 + DROP:
        fail("规模放大 10 倍后每条目耗时中位比 %.3f（小档 %.1f ns，大档 %.1f ns，上限 %.0f%%）"
             % (r10, t_small * 1e9, t_big * 1e9, DROP * 100))

    # 十、稳定性：八线程并发一致，连续高频调用不退化
    docs = []
    for case in ("uniform", "overlap", "dup", "offset"):
        raw, _m = cases.stream(case, 41)
        docs.append((raw, exact(raw)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                raw, exp = docs[(k + r) % len(docs)]
                verify(core.merge(cases.split(raw, "random", seed=k + 1, k=7)), exp,
                       "并发%d" % k)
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
    for raw, exp in docs:
        verify(core.merge(cases.split(raw, "entry")), exp, "并发后复算")
    hot, _m = cases.stream("tiny", 31)
    exp = exact(hot)
    for _ in range(200):
        verify(core.merge([hot]), exp, "高频调用")

    # 十一、工具链
    import bench
    bench.main()
    print("OK gradsplit")
    sys.exit(0)


if __name__ == "__main__":
    main()
