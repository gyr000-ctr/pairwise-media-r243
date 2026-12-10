"""稀疏梯度分片合并（同一索引跨分片重复；条目顺序 / 分片顺序 / 切块粒度均不影响结果）。

分片布局（小端）：
  [0:4]   魔数 u32 = 0x47535031
  [4:8]   分片编号 u32，取值 0..4095
  [8:12]  条目数 u32，取值 1..65536
  [12:20] 保留 u64，必须为 0
  随后 条目数 条：索引 u32（0..65535）| 取值 f64，共 12 字节

实现要点：
  * 流式解析：分片头与条目都可跨任意片段边界，残量只按“不足一条记录”的
    字节数记账；片段只被消费一次，空片段自然跳过。
  * 逐索引 Neumaier 补偿求和：每个索引的合并值与到达顺序无关到舍入误差量级
    （误差随 2*eps*sum|v|，不随中间部分和膨胀）；汇总值 / 绝对值和 / 平方和
    也做同样的补偿求和，避免“末位跳动”。
  * 工作区按线程持久化（定长 `array`：两条 65536 槽 double、世代号表、
    索引表），多次调用以世代号复用槽位：单次调用不新增工作区分配，
    流与流之间不残留中间量（旧世代槽位对本流不可见）。
  * 致命型错误按唯一编号抛 ValueError；跳过型只记账并继续。

merge(chunks) 返回 {"shards", "entries", "distinct", "dups", "index_sum",
"value_sum", "abs_sum", "l2", "peak", "skipped", "residues"}。

错误码（唯一编号）：40001 魔数不符、40002 保留字段非零、
40003 分片编号超过 4095、40004 条目数超出 1..65536、40005 索引超过 65535
—— 致命型，终止当前调用；40006 取值含 NaN 或无穷 —— 跳过型（该条不计入
合并，但计入条目数与索引和）；40007 尾部不足一条记录的残量 —— 跳过型
（按已完整记录计账，不报错）。
"""

import math
import struct
import threading
from array import array

MAGIC = 0x47535031
MAXSHARD = 4096
MAXENTRIES = 65536
MAXIDX = 65536
HEAD = 20

_INF = float("inf")
_HEAD = struct.Struct("<IIIQ")
_ENTRY = struct.Struct("<Id")
_ENTRY_ITER = _ENTRY.iter_unpack

_STATS = {"calls": 0, "alloc": 0}


def reset_stats():
    _STATS["calls"] = 0
    _STATS["alloc"] = 0


def stats():
    """返回本模块计数器：调用次数、合并工作区新增分配次数。"""
    return dict(_STATS)


class _Workspace(object):
    __slots__ = ("hi", "lo", "seen", "touched", "mhi", "mlo", "mseen", "gen")

    def __init__(self):
        _z8 = bytes(8 * MAXIDX)
        self.hi = array("d", _z8)          # 每索引高位（补偿求和主项）
        self.lo = array("d", _z8)          # 每索引低位（补偿项）
        self.seen = array("q", _z8)        # 每索引世代号
        self.touched = array("i", bytes(4 * MAXIDX))  # 本流出现过的索引
        self.mhi = memoryview(self.hi)
        self.mlo = memoryview(self.lo)
        self.mseen = memoryview(self.seen)
        self.gen = 0


_tls = threading.local()
_tls.ws = _Workspace()  # 主线程工作区在导入期建立，单次调用不再分配


def _workspace():
    ws = getattr(_tls, "ws", None)
    if ws is None:
        ws = _Workspace()
        _tls.ws = ws
        _STATS["alloc"] += 1
    return ws


def merge(chunks):
    """chunks: 可迭代的字节片段（任意切分，每片可为空）。

    返回见模块说明；错误码见模块说明。同一实例可连续处理多条流，
    调用之间不残留语义状态（工作区以世代号复用）。
    """
    _STATS["calls"] += 1
    if isinstance(chunks, (bytes, bytearray, memoryview)):
        chunks = (chunks,)
    ws = _workspace()
    hi = ws.mhi
    lo = ws.mlo
    seen = ws.mseen
    touched = ws.touched
    gen = ws.gen + 1
    if gen > 0x7FFFFFFFFFFFFFFF:
        # 约 9e18 次调用后才会发生；重置命中表避免世代号回绕。
        ws.seen = array("q", bytes(8 * MAXIDX))
        ws.mseen = seen = memoryview(ws.seen)
        gen = 1
    ws.gen = gen

    shards = 0
    entries = 0
    skipped = 0
    index_sum = 0
    tc = 0
    rem = 0
    carry = bytearray()   # rem > 0 时不足一条记录的残量（0..11 字节）
    hbuf = bytearray()    # rem == 0 时不足一个分片头的残量（0..19 字节）

    maxidx = MAXIDX
    inf = _INF
    head_u = _HEAD.unpack_from
    ent_u = _ENTRY.unpack_from
    ent_it = _ENTRY_ITER

    for chunk in chunks:
        if not chunk:
            continue
        mv = chunk if isinstance(chunk, memoryview) else memoryview(chunk)
        if mv.format != "B":
            mv = mv.cast("B")
        L = mv.nbytes
        i = 0
        while i < L:
            if rem:
                if carry:
                    need = 12 - len(carry)
                    if L - i < need:
                        carry.extend(mv[i:])
                        i = L
                        break
                    carry.extend(mv[i:i + need])
                    i += need
                    j, v = ent_u(carry)
                    carry.clear()
                else:
                    avail = (L - i) // 12
                    if not avail:
                        carry.extend(mv[i:])
                        i = L
                        break
                    cnt = rem if rem < avail else avail
                    end = i + cnt * 12
                    for j, v in ent_it(mv[i:end]):
                        index_sum += j
                        if j >= maxidx:
                            raise ValueError(40005)
                        if v - v != 0.0:
                            skipped += 1
                            continue
                        if seen[j] != gen:
                            seen[j] = gen
                            hi[j] = v
                            lo[j] = 0.0
                            touched[tc] = j
                            tc += 1
                        else:
                            a = hi[j]
                            t = a + v
                            if a * a >= v * v:
                                lo[j] += (a - t) + v
                            else:
                                lo[j] += (v - t) + a
                            hi[j] = t
                    entries += cnt
                    rem -= cnt
                    i = end
                    continue
                rem -= 1
                entries += 1
                index_sum += j
                if j >= maxidx:
                    raise ValueError(40005)
                if v - v != 0.0:
                    skipped += 1
                    continue
                if seen[j] != gen:
                    seen[j] = gen
                    hi[j] = v
                    lo[j] = 0.0
                    touched[tc] = j
                    tc += 1
                else:
                    a = hi[j]
                    t = a + v
                    if a * a >= v * v:
                        lo[j] += (a - t) + v
                    else:
                        lo[j] += (v - t) + a
                    hi[j] = t
                continue

            # rem == 0：读取下一个分片头
            if hbuf:
                need = 20 - len(hbuf)
                if L - i < need:
                    hbuf.extend(mv[i:])
                    i = L
                    break
                hbuf.extend(mv[i:i + need])
                i += need
                magic, ident, n, reserved = head_u(hbuf)
                hbuf.clear()
            else:
                if L - i < 20:
                    hbuf.extend(mv[i:])
                    i = L
                    break
                magic, ident, n, reserved = head_u(mv, i)
                i += 20

            if magic != MAGIC:
                raise ValueError(40001)
            if reserved:
                raise ValueError(40002)
            if ident >= MAXSHARD:
                raise ValueError(40003)
            if n == 0 or n > MAXENTRIES:
                raise ValueError(40004)
            shards += 1
            rem = n

    residues = len(carry) + len(hbuf)

    # 汇总：逐索引合并值（Neumaier 补偿和），再对合并值做补偿求和。
    value_sum = 0.0
    value_comp = 0.0
    abs_sum = 0.0
    abs_comp = 0.0
    sq_sum = 0.0
    sq_comp = 0.0
    peak = 0.0
    for x in range(tc):
        j = touched[x]
        m = hi[j] + lo[j]
        a = -m if m < 0.0 else m
        if a > peak:
            peak = a
        t = value_sum + m
        if abs(value_sum) >= a:
            value_comp += (value_sum - t) + m
        else:
            value_comp += (m - t) + value_sum
        value_sum = t
        t = abs_sum + a
        if abs_sum >= a:
            abs_comp += (abs_sum - t) + a
        else:
            abs_comp += (a - t) + abs_sum
        abs_sum = t
        a = m * m
        t = sq_sum + a
        if sq_sum >= a:
            sq_comp += (sq_sum - t) + a
        else:
            sq_comp += (a - t) + sq_sum
        sq_sum = t

    value_sum += value_comp
    abs_sum += abs_comp
    sq_sum += sq_comp
    l2 = math.sqrt(sq_sum) if sq_sum > 0.0 else 0.0

    return {
        "shards": shards,
        "entries": entries,
        "distinct": tc,
        "dups": entries - tc,
        "index_sum": index_sum,
        "value_sum": value_sum,
        "abs_sum": abs_sum,
        "l2": l2,
        "peak": peak,
        "skipped": skipped,
        "residues": residues,
    }
