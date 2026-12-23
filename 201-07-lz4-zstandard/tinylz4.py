#!/usr/bin/env python3
"""A small LZ4 compressor and decompressor, for the lab in Storage Algorithms 201, episode 7.

    python3 tinylz4.py --example   compress four short lines, and print every sequence
    python3 tinylz4.py --compare   our output, real LZ4 and Zstandard, on the same data
    python3 tinylz4.py --literals  what LZ4 leaves behind, and what a Huffman code would save
    python3 tinylz4.py --window    a repeat that sits 100 KB back
    python3 tinylz4.py --small     10,000 small records: one at a time, in blocks, with a dictionary
    python3 tinylz4.py --load      time to load 1 GB at several disk speeds, from published figures
    python3 tinylz4.py             all six
    python3 tinylz4.py FILE        compress your own file and check that it comes back

It writes the real LZ4 block format, so the real library can read what it makes. The search
is the simple one LZ4 uses: a table of 4,096 places, with one position in each.

--compare, --window and --small need the real libraries: pip install lz4 zstandard
Python makes this far slower than real LZ4. Compare the sizes, not the speed.

Copyright 2026 Jawbreaker Labs, LLC. MIT License.
"""
import argparse
import collections
import heapq
import json
import random

MIN_MATCH = 4            # a match shorter than this costs more than it saves
MAX_OFFSET = 65535       # the distance back has to fit in two bytes
LAST_LITERALS = 5        # the format's end rules: the last 5 bytes are always literals,
MATCH_LIMIT = 12         # and the last match starts at least 12 bytes before the end
HASH_BITS = 12           # 4,096 places in the table
SKIP_AFTER = 6           # after 2**6 = 64 misses, start stepping over bytes


def hash4(four):
    """Turn four bytes into a place in the table, the way LZ4 does."""
    return ((int.from_bytes(four, "little") * 2654435761) & 0xFFFFFFFF) >> (32 - HASH_BITS)


def find_sequences(data):
    """Yield (literals, offset, match length). The last one has no match."""
    table = {}
    at = anchor = misses = 0
    while at <= len(data) - MATCH_LIMIT - 1:
        place = hash4(data[at:at + 4])
        seen = table.get(place)              # where did we last see these four bytes?
        table[place] = at                    # remember this position for next time
        if seen is None or at - seen > MAX_OFFSET or data[seen:seen + 4] != data[at:at + 4]:
            misses += 1
            at += 1 + (misses >> SKIP_AFTER)     # no luck for a while? take bigger steps
            continue
        while at > anchor and seen > 0 and data[at - 1] == data[seen - 1]:
            at, seen = at - 1, seen - 1          # the match may start a little earlier
        length = MIN_MATCH
        while at + length < len(data) - LAST_LITERALS and data[seen + length] == data[at + length]:
            length += 1                          # and it may run on for longer
        yield data[anchor:at], at - seen, length
        at += length
        anchor, misses = at, 0
    yield data[anchor:], 0, 0


def extra(n):
    """The part of a length that didn't fit in its half of the token."""
    out = bytearray()
    while n >= 255:
        out.append(255)
        n -= 255
    out.append(n)
    return out


def compress(data):
    out = bytearray()
    for literals, offset, length in find_sequences(data):
        lit, mat = len(literals), length - MIN_MATCH if offset else 0
        out.append(min(lit, 15) << 4 | min(mat, 15))      # the token: two lengths in one byte
        if lit >= 15:
            out += extra(lit - 15)
        out += literals
        if offset:
            out += offset.to_bytes(2, "little")
            if mat >= 15:
                out += extra(mat - 15)
    return bytes(out)


def decompress(block):
    out, at = bytearray(), 0

    def read_length(n):
        nonlocal at
        while n >= 15:                       # 15 means "more to come"
            byte = block[at]
            at += 1
            n += byte
            if byte != 255:
                break
        return n

    while at < len(block):
        token = block[at]
        at += 1
        lit = read_length(token >> 4)
        out += block[at:at + lit]            # copy the literals
        at += lit
        if at >= len(block):
            break                            # the last sequence has no match
        offset = int.from_bytes(block[at:at + 2], "little")
        at += 2
        length = read_length(token & 15) + MIN_MATCH
        if not 0 < offset <= len(out):
            raise ValueError("bad offset: this block is damaged")
        for _ in range(length):              # one byte at a time, because a match
            out.append(out[-offset])         # may read bytes it has only just written
    return bytes(out)


# ---------------------------------------------------------------- the demos
def libraries():
    try:
        import lz4.block
        import zstandard
        return lz4.block, zstandard
    except ImportError:
        print("  needs the real libraries: pip install lz4 zstandard")
        return None, None


CITIES = ["Oslo", "Lima", "Cairo", "Quito", "Accra", "Rome", "Kyiv", "Bonn", "Lagos", "Perth"]
NAMES = ["ada", "bo", "chen", "dina", "emeka", "freya", "goran", "hana", "ines", "jonas", "kofi", "lena"]


def records(n, seed=7):
    """Made-up user records, about 200 bytes each."""
    rng = random.Random(seed)
    for i in range(n):
        name = rng.choice(NAMES) + str(rng.randrange(10000))
        yield json.dumps({
            "id": i, "name": name, "email": name + "@example.com", "city": rng.choice(CITIES),
            "plan": rng.choice(["free", "team", "business"]), "active": rng.random() < .8,
            "session": "%016x" % rng.getrandbits(64), "last_seen": 1766000000 + rng.randrange(10**7),
            "visits": rng.randrange(5000)}).encode() + b"\n"


def example():
    text = b"".join(b"user:%d city=%s\n" % r for r in ((43, b"Oslo"), (44, b"Oslo"), (45, b"Lima"), (46, b"Lima")))
    print("Compress %d bytes:" % len(text))
    print("  " + text.decode().replace("\n", "\n  ").rstrip())
    print("  literals                offset  match")
    for literals, offset, length in find_sequences(text):
        shown = repr(literals.decode())
        print("  %-22s  %6s  %5s" % (shown, offset or "-", length or "-"))
    block = compress(text)
    print("  %d bytes in, %d bytes out. Back again: %s" % (len(text), len(block), decompress(block) == text))
    run = b"-" * 1000
    print("A run of 1,000 dashes: %d bytes" % len(compress(run)))
    for literals, offset, length in find_sequences(run):
        print("  literals %d, offset %d, match %d" % (len(literals), offset, length))
    noise = random.Random(1).randbytes(100_000)
    print("100,000 random bytes: %s bytes. It can't shrink, so it grows a little." % format(len(compress(noise)), ","))


def compare(data=None, name="2,000 user records"):
    data = data or b"".join(records(2000))
    ours = compress(data)
    print("%s, %s bytes" % (name, format(len(data), ",")))
    print("  ours          %10s  %.2fx   back again: %s" % (format(len(ours), ","), len(data) / len(ours), decompress(ours) == data))
    lz4, zstd = libraries()
    if not lz4:
        return
    print("  real LZ4 can read ours: %s" % (lz4.decompress(ours, uncompressed_size=len(data)) == data))
    real = lz4.compress(data, store_size=False)
    print("  we can read real LZ4's: %s" % (decompress(real) == data))
    print("  real LZ4      %10s  %.2fx" % (format(len(real), ","), len(data) / len(real)))
    for level in (1, 3, 19):
        z = zstd.ZstdCompressor(level=level).compress(data)
        print("  Zstandard %-2d  %10s  %.2fx" % (level, format(len(z), ","), len(data) / len(z)))


def huffman_lengths(counts):
    """Bits per symbol in the best prefix code: join the two rarest groups until one is left."""
    heap = [(n, i, [s]) for i, (s, n) in enumerate(sorted(counts.items()))]
    heapq.heapify(heap)
    bits, tie = collections.Counter(), len(heap)
    while len(heap) > 1:
        (a, _, x), (b, _, y) = heapq.heappop(heap), heapq.heappop(heap)
        for symbol in x + y:
            bits[symbol] += 1
        heapq.heappush(heap, (a + b, tie, x + y))
        tie += 1
    return bits


def literals(data=None):
    data = data or b"".join(records(2000))
    left = b"".join(lit for lit, _, _ in find_sequences(data))
    counts = collections.Counter(left)
    bits = huffman_lengths(counts)
    total = sum(bits[s] * n for s, n in counts.items())
    print("LZ4 leaves %s literal bytes, at 8 bits each" % format(len(left), ","))
    print("  a Huffman code needs %.2f bits each: %s bytes" % (total / len(left), format(total // 8, ",")))
    print("  %d different bytes appear. The commonest: %s" % (len(counts), "  ".join(
        "%r %d bits" % (chr(s), bits[s]) for s, _ in counts.most_common(5))))
    rare = counts.most_common()[-1][0]
    print("  the rarest: %r %d bits" % (chr(rare), bits[rare]))


def window():
    chunk = random.Random(3).randbytes(100_000)
    data = chunk + chunk
    print("100,000 random bytes, then the same bytes again: %s bytes" % format(len(data), ","))
    print("  ours       %9s" % format(len(compress(data)), ","))
    lz4, zstd = libraries()
    if lz4:
        print("  real LZ4   %9s   it can only look back 64 KB" % format(len(lz4.compress(data, store_size=False)), ","))
        print("  Zstandard  %9s   it finds the copy" % format(len(zstd.ZstdCompressor(level=3).compress(data)), ","))


def small():
    recs = list(records(10_000))
    raw = sum(map(len, recs))
    print("10,000 records, %s bytes, %d each on average" % (format(raw, ","), raw // len(recs)))
    lz4, zstd = libraries()
    if not lz4:
        return
    plain = zstd.ZstdCompressor(level=3)

    def row(name, a, b):
        print("  %-26s LZ4 %.2fx   Zstandard %.2fx" % (name, raw / a, raw / b))
    row("one record at a time", sum(len(lz4.compress(r, store_size=False)) for r in recs), sum(len(plain.compress(r)) for r in recs))
    for kb in (4, 16, 128):
        blocks, cur = [], b""
        for r in recs:
            if cur and len(cur) + len(r) > kb * 1024:
                blocks.append(cur)
                cur = b""
            cur += r
        blocks.append(cur)
        row("%d KB blocks" % kb, sum(len(lz4.compress(b, store_size=False)) for b in blocks), sum(len(plain.compress(b)) for b in blocks))
    trained = zstd.train_dictionary(16 * 1024, list(records(5_000, seed=99)))      # other records of the same shape
    d = trained.as_bytes()
    with_dict = zstd.ZstdCompressor(level=3, dict_data=trained)
    row("one at a time, dictionary", sum(len(lz4.compress(r, store_size=False, dict=d)) for r in recs), sum(len(with_dict.compress(r)) for r in recs))
    print("  the dictionary is %s bytes, trained on 5,000 other records" % format(len(d), ","))


# Ratio and one-core decompression speed (MB/s), Silesia corpus, Core i7-9700K:
# https://github.com/lz4/lz4 (LZ4 1.11.1 and Zstandard 1.5.7 -1), read in December 2026
PUBLISHED = {"LZ4": (2.113, 5060), "Zstandard": (2.896, 1570)}


def load():
    print("Seconds to load 1 GB: read it all, then decompress on one core")
    print("  disk MB/s   uncompressed    " + "    ".join(PUBLISHED))
    for disk in (100, 290, 500, 1000, 3000, 7000):
        times = [1000 / ratio / disk + 1000 / speed for ratio, speed in PUBLISHED.values()]
        print("  %9d   %12.2f   %s" % (disk, 1000 / disk, "   ".join("%6.2f" % t for t in times)))
    (r1, s1), (r2, s2) = PUBLISHED.values()
    print("  Zstandard and LZ4 tie at %d MB/s" % ((1 / r1 - 1 / r2) / (1 / s2 - 1 / s1)))
    for name, (ratio, speed) in PUBLISHED.items():
        print("  %s stops paying at %s MB/s" % (name, format(round((1 - 1 / ratio) * speed), ",")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="A small LZ4 compressor and decompressor.")
    demos = {"example": example, "compare": compare, "literals": literals, "window": window, "small": small, "load": load}
    for name in demos:
        parser.add_argument("--" + name, action="store_true")
    parser.add_argument("file", nargs="?")
    args = parser.parse_args()
    if args.file:
        with open(args.file, "rb") as f:
            compare(f.read(), args.file)
    else:
        chosen = [n for n in demos if getattr(args, n)] or list(demos)
        for i, name in enumerate(chosen):
            print("\n" * (i > 0) + "== " + name)
            demos[name]()
