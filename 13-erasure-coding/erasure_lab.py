#!/usr/bin/env python3
"""Erasure coding lab for Computer Storage 101, episode 13. Copyright 2026 Jawbreaker Labs, LLC. MIT license.

  python3 erasure_lab.py              the whole tour
  python3 erasure_lab.py --code 6 3   lose every possible set of pieces from a 6 + 3 code
  python3 erasure_lab.py --chance 1   compare designs when each piece has a 1% chance of failing before it is repaired

It works in memory only: it makes a few hundred random bytes, and writes nothing to your drive.
The code is written to be read, not to be fast. Do not use it to protect real data."""
import argparse, os
from itertools import combinations
from math import comb

# ---- arithmetic on bytes -------------------------------------------------------------------------------------------
# Adding two bytes is XOR. Multiplying uses a table, built so that every answer is again one byte, and every byte
# except zero can be divided by. This number system has 256 members and is called GF(256).
EXP, LOG = [0] * 512, [0] * 256
x = 1
for i in range(255):
    EXP[i] = EXP[i + 255] = x; LOG[x] = i
    x <<= 1
    if x & 256: x ^= 0x11D
def mul(a, b): return 0 if a == 0 or b == 0 else EXP[LOG[a] + LOG[b]]
def inv(a): return EXP[255 - LOG[a]]

# ---- the code ------------------------------------------------------------------------------------------------------
def rows(k, m):
    """One row of multipliers per piece. The first k rows copy the data, and the last m rows are the parity equations.
    The parity rows form a Cauchy matrix, which guarantees that any k of the k + m rows can be solved."""
    data = [[int(i == j) for j in range(k)] for i in range(k)]
    return data + [[inv((k + i) ^ j) for j in range(k)] for i in range(m)]

def combine(row, pieces):
    out = bytearray(len(pieces[0]))
    for c, p in zip(row, pieces):
        for i, b in enumerate(p): out[i] ^= mul(c, b)
    return bytes(out)

def encode(data, k, m):
    """Split the data into k pieces and add m parity pieces."""
    size = -(-len(data) // k); data = data.ljust(size * k, b'\0')
    pieces = [data[i * size:(i + 1) * size] for i in range(k)]
    return [combine(r, pieces) for r in rows(k, m)]

def solve(R):
    """Turn k equations around (invert the matrix), so each data piece is written in terms of the pieces we have."""
    k = len(R); A = [list(r) + [int(i == j) for j in range(k)] for i, r in enumerate(R)]
    for c in range(k):
        p = next((r for r in range(c, k) if A[r][c]), None)
        if p is None: return None
        A[c], A[p] = A[p], A[c]; d = inv(A[c][c]); A[c] = [mul(d, v) for v in A[c]]
        for r in range(k):
            if r != c and A[r][c]:
                f = A[r][c]; A[r] = [v ^ mul(f, w) for v, w in zip(A[r], A[c])]
    return [r[k:] for r in A]

def rebuild(left, k, m, length):
    """left is {piece number: bytes}. Returns the data, or None when there are fewer than k pieces."""
    if len(left) < k: return None
    use = sorted(left)[:k]; M = rows(k, m); S = solve([M[i] for i in use])
    return b''.join(combine(r, [left[i] for i in use]) for r in S)[:length]

# ---- the tour ------------------------------------------------------------------------------------------------------
def bits(v): return format(v, '04b')
def xor_demo():
    A, B = 0b1011, 0b0110; P = A ^ B
    print('1. A 2 + 1 code with XOR\n')
    print(f'   A = {bits(A)}   B = {bits(B)}   parity = {bits(P)}')
    print(f'   lose B:  A xor parity = {bits(A ^ P)}   correct: {A ^ P == B}')
    print(f'   lose A:  B xor parity = {bits(B ^ P)}   correct: {B ^ P == A}')
    n = sum(1 for a in range(16) for b in range(16) if a ^ b == P)
    print(f'   lose both: {n} different pairs fit that parity. The data is gone.\n')

def sums_demo():
    A, B = 3, 5; P, Q = A + B, A + 2 * B
    print('2. A 2 + 2 code with ordinary numbers\n')
    print(f'   A = {A}   B = {B}   P = A + B = {P}   Q = A + 2B = {Q}')
    print(f'   lose A and B:  B = Q - P = {Q - P}   A = P - B = {P - (Q - P)}\n')

def every_loss(k, m, size=68):
    data = os.urandom(size); P = encode(data, k, m); n = k + m
    print(f'   {k} + {m}: {n} pieces, {len(P[0])} bytes each')
    for lost in range(1, m + 2):
        ok = tot = 0
        for gone in combinations(range(n), lost):
            tot += 1; ok += rebuild({i: p for i, p in enumerate(P) if i not in gone}, k, m, size) == data
        print(f'   lose {lost}: {tot:6,} ways to do it, {ok:6,} rebuilt')
    print()

DESIGNS = [('3 copies', 1, 2), ('4 + 2', 4, 2), ('10 + 4', 10, 4), ('17 + 3', 17, 3)]
def table(p):
    print(f'   {"design":10s} {"extra space":>12s} {"losses survived":>16s} {"read to rebuild 1":>18s} {"chance of losing data":>23s}')
    for name, k, m in DESIGNS:
        n = k + m; loss = sum(comb(n, j) * p ** j * (1 - p) ** (n - j) for j in range(m + 1, n + 1))
        print(f'   {name:10s} {m / k:12.0%} {m:16d} {f"{k} piece" + ("s" if k > 1 else ""):>18s} {f"1 in {1 / loss:,.0f}":>23s}')
    print(f'\n   The last column assumes that each piece has a {p:.3%} chance of failing before it is repaired,\n   and that pieces fail independently. Real failures often come in groups, so real odds are worse.\n')

if __name__ == '__main__':
    ap = argparse.ArgumentParser(description='Erasure coding lab'); ap.add_argument('--code', nargs=2, type=int, metavar=('K', 'M')); ap.add_argument('--chance', type=float, metavar='PERCENT', default=0.1)
    a = ap.parse_args()
    if not 0 < a.chance < 100: ap.error('--chance must be between 0 and 100')
    if a.code:
        if min(a.code) < 1 or sum(a.code) > 24: ap.error('use at least 1 + 1 and at most 24 pieces')
        every_loss(*a.code)
    else:
        xor_demo(); sums_demo()
        print('3. Lose every possible set of pieces\n'); every_loss(4, 2); every_loss(17, 3)
        print('4. Compare the designs\n'); table(a.chance / 100)
