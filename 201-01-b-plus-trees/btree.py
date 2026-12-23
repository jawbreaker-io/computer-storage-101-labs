#!/usr/bin/env python3
"""A small B+ tree, for the lab in Storage Algorithms 201, episode 1.

    python3 btree.py --example   eleven keys in tiny pages, and every split on the way
    python3 btree.py --fanout    how many rows each extra level of the tree can reach
    python3 btree.py --race      read during a split, with and without right-links
    python3 btree.py --fill      sorted keys against random keys: how full are the pages?
    python3 btree.py --cache     the same keys with a small cache: how many page reads?
    python3 btree.py             all five
    python3 btree.py --fill --key-bytes 100     longer keys, fewer to a page

The tree is a B-link tree, the kind PostgreSQL uses. Every page has a high key, which
is the point where the next page starts, and a right-link to that next page. The page
arithmetic copies PostgreSQL: 8 KB pages, a 24-byte page header, 16 bytes at the end
of the page for the links, and 12 bytes on top of each key.

Left out, to keep it short: deletes, values, latches, a log, and a file on disk. Pages
are Python objects, so this shows what a B+ tree does and not how fast one is. In --race
there is one writer at a time, because two writers would need latches.

Copyright 2026 Jawbreaker Labs, LLC. MIT License.
"""
import argparse
import bisect
import collections
import random

PAGE, PAGE_HEADER, PAGE_LINKS = 8192, 24, 16
ENTRY = 12                         # 4 bytes to find the entry on the page, 8 for its own header


def entries_per_page(key_bytes):
    return (PAGE - PAGE_HEADER - PAGE_LINKS) // (ENTRY + key_bytes)


class Page:
    def __init__(self, number, leaf):
        self.number, self.leaf = number, leaf
        self.keys = []             # leaf: the keys. Inner page: the lowest key under each child
        self.children = []         # inner pages only, one child for each key
        self.high = None           # keys from here up belong further right. None: no limit
        self.right = None          # the next page on this level


class Tree:
    def __init__(self, capacity=407, rightmost_fill=0.9, links=True, trace=None):
        self.capacity, self.rightmost_fill = capacity, rightmost_fill
        self.links, self.trace = links, trace
        self.pages = []
        self.root = self.new_page(leaf=True)
        self.splits = self.moves_right = 0
        self.touch = lambda page, write=False: None      # --cache listens here

    def new_page(self, leaf):
        page = Page(len(self.pages) + 1, leaf)
        self.pages.append(page)
        return page

    # ---- reading

    def child_for(self, page, key):
        # The first key on an inner page counts as minus infinity, so skip it.
        return page.children[bisect.bisect_right(page.keys, key, lo=1) - 1]

    def step_right(self, page, key):
        """The page was split after we got its address, so the key is further right."""
        while self.links and page.high is not None and key >= page.high:
            page = page.right
            self.moves_right += 1
        return page

    def search(self, key):
        """A generator. It pauses between pages, where another thread could run."""
        page = self.root
        while True:
            page = self.step_right(page, key)
            self.touch(page)
            if page.leaf:
                i = bisect.bisect_left(page.keys, key)
                return i < len(page.keys) and page.keys[i] == key
            page = self.child_for(page, key)
            yield                                        # we hold an address, and no lock

    def scan(self, start, count):
        """Find the first leaf, then follow the right-links."""
        page = self.root
        while not page.leaf:
            page = self.child_for(page, start)
        out = []
        while page and len(out) < count:
            out += [k for k in page.keys if k >= start]
            page = page.right
        return out[:count]

    # ---- writing

    def insert(self, key):
        """A generator, like search. It pauses in the middle of a split."""
        path, page = [], self.root
        while not page.leaf:
            self.touch(page)
            path.append(page)
            page = self.child_for(page, key)
        self.touch(page, write=True)
        at = bisect.bisect_left(page.keys, key)
        if at < len(page.keys) and page.keys[at] == key:
            return
        page.keys.insert(at, key)
        while len(page.keys) > self.capacity:
            new = self.split(page)                       # step 1: the new page joins the chain
            yield                                        # the parent doesn't know about it yet
            if path:
                parent = path.pop()
            else:                                        # the root split, so grow a level
                parent = self.new_page(leaf=False)
                parent.keys, parent.children = [page.keys[0]], [page]
                self.root = parent
            at = bisect.bisect_right(parent.keys, new.keys[0], lo=1)
            parent.keys.insert(at, new.keys[0])          # step 2: the parent learns about it
            parent.children.insert(at, new)
            self.touch(parent, write=True)
            page = parent

    def split(self, page):
        # The last page on a level is split unevenly, because sorted keys will only ever
        # fill the right half. PostgreSQL does the same.
        cut = len(page.keys) // 2
        if page.right is None and self.rightmost_fill:
            fill = self.rightmost_fill if page.leaf else 0.7
            cut = max(1, min(int(self.capacity * fill), len(page.keys) - 1))
        new = self.new_page(page.leaf)
        new.keys, new.children = page.keys[cut:], page.children[cut:]
        new.high, new.right = page.high, page.right      # fill in the new page first
        page.keys, page.children = page.keys[:cut], page.children[:cut]
        page.high, page.right = new.keys[0], new         # then link the old page to it
        self.splits += 1
        self.touch(new, write=True)
        if self.trace:
            self.trace(page, new)
        return new

    # ---- measuring

    def levels(self):
        out, first = [], self.root
        while first:
            row, page = [], first
            while page:
                row.append(page)
                page = page.right
            out.append(row)
            first = first.children[0] if first.children else None
        return out

    def leaf_fill(self):
        leaves = self.levels()[-1]
        return sum(len(p.keys) for p in leaves) / (len(leaves) * self.capacity)


def run(steps):
    """Run a search or an insert to the end, with no pauses."""
    while True:
        try:
            next(steps)
        except StopIteration as done:
            return done.value


# ---- the demos

def example():
    def show(page, new):
        print("  split page %d: %s stays, %s moves to page %d"
              % (page.number, page.keys, new.keys, new.number))
    tree = Tree(capacity=4, rightmost_fill=None, trace=show)
    for key in (10, 20, 30, 40, 25, 50, 60, 70, 80, 90, 65):
        print("  insert %d" % key)
        run(tree.insert(key))
    for depth, row in enumerate(tree.levels()):
        print("  level %d: %s" % (depth, "   ".join("page %d %s" % (p.number, p.keys) for p in row)))
    print("  scan from 25, four keys: %s" % tree.scan(25, 4))


def fanout():
    for name, size in (("8-byte integer", 8), ("16-byte UUID", 16), ("100-byte text", 100)):
        n = entries_per_page(size)
        print("  %-15s %3d entries per page. Full levels: 2 -> %s, 3 -> %s, 4 -> %s rows"
              % (name, n, *("{:,}".format(n ** d) for d in (2, 3, 4))))


def race(searches=100_000):
    """Readers and one writer take turns at random. Every search is for a key that is there."""
    for links in (False, True):
        rng = random.Random(3)
        tree = Tree(capacity=8, links=links)
        keys = rng.sample(range(10 ** 9), 20_000)
        for key in keys[:2000]:
            run(tree.insert(key))
        done, waiting, writer = 2000, [], None
        missed = finished = 0
        while finished < searches:
            if len(waiting) < 8:
                waiting.append(tree.search(keys[rng.randrange(done)]))
            if rng.random() < 0.3 and done < len(keys):
                writer = writer or tree.insert(keys[done])
                try:
                    next(writer)
                except StopIteration:
                    writer, done = None, done + 1
            i = rng.randrange(len(waiting))
            try:
                next(waiting[i])
            except StopIteration as result:
                waiting.pop(i)
                finished += 1
                missed += not result.value
        print("  right-links %-4s %d searches for keys that exist, %d came back empty, %d moves right"
              % ("on:" if links else "off:", finished, missed, tree.moves_right))


def orders(rows):
    rng = random.Random(1)
    return (("sorted keys", range(rows), 0.9),
            ("sorted, even splits", range(rows), None),
            ("random keys", (rng.getrandbits(62) for _ in range(rows)), 0.9))


def fill(rows=1_000_000, key_bytes=16):
    for name, keys, rightmost in orders(rows):
        tree = Tree(entries_per_page(key_bytes), rightmost)
        for key in keys:
            run(tree.insert(key))
        levels = tree.levels()
        print("  %-20s %d keys, %d levels, %5d leaf pages, %2.0f%% full, %.1f%% of pages are leaves"
              % (name, rows, len(levels), len(levels[-1]), 100 * tree.leaf_fill(),
                 100 * len(levels[-1]) / len(tree.pages)))


def cache(rows=1_000_000, frames=500, key_bytes=16):
    """Keep the most recently used pages in memory. Count reads and writes after a warm-up."""
    for name, keys, rightmost in orders(rows):
        if rightmost is None:
            continue
        tree = Tree(entries_per_page(key_bytes), rightmost)
        pool = collections.OrderedDict()
        count = collections.Counter()

        def touch(page, write=False):
            if page.number not in pool:
                count["read"] += 1
                if len(pool) >= frames:
                    _, dirty = pool.popitem(last=False)
                    count["written"] += dirty
            pool[page.number] = pool.get(page.number, False) or write
            pool.move_to_end(page.number)

        tree.touch = touch
        for i, key in enumerate(keys):
            if i == rows - 100_000:
                count.clear()
            run(tree.insert(key))
        print("  %-12s last 100,000 inserts, %d pages of cache in front of %d: %6d page reads, %6d page writes"
              % (name, frames, len(tree.pages), count["read"], count["written"]))


if __name__ == "__main__":
    demos = {"example": example, "fanout": fanout, "race": race, "fill": fill, "cache": cache}
    parser = argparse.ArgumentParser(description="A small B+ tree")
    for name in demos:
        parser.add_argument("--" + name, action="store_true")
    parser.add_argument("--key-bytes", type=int, default=16, help="key size for --fill and --cache")
    chosen = vars(parser.parse_args())
    key_bytes = chosen.pop("key_bytes")
    for name, demo in demos.items():
        if chosen[name] or not any(chosen.values()):
            print(name)
            demo(key_bytes=key_bytes) if demo in (fill, cache) else demo()
