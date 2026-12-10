"""逐条约束测量（只读工具：不修改 check.py / cases.py / witness.py）。

打印 C1..C7 的原始证据行；验收本体仍以 `python check.py` 为准。
"""
import gc
import math
import random
import sys
import threading
import time
import tracemalloc

import cases
import check
import core
import witness

ACCEL = 20.0


def same(got, exp):
    for k in check.KEYS:
        if got.get(k) != exp[k]:
            return False
    for k in check.FKEYS:
        if abs(got[k] - exp[k]) > 1e-12 * max(abs(exp[k]), 1e-300):
            return False
    return True


def c1():
    nv = bad = 0
    for case in ("single", "tiny", "uniform", "overlap", "dup"):
        raw, marks = cases.stream(case, 7)
        exp = check.exact(raw)
        ref = witness.merge([raw])
        variants = [("whole", [raw]), ("byte", cases.split(raw, "byte")),
                    ("entry", cases.split(raw, "entry"))]
        for k in (2, 5, 1000):
            variants.append(("random%d" % k, cases.split(raw, "random", seed=k + 3, k=k)))
        for k in (2, 3, 7):
            m = len(marks) - 1
            cuts = [marks[(m * j) // k] for j in range(1, k)]
            parts = [raw[:cuts[0]] if cuts else raw]
            prev = 0
            parts = []
            for c in cuts:
                parts.append(raw[prev:c])
                prev = c
            parts.append(raw[prev:])
            variants.append(("shardcut%d" % k, parts))
        for name, parts in variants:
            nv += 1
            if not same(core.merge(parts), exp) or not same(core.merge(parts), ref):
                bad += 1
                print("C1 MISMATCH case=%s mode=%s" % (case, name))
    # 乱序重放 + 两轮回放
    raw, marks = cases.stream("overlap", 23)
    exp = check.exact(raw)
    units = [raw[marks[j]:marks[j + 1]] for j in range(len(marks) - 1)]
    rnd = random.Random(5)
    nv += 1
    if not same(core.merge(units + units), check.exact(raw + raw)):
        bad += 1
        print("C1 MISMATCH replay2")
    for _ in range(6):
        order = list(units)
        rnd.shuffle(order)
        nv += 1
        if not same(core.merge(order), exp):
            bad += 1
            print("C1 MISMATCH shuffle")
    print("C1 variants=%d mismatches=%d (任意切分/乱序重放/两轮复算)" % (nv, bad))


def c2():
    raw, _m = cases.stream("tiny", 19)
    exp = check.exact(raw)
    n = len(raw)
    total = bad = 0
    for a in range(n + 1):
        for b in range(a, n + 1):
            total += 1
            if not same(core.merge([raw[:a], raw[a:b], raw[b:]]), exp):
                bad += 1
    # 切换不同流后状态复位
    sw = 0
    for case in ("uniform", "overlap", "dup", "single", "offset"):
        r2, _ = cases.stream(case, 13)
        e2 = check.exact(r2)
        for _ in range(2):
            sw += 1
            if not same(core.merge(cases.split(r2, "whole")), e2):
                bad += 1
            sw += 1
            if not same(core.merge(cases.split(r2, "entry")), e2):
                bad += 1
    print("C2 split_pairs=%d switches=%d mismatches=%d" % (total, sw, bad))


def c3():
    worst = 0.0
    where = None
    for case in ("offset", "scale", "cancel", "subnormal", "dup"):
        raw, _ = cases.stream(case, 9)
        exp = check.exact_frac(raw)
        for mode in ("whole", "entry", "random"):
            got = core.merge(cases.split(raw, mode, seed=3, k=4))
            for k in check.FKEYS:
                e = exp[k]
                rel = abs(got[k] - e) / max(abs(e), 1e-300)
                if rel > worst:
                    worst = rel
                    where = (case, mode, k)
        got = core.merge([raw])
        for k in check.FKEYS:
            e = witness.merge([raw])[k]
            rel = abs(got[k] - e) / max(abs(e), 1e-300)
            if rel > worst:
                worst = rel
                where = (case, "witness", k)
    print("C3 max_rel=%.3e at=%r limit=1e-12" % (worst, where))


def c4():
    blob = (cases.shard(0, [(1, 1.0), (2, 2.0)])
            + cases.shard(1, [(1, float("nan")), (1, 0.5)]))
    got = core.merge([blob])
    print("C4 nonfinite entries=%d skipped=%d value_sum=%r" %
          (got["entries"], got["skipped"], got["value_sum"]))
    blob2 = (cases.shard(0, [(1, 1.0), (2, 2.0)])
             + cases.shard(1, [(1, float("nan")), (1, 0.5), (5, float("inf")), (6, 3.0)])
             + cases.shard(2, [(7, 2.0), (7, 0.25)]))
    exp = check.exact(blob2)
    got = core.merge([blob2])
    print("C4 skip_then_continue entries=%d skipped=%d distinct=%d values=%r/%r" %
          (got["entries"], got["skipped"], got["distinct"],
           got["value_sum"], exp["value_sum"]))
    cut = blob2[:len(blob2) - 5]
    got = core.merge([cut])
    exp = check.exact(cut)
    print("C4 tail_residue entries=%d residues=%d expected_residues=%d" %
          (got["entries"], got["residues"], exp["residues"]))
    head = blob2[:5]
    got = core.merge([head])
    print("C4 head_residue shards=%d residues=%d expected=%d" %
          (got["shards"], got["residues"], check.exact(head)["residues"]))
    ok = (same(core.merge([blob2]), check.exact(blob2)) and
          same(core.merge([cut]), check.exact(cut)))
    print("C4 verify_after_skip=%s" % ok)


def c5():
    big = cases.stream("big", 5)[0]
    huge = cases.stream("huge", 6)[0]
    for name, blob in (("4KB", big[:4096]), ("1MB", big[:1 << 20]), ("4MB", huge)):
        core.reset_stats()
        got, peak = check.peak_of(lambda: core.merge([blob]))
        st = core.stats()
        print("C5 %s peak=%d alloc=%d entries=%d residues=%d match=%s" %
              (name, peak, st["alloc"], got["entries"], got["residues"],
               same(got, check.exact(blob)) and got["entries"] > 0))


def c6():
    bulk, _ = cases.stream("bulk", 12)
    gc.disable()
    try:
        tb, tn = check.best_pair(lambda: witness.merge([bulk]),
                                 lambda: core.merge([bulk]))
    finally:
        gc.enable()
    print("C6 throughput witness_ms=%.3f core_ms=%.3f ratio=%.2fx limit=%.1fx" %
          (tb * 1e3, tn * 1e3, tb / tn, ACCEL))
    small = cases.stream("scale1", 21)[0]
    bigp = cases.stream("scale10", 22)[0]
    core.merge([small])
    core.merge([bigp])
    ts, tb2, r10 = check.per_entry_pair(lambda: core.merge([small]),
                                        lambda: core.merge([bigp]),
                                        4 * 256, 40 * 256)
    print("C6 per_entry small_ns=%.1f big_ns=%.1f median_ratio=%.3f limit=1.10" %
          (ts * 1e9, tb2 * 1e9, r10))
    docs = []
    for case in ("uniform", "overlap", "dup", "offset"):
        raw, _ = cases.stream(case, 41)
        docs.append((raw, check.exact(raw)))
    errs = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(4):
                raw, exp = docs[(k + r) % len(docs)]
                if not same(core.merge(cases.split(raw, "random", seed=k + 100 + r, k=7)), exp):
                    errs.append("thread%d round%d" % (k, r))
        except Exception as e:  # noqa: BLE001
            errs.append(repr(e))

    ths = [threading.Thread(target=work, args=(k,)) for k in range(8)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    print("C6 threads=8 calls=32 mismatches=%d" % len(errs))


def c7():
    pair = [(1, 2.0), (2, 3.0)]
    bad = [
        (40001, cases.shard(0, pair, magic=0x1234)),
        (40001, b"\x00" * 20),
        (40002, cases.shard(0, pair, reserved=1)),
        (40003, cases.shard(4096, pair)),
        (40004, cases.shard(0, pair, count=0)),
        (40004, cases.shard(0, pair, count=65537)),
        (40005, cases.shard(0, pair, idx=[1, 65536])),
    ]
    got_codes = []
    for code, chunk in bad:
        for parts in ([chunk], [chunk[i:i + 1] for i in range(len(chunk))]):
            try:
                core.merge(parts)
                got_codes.append("NOERROR")
            except ValueError as e:
                got_codes.append(e.args[0] if e.args else "NONE")
            except Exception as e:  # noqa: BLE001
                got_codes.append(type(e).__name__)
    good, _ = cases.stream("tiny", 5)
    exp = check.exact(good)
    after = same(core.merge(cases.split(good, "entry")), exp)
    badseq = cases.shard(0, [(1, float("nan")), (2, 2.0)])
    skipped = core.merge([badseq])
    again = same(core.merge(cases.split(good, "entry")), exp) and skipped["skipped"] == 1
    print("C7 codes=%r fatal_then_reuse=%s skip_then_reuse=%s" %
          (got_codes, after, again))


def main():
    c1(); c2(); c3(); c4(); c5(); c6(); c7()
    print("REPORT done")


if __name__ == "__main__":
    main()
