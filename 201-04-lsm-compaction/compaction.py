#!/usr/bin/env python3
"""Three ways to merge an LSM tree, for the lab in Storage Algorithms 201, episode 4.

    python3 compaction.py --costs   the same writes through each strategy: write, read and space costs
    python3 compaction.py --keys    the same number of writes, with random, hot and rising keys
    python3 compaction.py --stall   give merging a fixed share of the disk, and watch level 0
    python3 compaction.py --check   random writes and deletes, compared with a plain dict
    python3 compaction.py           all four

Needs lsm.py, the tree from episode 3, in the same folder. This file adds levels.
A run is a list of files in key order that don't overlap. A level is a list of runs,
newest first. The strategies differ in one thing: how many runs a level may hold.

    leveled   one run per level, each level 10 times the one above (RocksDB's defaults)
    tiered    up to 4 runs per level, then merge them into one (Cassandra's classic default)
    hybrid    tiered, except for the last level, which is kept as one run

Left out: Bloom filters (episode 5), threads and a manifest, so these trees can't be
reopened after a crash. Do not keep real data in this.

Copyright 2026 Jawbreaker Labs, LLC. MIT License.
"""
import argparse
import heapq
import os
import random
import shutil
import tempfile
from concurrent.futures import ProcessPoolExecutor

from lsm import LSM, SSTable, TOMBSTONE, pack

KB = 1024


class Table(SSTable):
    """An SSTable that also knows its size and its last key."""

    def __init__(self, path):
        super().__init__(path)
        self.size = self.offset[-1]
        self.low = self.first[0]
        self.high = max(k for k, _ in self.scan(self.first[-1]))

    def overlaps(self, low, high):
        return self.low <= high and low <= self.high


def size(tables):
    return sum(t.size for t in tables)


class Tree(LSM):
    fanout = 4

    def __init__(self, folder, memtable_bytes=64 * KB, auto=True):
        super().__init__(folder, memtable_bytes)
        self.levels = [[]]                # levels[n] is a list of runs, newest first
        self.auto = auto                  # False: the caller decides when to merge
        self.merged_bytes = self.peak = 0

    # ---- the strategy: which files to merge next, and where they go

    def pick(self, busy=()):
        """Return (level, runs to merge) or None. Tiered: a full level becomes one run below.
        Levels in `busy` already have a merge running."""
        for n, runs in enumerate(self.levels):
            if len(runs) >= self.fanout and n not in busy:
                return n, runs[:]
        return None

    def merge(self, job):
        n, runs = job
        if n + 1 == len(self.levels):
            self.levels.append([])
        out = self._combine(runs, older=self.levels[n + 1:])
        self.levels[n] = [r for r in self.levels[n] if r not in runs]
        self.levels[n + 1].insert(0, out)
        self._delete(runs)

    # ---- shared machinery

    def flush(self):
        if self.mem:
            self.levels[0].insert(0, self._write_run(sorted(self.mem.items())))
            self.mem, self.mem_size = {}, 0
            self.log.truncate(0)
            self.peak = max(self.peak, self.disk())
        while self.auto and (job := self.pick()):
            self.merge(job)

    def _write_run(self, items, limit=None):
        """Write sorted items as one run, cut into files of about `limit` bytes."""
        run, batch, used = [], [], 0
        def cut():
            path = os.path.join(self.folder, "%06d.sst" % self.next_id)
            self.next_id += 1
            self.file_bytes += SSTable.write(path, batch)
            run.append(Table(path))
        for k, v in items:
            batch.append((k, v))
            used += len(pack(k, v))
            if limit and used >= limit:
                cut()
                batch, used = [], 0
        if batch:
            cut()
        return run

    def _combine(self, runs, older=()):
        """Merge runs, newest first, into one. The newest copy of each key wins."""
        before = self.file_bytes
        def tag(run, age):
            return ((k, age, v) for t in run for k, v in t.scan())
        older = [t for level in older for run in level for t in run]
        def newest():
            last = None
            for k, _, v in heapq.merge(*(tag(r, i) for i, r in enumerate(runs)), key=lambda r: r[:2]):
                if k != last:
                    last = k
                    if v is not TOMBSTONE or any(t.overlaps(k, k) for t in older):
                        yield k, v         # a tombstone stays while it may hide something
        out = self._write_run(newest(), self.limit)
        self.merged_bytes += self.file_bytes - before
        self.peak = max(self.peak, self.disk() + size(out))   # old and new, side by side
        return out

    def _delete(self, runs):
        for run in runs:
            for t in run:
                os.remove(t.path)

    def disk(self):
        return sum(size(run) for level in self.levels for run in level)

    def runs(self):
        return sum(1 for level in self.levels for run in level if run)

    def get(self, key):
        self.files_read = 0
        if key in self.mem:
            return self.mem[key]
        for level in self.levels:                 # newest level first
            for run in level:                     # newest run first
                for t in run:
                    if t.overlaps(key, key):      # at most one file per run
                        self.files_read += 1
                        found, value = t.get(key)
                        if found:
                            return value
        return None


class Tiered(Tree):
    pass


class Hybrid(Tree):
    """Tiered above, leveled at the bottom: the last level is always a single run."""

    def merge(self, job):
        n, runs = job
        last = len(self.levels) - 1
        if n == last - 1 or n == last == 0:       # include the run already down there
            if n == last:
                self.levels.append([])
            below = self.levels[n + 1]
            out = self._combine(runs + below)
            self.levels[n] = [r for r in self.levels[n] if r not in runs]
            self.levels[n + 1] = [out]
            self._delete(runs + below)
            if size(out) > self.limit * self.fanout ** (n + 2):
                self.levels[n + 1] = []           # too big for this level: move it down
                self.levels.append([out])
        else:
            super().merge(job)


class Leveled(Tree):
    """One run per level below level 0. Merge one file at a time into the level below."""
    fanout, trigger = 10, 4

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.cursor = {}                          # where each level's last merge stopped

    def target(self, n):
        return self.trigger * self.limit * self.fanout ** (n - 1)

    def pick(self):
        scores = [(len(self.levels[0]) / self.trigger, 0)]
        scores += [(size(run) / self.target(n), n)
                   for n, level in enumerate(self.levels) if n for run in level]
        score, n = max(scores)
        if score < 1 or (n and score == 1):
            return None
        if n == 0:
            chosen = self.levels[0][:]            # level 0 files overlap, so take them all
        else:
            run = self.levels[n][0]               # otherwise one file, taking turns
            chosen = [[next((t for t in run if t.low > self.cursor.get(n, b"")), run[0])]]
        low, high = min(t.low for r in chosen for t in r), max(t.high for r in chosen for t in r)
        below = self.levels[n + 1][0] if n + 1 < len(self.levels) and self.levels[n + 1] else []
        return n, chosen + [[t for t in below if t.overlaps(low, high)]]

    def merge(self, job):
        n, inputs = job
        *chosen, below = inputs
        if n + 1 == len(self.levels):
            self.levels.append([])
        moved = n and not below                   # nothing overlaps: move the file as it is
        out = chosen[0] if moved else self._combine(inputs, older=self.levels[n + 2:])
        gone = {t for run in inputs for t in run}
        if n:
            self.cursor[n] = chosen[0][0].high
        self.levels[n] = [r for r in ([t for t in run if t not in gone] for run in self.levels[n]) if r]
        kept = [t for run in self.levels[n + 1] for t in run if t not in gone]
        self.levels[n + 1] = [sorted(kept + out, key=lambda t: t.low)]
        if not moved:
            self._delete(inputs)


STRATEGIES = {"leveled": Leveled, "tiered": Tiered, "hybrid": Hybrid}


def in_folder(strategy, use, **options):
    """Build a tree in a temporary folder, use it, then clean up."""
    folder = tempfile.mkdtemp(prefix="compaction-")
    try:
        db = strategy(folder, **options)
        result = use(db)
        db.close()
        return result
    finally:
        shutil.rmtree(folder)


def each(work):
    """Run one strategy per process, and return the results in order."""
    with ProcessPoolExecutor() as pool:
        return zip(STRATEGIES, pool.map(work, STRATEGIES))


ROWS, ROW = 100_000, 100
VALUE = b"x" * (ROW - 12)


def key(i):
    return b"row:%08d" % i


def load(db):
    """Every row once, in random order."""
    for i in random.Random(1).sample(range(ROWS), ROWS):
        db.put(key(i), VALUE)
    db.flush()


UPDATES = 400_000


def measure(name):
    def use(db):
        load(db)
        live = ROWS * len(pack(key(0), VALUE))
        rng, probe = random.Random(2), random.Random(3)
        db.peak, hits, misses, space = 0, [], [], []
        for n in range(UPDATES):
            db.put(key(rng.randrange(ROWS)), VALUE)
            if n % 1000 == 0:
                space.append(db.disk() / live)
                k = key(probe.randrange(ROWS))
                db.get(k)
                hits.append(db.files_read)
                db.get(k + b"x")                   # no such key, but it sorts between real ones
                misses.append(db.files_read)
        db.flush()
        def mean(xs):
            return sum(xs) / len(xs)
        return db.file_bytes / db.user_bytes, mean(hits), mean(misses), mean(space), db.peak / live
    return in_folder(STRATEGIES[name], use)


def costs():
    print("  %d rows of %d bytes, then %d random overwrites. Logs not counted." % (ROWS, ROW, UPDATES))
    line = "  %-9s %14s %14s %14s %12s %12s"
    print(line % ("", "times each", "files checked,", "files checked,", "disk used,", "disk used,"))
    print(line % ("", "byte written", "key exists", "key missing", "average", "peak"))
    for name, r in each(measure):
        print("  %-9s %14.1f %14.1f %14.1f %11.2fx %11.2fx" % ((name,) + r))


def pattern(plan):
    """Times each byte is written, for one strategy and one pattern of keys."""
    name, keys = plan
    def use(db):
        rng = random.Random(2)
        if keys != "rising":
            load(db)
        start = db.file_bytes, db.user_bytes
        for n in range(UPDATES // 2):
            if keys == "rising":
                i = n                              # a timestamp or a counter
            elif keys == "hot" and rng.random() < .9:
                i = rng.randrange(ROWS // 1000)    # 9 updates in 10 hit 100 rows
            else:
                i = rng.randrange(ROWS)
            db.put(key(i), VALUE)
        db.flush()
        return (db.file_bytes - start[0]) / (db.user_bytes - start[1])
    return in_folder(STRATEGIES[name], use)


def keys():
    print("  Times each byte is written, over %d writes" % (UPDATES // 2))
    patterns, names = ("random", "hot", "rising"), ("leveled", "tiered")
    plans = [(name, p) for name in names for p in patterns]
    with ProcessPoolExecutor() as pool:
        got = list(pool.map(pattern, plans))
    print("  %-9s %8s %8s %8s" % (("",) + patterns))
    for n, name in enumerate(names):
        print("  %-9s %8.1f %8.1f %8.1f" % ((name,) + tuple(got[n * 3:n * 3 + 3])))


SECONDS, SLOW, STOP = 300, 20, 36                  # RocksDB's default limits on level 0


def race(plan, log=None):
    """One memtable of new data arrives each second. Merging may write `disk` memtables a
    second, shared by up to `workers` merges at once. More than one worker needs Tiered.
    `log`, if given, collects the number of level 0 files at each second."""
    name, disk, workers = plan
    def use(db):
        load(db)
        rng = random.Random(2)
        db.auto, jobs, first, accepted, most = False, {}, {}, 0, 0
        for now in range(SECONDS):
            files = len(db.levels[0])
            most = max(most, files)
            for mark in (SLOW, STOP):
                if files >= mark:
                    first.setdefault(mark, now)
            if log is not None:
                log.append(files)
            if files < SLOW or (files < STOP and now % 2):     # past 20 files, half speed
                accepted += 1
                before = db.next_id
                while db.next_id == before:
                    db.put(key(rng.randrange(ROWS)), VALUE)
            budget = disk * db.limit
            while budget > 0:
                while len(jobs) < workers and (job := db.pick(jobs) if jobs else db.pick()):
                    jobs[job[0]] = [job, sum(size(run) for run in job[1])]
                if not jobs:
                    break                          # nothing to merge: the disk sits idle
                share = min([budget / len(jobs)] + [left for _, left in jobs.values()])
                for n in list(jobs):
                    jobs[n][1] -= share
                    budget -= share
                    if jobs[n][1] <= 0:            # this merge is done
                        db.merge(jobs.pop(n)[0])
        return most, first.get(SLOW), first.get(STOP), accepted
    return in_folder(STRATEGIES[name], use)


PLANS = [("leveled", 12, 1), ("leveled", 4, 1), ("tiered", 8, 1), ("tiered", 8, 2)]


def stall():
    print("  New data: 1 memtable a second, for %d seconds. Limits on level 0: %d slows, %d stops."
          % (SECONDS, SLOW, STOP))
    with ProcessPoolExecutor() as pool:
        for (name, disk, workers), (most, slow, stop, accepted) in zip(PLANS, pool.map(race, PLANS)):
            print("  %-8s disk %2d a second, %d worker%s  most files in level 0: %2d  slowed at: %-6s"
                  " stopped at: %-6s took in %d of %d"
                  % (name, disk, workers, "s," if workers > 1 else ", ", most,
                     *("never" if x is None else "%d s" % x for x in (slow, stop)), accepted, SECONDS))


def compare(name, steps=60_000, count=5_000):
    def use(db):
        rng, truth = random.Random(3), {}
        for n in range(steps):
            k = b"k%05d" % rng.randrange(count)
            if rng.random() < .3:
                db.delete(k)
                truth.pop(k, None)
            else:
                truth[k] = b"v%d" % n
                db.put(k, truth[k])
        return sum(db.get(b"k%05d" % i) != truth.get(b"k%05d" % i) for i in range(count))
    return in_folder(STRATEGIES[name], use, memtable_bytes=8 * KB)


def check():
    for name, wrong in each(compare):
        print("  %-8s 60000 writes and deletes, then 5000 reads. Wrong answers: %d" % (name, wrong))


if __name__ == "__main__":
    demos = {"costs": costs, "keys": keys, "stall": stall, "check": check}
    parser = argparse.ArgumentParser(description="Leveled, tiered and hybrid compaction")
    for name in demos:
        parser.add_argument("--" + name, action="store_true")
    chosen = vars(parser.parse_args())
    for name, demo in demos.items():
        if chosen[name] or not any(chosen.values()):
            print(name)
            demo()
