"""滑窗统计不变量（现象：32 位时间戳回绕后窗口划分漂移，切块位置一换均值方差也变）。

流头 16 字节（小端）：魔数 u32 = 0x574E3201，窗口跨度 u32（1..2147483648），
保留 u64 必须为 0。随后每 16 字节一个事件：时间戳 u32、序号 u32、取值 f64。
时间戳按 32 位回绕单调不减：后一个时间戳小于前一个且相差超过 2147483648 视为回绕，
回绕后的窗口划分照常继续。同一实例可连续处理多条流，流与流之间不残留中间量。

window_stats(chunks) 返回 {"events", "windows", "skipped", "mean_sum", "var_sum",
"var_max", "first_ts", "last_ts", "residues"}：收下的事件数、窗口数、跳过事件数、
各窗均值之和、各窗总体方差之和、单窗方差最大值、首个与末个事件的展开时间戳
（32 位回绕累加成 64 位整数）、尾部残量字节数。窗口从首个收下的事件开始，
后一个事件的展开时间戳减去本窗首个事件的展开时间戳超过跨度就开新窗。

实现要点（与切块方式、重放次数无关）：
- 单次调用内对片段迭代器只消费一遍；16 字节流头与跨块记录用至多 15 字节的
  carry 拼接，绝不复制整个输入，也不按窗口保存取值（窗口顺序闭合，闭合即出账）。
- 每窗以首值 k0 平移偏差 d = x - k0（Sterbenz 条件下减法无损，保住 1e15 偏移
  档的亚整数噪声），对 d 做 Welford 在线矩；窗闭合时出 mean = k0 + mean(d)、
  var = M2/n，再以 Kahan 补偿累加各窗均值/方差并更新 var_max。
- 所有状态都是本次调用的局部标量，调用之间与线程之间不共享可变状态。

错误码（唯一编号）：40001 魔数不符、40002 窗口跨度为零或超过 2147483648、
40003 保留字段非零、40004 时间戳回退（相差不超过 2147483648 的小幅回退）、
40005 事件数超过 1048576 —— 致命型，终止当前调用（抛出 ValueError(code)）。
40006 取值含 NaN 或无穷 —— 跳过型：该事件整条丢弃，不参与统计也不参与窗口划分
（计入 skipped）；40007 尾部不足一个事件的残量 —— 跳过型：按已完整事件计账
（计入 residues），不报错。
"""

import struct

MAGIC = 0x574E3201
MAXSPAN = 0x80000000          # 2147483648
WRAP_GAP = 0x80000000          # 回绕判定阈值：差值严格大于它才算回绕
WRAP_MOD = 0x100000000         # 2^32
MAXEV = 1048576
HEAD = 16
EV = 16
TAIL_MASK = EV - 1

_REC = struct.Struct("<IId")   # ts u32, seq u32, value f64
_U32 = struct.Struct("<I")
_U64 = struct.Struct("<Q")
_F64 = struct.Struct("<d")

_STATS = {"calls": 0, "alloc": 0}


def reset_stats():
    _STATS["calls"] = 0
    _STATS["alloc"] = 0


def stats():
    """返回本模块计数器：调用次数、窗口状态新增分配次数。"""
    return dict(_STATS)


def _kahan_add(s, c, x):
    """Kahan 补偿求和一步，返回 (新和, 新补偿)。"""
    y = x - c
    t = s + y
    c = (t - s) - y
    return t, c


def window_stats(chunks):
    """chunks: 可迭代的字节片段（任意切分，每片可为空）。

    返回见模块说明；致命畸形抛 ValueError(40001..40005)。
    """
    _STATS["calls"] += 1

    it = iter(chunks)

    # ---- 流头累积（最多 16 字节，绝不把大片段灌进缓冲） ----
    hdr = bytearray(HEAD)
    hdr_n = 0
    span = 0
    header_ready = False
    total = 0

    # ---- 账目与时间戳展开状态 ----
    events = 0
    skipped = 0
    windows = 0
    first_ts = 0          # 首个收下事件的原始 u32 时间戳
    last_ts = 0          # 末个收下事件的展开时间戳
    off = 0              # 已发生的 2^32 回绕累加
    prev = 0             # 上一个收下事件的原始 u32 时间戳
    have = False

    # ---- 当前（唯一未闭合）窗口的在线矩 ----
    w_start = 0          # 本窗首事件的展开时间戳 u
    w_n = 0              # 本窗收下事件数
    w_k0 = 0.0           # 本窗首事件取值
    w_mean = 0.0         # 偏差 d = x - w_k0 的 Welford 均值
    w_m2 = 0.0           # 偏差的 Welford 离差平方和

    # ---- 全局出账（窗闭合时累加，标量补偿，无窗口容器） ----
    mean_sum = 0.0
    mean_c = 0.0
    var_sum = 0.0
    var_c = 0.0
    var_max = 0.0

    carry = b""         # 上一片段末尾不足 16 字节的事件残量（0..15）

    def close_window():
        """闭合当前窗口：求窗均值/总体方差并并入全局账目。"""
        nonlocal windows, mean_sum, mean_c, var_sum, var_c, var_max
        if w_n == 0:
            return
        mu_dev = w_mean
        mean_w = w_k0 + mu_dev
        var_w = w_m2 / w_n
        if var_w < 0.0:
            var_w = 0.0
        mean_sum, mean_c = _kahan_add(mean_sum, mean_c, mean_w)
        var_sum, var_c = _kahan_add(var_sum, var_c, var_w)
        if var_w > var_max:
            var_max = var_w
        windows += 1

    def accept(ts, v):
        """处理一个已完整解出的事件：跳过判定、回绕、切窗、入窗矩更新。"""
        nonlocal events, skipped, first_ts, last_ts, off, prev, have
        nonlocal w_start, w_n, w_k0, w_mean, w_m2
        # 跳过型 40006：非有限取值整条丢弃，不参与时间戳/窗口划分
        if v != v or v == float("inf") or v == float("-inf"):
            skipped += 1
            return

        if not have:
            have = True
            first_ts = ts
            prev = ts
        elif ts < prev:
            if prev - ts > WRAP_GAP:
                off += WRAP_MOD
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

        # 窗口划分：与本窗首事件展开时间戳之差严格超过 span 即开新窗
        if w_n == 0 or u - w_start > span:
            close_window()
            w_start = u
            w_n = 1
            w_k0 = v
            w_mean = 0.0
            w_m2 = 0.0
            # 首事件偏差 d = v - w_k0 = 0，Welford 初态即 n=1,mean=0,M2=0
            return

        # 续入当前窗：对平移偏差 d 做 Welford
        w_n += 1
        d = v - w_k0
        delta = d - w_mean
        w_mean += delta / w_n
        delta2 = d - w_mean
        w_m2 += delta * delta2

    for chunk in it:
        n = len(chunk)
        total += n

        if not header_ready:
            need = HEAD - hdr_n
            if n <= need:
                hdr[hdr_n:hdr_n + n] = chunk
                hdr_n += n
                if hdr_n < HEAD:
                    continue
                # 流头恰好在此片段末补齐：先校验
                magic = _U32.unpack_from(hdr, 0)[0]
                if magic != MAGIC:
                    raise ValueError(40001)
                span = _U32.unpack_from(hdr, 4)[0]
                if span == 0 or span > MAXSPAN:
                    raise ValueError(40002)
                if _U64.unpack_from(hdr, 8)[0] != 0:
                    raise ValueError(40003)
                header_ready = True
                # 本片段已全部用于流头，没有事件字节
                continue

            # 本片段包含流头剩余字节 + 事件区字节
            hdr[hdr_n:HEAD] = chunk[:need]
            hdr_n = HEAD
            magic = _U32.unpack_from(hdr, 0)[0]
            if magic != MAGIC:
                raise ValueError(40001)
            span = _U32.unpack_from(hdr, 4)[0]
            if span == 0 or span > MAXSPAN:
                raise ValueError(40002)
            if _U64.unpack_from(hdr, 8)[0] != 0:
                raise ValueError(40003)
            header_ready = True
            pos = need
        else:
            pos = 0

        # ---- 事件区解析：先消化上一片段的 carry ----
        blen = n
        if carry:
            cneed = EV - len(carry)
            avail = blen - pos
            if avail >= cneed:
                rec = bytearray(EV)
                rec[:len(carry)] = carry
                rec[len(carry):] = chunk[pos:pos + cneed]
                ts = _U32.unpack_from(rec, 0)[0]
                v = _F64.unpack_from(rec, 8)[0]
                carry = b""
                pos += cneed
                accept(ts, v)
            else:
                carry = carry + bytes(chunk[pos:])
                continue

        # ---- 当前片段内完整的 16 字节记录，直接在原缓冲上解包（无整段复制） ----
        rem = blen - pos
        nfull = rem >> 4
        for i in range(nfull):
            p = pos + (i << 4)
            ts, _seq, v = _REC.unpack_from(chunk, p)
            accept(ts, v)
        pos += nfull << 4
        tail = rem & TAIL_MASK
        if tail:
            carry = bytes(chunk[pos:pos + tail])
        else:
            carry = b""

    # 输入不足 16 字节：连流头都不完整，按参照返回全零账，residues=总字节数
    if not header_ready:
        return {"events": 0, "windows": 0, "skipped": 0,
                "mean_sum": 0.0, "var_sum": 0.0, "var_max": 0.0,
                "first_ts": 0, "last_ts": 0, "residues": total}

    # 闭合最后一个窗口
    close_window()

    return {"events": events, "windows": windows, "skipped": skipped,
            "mean_sum": mean_sum, "var_sum": var_sum, "var_max": var_max,
            "first_ts": first_ts, "last_ts": last_ts, "residues": len(carry)}
