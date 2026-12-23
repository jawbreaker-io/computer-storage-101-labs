#!/usr/bin/env python3
"""Bloom and Ribbon filters, for the lab in Storage Algorithms 201, episode 5.

    python3 filters.py --formula   measured false positives, against the formula
    python3 filters.py --blocked   what keeping each key in one cache line costs
    python3 filters.py --ribbon    a Ribbon filter against a Bloom filter
    python3 filters.py --files     file reads for a missing key, with and without filters
    python3 filters.py --cache     what happens when the filters outgrow the cache
    python3 filters.py             all five, in about half a minute

A filter answers one question about a file: might this key be in it? "No" is always
right. "Maybe" is wrong now and then, and the reader then opens the file for nothing.

Left out, to keep it short: SIMD, saving a filter to disk, and fractions of a bit per
key in the Ribbon filter. The --cache test is a simulation: it counts bytes, and
reads no real files.

Copyright 2026 Jawbreaker Labs, LLC. MIT License.
"""
import argparse
import hashlib
import math
import random
from collections import OrderedDict

LINE = 512                          # bits in a 64-byte cache line
BAND = 128                          # slots that one key can touch in a Ribbon filter


def hash128(key, seed=0):
    """Two independent 64-bit hashes of a key."""
    d = hashlib.blake2b(key, digest_size=16, salt=seed.to_bytes(8, "little")).digest()
    return int.from_bytes(d[:8], "little"), int.from_bytes(d[8:], "little")


class Bloom:
    def __init__(self, keys, bits_per_key=10, probes=None):
        self.m = max(64, int(len(keys) * bits_per_key))
        self.k = probes or max(1, round(bits_per_key * math.log(2)))
        self.bits = bytearray(self.m // 8 + 1)
        for key in keys:
            self.add(key)

    def spots(self, key):
        h, step = hash128(key)
        for i in range(self.k):                       # k spots from two hashes
            yield (h + i * step) % self.m

    def add(self, key):
        for s in self.spots(key):
            self.bits[s >> 3] |= 1 << (s & 7)

    def maybe(self, key):
        for s in self.spots(key):
            if not self.bits[s >> 3] & 1 << (s & 7):
                return False                          # a zero: certainly not here
        return True

    def full(self):
        return sum(bin(b).count("1") for b in self.bits) / self.m


class BlockedBloom(Bloom):
    """The same filter, but the first hash picks a cache line and every spot is in it."""

    def spots(self, key):
        h, step = hash128(key)
        line = h % (self.m // LINE) * LINE
        for i in range(self.k):
            yield line + (step >> 9 * i & LINE - 1)   # nine fresh bits for each spot


class Ribbon:
    """Every key is an equation: XOR some slots, and get this key's fingerprint."""

    def __init__(self, keys, fingerprint_bits=7, spare=1.05):
        self.b = fingerprint_bits
        self.m = int(len(keys) * spare) + BAND
        for self.seed in range(20):                   # no solution? Try other hashes
            if self._build(keys):
                return
        raise RuntimeError("no solution: allow more spare slots")

    def equation(self, key):
        h1, h2 = hash128(key, self.seed)
        g1, g2 = hash128(key, self.seed + 1000)
        start = h1 % (self.m - BAND + 1)
        picks = (g1 << 64 | g2) | 1                   # which of the 128 slots to XOR
        return start, picks, h2 & (1 << self.b) - 1

    def _build(self, keys):
        rows, want = [0] * self.m, [0] * self.m
        for key in keys:
            at, picks, result = self.equation(key)
            while rows[at]:                           # taken: subtract that equation
                picks ^= rows[at]
                result ^= want[at]
                if not picks:
                    if result:
                        return False                  # 0 = 1, so there is no solution
                    break                             # a repeat of what we know
                skip = (picks & -picks).bit_length() - 1
                at, picks = at + skip, picks >> skip
            if picks:
                rows[at], want[at] = picks, result
        # Solve from the last slot back. Column c holds bit c of every slot.
        self.columns = [0] * self.b
        window = [0] * self.b                         # the next 128 slots, per column
        out = [bytearray(self.m) for _ in range(self.b)]
        mask = (1 << BAND) - 1
        for at in range(self.m - 1, -1, -1):
            for c in range(self.b):
                window[c] = window[c] << 1 & mask
                bit = want[at] >> c & 1 if rows[at] else 0
                if bin(window[c] & rows[at]).count("1") & 1:
                    bit ^= 1
                window[c] |= bit
                out[c][at] = bit
        for c in range(self.b):
            self.columns[c] = int("".join(map(str, reversed(out[c]))), 2).to_bytes(self.m // 8 + 1, "little")
        return True

    def maybe(self, key):
        at, picks, result = self.equation(key)
        for c, column in enumerate(self.columns):
            some = int.from_bytes(column[at >> 3:(at >> 3) + BAND // 8 + 1], "little") >> (at & 7)
            if bin(some & picks).count("1") & 1 != result >> c & 1:
                return False
        return True


def formula(bits_per_key, probes):
    return (1 - math.exp(-probes / bits_per_key)) ** probes


def names(n, tag="user"):
    return [b"%s:%09d" % (tag.encode(), i) for i in range(n)]


def wrong(f, tries=200_000):
    """The share of keys that were never added, but get a "maybe"."""
    return sum(map(f.maybe, names(tries, "ghost"))) / tries


def show_formula():
    keys = names(100_000)
    print("  bits per key  probes  bits set  formula   measured")
    for bits in (5, 10, 15):
        f = Bloom(keys, bits)
        assert all(map(f.maybe, keys))                # never a wrong "no"
        print("  %8d  %8d  %7.1f%%  %6.3f%%  %7.3f%%"
              % (bits, f.k, 100 * f.full(), 100 * formula(bits, f.k), 100 * wrong(f)))
    long = [k * 50 for k in names(20_000)]
    f = Bloom(long, 10)
    ghosts = [k * 50 for k in names(100_000, "ghost")]
    print("  %d-byte keys at 10 bits: %.3f%% measured" % (len(long[0]), 100 * sum(map(f.maybe, ghosts)) / len(ghosts)))


def show_blocked():
    keys = names(200_000)
    for kind, title in ((Bloom, "anywhere in the filter"), (BlockedBloom, "all in one cache line")):
        print("  10 bits, 6 probes, %-24s %.2f%% wrong" % (title + ":", 100 * wrong(kind(keys, 10, 6), 600_000)))


def show_ribbon():
    keys = names(100_000)
    r = Ribbon(keys)
    assert all(map(r.maybe, keys))
    size = r.m * r.b / len(keys)
    rate = wrong(r, 400_000)
    print("  Ribbon: %5.2f bits per key, %.2f%% wrong" % (size, 100 * rate))
    bits = 1 / math.log(2) * math.log2(1 / 2 ** -r.b)  # Bloom bits for the same rate
    b = Bloom(keys, bits)
    print("  Bloom:  %5.2f bits per key, %.2f%% wrong" % (bits, 100 * wrong(b, 400_000)))
    print("  the Ribbon filter is %.0f%% smaller" % (100 * (1 - size / bits)))


def show_files(files=8, per_file=20_000, tries=50_000):
    """One missing key at a time, against every file that could hold it."""
    built = [Bloom(names(per_file, "file%d" % i)) for i in range(files)]
    reads = sum(f.maybe(key) for key in names(tries, "ghost") for f in built)
    print("  no filters: %d reads for a missing key" % files)
    print("  10 bits a key: %.3f reads, or 1 in every %.0f lookups" % (reads / tries, tries / reads))


class Cache:
    """Least recently used, with a limit in bytes. Counts what it has to load."""

    def __init__(self, limit):
        self.limit, self.used, self.items = limit, 0, OrderedDict()
        self.reads = self.loaded = 0

    def get(self, name, size):
        if name in self.items:
            self.items.move_to_end(name)
            return
        self.reads += 1
        self.loaded += size
        self.items[name] = size
        self.used += size
        while self.used > self.limit:
            self.used -= self.items.popitem(last=False)[1]


def lookups(cache_bytes, piece, tries=60_000, levels=(2, 23, 225), filter_bytes=5_000_000):
    """Random missing keys. One file per level could hold the key, so ask its filter.

    250 files with 4 million keys each is a billion keys, and 1.25 GB of filters.
    piece is how much of a filter is loaded at a time. None means no filters."""
    rng = random.Random(1)
    cache = Cache(cache_bytes)
    for n in range(2 * tries):
        if n == tries:                                # the first half warms the cache
            cache.reads = cache.loaded = 0
        for level, files in enumerate(levels):
            file = rng.randrange(files)
            if piece:
                part = rng.randrange(filter_bytes // piece)
                cache.get(("filter", level, file, part), piece)
            if not piece or rng.random() < 0.01:
                cache.get(("data", level, file, rng.randrange(65_536)), 4096)
    return cache.reads / tries, cache.loaded / tries


def show_cache():
    print("  1.25 GB of filters, one missing key at a time       reads      bytes")
    for title, cache, piece in (("cache 1.5 GB, whole 5 MB filters", 1500, 5_000_000),
                                ("cache 1.0 GB, whole 5 MB filters", 1000, 5_000_000),
                                ("cache 1.0 GB, filters in 4 KB pieces", 1000, 4096),
                                ("cache 1.0 GB, no filters at all", 1000, None)):
        # A 4 KB piece needs a long warm-up, so the piece run is scaled down 100 times.
        scale = 100 if piece == 4096 else 1
        reads, size = lookups(cache * 1_000_000 // scale, piece,
                              filter_bytes=5_000_000 // scale if piece else 0)
        print("  %-50s %6.2f %10s" % (title, reads, "{:,.0f}".format(size)))


if __name__ == "__main__":
    demos = {"formula": show_formula, "blocked": show_blocked, "ribbon": show_ribbon,
             "files": show_files, "cache": show_cache}
    parser = argparse.ArgumentParser(description="Bloom and Ribbon filters")
    for name in demos:
        parser.add_argument("--" + name, action="store_true")
    chosen = vars(parser.parse_args())
    for name, demo in demos.items():
        if chosen[name] or not any(chosen.values()):
            print(name)
            demo()
