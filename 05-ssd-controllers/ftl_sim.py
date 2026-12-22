#!/usr/bin/env python3
"""A tiny flash translation layer (FTL), for the lab in episode 5.

    python3 ftl_sim.py             write amplification against spare capacity
    python3 ftl_sim.py --example   the worked example: 192 of 256 pages valid
    python3 ftl_sim.py --trim      delete a quarter of the data, with and without TRIM

The model: a page-level map, writes appended to one open block, and greedy garbage
collection (always clean the block with the fewest valid pages). Writes hit random
logical pages, a hard case for a drive. Real controllers do far more than this.
Each full run takes about half a minute in plain Python.
"""
import argparse
import random

PAGES = 256          # pages per block
BLOCKS = 1024        # physical blocks in the drive
RESERVE = 3          # start cleaning when this few erased blocks remain


class FTL:
    def __init__(self, logical_pages):
        self.where = [None] * logical_pages             # logical page -> physical block
        self.live = [set() for _ in range(BLOCKS)]      # valid logical pages in each block
        self.free = list(range(1, BLOCKS))              # erased blocks
        self.open, self.used = 0, 0                     # block being filled, pages used in it
        self.host = self.flash = 0                      # pages asked for, pages programmed

    def _append(self, lpn):
        if self.used == PAGES:
            self.open, self.used = self.free.pop(), 0
        old = self.where[lpn]
        if old is not None:
            self.live[old].discard(lpn)                 # the old copy is now garbage
        self.live[self.open].add(lpn)
        self.where[lpn] = self.open
        self.used += 1
        self.flash += 1

    def write(self, lpn):
        self.host += 1
        self._append(lpn)
        while len(self.free) < RESERVE:
            self._clean()

    def trim(self, lpn):
        if self.where[lpn] is not None:
            self.live[self.where[lpn]].discard(lpn)
            self.where[lpn] = None

    def _clean(self):
        erased = set(self.free)
        victim = min((b for b in range(BLOCKS) if b != self.open and b not in erased),
                     key=lambda b: len(self.live[b]))
        for lpn in list(self.live[victim]):
            self._append(lpn)                           # copy the valid pages out
        self.free.append(victim)                        # then erase the block


def measure(spare, deleted=0.0, trim=True, seed=1):
    """Fill the drive, overwrite at random until it settles, then measure."""
    rng = random.Random(seed)
    logical = int(BLOCKS * PAGES / (1 + spare))
    ftl = FTL(logical)
    for lpn in range(logical):
        ftl.write(lpn)
    in_use = int(logical * (1 - deleted))
    if trim:
        for lpn in range(in_use, logical):              # tell the drive what was deleted
            ftl.trim(lpn)
    for _ in range(4 * logical):
        ftl.write(rng.randrange(in_use))
    ftl.host = ftl.flash = 0
    for _ in range(4 * logical):
        ftl.write(rng.randrange(in_use))
    return ftl.flash / ftl.host


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--example', action='store_true')
    ap.add_argument('--trim', action='store_true')
    a = ap.parse_args()
    if a.example:
        for valid in (0, 64, 128, 192, 224, 240):
            freed = PAGES - valid
            print(f'{valid:3} valid: copy {valid:3}, free {freed:3}, '
                  f'write amplification {PAGES / freed:.1f}')
    elif a.trim:
        print(f'7% spare, a quarter deleted, no TRIM: {measure(0.07, 0.25, trim=False):.2f}')
        print(f'7% spare, a quarter deleted, TRIM:    {measure(0.07, 0.25, trim=True):.2f}')
    else:
        for spare in (0.07, 0.15, 0.28, 0.50):
            wa = measure(spare)
            print(f'{spare:4.0%} spare  WA {wa:5.2f}  ' + '#' * round(wa * 5))


if __name__ == '__main__':
    main()
