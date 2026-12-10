
"""公开检查：功能 / 精度 / 资源 / 边界 / 性能 / 稳定性，与两条参照同时比对。"""
import gc
import math
import random
import struct
import sys
import threading
import time
import tracemalloc
import zlib

import cases
import core
import witness

REL = 1e-12
MEM_MAX = 4096
ACCEL = 20.0
DROP = 0.10
MAGIC = 0x5AA5
MAXPAY = 1 << 20
INF = float("inf")
_HL = {1: 12, 2: 16, 3: 8}
KEYS = ("frames", "valid_frames", "content_bytes", "digest", "skipped", "bad")


def fail(msg):
    print("FAIL %s" % msg)
    sys.exit(1)


def best_pair(a, b, reps=3):
    """参照实现与当前实现交错计时，各取最小值，抵消机器抖动。"""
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


def per_frame_pair(small, big, n_small, n_big, reps=15):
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
    """第二条参照：整块随机访问取头、载荷一次校验（不流式、无暂存）。"""
    frames = 0
    valid = 0
    cbytes = 0
    digest = 0
    skipped = 0
    bad = 0
    vals = []
    i = 0
    L = len(blob)
    while i + 3 <= L:
        if (blob[i] | (blob[i + 1] << 8)) != MAGIC:
            raise ValueError(40001)
        w = blob[i + 2]
        if w != 1 and w != 2 and w != 4:
            raise ValueError(40002)
        if i + 4 + w > L:
            break
        ver = blob[i + 3]
        if ver != 1 and ver != 2 and ver != 3:
            raise ValueError(40002)
        for k in range(1, w):
            if blob[i + 3 + k]:
                raise ValueError(40003)
        s = blob[i + 3 + w]
        if s != 1 and s != 2 and s != 4:
            raise ValueError(40004)
        hl = _HL[ver] + w + s
        if i + hl > L:
            break
        p = i + 4 + w
        length = int.from_bytes(blob[p:p + s], "big" if ver == 3 else "little")
        if length > MAXPAY:
            raise ValueError(40005)
        decl = int.from_bytes(blob[i + hl - 4:i + hl], "little")
        if i + hl + length > L:
            break
        payload = blob[i + hl:i + hl + length]
        ck = (zlib.adler32(payload) if ver == 1 else zlib.crc32(payload)) & 0xFFFFFFFF
        frames += 1
        if ck != decl:
            bad += 1
        elif length < 8:
            skipped += 1
        else:
            v = struct.unpack_from("<d", payload, 0)[0]
            if v != v or v == INF or v == -INF:
                skipped += 1
            else:
                valid += 1
                cbytes += length - 8
                digest ^= ck
                vals.append(v)
        i += hl + length
    return {"frames": frames, "valid_frames": valid, "content_bytes": cbytes,
            "digest": digest & 0xFFFFFFFF, "value_sum": math.fsum(vals),
            "skipped": skipped, "bad": bad}


def verify(got, exp, tag):
    if not isinstance(got, dict):
        fail("%s 返回值不是字典" % tag)
    for k in KEYS:
        if got.get(k) != exp[k]:
            fail("%s %s=%r 期望 %r" % (tag, k, got.get(k), exp[k]))
    try:
        s = float(got.get("value_sum"))
    except (TypeError, ValueError):
        fail("%s value_sum 不是数值" % tag)
    if abs(s - exp["value_sum"]) > REL * max(abs(exp["value_sum"]), 1e-300):
        fail("%s value_sum=%r 期望 %r" % (tag, s, exp["value_sum"]))


def run(parts):
    pulled = {"n": 0}

    def feed():
        for p in parts:
            pulled["n"] += 1
            yield p

    got = core.audit(feed())
    if pulled["n"] > len(parts):
        fail("片段被重复消费")
    return got


def both(blob, parts, tag):
    exp = exact(blob)
    verify(run(parts), exp, tag + "/整块参照")
    verify(run(parts), witness.audit(parts), tag + "/只读参照")


def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    r = fn()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, peak


def marks_split(blob, marks, k=2):
    n = len(marks) - 1
    cuts = [marks[(n * j) // k] for j in range(1, k)]
    out = []
    prev = 0
    for c in cuts:
        out.append(blob[prev:c])
        prev = c
    out.append(blob[prev:])
    return out


def main():
    # 一、功能：三种版本各自、混排、宽字段版 × 任意切分
    for case in ("v1", "v2", "v3", "mixed", "wide"):
        raw, marks = cases.stream(case, 7)
        exp = exact(raw)
        ref = witness.audit([raw])
        verify(core.audit([raw]), exp, case + "/整块")
        verify(core.audit([raw]), ref, case + "/只读参照")
        for mode, k in (("byte", 0), ("pairs", 0), ("random", 2),
                        ("random", 5), ("random", 1000)):
            parts = cases.split(raw, mode, seed=k + 3, k=k)
            verify(core.audit(parts), exp, "%s/%s%d" % (case, mode, k))
            verify(core.audit(parts), ref, "%s/%s%d" % (case, mode, k))
        for k in (2, 3, 7):
            verify(core.audit(marks_split(raw, marks, k)), exp,
                   "%s/帧边界%d" % (case, k))

    # 二、版本矩阵：同一实例连续处理不同版本，切换后状态复位
    for case in ("v1", "v3", "v2", "mixed", "wide"):
        raw, _m = cases.stream(case, 13)
        exp = exact(raw)
        verify(core.audit(cases.split(raw, "whole")), exp, case + "/连续1")
        verify(core.audit(cases.split(raw, "byte")), exp, case + "/连续2")

    # 三、任意切分等价：短流枚举全部两个切点
    raw, _m = cases.stream("tiny", 19)
    exp = exact(raw)
    n = len(raw)
    for a in range(n + 1):
        for b in range(a, n + 1):
            verify(core.audit([raw[:a], raw[a:b], raw[b:]]), exp,
                   "切点(%d,%d)" % (a, b))

    # 四、乱序重放：帧按任意顺序反复回放，账目一致
    raw, marks = cases.stream("mixed", 23)
    exp = exact(raw)
    rnd = random.Random(5)
    units = [raw[marks[j]:marks[j + 1]] for j in range(len(marks) - 1)]
    for _ in range(6):
        order = list(units)
        rnd.shuffle(order)
        verify(core.audit(order), exp, "帧乱序")
    verify(core.audit(units + units), exact(raw + raw), "两轮回放")

    # 五、精度：极端尺度混排与近抵消
    raw, _m = cases.stream("numeric", 9)
    for mode in ("whole", "byte", "random"):
        parts = cases.split(raw, mode, seed=3, k=4)
        verify(core.audit(parts), exact(raw), "numeric/" + mode)
        verify(core.audit(parts), witness.audit(parts), "numeric/" + mode)

    # 六、边界与畸形：致命型逐类唯一编号
    good = cases.stream("tiny", 5)[0]
    v1 = cases.frame(1, 1.0, b"")
    bad = [
        (40001, cases.raw_frame(1, struct.pack("<d", 1.0), magic=0x1234)),
        (40002, cases.raw_frame(1, struct.pack("<d", 1.0), w=3)),
        (40002, cases.raw_frame(1, struct.pack("<d", 1.0), vb=9)),
        (40002, cases.raw_frame(2, struct.pack("<d", 1.0), vb=0)),
        (40003, cases.raw_frame(1, struct.pack("<d", 1.0), w=2, hi=1)),
        (40003, cases.raw_frame(3, struct.pack("<d", 1.0), w=4, hi=1)),
        (40004, cases.raw_frame(1, struct.pack("<d", 1.0), s=3)),
        (40005, cases.raw_frame(2, b"", s=4, plen=MAXPAY + 1)),
    ]
    for code, chunk in bad:
        for parts in ([chunk], [chunk[i:i + 1] for i in range(len(chunk))]):
            try:
                core.audit(parts)
                fail("畸形帧 %d 未报错" % code)
            except ValueError as e:
                if not e.args or e.args[0] != code:
                    fail("畸形帧错误码 %r 期望 %d" % (e.args[:1], code))
            except Exception as e:  # noqa: BLE001
                fail("畸形帧抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))
    verify(core.audit(cases.split(good, "byte")), exact(good), "坏帧之后复算")

    # 七、跳过型：坏校验和、载荷不足 8 字节、取值非有限都不终止
    mixed = (cases.frame(1, 1.0, b"aa", w=1, s=2)
             + cases.raw_frame(2, struct.pack("<d", 2.0) + b"bb", ts=3, w=2, s=2))
    badck = (cases.frame(1, 1.0, b"aa")
             + cases.frame(2, 2.0, b"bb", w=2, s=1, ck=0xDEADBEEF)
             + cases.frame(3, 4.0, b"cc", w=4, s=4)
             + cases.frame(1, 8.0, b"dd", w=1, s=2))
    got = core.audit([badck])
    verify(got, exact(badck), "坏校验和跳过")
    if got["bad"] != 1 or got["valid_frames"] != 3:
        fail("坏校验和账目不对: %r" % (got,))
    short = cases.raw_frame(1, struct.pack("<d", 1.0)[:5])
    got = core.audit([short + cases.frame(2, 2.0, b"z", w=1, s=1)])
    verify(got, exact(short + cases.frame(2, 2.0, b"z", w=1, s=1)),
           "载荷不足 8 字节")
    if got["skipped"] != 1 or got["valid_frames"] != 1:
        fail("载荷不足 8 字节账目不对: %r" % (got,))
    nanf = cases.raw_frame(1, struct.pack("<d", float("nan")))
    tail = cases.frame(2, 2.0, b"z", w=2, s=2)
    got = core.audit([nanf + tail])
    verify(got, exact(nanf + tail), "取值非有限")
    if got["skipped"] != 1 or got["valid_frames"] != 1:
        fail("取值非有限账目不对: %r" % (got,))
    verify(core.audit([badck + mixed]), exact(badck + mixed), "混合跳过型")

    # 八、尾部截断：任意前缀都只丢弃残帧，不报错
    raw, _m = cases.stream("mixed", 21)
    cuts = list(range(0, 40)) + [len(raw) - 2, len(raw) - 1, len(raw)]
    for cut in cuts:
        if cut > len(raw):
            continue
        verify(core.audit([raw[:cut]]), exact(raw[:cut]), "截断%d" % cut)

    # 九、资源：4 KB / 1 MB / 4 MB 三档
    mid = cases.stream("bulk", 4)[0]
    big = cases.stream("huge", 5)[0]
    for name, blob in (("4KB", mid[:4096]), ("1MB", mid[:1 << 20]),
                       ("4MB", big)):
        core.reset_stats()
        got, peak = peak_of(lambda: core.audit([blob]))
        st = core.stats()
        if peak > MEM_MAX:
            fail("%s 单次调用新增内存峰值 %d 字节超过 %d" % (name, peak, MEM_MAX))
        if st.get("staging", 0) > MEM_MAX:
            fail("%s 暂存峰值 %d 字节超过 %d" % (name, st["staging"], MEM_MAX))
        if st.get("bytes", 0) != len(blob):
            fail("%s 已消费字节 %r != %d" % (name, st.get("bytes"), len(blob)))
        if st.get("frames", 0) != got["frames"]:
            fail("%s 帧计数与自报不一致" % name)

    # 十、性能：与只读参照比吞吐，且规模放大 10 倍后不退化
    scale, ms = cases.stream("scale", 12)
    cut = ms[32]
    shape = scale[:cut]
    mshape = ms[:33]
    bulk, _mb = cases.stream("bulk", 12)
    parts_s = [bulk]
    tb, tn = best_pair(lambda: witness.audit(parts_s), lambda: core.audit(parts_s))
    got = core.audit(parts_s)
    verify(got, exact(bulk), "性能档")
    ratio = tb / max(tn, 1e-9)
    if ratio < ACCEL:
        fail("吞吐只有只读参照的 %.2f 倍（参照 %.1f ms，当前 %.3f ms）"
             % (ratio, tb * 1e3, tn * 1e3))
    ns = len(mshape) - 1
    nb = len(ms) - 1
    core.audit([shape])
    core.audit([scale])
    t_small, t_big, r10 = per_frame_pair(lambda: core.audit([shape]),
                                        lambda: core.audit([scale]), ns, nb)
    if r10 > 1.0 + DROP:
        fail("规模放大 10 倍后每帧耗时中位比 %.3f（小档 %.1f ns，大档 %.1f ns，上限 %.0f%%）"
             % (r10, t_small * 1e9, t_big * 1e9, DROP * 100))

    # 十一、稳定性：八线程并发一致，连续高频调用不退化
    docs = []
    for case in ("v1", "v2", "v3", "mixed"):
        raw, _m = cases.stream(case, 41)
        docs.append((raw, exact(raw)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                raw, exp = docs[(k + r) % len(docs)]
                verify(core.audit(cases.split(raw, "random", seed=k + 1, k=7)), exp,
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
        verify(core.audit(cases.split(raw, "byte")), exp, "并发后复算")
    hot, _m = cases.stream("tiny", 31)
    exp = exact(hot)
    for _ in range(200):
        verify(core.audit([hot]), exp, "高频调用")

    # 十二、工具链
    import bench
    bench.main()
    print("OK framever")
    sys.exit(0)


if __name__ == "__main__":
    main()
