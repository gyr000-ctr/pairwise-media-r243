
import time

import cases
import core


def main():
    for case in ("single", "tiny", "uniform", "wide", "wrap", "offset", "scale"):
        raw, _m = cases.stream(case, 11)
        core.reset_stats()
        t0 = time.perf_counter()
        got = core.window_stats(cases.split(raw, "whole"))
        dt = (time.perf_counter() - t0) * 1e3
        print("case=%s bytes=%d events=%d windows=%d skipped=%d alloc=%d ms=%.3f "
              "mean_sum=%.17g var_sum=%.17g var_max=%.17g first=%d last=%d"
              % (case, len(raw), got["events"], got["windows"], got["skipped"],
                 core.stats()["alloc"], dt, got["mean_sum"], got["var_sum"],
                 got["var_max"], got["first_ts"], got["last_ts"]))
    raw, _m = cases.stream("bulk", 12)
    n = (len(raw) - 16) // 16
    best = 0.0
    for _ in range(3):
        t0 = time.perf_counter()
        core.window_stats(cases.split(raw, "whole"))
        dt = time.perf_counter() - t0
        rate = n / dt if dt > 0 else 0.0
        if rate > best:
            best = rate
    print("bulk events=%d events_per_s=%.0f" % (n, best))
    print("done")


if __name__ == "__main__":
    main()
