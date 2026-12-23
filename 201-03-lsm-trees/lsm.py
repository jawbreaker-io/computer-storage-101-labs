#!/usr/bin/env python3
"""A small LSM tree, for the lab in Storage Algorithms 201, episode 3.

    python3 lsm.py --example   one key: write, overwrite, delete, and what each read costs
    python3 lsm.py --writes    bytes written to disk, against updating 8 KB pages in place
    python3 lsm.py --queue     a queue-like table, and the tombstones a scan has to cross
    python3 lsm.py --crash     lose power halfway through a log record, then recover
    python3 lsm.py             all four

A write goes to a log and to a table in memory (the memtable). A full memtable is
sorted and written out as a file that never changes. A read looks in the memtable,
then in each file, newest first. compact() merges every file into one.

Left out, to keep it short: levels (episode 4), Bloom filters (episode 5), threads,
and a manifest, the list of live files a real engine keeps so that a crash during a
flush or a merge is safe. Do not keep real data in this.

Copyright 2026 Jawbreaker Labs, LLC. MIT License.
"""
import argparse
import bisect
import heapq
import os
import random
import shutil
import struct
import tempfile
import zlib

BLOCK = 4096                       # start a new block after this many bytes
TOMBSTONE = None                   # what a deleted key maps to
HEAD = struct.Struct("<IIi")       # checksum, key length, value length (-1: tombstone)


def pack(key, value):
    body = key + (b"" if value is TOMBSTONE else value)
    size = -1 if value is TOMBSTONE else len(value)
    crc = zlib.crc32(struct.pack("<Ii", len(key), size) + body)
    return HEAD.pack(crc, len(key), size) + body


def unpack(data):
    """Yield (key, value) records. Stop at the first torn or damaged one."""
    at = 0
    while at + HEAD.size <= len(data):
        crc, klen, vlen = HEAD.unpack_from(data, at)
        end = at + HEAD.size + klen + max(vlen, 0)
        body = data[at + HEAD.size:end]
        if end > len(data) or zlib.crc32(struct.pack("<Ii", klen, vlen) + body) != crc:
            return
        yield body[:klen], (TOMBSTONE if vlen < 0 else body[klen:])
        at = end


class SSTable:
    """A sorted file that never changes, plus an index of where each block starts."""

    def __init__(self, path):
        self.path, self.first, self.offset = path, [], []
        with open(path, "rb") as f:
            data = f.read()
        at = start = 0
        for key, value in unpack(data):
            if not self.first or at - start >= BLOCK:
                self.first.append(key)
                self.offset.append(at)
                start = at
            at += len(pack(key, value))
        self.offset.append(at)

    @staticmethod
    def write(path, items):
        size = 0
        with open(path, "wb") as f:
            for key, value in items:
                size += f.write(pack(key, value))
            f.flush()
            os.fsync(f.fileno())
        return size

    def get(self, key):
        """Return (found, value). Reads one block at most."""
        i = bisect.bisect_right(self.first, key) - 1
        if i < 0:
            return False, None
        with open(self.path, "rb") as f:
            f.seek(self.offset[i])
            block = f.read(self.offset[i + 1] - self.offset[i])
        for k, v in unpack(block):
            if k == key:
                return True, v
        return False, None

    def scan(self, start=b""):
        i = max(bisect.bisect_right(self.first, start) - 1, 0)
        with open(self.path, "rb") as f:
            f.seek(self.offset[i])
            for k, v in unpack(f.read()):
                if k >= start:
                    yield k, v


class LSM:
    def __init__(self, folder, memtable_bytes=1 << 20, sync=False):
        self.folder, self.limit, self.sync = folder, memtable_bytes, sync
        self.mem, self.mem_size = {}, 0
        self.log_bytes = self.file_bytes = self.user_bytes = 0
        self.files_read = self.skipped = 0
        names = sorted(n for n in os.listdir(folder) if n.endswith(".sst"))
        self.tables = [SSTable(os.path.join(folder, n)) for n in names]   # oldest first
        self.next_id = int(names[-1][:-4]) + 1 if names else 0
        self.log_path = os.path.join(folder, "wal.log")
        if os.path.exists(self.log_path):                  # recovery: replay the log
            with open(self.log_path, "rb") as f:
                good = 0
                for key, value in unpack(f.read()):
                    self._remember(key, value)
                    good += len(pack(key, value))
            os.truncate(self.log_path, good)               # drop a torn tail
        self.log = open(self.log_path, "ab")

    def _remember(self, key, value):
        self.mem[key] = value
        self.mem_size += len(key) + len(value or b"")

    def put(self, key, value):
        record = pack(key, value)
        self.log.write(record)                             # 1. the log, for safety
        self.log.flush()
        if self.sync:
            os.fsync(self.log.fileno())
        self._remember(key, value)                         # 2. memory, for speed
        self.log_bytes += len(record)
        self.user_bytes += len(key) + len(value or b"")
        if self.mem_size >= self.limit:
            self.flush()

    def delete(self, key):
        self.put(key, TOMBSTONE)                           # a delete is a write

    def _write_table(self, items):
        path = os.path.join(self.folder, "%06d.sst" % self.next_id)
        self.next_id += 1
        self.file_bytes += SSTable.write(path, items)
        return SSTable(path)

    def flush(self):
        """Sort the memtable, write it as one file, then empty the log."""
        if self.mem:
            self.tables.append(self._write_table(sorted(self.mem.items())))
            self.mem, self.mem_size = {}, 0
            self.log.truncate(0)

    def get(self, key):
        self.files_read = 0
        if key in self.mem:
            return self.mem[key]
        for table in reversed(self.tables):                # newest file first
            self.files_read += 1
            found, value = table.get(key)
            if found:
                return value                               # None if it is a tombstone
        return None

    def _merged(self, start=b""):
        """Every key once, in order, with its newest value or tombstone."""
        def tag(source, age):
            return ((k, age, v) for k, v in source)
        sources = [sorted((k, v) for k, v in self.mem.items() if k >= start)]
        sources += [t.scan(start) for t in reversed(self.tables)]
        last = None
        for k, _, v in heapq.merge(*(tag(s, i) for i, s in enumerate(sources)),
                                   key=lambda r: r[:2]):
            if k != last:
                last = k
                yield k, v

    def scan(self, start=b""):
        self.skipped = 0
        for k, v in self._merged(start):
            if v is TOMBSTONE:
                self.skipped += 1                          # read, then thrown away
            else:
                yield k, v

    def compact(self):
        """Merge every file into one. Nothing older remains, so tombstones can go."""
        self.flush()
        old = self.tables
        self.tables = [self._write_table((k, v) for k, v in self._merged()
                                         if v is not TOMBSTONE)]
        for t in old:
            os.remove(t.path)

    def close(self):
        self.log.close()


def example(folder):
    db = LSM(folder)
    def fill(tag):                      # other keys, so that each file has company
        for i in range(500):
            db.put(b"user:%04d" % (i * 2), tag)
    def show(step):
        value = db.get(b"user:0043")
        print("  %-34s read gives %-10s files checked: %d of %d"
              % (step, value.decode() if value else "nothing", db.files_read, len(db.tables)))
    fill(b"a"); db.put(b"user:0043", b"Oslo"); show("write Oslo")
    db.flush(); show("flush")
    fill(b"b"); db.put(b"user:0043", b"Lima"); db.flush(); show("write Lima, flush")
    fill(b"c"); db.delete(b"user:0043"); db.flush(); show("delete, flush")
    fill(b"d"); db.flush(); show("other writes, flush")
    db.get(b"user:0045")
    print("  %-34s %-21s files checked: %d of %d"
          % ("a key that never existed", "read gives nothing", db.files_read, len(db.tables)))
    copies = sum(k == b"user:0043" for t in db.tables for k, _ in t.scan())
    db.compact()
    after = sum(k == b"user:0043" for t in db.tables for k, _ in t.scan())
    print("  records on disk for that key: %d before compaction, %d after" % (copies, after))
    show("compact")
    db.close()


def writes(folder, rows=1_000_000, updates=200_000, row=100, page=8192):
    """Random updates to 100-byte rows. The page model writes each dirty page once
    per checkpoint, and both sides also write a log."""
    rng = random.Random(1)
    db = LSM(folder, memtable_bytes=4 << 20)
    dirty, page_bytes, since = set(), 0, 0
    per_page = page // row
    value = b"x" * (row - 12)
    for _ in range(updates):
        i = rng.randrange(rows)
        db.put(b"row:%08d" % i, value)
        dirty.add(i // per_page)
        since += row
        if since >= 4 << 20:            # the same memory before writing out
            page_bytes += len(dirty) * page
            dirty, since = set(), 0
    page_bytes += len(dirty) * page
    db.flush()
    mb = 1e6
    print("  %d random updates of %d-byte rows = %.0f MB of new data" % (updates, row, db.user_bytes / mb))
    print("  pages in place:   %6.0f MB of pages, %.0f times the data" % (page_bytes / mb, page_bytes / db.user_bytes))
    print("  LSM, first write: %6.0f MB of files, %.1f times the data, in %d files"
          % (db.file_bytes / mb, db.file_bytes / db.user_bytes, len(db.tables)))
    before = db.file_bytes
    db.compact()
    print("  one full merge later: %.0f MB more, and 1 file to search" % ((db.file_bytes - before) / mb))
    db.close()


def queue(folder, jobs=100_000):
    db = LSM(folder)
    for i in range(jobs):
        db.put(b"job:%08d" % i, b"payload")
        if i >= 10:
            db.delete(b"job:%08d" % (i - 10))      # a worker finishes the oldest job
    key, _ = next(db.scan(b"job:"))
    print("  jobs waiting: 10. Tombstones crossed to find the first one: %d" % db.skipped)
    next(db.scan(key))
    print("  same question, starting from the last known job: %d" % db.skipped)
    db.compact()
    next(db.scan(b"job:"))
    print("  same question, after compaction: %d" % db.skipped)
    db.close()


def crash(folder):
    db = LSM(folder)
    for i in range(1000):
        db.put(b"key:%04d" % i, b"value %d" % i)
    db.close()
    size = os.path.getsize(db.log_path)
    os.truncate(db.log_path, size - 5)             # power fails inside the last record
    db = LSM(folder)
    kept = sum(db.get(b"key:%04d" % i) == b"value %d" % i for i in range(1000))
    print("  1000 writes, power lost inside the last log record. Recovered: %d" % kept)
    print("  the damaged record reads as: %s" % db.get(b"key:0999"))
    db.close()


if __name__ == "__main__":
    demos = {"example": example, "writes": writes, "queue": queue, "crash": crash}
    parser = argparse.ArgumentParser(description="A small LSM tree")
    for name in demos:
        parser.add_argument("--" + name, action="store_true")
    chosen = vars(parser.parse_args())
    for name, demo in demos.items():
        if chosen[name] or not any(chosen.values()):
            folder = tempfile.mkdtemp(prefix="lsm-")
            print(name)
            try:
                demo(folder)
            finally:
                shutil.rmtree(folder)
