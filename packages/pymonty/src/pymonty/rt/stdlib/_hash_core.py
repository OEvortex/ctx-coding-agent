"""Pure-Python hash primitives: MD5, SHA-1, SHA-2, SHA-3/SHAKE (Keccak), BLAKE2.

Nothing is imported (not even ``struct`` or ``math``); every constant table is
written out literally and all word handling goes through ``int.from_bytes`` /
``int.to_bytes``. ``hashlib`` in the sandbox is built from these cores, so no
OpenSSL or host hash object is involved.

Streaming API shared by every core::

    core = Sha256()            # also: Md5(), Sha1(), Sha224(), Sha384(),
                               #       Sha512(), Sha3_256(), Shake128(), ...
    core.update(data: bytes)   # returns None
    core.copy()                # independent core with identical state
    core.digest() -> bytes     # finalises a copy, never mutates the stream

SHAKE cores also expose ``digest_xof(length)``; ``digest()`` on them yields
``b""`` because their ``digest_size`` is 0.

BLAKE2 (``Blake2b`` / ``Blake2s``) takes the full RFC 7693 parameter block:
``digest_size``, ``key``, ``salt``, ``person``, ``fanout``, ``depth``,
``leaf_size``, ``node_offset``, ``node_depth``, ``inner_size``, ``last_node``.
"""

from __future__ import annotations

_M32 = 0xFFFFFFFF
_M64 = 0xFFFFFFFFFFFFFFFF


def _rotl32(x, n):
    return ((x << n) | (x >> (32 - n))) & _M32


def _rotr32(x, n):
    return ((x >> n) | (x << (32 - n))) & _M32


def _rotl64(x, n):
    return ((x << n) | (x >> (64 - n))) & _M64


def _rotr64(x, n):
    return ((x >> n) | (x << (64 - n))) & _M64


def _as_bytes(data):
    if isinstance(data, bytes):
        return data
    if isinstance(data, memoryview):
        return data.tobytes()
    if isinstance(data, bytearray):
        return bytes(data)
    raise TypeError(f"a bytes-like object is required, not '{type(data).__name__}'")


def _pad(buf, block_size, length, len_bytes, order):
    """Append ``0x80``, zero fill, then the bit length, leaving full blocks."""
    buf.append(0x80)
    buf += b"\x00" * ((block_size - len_bytes - len(buf)) % block_size)
    buf += (length * 8).to_bytes(len_bytes, order)


class _Streaming:
    """Block buffering, copying and one-shot digest on top of a compressor."""

    block_size = 64
    digest_size = 0

    def __init__(self):
        self._buf = bytearray()
        self._len = 0

    def update(self, data):
        data = _as_bytes(data)
        if not data:
            return
        self._len += len(data)
        buf = self._buf
        step = self.block_size
        if buf:
            need = step - len(buf)
            if len(data) < need:
                buf += data
                return
            buf += data[:need]
            data = data[need:]
            self._emit(bytes(buf))
            del buf[:]
        cut = len(data) - len(data) % step
        for i in range(0, cut, step):
            self._emit(data[i : i + step])
        rest = data[cut:]
        if rest:
            buf += rest

    def _emit(self, block):
        self._compress(block)

    def copy(self):
        clone = object.__new__(type(self))
        for key, value in self.__dict__.items():
            if isinstance(value, (bytearray, list)):
                value = value[:]
            clone.__dict__[key] = value
        return clone

    def digest(self):
        return self.copy()._squeeze()

    def hexdigest(self):
        return self.digest().hex()

    def _compress(self, block, last=False):
        raise NotImplementedError

    def _squeeze(self):
        raise NotImplementedError

    def _finish(self):
        for i in range(0, len(self._buf), self.block_size):
            self._compress(bytes(self._buf[i : i + self.block_size]))


# ---------------------------------------------------------------------------
# MD5 (RFC 1321)
# ---------------------------------------------------------------------------

# fmt: off
_MD5_S = (
    0x7, 0xc, 0x11, 0x16, 0x7, 0xc, 0x11, 0x16, 0x7, 0xc, 0x11, 0x16, 0x7, 0xc, 0x11, 0x16,
    0x5, 0x9, 0xe, 0x14, 0x5, 0x9, 0xe, 0x14, 0x5, 0x9, 0xe, 0x14, 0x5, 0x9, 0xe, 0x14,
    0x4, 0xb, 0x10, 0x17, 0x4, 0xb, 0x10, 0x17, 0x4, 0xb, 0x10, 0x17, 0x4, 0xb, 0x10, 0x17,
    0x6, 0xa, 0xf, 0x15, 0x6, 0xa, 0xf, 0x15, 0x6, 0xa, 0xf, 0x15, 0x6, 0xa, 0xf, 0x15,
)
# fmt: on

# fmt: off
_MD5_K = (
    0xd76aa478, 0xe8c7b756, 0x242070db, 0xc1bdceee,
    0xf57c0faf, 0x4787c62a, 0xa8304613, 0xfd469501,
    0x698098d8, 0x8b44f7af, 0xffff5bb1, 0x895cd7be,
    0x6b901122, 0xfd987193, 0xa679438e, 0x49b40821,
    0xf61e2562, 0xc040b340, 0x265e5a51, 0xe9b6c7aa,
    0xd62f105d, 0x2441453, 0xd8a1e681, 0xe7d3fbc8,
    0x21e1cde6, 0xc33707d6, 0xf4d50d87, 0x455a14ed,
    0xa9e3e905, 0xfcefa3f8, 0x676f02d9, 0x8d2a4c8a,
    0xfffa3942, 0x8771f681, 0x6d9d6122, 0xfde5380c,
    0xa4beea44, 0x4bdecfa9, 0xf6bb4b60, 0xbebfbc70,
    0x289b7ec6, 0xeaa127fa, 0xd4ef3085, 0x4881d05,
    0xd9d4d039, 0xe6db99e5, 0x1fa27cf8, 0xc4ac5665,
    0xf4292244, 0x432aff97, 0xab9423a7, 0xfc93a039,
    0x655b59c3, 0x8f0ccc92, 0xffeff47d, 0x85845dd1,
    0x6fa87e4f, 0xfe2ce6e0, 0xa3014314, 0x4e0811a1,
    0xf7537e82, 0xbd3af235, 0x2ad7d2bb, 0xeb86d391,
)
# fmt: on


class Md5(_Streaming):
    block_size = 64
    digest_size = 16

    def __init__(self):
        super().__init__()
        self._h = [0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476]

    def _compress(self, block, last=False):
        m = [int.from_bytes(block[i : i + 4], "little") for i in range(0, 64, 4)]
        a, b, c, d = self._h
        for i in range(64):
            if i < 16:
                f = (b & c) | (~b & _M32 & d)
                g = i
            elif i < 32:
                f = (d & b) | (~d & _M32 & c)
                g = (5 * i + 1) & 15
            elif i < 48:
                f = b ^ c ^ d
                g = (3 * i + 5) & 15
            else:
                f = c ^ (b | (~d & _M32))
                g = (7 * i) & 15
            f = (f + a + _MD5_K[i] + m[g]) & _M32
            a, b, c, d = d, (b + _rotl32(f, _MD5_S[i])) & _M32, b, c
        self._h = [(x + y) & _M32 for x, y in zip(self._h, (a, b, c, d), strict=True)]

    def _squeeze(self):
        _pad(self._buf, 64, self._len, 8, "little")
        self._finish()
        return b"".join(x.to_bytes(4, "little") for x in self._h)


# ---------------------------------------------------------------------------
# SHA-1 (FIPS 180-4)
# ---------------------------------------------------------------------------

_SHA1_H = (0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476, 0xC3D2E1F0)


class Sha1(_Streaming):
    block_size = 64
    digest_size = 20

    def __init__(self):
        super().__init__()
        self._h = list(_SHA1_H)

    def _compress(self, block, last=False):
        w = [int.from_bytes(block[i : i + 4], "big") for i in range(0, 64, 4)]
        for i in range(16, 80):
            w.append(_rotl32(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1))
        a, b, c, d, e = self._h
        for i in range(80):
            if i < 20:
                f = (b & c) | (~b & _M32 & d)
                k = 0x5A827999
            elif i < 40:
                f = b ^ c ^ d
                k = 0x6ED9EBA1
            elif i < 60:
                f = (b & c) | (b & d) | (c & d)
                k = 0x8F1BBCDC
            else:
                f = b ^ c ^ d
                k = 0xCA62C1D6
            t = (_rotl32(a, 5) + f + e + k + w[i]) & _M32
            a, b, c, d, e = t, a, _rotl32(b, 30), c, d
        self._h = [(x + y) & _M32 for x, y in zip(self._h, (a, b, c, d, e), strict=True)]

    def _squeeze(self):
        _pad(self._buf, 64, self._len, 8, "big")
        self._finish()
        return b"".join(x.to_bytes(4, "big") for x in self._h)


# ---------------------------------------------------------------------------
# SHA-224 / SHA-256 (FIPS 180-4)
# ---------------------------------------------------------------------------

# fmt: off
_K256 = (
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5,
    0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
    0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0xfc19dc6, 0x240ca1cc,
    0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7,
    0xc6e00bf3, 0xd5a79147, 0x6ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
    0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3,
    0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5,
    0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
    0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
)
# fmt: on

# fmt: off
_H224 = (
    0xc1059ed8, 0x367cd507, 0x3070dd17, 0xf70e5939,
    0xffc00b31, 0x68581511, 0x64f98fa7, 0xbefa4fa4,
)
# fmt: on

# fmt: off
_H256 = (
    0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
    0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
)
# fmt: on


class _Sha2_32(_Streaming):  # noqa: N801
    block_size = 64
    _init = _H256

    def __init__(self):
        super().__init__()
        self._h = list(self._init)

    def _compress(self, block, last=False):
        w = [int.from_bytes(block[i : i + 4], "big") for i in range(0, 64, 4)]
        for i in range(16, 64):
            x = w[i - 15]
            y = w[i - 2]
            s0 = _rotr32(x, 7) ^ _rotr32(x, 18) ^ (x >> 3)
            s1 = _rotr32(y, 17) ^ _rotr32(y, 19) ^ (y >> 10)
            w.append((w[i - 16] + s0 + w[i - 7] + s1) & _M32)
        a, b, c, d, e, f, g, h = self._h
        for i in range(64):
            bsig1 = _rotr32(e, 6) ^ _rotr32(e, 11) ^ _rotr32(e, 25)
            ch = (e & f) ^ (~e & _M32 & g)
            t1 = (h + bsig1 + ch + _K256[i] + w[i]) & _M32
            bsig0 = _rotr32(a, 2) ^ _rotr32(a, 13) ^ _rotr32(a, 22)
            maj = (a & b) ^ (a & c) ^ (b & c)
            t2 = (bsig0 + maj) & _M32
            h, g, f, e, d, c, b, a = g, f, e, (d + t1) & _M32, c, b, a, (t1 + t2) & _M32
        self._h = [(x + y) & _M32 for x, y in zip(self._h, (a, b, c, d, e, f, g, h), strict=True)]

    def _squeeze(self):
        _pad(self._buf, 64, self._len, 8, "big")
        self._finish()
        out = b"".join(x.to_bytes(4, "big") for x in self._h)
        return out[: self.digest_size]


class Sha224(_Sha2_32):
    digest_size = 28
    _init = _H224


class Sha256(_Sha2_32):
    digest_size = 32
    _init = _H256


# ---------------------------------------------------------------------------
# SHA-384 / SHA-512 (FIPS 180-4)
# ---------------------------------------------------------------------------

# fmt: off
_K512 = (
    0x428a2f98d728ae22, 0x7137449123ef65cd,
    0xb5c0fbcfec4d3b2f, 0xe9b5dba58189dbbc,
    0x3956c25bf348b538, 0x59f111f1b605d019,
    0x923f82a4af194f9b, 0xab1c5ed5da6d8118,
    0xd807aa98a3030242, 0x12835b0145706fbe,
    0x243185be4ee4b28c, 0x550c7dc3d5ffb4e2,
    0x72be5d74f27b896f, 0x80deb1fe3b1696b1,
    0x9bdc06a725c71235, 0xc19bf174cf692694,
    0xe49b69c19ef14ad2, 0xefbe4786384f25e3,
    0xfc19dc68b8cd5b5, 0x240ca1cc77ac9c65,
    0x2de92c6f592b0275, 0x4a7484aa6ea6e483,
    0x5cb0a9dcbd41fbd4, 0x76f988da831153b5,
    0x983e5152ee66dfab, 0xa831c66d2db43210,
    0xb00327c898fb213f, 0xbf597fc7beef0ee4,
    0xc6e00bf33da88fc2, 0xd5a79147930aa725,
    0x6ca6351e003826f, 0x142929670a0e6e70,
    0x27b70a8546d22ffc, 0x2e1b21385c26c926,
    0x4d2c6dfc5ac42aed, 0x53380d139d95b3df,
    0x650a73548baf63de, 0x766a0abb3c77b2a8,
    0x81c2c92e47edaee6, 0x92722c851482353b,
    0xa2bfe8a14cf10364, 0xa81a664bbc423001,
    0xc24b8b70d0f89791, 0xc76c51a30654be30,
    0xd192e819d6ef5218, 0xd69906245565a910,
    0xf40e35855771202a, 0x106aa07032bbd1b8,
    0x19a4c116b8d2d0c8, 0x1e376c085141ab53,
    0x2748774cdf8eeb99, 0x34b0bcb5e19b48a8,
    0x391c0cb3c5c95a63, 0x4ed8aa4ae3418acb,
    0x5b9cca4f7763e373, 0x682e6ff3d6b2b8a3,
    0x748f82ee5defb2fc, 0x78a5636f43172f60,
    0x84c87814a1f0ab72, 0x8cc702081a6439ec,
    0x90befffa23631e28, 0xa4506cebde82bde9,
    0xbef9a3f7b2c67915, 0xc67178f2e372532b,
    0xca273eceea26619c, 0xd186b8c721c0c207,
    0xeada7dd6cde0eb1e, 0xf57d4f7fee6ed178,
    0x6f067aa72176fba, 0xa637dc5a2c898a6,
    0x113f9804bef90dae, 0x1b710b35131c471b,
    0x28db77f523047d84, 0x32caab7b40c72493,
    0x3c9ebe0a15c9bebc, 0x431d67c49c100d4c,
    0x4cc5d4becb3e42b6, 0x597f299cfc657e2a,
    0x5fcb6fab3ad6faec, 0x6c44198c4a475817,
)
# fmt: on

# fmt: off
_H512 = (
    0x6a09e667f3bcc908, 0xbb67ae8584caa73b,
    0x3c6ef372fe94f82b, 0xa54ff53a5f1d36f1,
    0x510e527fade682d1, 0x9b05688c2b3e6c1f,
    0x1f83d9abfb41bd6b, 0x5be0cd19137e2179,
)
# fmt: on

# fmt: off
_H384 = (
    0xcbbb9d5dc1059ed8, 0x629a292a367cd507,
    0x9159015a3070dd17, 0x152fecd8f70e5939,
    0x67332667ffc00b31, 0x8eb44a8768581511,
    0xdb0c2e0d64f98fa7, 0x47b5481dbefa4fa4,
)
# fmt: on


class _Sha2_64(_Streaming):  # noqa: N801
    block_size = 128
    _init = _H512

    def __init__(self):
        super().__init__()
        self._h = list(self._init)

    def _compress(self, block, last=False):
        w = [int.from_bytes(block[i : i + 8], "big") for i in range(0, 128, 8)]
        for i in range(16, 80):
            x = w[i - 15]
            y = w[i - 2]
            s0 = _rotr64(x, 1) ^ _rotr64(x, 8) ^ (x >> 7)
            s1 = _rotr64(y, 19) ^ _rotr64(y, 61) ^ (y >> 6)
            w.append((w[i - 16] + s0 + w[i - 7] + s1) & _M64)
        a, b, c, d, e, f, g, h = self._h
        for i in range(80):
            bsig1 = _rotr64(e, 14) ^ _rotr64(e, 18) ^ _rotr64(e, 41)
            ch = (e & f) ^ (~e & _M64 & g)
            t1 = (h + bsig1 + ch + _K512[i] + w[i]) & _M64
            bsig0 = _rotr64(a, 28) ^ _rotr64(a, 34) ^ _rotr64(a, 39)
            maj = (a & b) ^ (a & c) ^ (b & c)
            t2 = (bsig0 + maj) & _M64
            h, g, f, e, d, c, b, a = g, f, e, (d + t1) & _M64, c, b, a, (t1 + t2) & _M64
        self._h = [(x + y) & _M64 for x, y in zip(self._h, (a, b, c, d, e, f, g, h), strict=True)]

    def _squeeze(self):
        _pad(self._buf, 128, self._len, 16, "big")
        self._finish()
        out = b"".join(x.to_bytes(8, "big") for x in self._h)
        return out[: self.digest_size]


class Sha384(_Sha2_64):
    digest_size = 48
    _init = _H384


class Sha512(_Sha2_64):
    digest_size = 64
    _init = _H512


# ---------------------------------------------------------------------------
# SHA-3 and SHAKE (Keccak-f[1600], FIPS 202)
# ---------------------------------------------------------------------------

# fmt: off
_KECCAK_RC = (
    0x1, 0x8082, 0x800000000000808a, 0x8000000080008000,
    0x808b, 0x80000001, 0x8000000080008081, 0x8000000000008009,
    0x8a, 0x88, 0x80008009, 0x8000000a,
    0x8000808b, 0x800000000000008b, 0x8000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x800a, 0x800000008000000a,
    0x8000000080008081, 0x8000000000008080, 0x80000001, 0x8000000080008008,
)
# fmt: on

# rho rotation offsets, indexed lane = x + 5 * y
# fmt: off
_KECCAK_RHO = (
    0x0, 0x1, 0x3e, 0x1c, 0x1b,
    0x24, 0x2c, 0x6, 0x37, 0x14,
    0x3, 0xa, 0x2b, 0x19, 0x27,
    0x29, 0x2d, 0xf, 0x15, 0x8,
    0x12, 0x2, 0x3d, 0x38, 0xe,
)
# fmt: on


def _keccak_f(a):
    for rc in _KECCAK_RC:
        c0 = a[0] ^ a[5] ^ a[10] ^ a[15] ^ a[20]
        c1 = a[1] ^ a[6] ^ a[11] ^ a[16] ^ a[21]
        c2 = a[2] ^ a[7] ^ a[12] ^ a[17] ^ a[22]
        c3 = a[3] ^ a[8] ^ a[13] ^ a[18] ^ a[23]
        c4 = a[4] ^ a[9] ^ a[14] ^ a[19] ^ a[24]
        d0 = c4 ^ _rotl64(c1, 1)
        d1 = c0 ^ _rotl64(c2, 1)
        d2 = c1 ^ _rotl64(c3, 1)
        d3 = c2 ^ _rotl64(c4, 1)
        d4 = c3 ^ _rotl64(c0, 1)
        for i in range(0, 25, 5):
            a[i] ^= d0
            a[i + 1] ^= d1
            a[i + 2] ^= d2
            a[i + 3] ^= d3
            a[i + 4] ^= d4
        b = [0] * 25
        for x in range(5):
            for y in range(5):
                b[y + 5 * ((2 * x + 3 * y) % 5)] = _rotl64(a[x + 5 * y], _KECCAK_RHO[x + 5 * y])
        for x in range(5):
            for y in range(5):
                i = x + 5 * y
                a[i] = b[i] ^ (~b[(x + 1) % 5 + 5 * y] & _M64) & b[(x + 2) % 5 + 5 * y]
        a[0] ^= rc


class _Keccak(_Streaming):
    _ds = 0x06

    def __init__(self, rate, digest_size):
        super().__init__()
        self.block_size = rate
        self._rate = rate
        self._words = rate // 8
        self.digest_size = digest_size
        self._state = [0] * 25

    def _compress(self, block, last=False):
        st = self._state
        for i in range(self._words):
            st[i] ^= int.from_bytes(block[8 * i : 8 * i + 8], "little")
        _keccak_f(st)

    def _pad_final(self):
        buf = self._buf
        buf.append(self._ds)
        buf += b"\x00" * (self._rate - len(buf))
        buf[-1] |= 0x80
        self._compress(bytes(buf))

    def _squeeze_bytes(self, length):
        st = self._state
        words = self._words
        out = bytearray()
        while len(out) < length:
            for i in range(words):
                out += st[i].to_bytes(8, "little")
            if len(out) >= length:
                break
            _keccak_f(st)
        return bytes(out[:length])

    def _squeeze(self):
        self._pad_final()
        return self._squeeze_bytes(self.digest_size)

    def digest(self):
        return self.copy()._squeeze()


class Sha3_224(_Keccak):  # noqa: N801
    def __init__(self):
        super().__init__(144, 28)


class Sha3_256(_Keccak):  # noqa: N801
    def __init__(self):
        super().__init__(136, 32)


class Sha3_384(_Keccak):  # noqa: N801
    def __init__(self):
        super().__init__(104, 48)


class Sha3_512(_Keccak):  # noqa: N801
    def __init__(self):
        super().__init__(72, 64)


class _Shake(_Keccak):
    _ds = 0x1F

    def digest_xof(self, length):
        if length < 0:
            raise ValueError("length must not be negative")
        clone = self.copy()
        clone._pad_final()
        return clone._squeeze_bytes(length)


class Shake128(_Shake):
    def __init__(self):
        super().__init__(168, 0)


class Shake256(_Shake):
    def __init__(self):
        super().__init__(136, 0)


# ---------------------------------------------------------------------------
# BLAKE2b / BLAKE2s (RFC 7693, full parameter block)
# ---------------------------------------------------------------------------

# fmt: off
_BLAKE2B_IV = (
    0x6a09e667f3bcc908, 0xbb67ae8584caa73b,
    0x3c6ef372fe94f82b, 0xa54ff53a5f1d36f1,
    0x510e527fade682d1, 0x9b05688c2b3e6c1f,
    0x1f83d9abfb41bd6b, 0x5be0cd19137e2179,
)
# fmt: on

# fmt: off
_BLAKE2S_IV = (
    0x6a09e667, 0xbb67ae85,
    0x3c6ef372, 0xa54ff53a,
    0x510e527f, 0x9b05688c,
    0x1f83d9ab, 0x5be0cd19,
)
# fmt: on

# fmt: off
_SIGMA = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15),
    (14, 10, 4, 8, 9, 15, 13, 6, 1, 12, 0, 2, 11, 7, 5, 3),
    (11, 8, 12, 0, 5, 2, 15, 13, 10, 14, 3, 6, 7, 1, 9, 4),
    (7, 9, 3, 1, 13, 12, 11, 14, 2, 6, 5, 10, 4, 0, 15, 8),
    (9, 0, 5, 7, 2, 4, 10, 15, 14, 1, 11, 12, 6, 8, 3, 13),
    (2, 12, 6, 10, 0, 11, 8, 3, 4, 13, 7, 5, 15, 14, 1, 9),
    (12, 5, 1, 15, 14, 13, 4, 10, 0, 7, 6, 3, 9, 2, 8, 11),
    (13, 11, 7, 14, 12, 1, 3, 9, 5, 0, 15, 4, 8, 6, 2, 10),
    (6, 15, 14, 9, 11, 3, 0, 8, 12, 2, 13, 7, 1, 4, 10, 5),
    (10, 2, 8, 4, 7, 6, 1, 5, 15, 11, 9, 14, 3, 12, 13, 0),
)
# fmt: on


def _b2_g(v, a, b, c, d, x, y, rots, rotr, mask):
    """One BLAKE2 mixing step; ``rotr``/``mask`` pick the 32- or 64-bit word size."""
    r1, r2, r3, r4 = rots
    v[a] = (v[a] + v[b] + x) & mask
    v[d] = rotr(v[d] ^ v[a], r1)
    v[c] = (v[c] + v[d]) & mask
    v[b] = rotr(v[b] ^ v[c], r2)
    v[a] = (v[a] + v[b] + y) & mask
    v[d] = rotr(v[d] ^ v[a], r3)
    v[c] = (v[c] + v[d]) & mask
    v[b] = rotr(v[b] ^ v[c], r4)


def _b2_round(v, m, s, rots, rotr, mask):
    _b2_g(v, 0, 4, 8, 12, m[s[0]], m[s[1]], rots, rotr, mask)
    _b2_g(v, 1, 5, 9, 13, m[s[2]], m[s[3]], rots, rotr, mask)
    _b2_g(v, 2, 6, 10, 14, m[s[4]], m[s[5]], rots, rotr, mask)
    _b2_g(v, 3, 7, 11, 15, m[s[6]], m[s[7]], rots, rotr, mask)
    _b2_g(v, 0, 5, 10, 15, m[s[8]], m[s[9]], rots, rotr, mask)
    _b2_g(v, 1, 6, 11, 12, m[s[10]], m[s[11]], rots, rotr, mask)
    _b2_g(v, 2, 7, 8, 13, m[s[12]], m[s[13]], rots, rotr, mask)
    _b2_g(v, 3, 4, 9, 14, m[s[14]], m[s[15]], rots, rotr, mask)


def _int_param(name, value, low, high):
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return value


def _wide_param(name, value, limit):
    if value > limit:
        raise OverflowError(f"{name} is too large")
    return value


def _bytes_param(name, value, limit):
    value = _as_bytes(value)
    if len(value) > limit:
        raise ValueError(f"{name} must be at most {limit} bytes long")
    return value


class _Blake2(_Streaming):
    _iv = _BLAKE2B_IV
    _rounds = 12
    _rots = (32, 24, 16, 63)
    _word = 8
    _mask = _M64
    _max_digest = 64
    _max_key = 64
    _max_salt = 16
    _max_person = 16
    _max_node_offset = _M64
    _max_inner = 64
    _param_len = 64

    def __init__(
        self,
        digest_size=None,
        key=b"",
        salt=b"",
        person=b"",
        fanout=1,
        depth=1,
        leaf_size=0,
        node_offset=0,
        node_depth=0,
        inner_size=0,
        last_node=False,
    ):
        super().__init__()
        block = self._word
        if digest_size is None:
            digest_size = self._max_digest
        self.digest_size = _int_param("digest_size", digest_size, 1, self._max_digest)
        key = _bytes_param("key", key, self._max_key)
        salt = _bytes_param("salt", salt, self._max_salt)
        person = _bytes_param("person", person, self._max_person)
        _int_param("fanout", fanout, 0, 255)
        _int_param("depth", depth, 1, 255)
        _wide_param("leaf_size", leaf_size, 0xFFFFFFFF)
        _wide_param("node_offset", node_offset, self._max_node_offset)
        _int_param("node_depth", node_depth, 0, 255)
        _int_param("inner_size", inner_size, 0, self._max_inner)
        self.block_size = block * 16

        # Parameter block, little-endian, XORed into the IV.
        head = bytearray(self._param_len)
        head[0] = self.digest_size
        head[1] = len(key)
        head[2] = fanout
        head[3] = depth
        head[4:8] = leaf_size.to_bytes(4, "little")
        if block == 8:
            head[8:16] = node_offset.to_bytes(8, "little")
            head[16] = node_depth
            head[17] = inner_size
            head[32:48] = salt.ljust(16, b"\x00")
            head[48:64] = person.ljust(16, b"\x00")
        else:
            head[8:14] = node_offset.to_bytes(6, "little")
            head[14] = node_depth
            head[15] = inner_size
            head[16:24] = salt.ljust(8, b"\x00")
            head[24:32] = person.ljust(8, b"\x00")
        self._h = [
            iv ^ int.from_bytes(head[block * i : block * i + block], "little")
            for i, iv in enumerate(self._iv)
        ]
        self._last_node = bool(last_node)
        self._t = 0
        if key:
            self._buf = bytearray(key) + b"\x00" * (self.block_size - len(key))
            self._len = self.block_size

    def update(self, data):
        # Mirrors blake2b_update(): a full block is only compressed once more
        # data follows it, so the final block always stays in the buffer.
        data = _as_bytes(data)
        if not data:
            return
        self._len += len(data)
        buf = self._buf
        step = self.block_size
        fill = step - len(buf)
        if len(data) > fill:
            buf += data[:fill]
            data = data[fill:]
            self._emit(bytes(buf))
            del buf[:]
            while len(data) > step:
                self._emit(data[:step])
                data = data[step:]
        buf += data

    def _emit(self, block):
        self._t += len(block)
        self._compress(block, False)

    def _compress(self, block, last=False):
        word = self._word
        mask = self._mask
        m = [int.from_bytes(block[word * i : word * i + word], "little") for i in range(16)]
        h = self._h
        v = h + list(self._iv)
        v[12] ^= self._t & mask
        v[13] ^= (self._t >> (word * 8)) & mask
        if last:
            v[14] ^= mask
            if self._last_node:
                v[15] ^= mask
        rots = self._rots
        rotr = _rotr64 if word == 8 else _rotr32
        for r in range(self._rounds):
            _b2_round(v, m, _SIGMA[r % 10], rots, rotr, mask)
        self._h = [h[i] ^ v[i] ^ v[i + 8] for i in range(8)]

    def _squeeze(self):
        buf = self._buf
        buf += b"\x00" * (self.block_size - len(buf))
        self._t = self._len
        self._compress(bytes(buf), True)
        word = self._word
        out = b"".join(x.to_bytes(word, "little") for x in self._h)
        return out[: self.digest_size]


class Blake2b(_Blake2):
    _iv = _BLAKE2B_IV
    _rounds = 12
    _rots = (32, 24, 16, 63)
    _word = 8
    _mask = _M64
    _max_digest = 64
    _max_key = 64
    _max_salt = 16
    _max_person = 16
    _max_node_offset = _M64
    _max_inner = 64
    _param_len = 64


class Blake2s(_Blake2):
    _iv = _BLAKE2S_IV
    _rounds = 10
    _rots = (16, 12, 8, 7)
    _word = 4
    _mask = _M32
    _max_digest = 32
    _max_key = 32
    _max_salt = 8
    _max_person = 8
    _max_node_offset = 0xFFFFFFFFFFFF
    _max_inner = 32
    _param_len = 32


# ---------------------------------------------------------------------------
# PBKDF2 (RFC 2898) built generically on any core above
# ---------------------------------------------------------------------------


def pbkdf2(algorithm_factory, password, salt, iterations, dklen):
    """PBKDF2-HMAC using ``algorithm_factory()`` as the digest core."""
    probe = algorithm_factory()
    block_size = probe.block_size
    digest_size = probe.digest_size
    if iterations < 1:
        raise ValueError("iteration count must be at least 1")
    if dklen < 1:
        raise ValueError("dklen must be positive")
    password = _as_bytes(password)
    salt = _as_bytes(salt)
    if len(password) > block_size:
        shrunk = algorithm_factory()
        shrunk.update(password)
        password = shrunk.digest()
    password = password + b"\x00" * (block_size - len(password))
    ipad = bytes(b ^ 0x36 for b in password)
    opad = bytes(b ^ 0x5C for b in password)
    inner_base = algorithm_factory()
    inner_base.update(ipad)
    outer_base = algorithm_factory()
    outer_base.update(opad)

    def hmac(msg):
        inner = inner_base.copy()
        inner.update(msg)
        outer = outer_base.copy()
        outer.update(inner.digest())
        return outer.digest()

    out = bytearray()
    index = 1
    while len(out) < dklen:
        u = hmac(salt + index.to_bytes(4, "big"))
        acc = int.from_bytes(u, "big")
        for _ in range(iterations - 1):
            u = hmac(u)
            acc ^= int.from_bytes(u, "big")
        out += acc.to_bytes(digest_size, "big")
        index += 1
    return bytes(out[:dklen])
