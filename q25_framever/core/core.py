
"""版本化帧审计流 —— 流式任意切分状态机实现（仅标准库）。

帧布局（小端，除版本 3 长度字段为大端外）：
  [0:2]    魔数 u16 = 0x5AA5
  [2]      版本字段宽度 w，取值 1 / 2 / 4
  [3:3+w]  版本号：低字节 1..3，其余字节必须为 0
  [3+w]    长度字段宽度 s，取值 1 / 2 / 4
  版本 1：长度（小端 u(8s) 位）| 序号 u32 | 载荷 adler32 u32      头部 12+w+s 字节
  版本 2：长度（小端 u(8s) 位）| 时间戳 u32 | 序号 u32 | 载荷 crc32 u32
                                                                  头部 16+w+s 字节
  版本 3：长度（大端 u(8s) 位）| 载荷 crc32 u32                    头部 8+w+s 字节
载荷前 8 字节是一个 f64 取值，其余为内容字节。

设计要点
--------
* ``audit(chunks)`` 每次调用新建一个 :class:`FrameAuditor`，逐片段推进；
  每个帧的 w/ver/s/长度/校验状态都是帧内自描述的，帧完成即全部复位，
  因此切块位置、片段顺序、帧重放顺序都不影响账目，调用之间也无残留。
* 内存有界：头部只暂存至多 24 字节（最大头 16+4+4），取值只截取载荷前
  8 字节；载荷校验和用 zlib 的增量接口按到达片段滚动计算，绝不整帧复制、
  绝不 join 全部输入。求和用 Shewchuk 多部分补偿（与 ``math.fsum`` 逐位
  一致），部分数只由 float64 精度结构决定，与帧数无关。
* 错误编号与 ``check.exact`` / 只读参照完全一致，校验顺序也一致：
  40001 魔数不符、40002 版本宽度或版本号不支持、40003 版本高位非零、
  40004 长度字段宽度不支持、40005 载荷长度越界 —— 致命型，抛出
  ``ValueError(编号)`` 终止本次调用；
  40006 校验和与声明不符（作废 ``bad``）、40007 载荷不足 8 字节或取值
  非有限（跳过 ``skipped``）—— 跳过型，该帧不计入有效账，流继续。
输入结束时不足一帧的尾部残片静默丢弃。
"""

import math
import struct
import threading
import zlib

MAGIC = 0x5AA5
MAXPAY = 1 << 20
_U32_MASK = 0xFFFFFFFF
_INF = float("inf")
_WIDTHS = (1, 2, 4)
_WIDTH_SET = frozenset(_WIDTHS)
# 各版本头部中除去 w、s 两个宽度字节后固定部分的长度（含魔数/宽度字节/
# 版本首字节/s 字节以及定长尾字段），与 check._HL 一致。
_HEADER_FIXED = {1: 12, 2: 16, 3: 8}

# 致命错误唯一编号（跳过型 40006/40007 不抛出，仅记账）。
E_MAGIC = 40001
E_VER_WIDTH = 40002
E_VER_HIGH = 40003
E_LEN_WIDTH = 40004
E_PAYLOAD_RANGE = 40005

_STATS = {"bytes": 0, "staging": 0, "frames": 0}
_STATS_LOCK = threading.Lock()

__all__ = ("audit", "reset_stats", "stats", "FrameAuditor")


def reset_stats():
    """清零模块计数器（已消费字节、暂存峰值、已扫描完整帧数）。"""
    with _STATS_LOCK:
        _STATS["bytes"] = 0
        _STATS["staging"] = 0
        _STATS["frames"] = 0


def stats():
    """返回本模块计数器的快照：已消费字节数、头部暂存峰值字节数、完整帧数。"""
    with _STATS_LOCK:
        return dict(_STATS)


class _PreciseSum:
    """Shewchuk 精确部分和（与 ``math.fsum`` 同一算法族）。

    每个加入的 float 都被拆成若干互不重叠的高精度部分；末尾对部分表做一次
    ``math.fsum`` 即得到与 ``math.fsum(全部取值)`` 逐位相同的舍入结果。
    部分表长度受 float64 尾数位数约束（实测病态序列也仅数十项），不随帧数
    线性增长，因此 4 MB / 数万帧输入下暂存仍为常数级。
    """

    __slots__ = ("_parts",)

    def __init__(self):
        self._parts = []

    def add(self, x):
        parts = self._parts
        i = 0
        for y in parts:
            if abs(x) < abs(y):
                x, y = y, x
            hi = x + y
            lo = y - (hi - x)  # two-sum 误差项
            if lo != 0.0:
                parts[i] = lo
                i += 1
            x = hi
        del parts[i:]
        parts.append(x)

    def value(self):
        return math.fsum(self._parts)


class FrameAuditor:
    """有状态的单实例帧审计器。

    用法::

        aud = FrameAuditor()
        for fragment in fragments:           # 任意粒度、可空片段
            aud.feed(fragment)
        report = aud.result()                # 七项账目

    同一实例可按片段持续推进；每个完整帧处理完后帧级解码状态全部复位，
    只有累计账目与精确求和部分表跨帧保留。也可以直接使用模块级
    :func:`audit`（它每次调用新建一个本类实例并驱动完整迭代）。
    """

    __slots__ = (
        # 累计账目
        "frames", "valid_frames", "content_bytes", "digest",
        "skipped", "bad", "_sum",
        # 流式解码状态
        "_hb", "_stage", "_target",
        "_w", "_ver", "_s", "_hl",
        "_length", "_decl", "_adler", "_ck",
        "_pay_got", "_val8",
        # 资源计量
        "bytes_fed", "staging_peak",
    )

    # 阶段：0 = 凑齐前 3 字节（魔数 + w）；1 = 凑齐 4+w（版本字段 + s）；
    # 2 = 凑齐完整头部 hl；3 = 接收载荷。
    _STAGE_HEADER0 = 0
    _STAGE_HEADER1 = 1
    _STAGE_HEADER2 = 2
    _STAGE_PAYLOAD = 3

    def __init__(self):
        self.frames = 0
        self.valid_frames = 0
        self.content_bytes = 0
        self.digest = 0
        self.skipped = 0
        self.bad = 0
        self._sum = _PreciseSum()

        self._hb = bytearray()
        self._stage = self._STAGE_HEADER0
        self._target = 3
        self._w = 0
        self._ver = 0
        self._s = 0
        self._hl = 0
        self._length = 0
        self._decl = 0
        self._adler = False
        self._ck = 0
        self._pay_got = 0
        self._val8 = bytearray()

        self.bytes_fed = 0
        self.staging_peak = 0

    # ------------------------------------------------------------------ feed
    def feed(self, chunk):
        """喂入一个字节片段（bytes / bytearray / memoryview 均可，可为空）。

        片段内可能包含任意多个完整帧以及下一帧的开头；跨片段的残头/残载荷
        由内部小缓冲承接。致命错误在此抛出 ``ValueError(错误编号)``。

        位于帧边界的片段先走 :meth:`_scan_fast` 紧索引快路径（零拷贝、
        每帧仅一次 zlib/struct 调用）；快路径在首个不完整帧处停下，把该帧
        起点之后的尾部交给逐阶段状态机 :meth:`_step` 跨片段承接。两条路径
        的校验顺序、错误编号与记账规则完全一致。
        """
        if chunk is None:
            return self
        mv = memoryview(chunk)
        n = len(mv)
        if n == 0:
            return self
        self.bytes_fed += n

        if self._stage == self._STAGE_HEADER0 and not self._hb:
            pos = self._scan_fast(mv, n)
            if pos < n:
                # 片段尾部是一个尚未收齐的帧：从其帧首进入慢状态机。
                while pos < n:
                    pos = self._step(mv, pos, n)
        else:
            pos = 0
            while pos < n:
                pos = self._step(mv, pos, n)
        return self

    def _scan_fast(self, mv, n):
        """帧边界快路径：在单个连续片段内直接索引扫描全部完整帧。

        只对完整帧记账并更新累计量；遇到头部/载荷不完整的帧即停在该帧
        起始偏移并返回（不改动帧级解码状态，交由慢路径重放）。致命畸形
        按与慢路径/参照相同的顺序抛出对应编号。
        """
        frames = self.frames
        valid = self.valid_frames
        cbytes = self.content_bytes
        digest = self.digest
        skipped = self.skipped
        bad = self.bad
        psum = self._sum

        pos = 0
        while pos < n:
            # 至少需要魔数 2 字节 + 宽度字节 w 本身（与参照 i+3<=L 同闸）。
            if pos + 3 > n:
                break
            if (mv[pos] | (mv[pos + 1] << 8)) != MAGIC:
                raise ValueError(E_MAGIC)
            w = mv[pos + 2]
            if w != 1 and w != 2 and w != 4:
                raise ValueError(E_VER_WIDTH)

            gate = pos + 4 + w  # 版本字段 w 字节 + 长度宽度字节 s 到位
            if gate > n:
                break
            ver = mv[pos + 3]
            if ver != 1 and ver != 2 and ver != 3:
                raise ValueError(E_VER_WIDTH)
            for k in range(1, w):
                if mv[pos + 3 + k]:
                    raise ValueError(E_VER_HIGH)
            s = mv[pos + 3 + w]
            if s != 1 and s != 2 and s != 4:
                raise ValueError(E_LEN_WIDTH)

            hl = _HEADER_FIXED[ver] + w + s
            hdr_end = pos + hl
            if hdr_end > n:
                break  # 完整头部尚未到齐

            p = pos + 4 + w  # 长度字段起始
            if ver == 3:
                length = int.from_bytes(mv[p:p + s], "big")
            else:
                length = int.from_bytes(mv[p:p + s], "little")
            if length > MAXPAY:
                raise ValueError(E_PAYLOAD_RANGE)
            decl = int.from_bytes(mv[hdr_end - 4:hdr_end], "little")

            pay_start = hdr_end
            pay_end = hdr_end + length
            if pay_end > n:
                break  # 载荷尚未到齐，留待跨片段状态机

            if ver == 1:
                ck = zlib.adler32(mv[pay_start:pay_end]) & _U32_MASK
            else:
                ck = zlib.crc32(mv[pay_start:pay_end]) & _U32_MASK

            frames += 1
            if ck != decl:
                bad += 1
            elif length < 8:
                skipped += 1
            else:
                v = struct.unpack_from("<d", mv, pay_start)[0]
                if v != v or v == _INF or v == -_INF:
                    skipped += 1
                else:
                    valid += 1
                    cbytes += length - 8
                    digest ^= ck
                    psum.add(v)

            pos = pay_end

        self.frames = frames
        self.valid_frames = valid
        self.content_bytes = cbytes
        self.digest = digest
        self.skipped = skipped
        self.bad = bad
        return pos


    def finish(self):
        """声明片段已全部喂入；尾部不足一帧的残片静默丢弃。"""
        return self

    def result(self):
        """返回七项账目字典（与只读参照同构）。"""
        return {
            "frames": self.frames,
            "valid_frames": self.valid_frames,
            "content_bytes": self.content_bytes,
            "digest": self.digest & _U32_MASK,
            "value_sum": self._sum.value(),
            "skipped": self.skipped,
            "bad": self.bad,
        }

    # ------------------------------------------------------------- state机
    def _step(self, mv, pos, n):
        stage = self._stage

        if stage == self._STAGE_PAYLOAD:
            return self._step_payload(mv, pos, n)

        # 头部阶段：向 _hb 精确凑到当前目标长度，绝不越过目标多拷字节。
        hb = self._hb
        target = self._target
        take = target - len(hb)
        avail = n - pos
        if take > avail:
            take = avail
        if take:
            hb.extend(mv[pos:pos + take])
            pos += take
            if len(hb) > self.staging_peak:
                self.staging_peak = len(hb)
        if len(hb) < target:
            return pos  # 本片段已耗尽，等下一片继续凑

        if stage == self._STAGE_HEADER0:
            self._check_magic_and_w()
            self._target = 4 + self._w
            self._stage = self._STAGE_HEADER1
            return pos

        if stage == self._STAGE_HEADER1:
            self._check_version_and_s()
            self._hl = _HEADER_FIXED[self._ver] + self._w + self._s
            self._target = self._hl
            self._stage = self._STAGE_HEADER2
            return pos

        # STAGE_HEADER2：完整头部到位，解析长度/声明校验和并进入载荷阶段。
        self._begin_payload()
        return pos

    def _check_magic_and_w(self):
        hb = self._hb
        if (hb[0] | (hb[1] << 8)) != MAGIC:
            raise ValueError(E_MAGIC)
        w = hb[2]
        if w not in _WIDTH_SET:
            raise ValueError(E_VER_WIDTH)
        self._w = w

    def _check_version_and_s(self):
        hb = self._hb
        w = self._w
        ver = hb[3]
        if ver not in (1, 2, 3):
            raise ValueError(E_VER_WIDTH)
        for k in range(1, w):
            if hb[3 + k]:
                raise ValueError(E_VER_HIGH)
        s = hb[3 + w]
        if s not in _WIDTH_SET:
            raise ValueError(E_LEN_WIDTH)
        self._ver = ver
        self._s = s

    def _begin_payload(self):
        hb = self._hb
        w = self._w
        ver = self._ver
        s = self._s
        hl = self._hl
        p = 4 + w  # 长度字段起始偏移
        if ver == 3:
            length = int.from_bytes(hb[p:p + s], "big")
        else:
            length = int.from_bytes(hb[p:p + s], "little")
        if length > MAXPAY:
            raise ValueError(E_PAYLOAD_RANGE)
        decl = int.from_bytes(hb[hl - 4:hl], "little")

        self._length = length
        self._decl = decl
        self._adler = (ver == 1)
        # adler32 滚动初值为 1（s1=1,s2=0）；crc32 滚动初值为 0。
        self._ck = 1 if ver == 1 else 0
        self._pay_got = 0
        self._val8 = bytearray()
        hb.clear()
        self._stage = self._STAGE_PAYLOAD

        if length == 0:
            # 空载荷也是一帧：校验和为算法初值，立即结账并复位。
            self._complete_frame()

    def _step_payload(self, mv, pos, n):
        want = self._length - self._pay_got
        avail = n - pos
        take = want if want < avail else avail
        if take:
            seg = mv[pos:pos + take]  # memoryview 切片：零拷贝
            if self._adler:
                self._ck = zlib.adler32(seg, self._ck) & _U32_MASK
            else:
                self._ck = zlib.crc32(seg, self._ck) & _U32_MASK

            val8 = self._val8
            if len(val8) < 8:
                room = 8 - len(val8)
                if take >= room:
                    val8.extend(seg[:room])
                else:
                    val8.extend(seg)
                if len(val8) > self.staging_peak:
                    self.staging_peak = len(val8)

            self._pay_got += take
            pos += take

        if self._pay_got == self._length:
            self._complete_frame()
        return pos

    def _complete_frame(self):
        """一帧载荷收齐：按 校验和 -> 长度 -> 有限性 的顺序分类记账并复位。"""
        ck = self._ck & _U32_MASK
        self.frames += 1

        if ck != self._decl:
            # 40006 跳过型：校验和不符，该帧作废，不计有效账，流继续。
            self.bad += 1
        elif self._length < 8:
            # 40007 跳过型：载荷不足 8 字节，无法取 f64。
            self.skipped += 1
        else:
            v = struct.unpack_from("<d", self._val8, 0)[0]
            if v != v or v == _INF or v == -_INF:
                # 40007 跳过型：NaN / +Inf / -Inf。
                self.skipped += 1
            else:
                self.valid_frames += 1
                self.content_bytes += self._length - 8
                self.digest ^= ck
                self._sum.add(v)

        # 帧级解码状态全部复位，保证下一帧（可能换版本/换宽度）从零开始。
        self._hb.clear()
        self._stage = self._STAGE_HEADER0
        self._target = 3
        self._w = 0
        self._ver = 0
        self._s = 0
        self._hl = 0
        self._length = 0
        self._decl = 0
        self._adler = False
        self._ck = 0
        self._pay_got = 0
        self._val8 = bytearray()


def audit(chunks):
    """审计任意切分的版本化帧流。

    :param chunks: 字节片段的可迭代对象（每个片段为 bytes-like，可为空；
                   迭代器只会被消费一次）。
    :return: ``{"frames", "valid_frames", "content_bytes", "digest",
             "value_sum", "skipped", "bad"}`` 七项账目。
    :raises ValueError: 五类致命错误之一，``args[0]`` 为唯一编号
                        40001..40005；抛出后本次调用终止。
    """
    auditor = FrameAuditor()
    for chunk in chunks:
        auditor.feed(chunk)
    auditor.finish()
    report = auditor.result()

    with _STATS_LOCK:
        _STATS["bytes"] += auditor.bytes_fed
        _STATS["frames"] += report["frames"]
        if auditor.staging_peak > _STATS["staging"]:
            _STATS["staging"] = auditor.staging_peak
    return report
