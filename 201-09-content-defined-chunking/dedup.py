#!/usr/bin/env python3
"""A small deduplicating backup tool, for the lab in Storage Algorithms 201, episode 9.

    python3 dedup.py --example        insert one byte, then count the chunks that change
    python3 dedup.py --backup         back up two versions of a folder, restore, forget, collect garbage
    python3 dedup.py --leak           name a file from nothing but the sizes of its chunks
    python3 dedup.py                  all three
    python3 dedup.py --compare A B    two versions of your own file or folder, at five chunk sizes

A backup cuts each file into chunks, names each chunk by its SHA-256, and stores only
the names it hasn't seen. A snapshot is a list of files, and a file is a list of chunk
names. chunks() picks the cut points from the data itself, with a Gear rolling hash.

Left out, to keep it short: compression, encryption, pack files, file metadata, locks
and threads. Do not keep real backups in this.

Copyright 2026 Jawbreaker Labs, LLC. MIT License.
"""
import argparse
import hashlib
import json
import os
import random
import shutil
import tempfile

M64 = (1 << 64) - 1
WINDOW = 64                        # a 64-bit Gear hash forgets a byte after 64 more


def gear_table(seed=9):
    """One random 64-bit number for each value a byte can have."""
    rng = random.Random(seed)
    return [rng.getrandbits(64) for _ in range(256)]


GEAR = gear_table()


def fixed(data, size=8192):
    """Cut every `size` bytes."""
    for i in range(0, len(data), size):
        yield data[i:i + size]


def chunks(data, bits=13, gear=GEAR, low=None, high=None, normal=0):
    """Cut where the top `bits` bits of the rolling hash are all zero: about every 2**bits bytes.

    No chunk is shorter than `low` or longer than `high`, except the last. With normal=2 the
    test is 4 times harder before the target size and 4 times easier after it (FastCDC's idea).
    """
    size = 1 << bits
    low = size // 4 if low is None else low
    high = size * 8 if high is None else high
    start, n = 0, len(data)
    while start < n:
        end = min(start + high, n)
        middle = min(start + size, end) if normal else end
        cut, h = end, 0
        i = max(start, start + low - WINDOW)       # no cut is allowed before low, so skip ahead
        first = start + low
        for stop, need in ((middle, bits + normal), (end, bits - normal)):
            limit = 1 << (64 - need)               # h < limit: the top `need` bits are zero
            for byte in data[i:stop]:
                h = ((h << 1) + gear[byte]) & M64
                i += 1
                if h < limit and i >= first:
                    cut = i
                    break
            if cut < end:
                break
        yield data[start:cut]
        start = cut


def name(chunk):
    return hashlib.sha256(chunk).hexdigest()


class Repo:
    """A folder of chunks, each stored once, and a list of snapshots that point at them."""

    def __init__(self, folder, cut=chunks):
        self.folder, self.cut = folder, cut
        os.makedirs(os.path.join(folder, "chunks"), exist_ok=True)
        os.makedirs(os.path.join(folder, "snapshots"), exist_ok=True)
        self.index = set(os.listdir(os.path.join(folder, "chunks")))

    def path(self, *parts):
        return os.path.join(self.folder, *parts)

    def put(self, chunk):
        key = name(chunk)
        if key not in self.index:                  # a new chunk: store it, once
            with open(self.path("chunks", key), "wb") as f:
                f.write(chunk)
            self.index.add(key)
            self.new_chunks += 1
            self.new_bytes += len(chunk)
        self.seen += 1
        return key

    def backup(self, folder, snapshot):
        self.new_chunks = self.new_bytes = self.seen = 0
        files = {}
        for path, data in read_tree(folder):
            files[path] = [self.put(c) for c in self.cut(data)]
        with open(self.path("snapshots", snapshot), "w") as f:
            json.dump(files, f)

    def snapshot(self, snapshot):
        with open(self.path("snapshots", snapshot)) as f:
            return json.load(f)

    def read(self, keys):
        out = []
        for key in keys:
            with open(self.path("chunks", key), "rb") as f:
                chunk = f.read()
            if name(chunk) != key:
                raise ValueError("chunk %s is damaged" % key[:12])
            out.append(chunk)
        return b"".join(out)

    def restores(self, snapshot):
        try:
            return all(self.read(keys) is not None for keys in self.snapshot(snapshot).values())
        except (FileNotFoundError, ValueError):
            return False

    def forget(self, snapshot):
        os.remove(self.path("snapshots", snapshot))

    def collect(self):
        """Mark every chunk a snapshot still uses, then sweep the rest."""
        used = set()
        for snapshot in os.listdir(self.path("snapshots")):
            for keys in self.snapshot(snapshot).values():
                used.update(keys)
        dead = self.index - used
        for key in dead:
            os.remove(self.path("chunks", key))
        self.index -= dead
        return len(dead)

    def bytes(self):
        return sum(os.path.getsize(self.path("chunks", k)) for k in self.index)


def read_tree(folder):
    """Every file under a folder, or the file itself, as (path, bytes)."""
    if os.path.isfile(folder):
        with open(folder, "rb") as f:
            yield "", f.read()
        return
    for root, dirs, names in os.walk(folder):
        dirs.sort()
        for n in sorted(names):
            path = os.path.join(root, n)
            if os.path.isfile(path) and not os.path.islink(path):
                with open(path, "rb") as f:
                    yield os.path.relpath(path, folder), f.read()


def example():
    data = random.Random(1).randbytes(8 << 20)
    changed = b"!" + data
    print("  one byte added to the front of an 8 MB file")
    for label, cut in (("fixed 8 KB blocks", fixed), ("content-defined", chunks)):
        old, new = [name(c) for c in cut(data)], [name(c) for c in cut(changed)]
        known = set(old)
        fresh = [c for c in new if c not in known]
        print("    %-18s %5d chunks, then %5d. New chunks to store: %d"
              % (label + ":", len(old), len(new), len(fresh)))


WORDS = "disk page block chunk write read index cache log tree hash byte cut store file key".split()


def practice(folder, rng):
    """200 text files of a few KB to 140 KB."""
    for i in range(200):
        lines = [" ".join(rng.choices(WORDS, k=9)) + " %d" % rng.randrange(10**6)
                 for _ in range(rng.randrange(60, 2500))]
        os.makedirs(os.path.join(folder, "part%d" % (i % 8)), exist_ok=True)
        with open(os.path.join(folder, "part%d" % (i % 8), "file%03d.txt" % i), "w") as f:
            f.write("\n".join(lines) + "\n")


def edit(folder, rng):
    """Add a line somewhere in 20 files, rename one, and copy one."""
    paths = [os.path.join(folder, p) for p, _ in read_tree(folder)]
    for path in rng.sample(paths, 20):
        with open(path) as f:
            lines = f.readlines()
        lines.insert(rng.randrange(len(lines)), "a new line\n")
        with open(path, "w") as f:
            f.writelines(lines)
    os.rename(paths[0], paths[0] + ".renamed")
    shutil.copy(paths[1], paths[1] + ".copy")


def backup():
    for label, cut in (("fixed 8 KB blocks", fixed), ("content-defined", chunks)):
        top = tempfile.mkdtemp(prefix="dedup-")
        try:
            rng, source = random.Random(4), os.path.join(top, "source")
            practice(source, rng)
            repo = Repo(os.path.join(top, "repo"), cut)
            print("  " + label)
            for day in ("monday", "tuesday"):
                if day == "tuesday":
                    edit(source, rng)
                repo.backup(source, day)
                print("    %-8s %6d chunks seen, %5d new, %8.2f MB stored"
                      % (day + ":", repo.seen, repo.new_chunks, repo.new_bytes / 1e6))
            same = all(repo.read(repo.snapshot("tuesday")[p]) == d for p, d in read_tree(source))
            print("    restored tuesday, every byte the same: %s" % same)
            shared = repo.snapshot("tuesday")["part2/file002.txt"][0]
            os.rename(repo.path("chunks", shared), repo.path("lost"))
            broken = [day for day in ("monday", "tuesday") if not repo.restores(day)]
            os.rename(repo.path("lost"), repo.path("chunks", shared))
            print("    lose one chunk: these backups no longer restore: %s" % ", ".join(broken))
            before = repo.bytes()
            repo.forget("monday")
            print("    forget monday: %.2f MB freed" % ((before - repo.bytes()) / 1e6))
            dead = repo.collect()
            print("    collect garbage: %d chunks, %.2f MB freed"
                  % (dead, (before - repo.bytes()) / 1e6))
        finally:
            shutil.rmtree(top)


def leak():
    """The store is encrypted, so only chunk sizes show. Can they name the file?"""
    rng = random.Random(7)
    library = [rng.randbytes(rng.randrange(200_000, 400_000)) for _ in range(300)]
    secret = 137                                   # the file the victim backed up
    for label, table in (("public table", GEAR), ("table from a secret seed", gear_table(2 ** 80 + 5))):
        visible = [len(c) for c in chunks(library[secret], gear=table)]
        hits = [i for i, f in enumerate(library) if [len(c) for c in chunks(f)] == visible]
        print("  %-25s first sizes %s. Files that match: %s"
              % (label + ":", visible[:4], hits or "none"))


def compare(old, new):
    a, b = [d for _, d in read_tree(old)], [d for _, d in read_tree(new)]
    total = sum(map(len, b))
    print("  %.1f MB, then %.1f MB" % (sum(map(len, a)) / 1e6, total / 1e6))

    def report(label, cut):
        known = {name(c) for d in a for c in cut(d)}
        fresh = {name(c): len(c) for d in b for c in cut(d)}
        extra = sum(size for key, size in fresh.items() if key not in known)
        print("    %-18s %8d chunks to index, %8.2f MB new, %5.1f%% saved"
              % (label, len(known | fresh.keys()), extra / 1e6, 100 - 100 * extra / total), flush=True)

    report("whole files", lambda d: [d])
    report("fixed, 8 KB", fixed)
    for bits in (11, 13, 16, 18, 20):
        report("cut near %d KB" % (1 << bits - 10), lambda d: chunks(d, bits))


if __name__ == "__main__":
    demos = {"example": example, "backup": backup, "leak": leak}
    parser = argparse.ArgumentParser(description="A small deduplicating backup tool")
    for demo in demos:
        parser.add_argument("--" + demo, action="store_true")
    parser.add_argument("--compare", nargs=2, metavar=("OLD", "NEW"))
    args = vars(parser.parse_args())
    pair = args.pop("compare")
    if pair:
        print("compare")
        compare(*pair)
    for demo, run in demos.items():
        if args[demo] or not (pair or any(args.values())):
            print(demo)
            run()
