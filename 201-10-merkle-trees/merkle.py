#!/usr/bin/env python3
"""Checksums and Merkle trees, for the lab in Storage Algorithms 201, episode 10.

    python3 merkle.py --detect    what a byte sum, a CRC and a short CRC each miss
    python3 merkle.py --forge     change a message and keep its CRC-32
    python3 merkle.py --place     four disk faults against three places to keep a checksum
    python3 merkle.py --find      flip one bit in a file, then find the damaged block
    python3 merkle.py --replicas  a million keys on two machines, and what a repair sends
    python3 merkle.py --early     damage that happens before the checksum is taken
    python3 merkle.py             all six

Left out, to keep it short: keeping the tree up to date as data changes (ZFS does it on
every write), threads, and a real network. The byte counts are sums, not packets.

Copyright 2026 Jawbreaker Labs, LLC. MIT License.
"""
import argparse
import hashlib
import os
import random
import tempfile
import time
import zlib

BLOCK = 4096
LEAF_BITS = 15                     # the small tree in --replicas has 2 ** LEAF_BITS leaves


# ---------------------------------------------------------------- the tree
def leaf(data):
    return hashlib.sha256(b"\x00" + data).digest()


def parent(left, right):
    return hashlib.sha256(b"\x01" + left + right).digest()


def build(leaves):
    """Return every level of the tree: the leaves first, the root last."""
    levels = [leaves]
    while len(levels[-1]) > 1:
        row = levels[-1]
        up = [parent(row[i], row[i + 1]) for i in range(0, len(row) - 1, 2)]
        if len(row) % 2:                       # a node with no partner moves up unchanged
            up.append(row[-1])
        levels.append(up)
    return levels


def diff(a, b):
    """Return (leaves that differ, hashes sent). Only walks down where the hashes disagree."""
    top, sent = len(a) - 1, 1
    bad = [0] if a[top][0] != b[top][0] else []
    for level in range(top - 1, -1, -1):
        below = []
        for i in bad:
            for child in (2 * i, 2 * i + 1):
                if child < len(a[level]):
                    sent += 1
                    if a[level][child] != b[level][child]:
                        below.append(child)
        bad = below
    return bad, sent


# ---------------------------------------------------------------- what a checksum catches
def crc32(data):
    """The same answer as zlib.crc32, one bit at a time, to show how it works."""
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            odd = crc & 1
            crc >>= 1
            if odd:
                crc ^= 0xEDB88320
    return crc ^ 0xFFFFFFFF


def flip(data, bits):
    out = bytearray(data)
    for b in bits:
        out[b // 8] ^= 1 << (b % 8)
    return bytes(out)


def detect(trials=200_000):
    rng = random.Random(10)
    data = rng.randbytes(BLOCK)
    total, crc = sum(data), zlib.crc32(data)
    assert crc32(data) == crc                  # our eight-shift loop agrees with the library

    def swapped():
        i, j = rng.sample(range(BLOCK), 2)
        out = bytearray(data)
        out[i], out[j] = out[j], out[i]
        return bytes(out)

    def burst():
        start, body = rng.randrange(BLOCK * 8 - 32), rng.getrandbits(30)
        bits = [0, 31] + [k + 1 for k in range(30) if body >> k & 1]
        return flip(data, [start + k for k in bits])

    print(f"One {BLOCK} byte block, damaged {trials:,} times in each way")
    print(f"{'damage':24}{'really changed':>16}{'sum missed':>12}{'CRC-32 missed':>15}")
    kinds = (("one bit flipped", lambda: flip(data, [rng.randrange(BLOCK * 8)])),
             ("three bits flipped", lambda: flip(data, rng.sample(range(BLOCK * 8), 3))),
             ("a burst of 32 bits", burst),
             ("two bytes swapped", swapped))
    for name, damage in kinds:
        changed = sums = crcs = 0
        for _ in range(trials):
            bad = damage()
            if bad == data:                    # swapping two equal bytes is not damage
                continue
            changed += 1
            sums += sum(bad) == total
            crcs += zlib.crc32(bad) == crc
        print(f"{name:24}{changed:>16,}{sums:>12,}{crcs:>15,}")

    n, short = 1_000_000, 0
    want = zlib.crc32(data[:64]) & 0xFFFF
    for _ in range(n):
        short += zlib.crc32(rng.randbytes(64)) & 0xFFFF == want
    print(f"\nRandom garbage, checked with only 16 bits of the CRC: "
          f"{short} of {n:,} passed, about 1 in {n // max(short, 1):,}")

    big = rng.randbytes(64 << 20)
    for name, fn in (("CRC-32", zlib.crc32), ("SHA-256", lambda d: hashlib.sha256(d).digest())):
        t = time.perf_counter()
        fn(big)
        print(f"{name:8} {len(big) / (time.perf_counter() - t) / 1e9:5.2f} GB/s on this machine")


# ---------------------------------------------------------------- a CRC is not a lock
def forge_tail(data, want):
    """Four bytes that make zlib.crc32(data + tail) equal want."""
    table = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = c >> 1 ^ (0xEDB88320 if c & 1 else 0)
        table.append(c)
    back = {t >> 24: i for i, t in enumerate(table)}
    state = want ^ 0xFFFFFFFF                  # run the CRC backwards for four bytes
    for _ in range(4):
        i = back[state >> 24]
        state = (state ^ table[i]) << 8 & 0xFFFFFFFF | i
    now = zlib.crc32(data) ^ 0xFFFFFFFF
    return (state ^ now).to_bytes(4, "little")


def forge():
    real, fake = b"pay Ann 100", b"pay Bob 900"
    fake += forge_tail(fake, zlib.crc32(real))
    for name, m in (("real", real), ("fake", fake)):
        print(f"{name}  {str(m):34} CRC-32 {zlib.crc32(m):08x}  SHA-256 {hashlib.sha256(m).hexdigest()[:8]}...")


# ---------------------------------------------------------------- where the checksum lives
def place():
    """Each block on the disk is (block number, data, checksum of the data)."""
    crc = zlib.crc32

    def disk():
        return {n: (n, b"old %d" % n, crc(b"old %d" % n)) for n in range(8)}

    def write(d, n, data):
        d[n] = (n, data, crc(data))

    new = b"new 3"
    cases = []
    d = disk(); write(d, 3, new); n, x, c = d[3]; d[3] = (n, flip(x, [9]), c)
    cases.append(("a bit flips", d, 3, new))
    d = disk(); write(d, 3, new); n, x, c = d[3]; d[3] = (n, x[:2] + b"old 3"[2:], c)
    cases.append(("half the write lands", d, 3, new))
    d = disk(); d[5] = (3, new, crc(new))
    cases.append(("another block lands on top", d, 5, b"old 5"))
    d = disk()
    cases.append(("the write never lands", d, 3, new))

    print(f"{'fault':30}{'beside it':>12}{'plus number':>13}{'in parent':>11}")
    for name, d, at, should_be in cases:
        number, data, stored = d[at]
        assert data != should_be
        beside = crc(data) != stored
        numbered = beside or number != at
        above = crc(data) != crc(should_be)    # the parent recorded this when it was written
        print(f"{name:30}" + "".join(f"{'caught' if ok else 'MISSED':>{w}}"
                                     for ok, w in ((beside, 12), (numbered, 13), (above, 11))))


# ---------------------------------------------------------------- find one bad block
def file_leaves(path):
    with open(path, "rb") as f:
        return [leaf(b) for b in iter(lambda: f.read(BLOCK), b"")]


def find(size=64 << 20):
    rng = random.Random(3)
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "data.bin")
        with open(path, "wb") as f:
            f.write(rng.randbytes(size))
        good = build(file_leaves(path))
        at = rng.randrange(size * 8)
        with open(path, "r+b") as f:           # flip one bit on disk
            f.seek(at // 8)
            byte = f.read(1)[0]
            f.seek(at // 8)
            f.write(bytes([byte ^ 1 << at % 8]))
        now = build(file_leaves(path))
        bad, compared = diff(good, now)
    print(f"{size >> 20} MB file, {len(good[0]):,} blocks of {BLOCK} bytes, {len(good) - 1} levels below the root")
    print(f"flipped bit {at:,}, which is in block {at // 8 // BLOCK:,}")
    print(f"the tree says block {', '.join(f'{b:,}' for b in bad)}, after comparing {compared} pairs of hashes")


# ---------------------------------------------------------------- two replicas
def replicas(n=1_000_000):
    rng = random.Random(7)
    here = {b"user:%07d" % i: b"v1" for i in range(n)}
    keys = sorted(here)
    hashes = [leaf(k + here[k]) for k in keys]
    a = build(hashes)
    gone = rng.randrange(n)
    other = list(hashes)
    other[gone] = leaf(keys[gone] + b"v0")
    bad, sent = diff(a, build(other))
    assert bad == [gone]
    print(f"{n:,} keys on each side, one is stale")
    print(f"send every hash:  {n:,} hashes, {n * 32 / 1e6:.0f} MB")
    print(f"walk the tree:    {sent} hashes, {sent * 32:,} bytes, {len(a) - 1} levels below the root")

    # Smaller trees: each leaf covers a range of hashed keys, as in Cassandra.
    token = [int.from_bytes(hashlib.sha256(k).digest()[:8], "big") for k in keys]
    print(f"\nA tree with 2^{LEAF_BITS} leaves, so about {n / 2 ** LEAF_BITS:.0f} keys share a leaf")
    print(f"{'stale keys':>12}{'keys sent':>12}{'share of all':>14}")
    spot = [t >> 64 - LEAF_BITS for t in token]
    size = [0] * 2 ** LEAF_BITS
    for s in spot:
        size[s] += 1
    for stale in (1, 100, 1_000, 10_000, 100_000):
        hit = {spot[i] for i in rng.sample(range(n), stale)}
        moved = sum(size[s] for s in hit)
        print(f"{stale:>12,}{moved:>12,}{moved / n:>13.1%}")


# ---------------------------------------------------------------- too late
def early():
    typed = b"balance=1000"
    in_memory = flip(typed, [8 * 8])           # memory goes wrong before the checksum is taken
    stored = (in_memory, hashlib.sha256(in_memory).hexdigest())
    ok = hashlib.sha256(stored[0]).hexdigest() == stored[1]
    print(f"the app sent {typed.decode()}, the disk holds {stored[0].decode()}, SHA-256 check: {'pass' if ok else 'fail'}")
    ok = hashlib.sha256(stored[0]).hexdigest() == hashlib.sha256(typed).hexdigest()
    print(f"with a checksum taken by the app first, the check: {'pass' if ok else 'fail'}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    steps = dict(detect=detect, forge=forge, place=place, find=find, replicas=replicas, early=early)
    for name in steps:
        p.add_argument("--" + name, action="store_true")
    args = p.parse_args()
    chosen = [s for s in steps if getattr(args, s)] or list(steps)
    for k, name in enumerate(chosen):
        print(("\n" if k else "") + f"== {name}")
        steps[name]()
