
import time

import cases
import core


def main():
    for case in ("single", "tiny", "uniform", "wide", "odd", "offset", "const"):
        raw, _m = cases.stream(case, 11)
        dim = int.from_bytes(raw[4:8], "little") if len(raw) >= 16 else 0
        core.reset_stats()
        t0 = time.perf_counter()
        got = core.chunk_norm(cases.split(raw, "whole", dim=dim))
        dt = (time.perf_counter() - t0) * 1e3
        print("case=%s bytes=%d dim=%d chunks=%d values=%d skipped=%d alloc=%d "
              "ms=%.3f norm_sum=%.17g norm_max=%.17g rms=%.17g"
              % (case, len(raw), dim, got["chunks"], got["values"],
                 got["skipped_chunks"], core.stats()["alloc"], dt,
                 got["norm_abs_sum"], got["norm_abs_max"], got["rms"]))
    raw, _m = cases.stream("bulk", 12)
    n = int.from_bytes(raw[4:8], "little") * 32
    best = 0.0
    for _ in range(3):
        t0 = time.perf_counter()
        core.chunk_norm(cases.split(raw, "whole"))
        dt = time.perf_counter() - t0
        rate = n / dt if dt > 0 else 0.0
        if rate > best:
            best = rate
    print("bulk values=%d values_per_s=%.0f" % (n, best))
    print("done")


if __name__ == "__main__":
    main()
