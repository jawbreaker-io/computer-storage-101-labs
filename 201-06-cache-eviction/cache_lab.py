#!/usr/bin/env python3
"""Six cache eviction policies, for the lab in Storage Algorithms 201, episode 6.

    python3 cache_lab.py --loop     five pages in a four-page cache, then the same loop at a larger size
    python3 cache_lab.py --scan     one full table scan, and what it does to everybody else's hit rate
    python3 cache_lab.py --lock     how many hits have to change a shared list
    python3 cache_lab.py --twice    pages read exactly twice: the pattern that hurts the newer policies
    python3 cache_lab.py --sizes    hit rate against cache size, on one mixed trace (about a minute)
    python3 cache_lab.py            all five

Every policy has the same two parts: access(key) returns True on a hit, and a miss
puts the key in, throwing another one out if the cache is full. holds() lists what is
in the cache, for the scan demo. No values are stored,
because eviction only looks at keys.

Left out, to keep it short: threads, entries of different sizes, expiry, and the hill
climber that resizes Caffeine's window while it runs. The traces are made up. Replay
your own with --trace FILE, one key per line.

Copyright 2026 Jawbreaker Labs, LLC. MIT License.
"""
import argparse
import bisect
import heapq
import itertools
import random
from collections import OrderedDict, deque


class LRU:
    """Evict the page that has gone unused for longest. Every hit moves a page."""
    def __init__(self, size):
        self.size, self.pages, self.list_moves = size, OrderedDict(), 0

    def holds(self):
        return set(self.pages)

    def access(self, key):
        if key in self.pages:
            self.pages.move_to_end(key)            # the shared list changes on a hit
            self.list_moves += 1
            return True
        if len(self.pages) >= self.size:
            self.pages.popitem(last=False)
        self.pages[key] = True
        return False


class CLOCK:
    """A ring of pages with a small counter each. A hit only bumps the counter."""
    def __init__(self, size, limit=1):
        self.size, self.limit, self.list_moves = size, limit, 0
        self.ring, self.count, self.hand = [], {}, 0

    def holds(self):
        return set(self.count)

    def access(self, key):
        if key in self.count:
            self.count[key] = min(self.count[key] + 1, self.limit)
            return True
        if len(self.ring) < self.size:
            self.ring.append(key)
        else:
            while self.count[self.ring[self.hand]] > 0:      # used lately: spare it once
                self.count[self.ring[self.hand]] -= 1
                self.hand = (self.hand + 1) % self.size
            del self.count[self.ring[self.hand]]
            self.ring[self.hand] = key
            self.hand = (self.hand + 1) % self.size
        self.count[key] = 0
        return False


class ARC:
    """Two LRU lists, seen once and seen again. Two lists of evicted keys tune the split."""
    def __init__(self, size):
        self.size, self.target, self.list_moves = size, 0, 0
        self.once, self.again = OrderedDict(), OrderedDict()
        self.once_gone, self.again_gone = OrderedDict(), OrderedDict()

    def _replace(self, key):
        if self.once and (len(self.once) > self.target or
                          (key in self.again_gone and len(self.once) == self.target)):
            self.once_gone[self.once.popitem(last=False)[0]] = True
        else:
            self.again_gone[self.again.popitem(last=False)[0]] = True

    def holds(self):
        return set(self.once) | set(self.again)

    def access(self, key):
        if key in self.once or key in self.again:
            self.once.pop(key, None)
            self.again[key] = True
            self.again.move_to_end(key)
            self.list_moves += 1
            return True
        if key in self.once_gone:                  # evicted too soon: grow the "once" side
            self.target = min(self.size, self.target +
                              max(1, len(self.again_gone) // len(self.once_gone)))
            self._replace(key)
            del self.once_gone[key]
            self.again[key] = True
            return False
        if key in self.again_gone:                 # evicted too soon: grow the "again" side
            self.target = max(0, self.target -
                              max(1, len(self.once_gone) // len(self.again_gone)))
            self._replace(key)
            del self.again_gone[key]
            self.again[key] = True
            return False
        total = sum(map(len, (self.once, self.again, self.once_gone, self.again_gone)))
        if len(self.once) + len(self.once_gone) == self.size:
            if len(self.once) < self.size:
                self.once_gone.popitem(last=False)
                self._replace(key)
            else:
                self.once.popitem(last=False)
        elif total >= self.size:
            if total == 2 * self.size:
                self.again_gone.popitem(last=False)
            self._replace(key)
        self.once[key] = True
        return False


class Sketch:
    """A count-min sketch: roughly how often each key was asked for, in very little memory."""
    def __init__(self, size):
        self.width = 1 << max(8, (size * 4 - 1).bit_length())
        self.rows = [bytearray(self.width) for _ in range(4)]
        self.added, self.sample = 0, size * 10

    def _slots(self, key):
        return [hash((row, key)) & (self.width - 1) for row in range(4)]

    def add(self, key):
        for row, i in zip(self.rows, self._slots(key)):
            if row[i] < 15:                        # a counter fits in 4 bits
                row[i] += 1
        self.added += 1
        if self.added >= self.sample:              # halve everything, so old fame fades
            half = bytes(i // 2 for i in range(256))
            self.rows = [bytearray(row.translate(half)) for row in self.rows]
            self.added //= 2

    def count(self, key):
        return min(row[i] for row, i in zip(self.rows, self._slots(key)))


class WTinyLFU:
    """A small LRU window, then a contest: a newcomer enters only if it beats the victim."""
    def __init__(self, size, window=0.01):
        self.list_moves = 0
        self.window_size = max(1, int(size * window))
        self.main_size = size - self.window_size
        self.protected_size = int(self.main_size * 0.8)
        self.window, self.probation, self.protected = OrderedDict(), OrderedDict(), OrderedDict()
        self.sketch = Sketch(size)

    def holds(self):
        return set(self.window) | set(self.probation) | set(self.protected)

    def access(self, key):
        self.sketch.add(key)
        if key in self.window or key in self.protected:
            (self.window if key in self.window else self.protected).move_to_end(key)
            self.list_moves += 1
            return True
        if key in self.probation:                  # a second hit earns protection
            del self.probation[key]
            self.protected[key] = True
            if len(self.protected) > self.protected_size:
                self.probation[self.protected.popitem(last=False)[0]] = True
            self.list_moves += 1
            return True
        self.window[key] = True
        if len(self.window) > self.window_size:
            newcomer = self.window.popitem(last=False)[0]
            if len(self.probation) + len(self.protected) < self.main_size:
                self.probation[newcomer] = True
            else:
                victims = self.probation or self.protected
                victim = next(iter(victims))
                if self.sketch.count(newcomer) > self.sketch.count(victim):
                    del victims[victim]
                    self.probation[newcomer] = True
        return False


class S3FIFO:
    """Three queues: small for newcomers, main for keepers, ghost for names of the evicted."""
    def __init__(self, size, small=0.1):
        self.size, self.small_size, self.list_moves = size, max(1, int(size * small)), 0
        self.small, self.main, self.ghost = deque(), deque(), OrderedDict()
        self.count = {}

    def holds(self):
        return set(self.count)

    def access(self, key):
        if key in self.count:
            self.count[key] = min(self.count[key] + 1, 3)    # a hit moves nothing
            return True
        while len(self.count) >= self.size:
            self.evict()
        if key in self.ghost:                      # we threw this out too soon
            del self.ghost[key]
            self.main.append(key)
        else:
            self.small.append(key)
        self.count[key] = 0
        return False

    def evict(self):
        if self.small and (len(self.small) >= self.small_size or not self.main):
            key = self.small.popleft()
            if self.count[key] > 1:                # used more than once: keep it
                self.main.append(key)
                self.count[key] = 0
            else:                                  # drop the page, remember the name
                del self.count[key]
                self.ghost[key] = True
                if len(self.ghost) > self.size - self.small_size:
                    self.ghost.popitem(last=False)
        else:
            key = self.main.popleft()
            if self.count[key] > 0:                # used lately: go round again
                self.count[key] -= 1
                self.main.append(key)
            else:
                del self.count[key]


class SIEVE:
    """One queue and one hand. Like CLOCK, but a spared page keeps its place in line."""
    def __init__(self, size):
        self.size, self.used, self.list_moves = size, {}, 0
        self.newer, self.older = {}, {}            # a linked list, newest at the head
        self.head = self.tail = self.hand = None

    def holds(self):
        return set(self.used)

    def access(self, key):
        if key in self.used:
            self.used[key] = True
            return True
        if len(self.used) >= self.size:
            page = self.hand if self.hand is not None else self.tail
            while self.used[page]:
                self.used[page] = False
                page = self.newer[page] if self.newer[page] is not None else self.tail
            self.hand = self.newer[page]           # stay here for the next eviction
            self._remove(page)
        self.used[key] = False
        self.newer[key], self.older[key] = None, self.head
        if self.head is not None:
            self.newer[self.head] = key
        self.head = key
        if self.tail is None:
            self.tail = key
        return False

    def _remove(self, page):
        newer, older = self.newer.pop(page), self.older.pop(page)
        if newer is None:
            self.head = older
        else:
            self.older[newer] = older
        if older is None:
            self.tail = newer
        else:
            self.newer[older] = newer
        del self.used[page]


POLICIES = {"LRU": LRU, "CLOCK": CLOCK, "ARC": ARC, "W-TinyLFU": WTinyLFU,
            "S3-FIFO": S3FIFO, "SIEVE": SIEVE}


def hit_rate(policy, trace):
    return sum(map(policy.access, trace)) / len(trace)


def best_possible(size, trace):
    """Belady's rule: evict the page needed furthest in the future. It has to see the future."""
    never = len(trace)
    next_use, last = [never] * len(trace), {}
    for i in range(len(trace) - 1, -1, -1):
        next_use[i] = last.get(trace[i], never)
        last[trace[i]] = i
    cached, heap, hits = {}, [], 0
    for i, key in enumerate(trace):
        if key in cached:
            hits += 1
        elif len(cached) >= size:
            while True:
                when, page = heapq.heappop(heap)
                if cached.get(page) == -when:
                    del cached[page]
                    break
        cached[key] = next_use[i]
        heapq.heappush(heap, (-next_use[i], key))
    return hits / len(trace)


def skewed(rng, pages, requests, skew=0.9):
    """Point queries: a few pages get most of the requests (a Zipf distribution)."""
    totals = list(itertools.accumulate(1 / (i + 1) ** skew for i in range(pages)))
    names = list(range(pages))
    rng.shuffle(names)
    return [names[bisect.bisect_left(totals, rng.random() * totals[-1])] for _ in range(requests)]


def loop():
    for pages, size, laps in ((5, 4, 200), (1250, 1000, 200)):
        trace = list(range(pages)) * laps
        print("  %d pages in a loop, room for %d" % (pages, size))
        for name, policy in POLICIES.items():
            print("    %-10s %5.1f%% hits" % (name, 100 * hit_rate(policy(size), trace)))
        print("    %-10s %5.1f%% hits" % ("best", 100 * best_possible(size, trace)))


def scan(pages=20_000, size=2_000, warm=200_000):
    rng = random.Random(1)
    queries = skewed(rng, pages, warm + 500)
    print("  %d pages, room for %d. Point queries, one full table scan, then more queries." % (pages, size))
    print("    %-10s %12s %14s %18s" % ("", "hits before", "next 500 reads", "pages it kept"))
    for name, policy in POLICIES.items():
        cache = policy(size)
        before = [cache.access(key) for key in queries[:warm]]
        held = cache.holds()
        for key in range(pages):                   # the scan: every page, once, in order
            cache.access(key)
        kept = len(held & cache.holds())
        after = [cache.access(key) for key in queries[warm:]]
        print("    %-10s %11.0f%% %13.0f%% %9d of %d" % (name, sum(before[-2000:]) / 20,
              sum(after) / 5, kept, len(held)))


def lock(pages=20_000, size=2_000, requests=300_000):
    trace = skewed(random.Random(2), pages, requests)
    print("  %d requests. On a hit, does a shared list change?" % requests)
    for name, policy in POLICIES.items():
        cache = policy(size)
        hits = sum(map(cache.access, trace))
        print("    %-10s %7d hits, %7d moved something in a list" % (name, hits, cache.list_moves))


def twice(size=1_000, busy=880, gap=150, steps=100_000):
    """A busy set nearly fills the cache. Beside it, a stream of pages that are each read
    twice, `gap` steps apart, and never again."""
    print("  room for %d. %d busy pages, and a stream of pages that are each read twice" % (size, busy))
    print("    %-10s %18s %12s" % ("", "second reads hit", "busy hits"))
    for name, policy in POLICIES.items():
        rng, cache, second, steady = random.Random(4), policy(size), 0, 0
        for i in range(steps):
            steady += cache.access(("busy", rng.randrange(busy)))
            cache.access(("twice", i))
            if i >= gap:
                second += cache.access(("twice", i - gap))
        print("    %-10s %17.0f%% %11.0f%%" % (name, 100 * second / (steps - gap), 100 * steady / steps))


def mixed(pages=20_000, requests=400_000, every=50_000, seed=3):
    """Skewed point queries. After each 50,000, a scan reads a quarter of the table."""
    rng = random.Random(seed)
    queries, trace = skewed(rng, pages, requests), []
    for i in range(0, requests, every):
        trace += queries[i:i + every]
        start = rng.randrange(pages)
        trace += [(start + j) % pages for j in range(pages // 4)]
    return trace


def sizes(trace=None):
    trace = trace or mixed()
    pages = len(set(trace))
    shares = (0.01, 0.025, 0.05, 0.1, 0.2)
    print("  %d requests for %d pages. Cache size, as a share of the pages:" % (len(trace), pages))
    print("    %-10s" % "" + "".join("%8.1f%%" % (100 * s) for s in shares))
    for name, policy in list(POLICIES.items()) + [("best", None)]:
        row = []
        for share in shares:
            size = max(4, int(pages * share))
            row.append(hit_rate(policy(size), trace) if policy else best_possible(size, trace))
        print("    %-10s" % name + "".join("%8.1f%%" % (100 * r) for r in row))


if __name__ == "__main__":
    demos = {"loop": loop, "scan": scan, "lock": lock, "twice": twice, "sizes": sizes}
    parser = argparse.ArgumentParser(description="Six cache eviction policies")
    for name in demos:
        parser.add_argument("--" + name, action="store_true")
    parser.add_argument("--trace", metavar="FILE", help="replay your own trace, one key per line")
    chosen = vars(parser.parse_args())
    path = chosen.pop("trace")
    if path:
        with open(path) as f:
            sizes([line.strip() for line in f if line.strip()])
    else:
        for name, demo in demos.items():
            if chosen[name] or not any(chosen.values()):
                print(name)
                demo()
