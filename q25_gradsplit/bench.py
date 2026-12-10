
import time

import cases
import core


def main():
    for case in ("single", "uniform", "overlap", "dup", "offset", "scale", "cancel"):
        raw, _m = cases.stream(case, 11)
        core.reset_stats()
        t0 = time.perf_counter()
        got = core.merge(cases.split(raw, "whole"))
        dt = (time.perf_counter() - t0) * 1e3
        st = core.stats()
        print("case=%s bytes=%d shards=%d entries=%d distinct=%d dups=%d alloc=%d "
              "ms=%.3f sum=%.17g abs=%.17g l2=%.17g peak=%.17g"
              % (case, len(raw), got["shards"], got["entries"], got["distinct"],
                 got["dups"], st["alloc"], dt, got["value_sum"], got["abs_sum"],
                 got["l2"], got["peak"]))
    raw, _m = cases.stream("bulk", 12)
    n = int.from_bytes(raw[8:12], "little") * 32
    best = 0.0
    for _ in range(3):
        t0 = time.perf_counter()
        core.merge(cases.split(raw, "whole"))
        dt = time.perf_counter() - t0
        rate = n / dt if dt > 0 else 0.0
        if rate > best:
            best = rate
    print("bulk entries=%d entries_per_s=%.0f" % (n, best))
    print("done")


if __name__ == "__main__":
    main()
