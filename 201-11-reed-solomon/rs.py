#!/usr/bin/env python3
"""Reed-Solomon erasure coding from scratch, for the lab in Storage Algorithms 201, episode 11.

    python3 rs.py --field     arithmetic on single bytes, where the answer is always one byte
    python3 rs.py --example   four data bytes, two parity bytes: lose two, and solve for them
    python3 rs.py --matrix    count the losses each matrix can't undo, including one that is almost right
    python3 rs.py --speed     one multiply at a time, against a table for the whole piece
    python3 rs.py --repair    Reed-Solomon 12+4 against a local code, 12+2+2, at the same size
    python3 rs.py --update    change one piece, and count the reads and writes
    python3 rs.py --slow      how often a repair has to wait for a slow disk
    python3 rs.py --corrupt   one wrong byte, not a missing one
    python3 rs.py --check powers 6 5     try every loss from a code of your own: powers,
                                          tutorial_1997 or cauchy, then k and m
    python3 rs.py             all of them, in a few seconds

It works in memory and writes nothing to disk. Speeds depend on your machine.

Left out: placing pieces on machines (episode 12), splitting large files into stripes, and
crash safety when several pieces change together. Do not protect real data with this.

Copyright 2026 Jawbreaker Labs, LLC. MIT License.
"""
import argparse
import os
import random
import time
import zlib
from itertools import combinations
from math import comb

# ---- arithmetic on bytes: the field GF(256) -------------------------------------------
# Adding is XOR. Doubling is a shift, and if a bit falls off the top, an XOR with 0x1D (29).
# Doubling from 1 visits every byte except zero, so two small tables turn a multiply into an add.
EXP, LOG = [0] * 512, [0] * 256
_x = 1
for _i in range(255):
    EXP[_i] = EXP[_i + 255] = _x
    LOG[_x] = _i
    _x <<= 1
    if _x > 255:
        _x ^= 0x11D                                # drops the ninth bit and XORs in 0x1D


def mul(a, b):
    if a == 0 or b == 0:
        return 0
    return EXP[LOG[a] + LOG[b]]


def inverse(a):
    """The byte that gives 1 when multiplied by a. Dividing by a is multiplying by this."""
    return EXP[255 - LOG[a]]


# ---- parity rows: the weights that make each parity piece -----------------------------
def powers(k, m):
    """1 1 1 1, then 1 2 4 8, then 1 4 16 64. Safe with up to 3 parity rows, not always beyond."""
    return [[EXP[i * j % 255] for j in range(k)] for i in range(m)]


def tutorial_1997(k, m):
    """Row i holds 1, 2, 3 ... each raised to the power i, as in the 1997 tutorial."""
    rows, row = [], [1] * k
    for _ in range(m):
        rows.append(row)
        row = [mul(v, j + 1) for j, v in enumerate(row)]
    return rows


def cauchy(k, m):
    """1 / (row number XOR column number). Every square cut from this can be inverted."""
    return [[inverse((k + i) ^ j) for j in range(k)] for i in range(m)]


def local_code(k=12):
    """12+2+2: one plain parity for each group of six, and two global rows over everything.
    These global weights are ours, not Azure's."""
    half = k // 2
    groups = [[1] * half + [0] * half, [0] * half + [1] * half]
    w = [EXP[j] if j < half else mul(EXP[j - half], 32) for j in range(k)]
    return groups + [w, [mul(v, v) for v in w]]


def full(parity):
    """The whole matrix: k rows that copy the data, then the parity rows."""
    k = len(parity[0])
    return [[int(i == j) for j in range(k)] for i in range(k)] + parity


# ---- the code itself -------------------------------------------------------------------
def scale(piece, weight):
    """Multiply every byte of a piece by one weight, using a table built once."""
    return piece.translate(bytes(mul(weight, b) for b in range(256)))


def xor(a, b):
    return (int.from_bytes(a, "little") ^ int.from_bytes(b, "little")).to_bytes(len(a), "little")


def combine(weights, pieces):
    out = bytes(len(pieces[0]))
    for w, piece in zip(weights, pieces):
        if w:
            out = xor(out, piece if w == 1 else scale(piece, w))
    return out


def encode(data_pieces, parity):
    return list(data_pieces) + [combine(row, data_pieces) for row in parity]


def invert(matrix):
    """Gauss-Jordan elimination, as in a textbook, with XOR for subtraction."""
    n = len(matrix)
    rows = [list(r) + [int(i == j) for j in range(n)] for i, r in enumerate(matrix)]
    for c in range(n):
        pivot = next((r for r in range(c, n) if rows[r][c]), None)
        if pivot is None:
            return None                            # these equations don't have one answer
        rows[c], rows[pivot] = rows[pivot], rows[c]
        d = inverse(rows[c][c])
        rows[c] = [mul(d, v) for v in rows[c]]
        for r in range(n):
            if r != c and rows[r][c]:
                f = rows[r][c]
                rows[r] = [v ^ mul(f, w) for v, w in zip(rows[r], rows[c])]
    return [r[n:] for r in rows]


def rebuild(pieces, parity):
    """pieces maps piece number to bytes, for the pieces that are left. Returns the data."""
    k = len(parity[0])
    use = sorted(pieces)[:k]                       # any k will do
    matrix = full(parity)
    undo = invert([matrix[i] for i in use])
    return undo and [combine(row, [pieces[i] for i in use]) for row in undo]


def rank(matrix):
    rows, found = [r[:] for r in matrix], 0
    for c in range(len(rows[0])):
        pivot = next((r for r in range(found, len(rows)) if rows[r][c]), None)
        if pivot is None:
            continue
        rows[found], rows[pivot] = rows[pivot], rows[found]
        d = inverse(rows[found][c])
        for r in range(found + 1, len(rows)):
            if rows[r][c]:
                f = mul(rows[r][c], d)
                rows[r] = [v ^ mul(f, w) for v, w in zip(rows[r], rows[found])]
        found += 1
    return found


def unrecoverable(parity, lost):
    """Try every way to lose this many pieces. Return (ways that lose data, all ways)."""
    k, m, bad = len(parity[0]), len(parity), 0
    for gone in combinations(range(k + m), lost):
        data = [c for c in gone if c < k]          # only lost data pieces are unknowns
        left = [parity[i] for i in range(m) if k + i not in gone]
        if data and (not left or rank([[row[c] for c in data] for row in left]) < len(data)):
            bad += 1
    return bad, comb(k + m, lost)


# ---- the demos ------------------------------------------------------------------------
def field():
    print("  200 + 100 = %d with ordinary numbers, and %d here" % (200 + 100, 200 ^ 100))
    print("  128 x 2   = %d with ordinary numbers, and %d here" % (128 * 2, mul(128, 2)))
    print("  3 x 3     = %d" % mul(3, 3))
    print("  1 / 2     = %d, because 2 x %d = %d" % (inverse(2), inverse(2), mul(2, inverse(2))))
    seen = {EXP[i] for i in range(255)}
    print("  doubling from 1 visits %d different bytes before it repeats" % len(seen))
    ok = all(mul(mul(a, b), inverse(b)) == a for a in range(256) for b in range(1, 256))
    print("  every a x b / b gives back a: %s (%d pairs tried)" % (ok, 256 * 255))


def example():
    data, parity = b"DISK", powers(4, 2)
    pieces = encode([bytes([b]) for b in data], parity)
    print("  data    %s = %s" % (data.decode(), " ".join("%d" % b for b in data)))
    print("  P = %d    Q = %d" % (pieces[4][0], pieces[5][0]))
    left = {i: p for i, p in enumerate(pieces) if i not in (1, 3)}
    use = sorted(left)
    print("  lose I and K. The rows that are left, and their inverse:")
    matrix = [full(parity)[i] for i in use]
    for row, back in zip(matrix, invert(matrix)):
        print("    %s      %s" % (" ".join("%3d" % v for v in row), " ".join("%3d" % v for v in back)))
    print("  rebuilt: %s" % b"".join(rebuild(left, parity)).decode())
    size = 1000
    data = [os.urandom(size) for _ in range(4)]
    pieces, ok, ways = encode(data, parity), 0, 0
    for gone in combinations(range(6), 2):
        ways += 1
        ok += rebuild({i: p for i, p in enumerate(pieces) if i not in gone}, parity) == data
    print("  lose any two of six, with random data: %d ways, %d rebuilt exactly" % (ways, ok))


def matrix():
    print("  %-28s %6s %22s" % ("parity rows", "code", "can't be rebuilt"))
    for name, rows, k, m in (("powers of two", powers, 21, 4), ("powers of two", powers, 22, 4),
                             ("Cauchy", cauchy, 22, 4), ("1997 tutorial", tutorial_1997, 12, 4),
                             ("Cauchy", cauchy, 12, 4)):
        bad, ways = unrecoverable(rows(k, m), m)
        print("  %-28s %6s %8s of %8s" % (name, "%d+%d" % (k, m), "{:,}".format(bad), "{:,}".format(ways)))
    miss = (1 - 2 / comb(26, 4)) ** 1000
    print("  a test of 1,000 random losses misses the two bad ones %.0f%% of the time" % (miss * 100))


def speed(size=4 << 20):
    piece, weight = os.urandom(size), 29
    small = piece[:size // 8]
    t = time.perf_counter()
    slow = bytes(mul(weight, b) for b in small)
    slow_rate = len(small) / (time.perf_counter() - t) / 1e6
    best = 0
    for _ in range(7):
        t = time.perf_counter()
        fast = scale(piece, weight)
        best = max(best, size / (time.perf_counter() - t) / 1e6)
    assert fast[:len(small)] == slow
    low = [mul(weight, b) for b in range(16)]
    high = [mul(weight, b << 4) for b in range(16)]
    halves = all(low[b & 15] ^ high[b >> 4] == mul(weight, b) for b in range(256))
    print("  one multiply at a time: %5.0f MB/s" % slow_rate)
    print("  one table per weight:   %5.0f MB/s, %.0f times faster" % (best, best / slow_rate))
    print("  two 16-entry tables give the same answer for every byte: %s" % halves)


def reads_to_repair(parity, lost):
    """The fewest surviving pieces that can rebuild one lost piece, found by trying each parity row."""
    k = len(parity[0])
    if lost >= k:
        return sum(1 for w in parity[lost - k] if w)
    return min(sum(1 for w in row if w) for row in parity if row[lost])   # the others, plus the parity


def repair():
    print("  %-22s %7s %14s %20s" % ("code", "space", "reads, 1 piece", "losses of 4 survived"))
    for name, rows in (("Reed-Solomon 12+4", cauchy(12, 4)), ("local code 12+2+2", local_code())):
        three = unrecoverable(rows, 3)[0]
        assert three == 0
        bad, ways = unrecoverable(rows, 4)
        reads = [reads_to_repair(rows, i) for i in range(16)]
        print("  %-22s %6.2fx %14s %11s of %s" % (name, 16 / 12, reads[0], "{:,}".format(ways - bad), "{:,}".format(ways)))
        print("  %-22s reads for each piece: %s" % ("", " ".join(map(str, reads))))
    print("  both survive every loss of 3. A dead 20 TB drive means %d TB of reads, or %d TB" % (12 * 20, 6 * 20))


def update(k=12, m=4, size=4096):
    parity = cauchy(k, m)
    data = [os.urandom(size) for _ in range(k)]
    pieces = encode(data, parity)
    new = os.urandom(size)
    delta = xor(pieces[5], new)                    # what changed
    patched = pieces[:]
    patched[5] = new
    for i in range(m):
        patched[k + i] = xor(pieces[k + i], scale(delta, parity[i][5]))
    data[5] = new
    print("  patched parity matches a full re-encode: %s" % (patched == encode(data, parity)))
    print("  one %d KB change to %d+%d: %d reads and %d writes. With 3 copies: 0 reads and 3 writes"
          % (size // 1024, k, m, m + 1, m + 1))


def slow(chance=0.01):
    def late(need, ask):
        """The chance that fewer than `need` of the `ask` reads come from disks that are on time."""
        return sum(comb(ask, s) * chance ** s * (1 - chance) ** (ask - s) for s in range(ask - need + 1, ask + 1))
    print("  if %.0f%% of disks are slow at any moment, a repair waits for one:" % (chance * 100))
    for name, need, ask in (("read 1 copy", 1, 1), ("need 6, ask 6", 6, 6), ("need 12, ask 12", 12, 12), ("need 12, ask 13", 12, 13)):
        print("    %-18s %5.1f%% of the time" % (name, late(need, ask) * 100))


def corrupt():
    parity = powers(4, 2)
    data = [b"four", b"good", b"data", b"bits"]
    pieces = encode(data, parity)
    sums = [zlib.crc32(p) for p in pieces]
    left = {i: p for i, p in enumerate(pieces) if i != 1}
    left[2] = bytes([left[2][0] ^ 1]) + left[2][1:]           # one flipped bit, and no error
    print("  lost piece 1, and one bit flipped in piece 2")
    print("  rebuilt without checksums: %s" % b" ".join(rebuild(left, parity)))
    checked = {i: p for i, p in left.items() if zlib.crc32(p) == sums[i]}
    print("  drop pieces that fail their checksum, then rebuild: %s" % b" ".join(rebuild(checked, parity)))


def check(name, k, m):
    rows = {"powers": powers, "tutorial_1997": tutorial_1997, "cauchy": cauchy}[name](k, m)
    for lost in range(1, m + 1):
        bad, ways = unrecoverable(rows, lost)
        print("  lose %d of %d: %s of %s can't be rebuilt" % (lost, k + m, "{:,}".format(bad), "{:,}".format(ways)))


if __name__ == "__main__":
    demos = {f.__name__: f for f in (field, example, matrix, speed, repair, update, slow, corrupt)}
    parser = argparse.ArgumentParser(description="Reed-Solomon erasure coding from scratch")
    for name in demos:
        parser.add_argument("--" + name, action="store_true")
    parser.add_argument("--check", nargs=3, metavar=("NAME", "K", "M"))
    chosen = vars(parser.parse_args())
    own = chosen.pop("check")
    if own:
        name, k, m = own[0], *map(int, own[1:])
        if name not in ("powers", "tutorial_1997", "cauchy") or min(k, m) < 1 or k + m > 26:
            parser.error("use powers, tutorial_1997 or cauchy, with at least 1 + 1 and at most 26 pieces")
        print("check %s %d+%d" % (name, k, m))
        check(name, k, m)
        raise SystemExit
    for name, demo in demos.items():
        if chosen[name] or not any(chosen.values()):
            print(name)
            demo()
