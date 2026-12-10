"""q25_winstat2 约束证据采集：复刻 check.py 的各门限测量并打印原始数字。
仅用于填写 CONSTRAINT_MAP.md，不参与验收；验收以 check.py 为准。"""
import gc, os, sys, time, tracemalloc, threading, struct
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cases, core, witness, check as C

REL = 1e-12

print("== C1 切分/重放逐位一致（同一 blob 各切分方式返回字典全等） ==")
for case, seed in (("single",7),("tiny",7),("uniform",7),("wide",7),("wrap",7),
                   ("numeric",7),("offset",9),("scale",9),("micro",9),("bulk",12)):
    raw, _ = cases.stream(case, seed)
    base = core.window_stats([raw])
    variants = []
    for mode, k in (("whole",0),("byte",0),("event",0),("random",2),("random",5),("random",1000)):
        variants.append((mode+str(k), core.window_stats(cases.split(raw, mode, seed=k+3, k=k))))
    for k in (2,3,7):
        marks = [0] + [C.HEAD + i*C.EV for i in range((len(raw)-1)//C.EV)]
        n = len(marks)-1
        cuts = [marks[(n*j)//k] for j in range(1,k)]
        parts, prev = [], 0
        for c in cuts:
            parts.append(raw[prev:c]); prev = c
        parts.append(raw[prev:])
        variants.append(("eb%d"%k, core.window_stats(parts)))
    bad = [name for name, g in variants if g != base]
    print("case=%-8s events=%-6d windows=%-4d variants=%-2d bitwise_identical=%s"
          % (case, base["events"], base["windows"], len(variants)+1, not bad))
    if bad:
        print("  MISMATCH:", bad); sys.exit(1)
# 重放 3 遍同一批片段
raw,_ = cases.stream("uniform",23); parts = cases.split(raw,"event")
r0 = core.window_stats(parts)
for _ in range(3):
    assert core.window_stats(parts) == r0
print("replay x3 identical: True")

print("== C2 短流全切点枚举 + 回绕连续性 ==")
raw,_ = cases.stream("tiny",19); n=len(raw); cnt=0
exp = C.exact(raw)
for a in range(n+1):
    for b in range(a,n+1):
        g = core.window_stats([raw[:a], raw[a:b], raw[b:]])
        assert g == exp or all(abs(g[k]-exp[k]) <= REL*max(abs(exp[k]),1e-300) for k in C.FKEYS)
        cnt += 1
print("exhaustive cuts=%d (a,b over %d bytes) all match exact" % (cnt, n))
wrap,_ = cases.stream("wrap",17); ew = C.exact(wrap)
gw = core.window_stats(cases.split(wrap,"byte"))
print("wrap last_ts=%d first_ts=%d crosses_2^32=%s monotonic=%s byte-split match=%s"
      % (gw["last_ts"], gw["first_ts"], ew["last_ts"] >= 1<<32, ew["first_ts"] < ew["last_ts"], gw == ew))

print("== C3 精度 vs 有理数精确参照 exact_frac ==")
for case in ("offset","scale","micro"):
    raw,_ = cases.stream(case,9)
    ef = C.exact_frac(raw)
    g = core.window_stats(cases.split(raw,"random",seed=3,k=4))
    worst = 0.0
    for k in ("mean_sum","var_sum","var_max"):
        e = ef[k]
        err = abs(g[k]-e)/max(abs(e),1e-300)
        worst = max(worst, err)
    print("case=%-7s mean_sum=%.17g var_sum=%.17g var_max=%.17g worst_rel_err_vs_frac=%.3e limit=1e-12 %s"
          % (case, g["mean_sum"], g["var_sum"], g["var_max"], worst, "PASS" if worst <= REL else "FAIL"))

print("== C4 跳过型账目 ==")
blob = (cases.header(4) + cases.event(0,0,1.0) + cases.event(2,1,float("nan"))
        + cases.event(5,2,3.0) + cases.event(6,3,float("inf")))
g = core.window_stats([blob]); e = C.exact(blob)
print("nonfinite got=%s match_exact=%s (skipped=%d events=%d windows=%d)"
      % ({k:g[k] for k in C.KEYS}, g == e, g["skipped"], g["events"], g["windows"]))
cut = blob[:len(blob)-6]
gc_ = core.window_stats([cut]); ec = C.exact(cut)
print("tail6 cut residues=%d skipped=%d events=%d match=%s; empty-chunk match=%s"
      % (gc_["residues"], gc_["skipped"], gc_["events"], gc_ == ec,
         core.window_stats([cut,b""]) == ec))
for size in (0,5,15):
    assert core.window_stats([blob[:size]]) == C.exact(blob[:size])
print("header-trunc sizes 0/5/15 all match zero-account")

print("== C5 内存（复刻 check.peak_of，tracemalloc 峰值阈值 4096） ==")
bulk,_ = cases.stream("bulk",4); huge,_ = cases.stream("huge",5)
for name, b in (("4KB", bulk[:4096]), ("1MB", huge[:1<<20]), ("4MB", huge)):
    core.reset_stats()
    tracemalloc.start(); tracemalloc.reset_peak()
    r = core.window_stats([b])
    _cur, peak = tracemalloc.get_traced_memory(); tracemalloc.stop()
    print("%-4s bytes=%-8d peak=%-5d limit=4096 %s alloc_counter=%d events=%d"
          % (name, len(b), peak, "PASS" if peak <= 4096 else "FAIL", core.stats()["alloc"], r["events"]))

print("== C6 性能（复刻 check.best_pair / per_event_pair） ==")
bulk,_ = cases.stream("bulk",12)
gc.disable()
ta = tb = float("inf")
for _ in range(3):
    t0=time.perf_counter(); witness.window_stats([bulk]); dt=time.perf_counter()-t0; ta=min(ta,dt)
    t0=time.perf_counter(); core.window_stats([bulk]); dt=time.perf_counter()-t0; tb=min(tb,dt)
gc.enable()
print("best-of-3 witness=%.3f ms core=%.3f ms ratio=%.2fx (gate>=20) %s"
      % (ta*1e3, tb*1e3, ta/tb, "PASS" if ta/tb >= 20 else "FAIL"))
small,_ = cases.stream("scale1",12); bigp,_ = cases.stream("scale10",12)
ratios=[]; tsa=float("inf"); tbb=float("inf")
gc.disable()
for _ in range(15):
    t0=time.perf_counter(); core.window_stats([small]); a=time.perf_counter()-t0
    t0=time.perf_counter(); core.window_stats([bigp]); b=time.perf_counter()-t0
    tsa=min(tsa,a); tbb=min(tbb,b)
    if a>0 and b>0: ratios.append((b/5120)/(a/512))
gc.enable()
ratios.sort(); med=ratios[len(ratios)//2]
print("per-event small=%.1f ns big=%.1f ns median_10x_ratio=%.4f (gate<=1.10) %s"
      % (tsa/512*1e9, tbb/5120*1e9, med, "PASS" if med <= 1.10 else "FAIL"))
t0=time.perf_counter()
for _ in range(3): core.window_stats(cases.split(bulk,"whole"))
dt=(time.perf_counter()-t0)/3
print("core bulk throughput=%.0f events/s (%.3f ms/call)" % (4096/dt, dt*1e3))

print("== C7 错误编号 ==")
bad = [(40001, cases.header(8, magic=0x1234)+cases.event(0,0,1.0)),
       (40002, cases.header(0)+cases.event(0,0,1.0)),
       (40002, cases.header(C.MAXSPAN+1)+cases.event(0,0,1.0)),
       (40003, cases.header(8, reserved=1)+cases.event(0,0,1.0)),
       (40004, cases.header(8)+cases.event(100,0,1.0)+cases.event(50,1,2.0))]
for code, chunk in bad:
    for label, parts in (("whole",[chunk]), ("bytewise",[chunk[i:i+1] for i in range(len(chunk))])):
        try:
            core.window_stats(parts); print("code",code,label,"NO RAISE FAIL")
        except ValueError as e:
            print("code=%d %-8s raised ValueError(%s) %s" % (code, label, e.args[0], "PASS" if e.args[0]==code else "FAIL"))
over = cases.header(10)+b"\x00"*(C.EV*(C.MAXEV+1))
try:
    core.window_stats([over]); print("40005 NO RAISE FAIL")
except ValueError as e:
    print("code=40005 whole      raised ValueError(%s) %s" % (e.args[0], "PASS" if e.args[0]==40005 else "FAIL"))
good = cases.stream("tiny",5)[0]
print("after fatal, same entry continues:", core.window_stats(cases.split(good,"event")) == C.exact(good))

print("== 八线程并发一致 ==")
docs=[]
for case in ("uniform","wrap","wide","offset"):
    raw,_=cases.stream(case,41); docs.append((raw,C.exact(raw)))
errors=[]; barrier=threading.Barrier(8)
def work(k):
    try:
        barrier.wait()
        for r in range(2):
            raw,exp = docs[(k+r)%len(docs)]
            g = core.window_stats(cases.split(raw,"random",seed=k+1,k=7))
            assert all(g[kk]==exp[kk] for kk in C.KEYS)
            for kk in C.FKEYS:
                assert abs(g[kk]-exp[kk]) <= REL*max(abs(exp[kk]),1e-300)
    except Exception as e:
        errors.append((k,repr(e)))
ts=[threading.Thread(target=work,args=(k,)) for k in range(8)]
[t.start() for t in ts]; [t.join() for t in ts]
print("8 threads x2 rounds, random splits: %s errors=%s" % ("PASS" if not errors else "FAIL", errors[:1]))
print("EVIDENCE DONE")
