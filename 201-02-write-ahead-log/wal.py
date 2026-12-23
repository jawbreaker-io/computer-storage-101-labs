#!/usr/bin/env python3
"""A small write-ahead log, for the lab in Storage Algorithms 201, episode 2.

    python3 wal.py --crash    cut the log at every byte, recover each time, check every balance
    python3 wal.py --group    commits per second as sessions join, with a flush that takes 1 ms
    python3 wal.py --torn     a page half written at the crash, with and without full-page images
    python3 wal.py --images   how checkpoints change the size of the log
    python3 wal.py --fsync    a failed fsync: try again, or stop and recover
    python3 wal.py            all five
    python3 wal.py --real     the --group test again, with real flushes of a file on your disk

The database is a list of account balances, held in 8 KB pages. A transfer adds two
records and a commit record to the log, changes the pages in memory, then waits until
the log is flushed. Pages reach the data file only at a checkpoint.

Disk is a stand-in for a real drive with the operating system's page cache in front.
That is what lets the lab cut the power at any moment, without harming your machine.

Left out, to keep it short: rollback and undo (pages of an unfinished transfer never
reach the disk here), checkpoints that run beside other work, and recycling old log
space. Do not keep real data in this.

Copyright 2026 Jawbreaker Labs, LLC. MIT License.
"""
import argparse
import os
import random
import struct
import tempfile
import threading
import time
import zlib

PAGE = 8192
SLOTS = PAGE // 8 - 1                       # each page: its LSN, then 1,023 balances
HEAD = struct.Struct("<IIB")                # checksum, body length, kind
ADD, COMMIT, IMAGE = 1, 2, 3


class Disk:
    """One file. Writes sit in a cache until sync(). crash() throws the cache away."""

    def __init__(self, size=0, flush_seconds=0.0):
        self.durable, self.cache = bytearray(size), bytearray(size)
        self.waiting, self.flush_seconds, self.fail_next = [], flush_seconds, False

    def write(self, at, data):
        self.cache[at:at + len(data)] = data
        self.waiting.append((at, bytes(data)))

    def sync(self):
        if self.flush_seconds:
            time.sleep(self.flush_seconds)
        waiting, self.waiting = self.waiting, []     # Linux marks pages clean even on failure
        if self.fail_next:
            self.fail_next = False
            raise OSError("fsync failed")
        for at, data in waiting:
            self.durable[at:at + len(data)] = data

    def truncate(self, size):
        del self.cache[size:], self.durable[size:]

    def crash(self):
        self.cache, self.waiting = bytearray(self.durable), []


class RealFile:
    """The same two calls, on a real file."""

    def __init__(self, path):
        self.fd = os.open(path, os.O_CREAT | os.O_RDWR)

    def write(self, at, data):
        os.pwrite(self.fd, data, at)

    def sync(self):
        getattr(os, "fdatasync", os.fsync)(self.fd)


def pack(kind, body=b""):
    crc = zlib.crc32(bytes([kind]) + body)
    return HEAD.pack(crc, len(body), kind) + body


def unpack(data, at=0):
    """Yield (end LSN, kind, body). Stop at the first torn or damaged record."""
    while at + HEAD.size <= len(data):
        crc, size, kind = HEAD.unpack_from(data, at)
        body = bytes(data[at + HEAD.size:at + HEAD.size + size])
        if len(body) < size or zlib.crc32(bytes([kind]) + body) != crc:
            return
        at += HEAD.size + size
        yield at, kind, body


class Log:
    def __init__(self, disk, end=0, delay=0.0):
        self.disk, self.buffer, self.delay = disk, [], delay
        self.end = self.flushed = end       # an LSN is a position in the log, in bytes
        self.flushing, self.failed, self.flushes = False, False, 0
        self.turn = threading.Condition()

    def append(self, kind, body=b""):
        with self.turn:
            record = pack(kind, body)
            self.buffer.append(record)
            self.end += len(record)
            return self.end

    def flush(self, lsn):
        """Return once the log is on disk up to lsn. One caller flushes for everyone waiting."""
        with self.turn:
            while self.flushed < lsn:
                if self.failed:
                    raise OSError("the log could not be flushed: restart and recover")
                if self.flushing:                    # someone else is at the disk
                    self.turn.wait()
                    continue                         # look again: they may have done mine
                self.flushing = True                 # I lead, and take all that is waiting
                if self.delay:                       # hold the door for latecomers
                    self.turn.release()
                    time.sleep(self.delay)
                    self.turn.acquire()
                batch, self.buffer = b"".join(self.buffer), []
                start, upto = self.flushed, self.end
                self.turn.release()                  # others can append during the flush
                try:
                    self.disk.write(start, batch)
                    self.disk.sync()
                    ok = True
                except OSError:
                    ok = False                       # never try the same flush again
                self.turn.acquire()
                self.flushing, self.failed = False, not ok
                if ok:
                    self.flushed = upto
                    self.flushes += 1
                self.turn.notify_all()


class Bank:
    def __init__(self, data, log_disk, control, images=True):
        self.data, self.log_disk, self.control = data, log_disk, control
        self.images, self.pages, self.dirty = images, {}, set()
        self.lock, self.commits = threading.Lock(), 0
        self.log = Log(log_disk, self.recover())

    def page(self, n):
        if n not in self.pages:
            raw = self.data.cache[n * PAGE:(n + 1) * PAGE]
            self.pages[n] = list(struct.unpack("<%dq" % (PAGE // 8), raw))
        return self.pages[n]                         # [LSN, balance, balance, ...]

    def balance(self, account):
        return self.page(account // SLOTS)[1 + account % SLOTS]

    def _add(self, account, amount):
        n, slot = divmod(account, SLOTS)
        page = self.page(n)
        if self.images and n not in self.dirty:      # first change since the checkpoint
            self.log.append(IMAGE, struct.pack("<I%dq" % len(page), n, *page))
        self.dirty.add(n)
        page[0] = self.log.append(ADD, struct.pack("<IIq", n, slot, amount))
        page[1 + slot] += amount

    def transfer(self, a, b, amount, wait=True):
        with self.lock:
            self._add(a, -amount)
            self._add(b, amount)
            lsn = self.log.append(COMMIT)
            self.commits += 1
        if wait:
            self.log.flush(lsn)                      # only now is it safe to say "done"

    def write_page(self, n):
        self.log.flush(self.page(n)[0])              # the rule: the log goes first
        self.data.write(n * PAGE, struct.pack("<%dq" % (PAGE // 8), *self.page(n)))

    def checkpoint(self, retry=False):
        with self.lock:
            self.log.flush(self.log.end)
            for n in sorted(self.dirty):
                self.write_page(n)
            try:
                self.data.sync()
            except OSError:
                if not retry:
                    raise
                self.data.sync()                     # looks fine, and is not
            self.control.write(0, struct.pack("<Q", self.log.end))
            self.control.sync()                      # the switch: recovery now starts here
            self.dirty = set()

    def recover(self):
        """Redo every finished transfer since the last checkpoint. Return the log's end."""
        end = start = struct.unpack("<Q", self.control.cache[:8])[0]
        pending = []
        for lsn, kind, body in unpack(self.log_disk.cache, start):
            if kind != COMMIT:
                pending.append((lsn, kind, body))
                continue
            for at, k, b in pending:
                self._redo(at, k, b)
            self.commits += 1
            pending, end = [], lsn
        self.log_disk.truncate(end)                  # drop an unfinished or torn transfer
        return end

    def _redo(self, lsn, kind, body):
        n = struct.unpack_from("<I", body)[0]
        if kind == IMAGE:
            self.pages[n] = list(struct.unpack_from("<%dq" % (PAGE // 8), body, 4))
            self.dirty.add(n)
            return
        page = self.page(n)
        if page[0] >= lsn:
            return                                   # this page already has the change
        _, slot, amount = struct.unpack("<IIq", body)
        page[1 + slot] += amount
        page[0] = lsn
        self.dirty.add(n)


def new_bank(accounts, money=0, images=True, flush_seconds=0.0):
    size = (accounts + SLOTS - 1) // SLOTS * PAGE
    data = Disk(size)
    for i in range(accounts):
        at = (i // SLOTS) * PAGE + 8 + (i % SLOTS) * 8
        data.durable[at:at + 8] = data.cache[at:at + 8] = struct.pack("<q", money)
    return Bank(data, Disk(flush_seconds=flush_seconds), Disk(8), images)


def reopen(bank):
    """Lose power, then start again from what the disks really hold."""
    for disk in (bank.data, bank.log_disk, bank.control):
        disk.crash()
    return Bank(bank.data, bank.log_disk, bank.control, bank.images)


def crash(transfers=60):
    accounts, rng = 8, random.Random(2)
    bank = new_bank(accounts, 100, images=False)
    history, before = [[100] * accounts], bytes(bank.data.durable)
    for i in range(transfers):
        a, b = rng.sample(range(accounts), 2)
        bank.transfer(a, b, rng.randint(1, 9))
        history.append([bank.balance(x) for x in range(accounts)])
        if i == transfers // 2:                      # write the page early, with no checkpoint,
            bank.write_page(0)                       # so replay meets changes the page already has
            bank.data.sync()
            page_written = bank.log.end
    log, page = bytes(bank.log_disk.durable), bytes(bank.data.durable)
    commits = [end for end, kind, _ in unpack(log) if kind == COMMIT]
    exact = totals = 0
    for cut in range(len(log) + 1):
        bank.log_disk.durable = bytearray(log[:cut])
        bank.data.durable = bytearray(page if cut >= page_written else before)
        after = reopen(bank)
        finished = sum(end <= cut for end in commits)
        balances = [after.balance(x) for x in range(accounts)]
        exact += balances == history[finished]
        totals += sum(balances) == 100 * accounts
    print("  %d transfers, %d bytes of log. Power cut after every byte: %d crashes."
          % (transfers, len(log), len(log) + 1))
    print("  Total money right: %d. Exactly the finished transfers, and no others: %d" % (totals, exact))


def run_group(log, sessions, seconds):
    stop, counts = time.perf_counter() + seconds, [0] * sessions
    waits = [0.0] * sessions

    def session(i):
        while time.perf_counter() < stop:
            began = time.perf_counter()
            log.append(ADD, bytes(16))
            log.flush(log.append(COMMIT))
            waits[i] += time.perf_counter() - began
            counts[i] += 1
    threads = [threading.Thread(target=session, args=(i,)) for i in range(sessions)]
    began = time.perf_counter()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    took, total = time.perf_counter() - began, sum(counts)
    print("  %3d sessions: %7.0f commits a second, %4.1f commits per flush, %4.1f ms to commit"
          % (sessions, total / took, total / log.flushes, 1000 * sum(waits) / total))


def group(real=False, seconds=1.5):
    def one(sessions, delay=0.0):
        if real:
            with tempfile.NamedTemporaryFile(dir=".", prefix="wal-") as f:
                run_group(Log(RealFile(f.name), delay=delay), sessions, seconds)
        else:
            run_group(Log(Disk(flush_seconds=0.001), delay=delay), sessions, seconds)
    for sessions in (1, 2, 5, 10, 20, 50):
        one(sessions)
    print("  the same, but each leader waits 0.5 ms for latecomers before it flushes")
    for sessions in (1, 5, 50):
        one(sessions, 0.0005)


def torn():
    for images in (False, True):
        bank = new_bank(SLOTS, 100, images)
        first, last = 0, SLOTS - 1                   # same page: one in each half
        bank.transfer(last, first, 30)
        old = bytes(bank.data.durable)
        bank.write_page(0)                           # a checkpoint starts to write the page
        bank.data.sync()
        bank.data.durable[PAGE // 2:] = old[PAGE // 2:]      # but only half of it lands
        after = reopen(bank)
        print("  %-24s first account %d, last account %d, total %d (should be 200)"
              % ("with page images:" if images else "without page images:",
                 after.balance(first), after.balance(last), after.balance(first) + after.balance(last)))


def images(updates=100_000, pages=1000):
    def size(every, on):
        rng, bank = random.Random(3), new_bank(pages * SLOTS, 0, on)
        for i in range(updates // 2):
            bank.transfer(rng.randrange(pages * SLOTS), rng.randrange(pages * SLOTS), 1, wait=False)
            if (i + 1) % every == 0:
                bank.checkpoint()
        return bank.log.end / 1e6
    print("  %d changes spread over %d pages" % (updates, pages))
    print("  no page images:                           %6.1f MB of log" % size(updates, False))
    for every in (updates // 4, updates // 20, updates // 100):
        print("  page images, checkpoint every %6d changes: %5.1f MB" % (every * 2, size(every, True)))


def fsync():
    for retry in (True, False):
        bank = new_bank(10, 100)
        bank.transfer(0, 1, 30)
        bank.data.fail_next = True
        try:
            bank.checkpoint(retry)
            said = "second fsync said OK"
        except OSError:
            said = "stopped at the error"
        after = reopen(bank)
        print("  %-22s after the restart: %d and %d (should be 70 and 130)"
              % (said + ".", after.balance(0), after.balance(1)))


if __name__ == "__main__":
    demos = {"crash": crash, "group": group, "torn": torn, "images": images, "fsync": fsync}
    parser = argparse.ArgumentParser(description="A small write-ahead log")
    for name in list(demos) + ["real"]:
        parser.add_argument("--" + name, action="store_true")
    chosen = vars(parser.parse_args())
    if chosen.pop("real"):
        print("group, with real flushes")
        group(real=True)
    elif not any(chosen.values()):
        chosen = dict.fromkeys(demos, True)
    for name, demo in demos.items():
        if chosen[name]:
            print(name)
            demo()
