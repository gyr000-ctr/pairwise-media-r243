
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
MAGIC = 0x574E3201
MAXSPAN = 0x80000000
MAXEV = 1048576
HEAD = 16
EV = 16
INF = float("inf")
KEYS = ("events", "windows", "skipped", "first_ts", "last_ts", "residues")
FKEYS = ("mean_sum", "var_sum", "var_max")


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


def per_event_pair(small, big, n_small, n_big, reps=15):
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
    """第二条参照：整块随机访问、按窗收齐后两遍 fsum 求矩（不流式、无状态）。"""
    L = len(blob)
    if L < HEAD:
        return {"events": 0, "windows": 0, "skipped": 0, "mean_sum": 0.0,
                "var_sum": 0.0, "var_max": 0.0, "first_ts": 0, "last_ts": 0,
                "residues": L}
    if int.from_bytes(blob[0:4], "little") != MAGIC:
        raise ValueError(40001)
    span = int.from_bytes(blob[4:8], "little")
    if span == 0 or span > MAXSPAN:
        raise ValueError(40002)
    if any(blob[8:16]):
        raise ValueError(40003)
    at = HEAD
    events = 0
    skipped = 0
    first_ts = 0
    last_ts = 0
    off = 0
    prev = 0
    have = False
    starts = []
    wins = []
    while at + EV <= L:
        ts = int.from_bytes(blob[at:at + 4], "little")
        v = struct.unpack_from("<d", blob, at + 8)[0]
        at += EV
        if v != v or v == INF or v == -INF:
            skipped += 1
            continue
        if not have:
            have = True
            first_ts = ts
            prev = ts
        elif ts < prev:
            if prev - ts > 0x80000000:
                off += 0x100000000
                prev = ts
            else:
                raise ValueError(40004)
        else:
            prev = ts
        u = off + ts
        last_ts = u
        events += 1
        if events > MAXEV:
            raise ValueError(40005)
        if not starts or u - starts[-1] > span:
            starts.append(u)
            wins.append([])
        wins[-1].append(v)
    means = []
    vars_ = []
    for win in wins:
        k0 = win[0]
        devs = [x - k0 for x in win]
        mu = math.fsum(devs) / len(win)
        var = math.fsum([(d - mu) * (d - mu) for d in devs]) / len(win)
        if var < 0.0:
            var = 0.0
        means.append(k0 + mu)
        vars_.append(var)
    return {"events": events, "windows": len(vars_), "skipped": skipped,
            "mean_sum": math.fsum(means), "var_sum": math.fsum(vars_),
            "var_max": max(vars_) if vars_ else 0.0,
            "first_ts": first_ts, "last_ts": last_ts, "residues": L - at}


def exact_frac(blob):
    """第三条参照（仅精度档用）：逐窗精确有理数求矩。"""
    exp = exact(blob)
    L = len(blob)
    at = HEAD
    vals = []
    starts = []
    span = int.from_bytes(blob[4:8], "little")
    off = 0
    prev = 0
    have = False
    while at + EV <= L:
        ts = int.from_bytes(blob[at:at + 4], "little")
        v = struct.unpack_from("<d", blob, at + 8)[0]
        at += EV
        if v != v or v == INF or v == -INF:
            continue
        if not have:
            have = True
            prev = ts
        elif ts < prev:
            if prev - ts > 0x80000000:
                off += 0x100000000
            prev = ts
        else:
            prev = ts
        u = off + ts
        if not starts or u - starts[-1] > span:
            starts.append(u)
            vals.append([])
        vals[-1].append(v)
    means = []
    vars_ = []
    for win in vals:
        tot = Fraction(0)
        for x in win:
            tot += Fraction(x)
        mu = tot / len(win)
        dev = Fraction(0)
        for x in win:
            d = Fraction(x) - mu
            dev += d * d
        means.append(mu)
        vars_.append(dev / len(win))
    exp["mean_sum"] = float(sum(means, Fraction(0)))
    exp["var_sum"] = float(sum(vars_, Fraction(0)))
    exp["var_max"] = float(max(vars_)) if vars_ else 0.0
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

    got = core.window_stats(feed())
    if pulled["n"] > len(parts):
        fail("片段被重复消费")
    return got


def both(blob, parts, tag):
    exp = exact(blob)
    verify(run(parts), exp, tag + "/整块参照")
    verify(run(parts), witness.window_stats(parts), tag + "/只读参照")


def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    r = fn()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, peak


def main():
    # 一、功能：多种流形态 × 任意切分
    for case in ("single", "tiny", "uniform", "wide", "wrap", "numeric"):
        raw, marks = cases.stream(case, 7)
        exp = exact(raw)
        ref = witness.window_stats([raw])
        verify(core.window_stats([raw]), exp, case + "/整块")
        verify(core.window_stats([raw]), ref, case + "/只读参照")
        for mode, k in (("byte", 0), ("event", 0), ("random", 2),
                        ("random", 5), ("random", 1000)):
            parts = cases.split(raw, mode, seed=k + 3, k=k)
            verify(core.window_stats(parts), exp, "%s/%s%d" % (case, mode, k))
            verify(core.window_stats(parts), ref, "%s/%s%d" % (case, mode, k))
        for k in (2, 3, 7):
            n = len(marks) - 1
            cuts = [marks[(n * j) // k] for j in range(1, k)]
            parts = []
            prev = 0
            for c in cuts:
                parts.append(raw[prev:c])
                prev = c
            parts.append(raw[prev:])
            verify(core.window_stats(parts), exp, "%s/事件边界%d" % (case, k))

    # 二、形态矩阵：同一实例连续处理不同流，切换后状态复位
    for case in ("uniform", "wrap", "wide", "offset", "tiny"):
        raw, _m = cases.stream(case, 13)
        exp = exact(raw)
        verify(core.window_stats(cases.split(raw, "whole")), exp, case + "/连续1")
        verify(core.window_stats(cases.split(raw, "event")), exp, case + "/连续2")

    # 三、任意切分等价：短流枚举全部两个切点
    raw, _m = cases.stream("tiny", 19)
    exp = exact(raw)
    n = len(raw)
    for a in range(n + 1):
        for b in range(a, n + 1):
            verify(core.window_stats([raw[:a], raw[a:b], raw[b:]]), exp,
                   "切点(%d,%d)" % (a, b))

    # 四、重复回放与跨流切换：同一批片段反复喂入同一结果，换流后状态复位
    raw, _m = cases.stream("uniform", 23)
    exp = exact(raw)
    parts = cases.split(raw, "event")
    for _ in range(3):
        verify(core.window_stats(parts), exp, "片段重复回放")
    other, _m2 = cases.stream("wrap", 27)
    verify(core.window_stats([raw]), exp, "换流前")
    verify(core.window_stats([other]), exact(other), "换流后")
    verify(core.window_stats(cases.split(raw, "byte")), exp, "换流回退")

    # 五、精度：1e15 偏移、1e150 尺度、1e-150 微尺度
    for case in ("offset", "scale", "micro"):
        raw, _m = cases.stream(case, 9)
        exp = exact_frac(raw)
        base = exact(raw)
        for mode in ("whole", "event", "random"):
            parts = cases.split(raw, mode, seed=3, k=4)
            got = core.window_stats(parts)
            verify(got, base, "%s/%s" % (case, mode))
            for k in ("var_sum", "var_max"):
                if abs(got[k] - exp[k]) > REL * max(abs(exp[k]), 1e-300):
                    fail("%s/%s %s=%r 与精确有理数参照 %r 不一致"
                         % (case, mode, k, got[k], exp[k]))
        verify(core.window_stats([raw]), witness.window_stats([raw]), case + "/只读参照")

    # 六、边界与畸形：致命型逐类唯一编号
    good = cases.stream("tiny", 5)[0]
    bad = [
        (40001, cases.header(8, magic=0x1234) + cases.event(0, 0, 1.0)),
        (40002, cases.header(0) + cases.event(0, 0, 1.0)),
        (40002, cases.header(MAXSPAN + 1) + cases.event(0, 0, 1.0)),
        (40003, cases.header(8, reserved=1) + cases.event(0, 0, 1.0)),
        (40004, cases.header(8) + cases.event(100, 0, 1.0) + cases.event(50, 1, 2.0)),
    ]
    for code, chunk in bad:
        for parts in ([chunk], [chunk[i:i + 1] for i in range(len(chunk))]):
            try:
                core.window_stats(parts)
                fail("畸形流 %d 未报错" % code)
            except ValueError as e:
                if not e.args or e.args[0] != code:
                    fail("畸形流错误码 %r 期望 %d" % (e.args[:1], code))
            except Exception as e:  # noqa: BLE001
                fail("畸形流抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))
    over = cases.header(10) + b"\x00" * (EV * (MAXEV + 1))
    try:
        core.window_stats([over])
        fail("事件数越界未报错")
    except ValueError as e:
        if not e.args or e.args[0] != 40005:
            fail("事件数越界错误码 %r 期望 40005" % (e.args[:1],))
    verify(core.window_stats(cases.split(good, "event")), exact(good), "坏流之后复算")

    # 七、跳过型：非有限取值整条丢弃、残量按已完整事件计账
    blob = (cases.header(4) + cases.event(0, 0, 1.0)
            + cases.event(2, 1, float("nan")) + cases.event(5, 2, 3.0)
            + cases.event(6, 3, float("inf")))
    got = core.window_stats([blob])
    verify(got, exact(blob), "非有限取值")
    if got["skipped"] != 2 or got["events"] != 2 or got["windows"] != 2:
        fail("非有限取值账目不对: %r" % (got,))
    cut = blob[:len(blob) - 6]
    verify(core.window_stats([cut]), exact(cut), "尾部残量")
    verify(core.window_stats([cut, b""]), exact(cut), "尾部残量带空片")
    for size in (0, 5, 15):
        verify(core.window_stats([blob[:size]]), exact(blob[:size]), "头截断%d" % size)

    # 八、回绕：展开时间戳单调，窗口划分跨回绕连续
    wrap, _m = cases.stream("wrap", 17)
    exp = exact(wrap)
    verify(core.window_stats(cases.split(wrap, "byte")), exp, "回绕逐字节")
    if exp["last_ts"] < 0x100000000:
        fail("回绕档没有跨过 32 位边界")
    if exp["first_ts"] >= exp["last_ts"]:
        fail("展开时间戳没有递增")

    # 九、资源：4 KB / 1 MB / 4 MB 三档
    bulk = cases.stream("bulk", 4)[0]
    huge = cases.stream("huge", 5)[0]
    for name, blob in (("4KB", bulk[:4096]), ("1MB", huge[:1 << 20]), ("4MB", huge)):
        core.reset_stats()
        got, peak = peak_of(lambda: core.window_stats([blob]))
        st = core.stats()
        if peak > MEM_MAX:
            fail("%s 单次调用新增内存峰值 %d 字节超过 %d" % (name, peak, MEM_MAX))
        if st.get("alloc", 0) != 0:
            fail("%s 窗口状态新增分配 %r 次" % (name, st.get("alloc")))
        if got["events"] <= 0:
            fail("%s 没有事件" % name)
        verify(got, exact(blob), name + "/复算")

    # 十、性能：与只读参照比吞吐，且规模放大 10 倍后不退化
    small, _m = cases.stream("scale1", 12)
    bigp, _m2 = cases.stream("scale10", 12)
    bulk, _m3 = cases.stream("bulk", 12)
    tb, tn = best_pair(lambda: witness.window_stats([bulk]),
                       lambda: core.window_stats([bulk]))
    verify(core.window_stats([bulk]), exact(bulk), "性能档")
    ratio = tb / max(tn, 1e-9)
    if ratio < ACCEL:
        fail("吞吐只有只读参照的 %.2f 倍（参照 %.1f ms，当前 %.3f ms）"
             % (ratio, tb * 1e3, tn * 1e3))
    core.window_stats([small])
    core.window_stats([bigp])
    t_small, t_big, r10 = per_event_pair(lambda: core.window_stats([small]),
                                        lambda: core.window_stats([bigp]), 512, 5120)
    if r10 > 1.0 + DROP:
        fail("规模放大 10 倍后每事件耗时中位比 %.3f（小档 %.1f ns，大档 %.1f ns，上限 %.0f%%）"
             % (r10, t_small * 1e9, t_big * 1e9, DROP * 100))

    # 十一、稳定性：八线程并发一致，连续高频调用不退化
    docs = []
    for case in ("uniform", "wrap", "wide", "offset"):
        raw, _m = cases.stream(case, 41)
        docs.append((raw, exact(raw)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                raw, exp = docs[(k + r) % len(docs)]
                verify(core.window_stats(cases.split(raw, "random", seed=k + 1, k=7)),
                       exp, "并发%d" % k)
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
        verify(core.window_stats(cases.split(raw, "event")), exp, "并发后复算")
    hot, _m = cases.stream("tiny", 31)
    exp = exact(hot)
    for _ in range(200):
        verify(core.window_stats([hot]), exp, "高频调用")

    # 十二、工具链
    import bench
    bench.main()
    print("OK winstat2")
    sys.exit(0)


if __name__ == "__main__":
    main()
