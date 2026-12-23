#!/usr/bin/env python3
"""Three ways to decide where data lives, for the lab in Storage Algorithms 201, episode 12.

    python3 placement.py --grow      add an 11th server: keys moved, and how even the load is
    python3 placement.py --tokens    how even a ring is with 1, 4, 16, 64 and 256 tokens a server
    python3 placement.py --fail      one server dies: who takes over its keys?
    python3 placement.py --pairs     two servers die: does any data drop to one copy?
    python3 placement.py --groups    how even the load is with 10, 100 and 200 groups a server
    python3 placement.py --weights   one server doubles in size
    python3 placement.py --racks     three copies in three racks, then a rack goes dark
    python3 placement.py --rackgrow  add a server inside a rack, and count the extra moves
    python3 placement.py --hot       one key takes 10% of the traffic
    python3 placement.py             all nine, in about 20 seconds

modulo() is hash % n. Ring is consistent hashing with tokens (virtual nodes). straw2() is the draw
that CRUSH makes at each level of its map, and crush() walks that map: pick racks, then a server
inside each one.

This follows the shape of Ceph's CRUSH and not its exact arithmetic. Ceph uses its own 32-bit hash, a
fixed-point logarithm and tunable retry rules, so the numbers here will not match a real cluster's
map. Left out: disks inside servers, erasure-coded rules, and the upmap exception table.

Copyright 2026 Jawbreaker Labs, LLC. MIT License.
"""
import argparse
import bisect
import hashlib
import itertools
import math
from collections import Counter

SPACE = 2 ** 64
RACKS = (3, 4)                       # the layouts that --racks tries. Add 5 to see a fifth rack
KEYS = [f"photo-{i}" for i in range(100_000)]


def h(*parts):
    """A 64-bit hash of its arguments. Every client gets the same answer."""
    text = "/".join(map(str, parts)).encode()
    return int.from_bytes(hashlib.blake2b(text, digest_size=8).digest(), "big")


# ---------------------------------------------------------------- the three ways to place a key

def modulo(key, servers):
    return servers[h(key) % len(servers)]


class Ring:
    """Consistent hashing. Each server owns the stretch of ring that ends at each of its tokens."""

    def __init__(self, servers, tokens=1, seed=""):
        self.points = sorted((h(seed, s, t), s) for s in servers for t in range(tokens))
        self.at = [p for p, _ in self.points]

    def owner(self, key):
        i = bisect.bisect_left(self.at, h(key))
        return self.points[i % len(self.points)][1]

    def owners(self, key, n):
        """Keep walking clockwise until n different servers turn up."""
        i, found = bisect.bisect_left(self.at, h(key)), []
        while len(found) < n:
            server = self.points[i % len(self.points)][1]
            if server not in found:
                found.append(server)
            i += 1
        return found

    def shares(self):
        """The exact fraction of the ring that each server owns."""
        out, last = Counter(), self.at[-1] - SPACE
        for point, server in self.points:
            out[server] += (point - last) / SPACE
            last = point
        return out


def straw2(key, items, attempt=0):
    """items is {name: weight}. Every item draws a straw. The longest wins."""
    def straw(name):
        u = (h(key, name, attempt) + 1) / SPACE      # between 0 and 1
        return math.log(u) / items[name]             # below zero; a big weight pulls it towards zero
    return max(items, key=straw)


def crush(key, racks, copies=3, out=(), tries=50):
    """racks is {rack: {server: weight}}. Pick `copies` different racks, and one server in each.

    A server in `out` stays in the map, but gets turned down, so the draw is made again.
    """
    weights = {rack: sum(servers.values()) for rack, servers in racks.items()}
    placed, used, attempt = [], set(), 0
    while len(placed) < copies and attempt < tries:
        rack = straw2(key, weights, attempt)
        if rack not in used:
            server = straw2(key, racks[rack], attempt)
            if server not in out:
                placed.append((rack, server))
                used.add(rack)
        attempt += 1
    return placed                                    # may hold fewer than `copies`


# ---------------------------------------------------------------- the experiments

def names(n):
    return [f"server-{i}" for i in range(1, n + 1)]


def busiest(owners, servers):
    """The busiest server's load, as a multiple of a fair share."""
    counts = Counter(owners)
    return max(counts[s] for s in servers) / (len(owners) / len(servers))


def all_straw2(servers):
    items = dict.fromkeys(servers, 1)
    return [straw2(k, items) for k in KEYS]


def all_ring(tokens):
    def run(servers):
        ring = Ring(servers, tokens)
        return [ring.owner(k) for k in KEYS]
    return run


def grow():
    old, new = names(10), names(11)
    print(f"Add an 11th server. {len(KEYS):,} keys. Best possible: {1 / 11:.1%} move.")
    print(f"  {'method':<18}{'keys moved':>12}{'old to old':>12}{'busiest of 11':>15}")
    methods = (("hash % n", lambda servers: [modulo(k, servers) for k in KEYS]),
               ("ring, 1 token", all_ring(1)), ("ring, 16 tokens", all_ring(16)),
               ("ring, 256 tokens", all_ring(256)), ("straw2", all_straw2))
    for label, run in methods:
        before, after = run(old), run(new)
        moved = [b for a, b in zip(before, after) if a != b]
        print(f"  {label:<18}{len(moved) / len(KEYS):>12.1%}{sum(b != new[-1] for b in moved):>12,}"
              f"{busiest(after, new):>14.2f}x")


def tokens():
    runs = 200
    print(f"Ten servers on a ring. The busiest and quietest server, averaged over {runs} rings.")
    print(f"  {'tokens each':<14}{'busiest':>10}{'quietest':>10}")
    for count in (1, 4, 16, 64, 256):
        high = low = 0.0
        for seed in range(runs):
            share = Ring(names(10), count, seed).shares().values()
            high += max(share) * 10 / runs
            low += min(share) * 10 / runs
        print(f"  {count:<14}{high:>9.2f}x{low:>9.2f}x")


def fail():
    servers = names(10)
    left = [s for s in servers if s != "server-4"]
    print("server-4 dies. Who takes over its keys?")
    for label, run in (("ring, 1 token", all_ring(1)), ("ring, 16 tokens", all_ring(16)), ("straw2", all_straw2)):
        before, after = run(servers), run(left)
        heirs = Counter(b for a, b in zip(before, after) if a == "server-4")
        assert sum(a != b for a, b in zip(before, after)) == sum(heirs.values())    # nothing else moves
        print(f"  {label:<18}{len(heirs)} of 9 servers. The biggest taker gets "
              f"{max(heirs.values()) / sum(heirs.values()):.0%}")


def pairs():
    print("50 servers, three copies of everything. Two servers die at once. How often is some data")
    print("down to one copy?")
    for count in (1, 4, 16):
        ring, together = Ring(names(50), count), set()
        for i in range(len(ring.points)):                       # the owners of each stretch of the ring
            found, j = [], i
            while len(found) < 3:
                server = ring.points[j % len(ring.points)][1]
                found += [server] if server not in found else []
                j += 1
            together.update(frozenset(p) for p in itertools.combinations(found, 2))
        label = f"{count} token{'s' * (count > 1)} each:"
        print(f"  {label:<16}{len(together) / math.comb(50, 2):.0%} of pairs")


def groups():
    print("Ten servers, three copies, each on a different server, placed by straw2. Load by group count.")
    for per_server in (10, 100, 200):
        total = per_server * 10 // 3
        high = 0.0
        for run in range(20):
            layout = {s: {s: 1} for s in names(10)}
            load = Counter(s for g in range(total) for _, s in crush(f"{run}/{g}", layout))
            high += max(load.values()) / (total * 3 / 10) / 20
        print(f"  about {per_server:>3} groups on each server: the busiest holds {high:.2f}x a fair share")


def weights():
    items = dict.fromkeys(names(10), 1)
    before = [straw2(k, items) for k in KEYS]
    items["server-7"] = 2
    after = [straw2(k, items) for k in KEYS]
    count = Counter(after)
    others = [count[s] for s in items if s != "server-7"]
    moved = [(a, b) for a, b in zip(before, after) if a != b]
    print("server-7 gets a disk twice the size, so its weight goes from 1 to 2.")
    print(f"  server-7 holds {count['server-7']:,} keys. The others average {sum(others) / 9:,.0f}.")
    print(f"  Keys moved: {len(moved):,}. Keys moved to any server but server-7: "
          f"{sum(b != 'server-7' for _, b in moved)}")


def rack_map(racks, per_rack=4):
    return {f"rack-{r}": {f"r{r}-s{s}": 1 for s in range(1, per_rack + 1)} for r in range(1, racks + 1)}


def racks():
    groups = [f"pg-{i}" for i in range(4096)]
    print("4,096 groups of data, three copies each, four servers in each rack.")
    for count in RACKS:
        layout = rack_map(count)
        before = {g: crush(g, layout) for g in groups}
        assert all(len({r for r, _ in p}) == 3 for p in before.values())
        dark = set(layout["rack-2"])
        after = {g: crush(g, layout, out=dark) for g in groups}
        lost = sum(s in dark for p in before.values() for _, s in p)
        rebuilt = sum(len(set(after[g]) - set(before[g])) for g in groups)
        two = sum(len(p) == 2 for p in after.values())
        full = max(Counter(s for p in after.values() for _, s in p).values())
        was = 4096 * 3 / (count * 4)
        print(f"  {count} racks, rack-2 goes dark: {lost:,} copies lost, {rebuilt:,} rebuilt elsewhere, "
              f"{two:,} groups stuck at two copies. Fullest server: {full / was:.2f}x its old average")
    ring = Ring([s for servers in rack_map(3).values() for s in servers], 16)
    apart = sum(len({s.split("-")[0] for s in ring.owners(g, 3)}) < 3 for g in groups)
    print(f"  A plain ring that ignores racks, 3 racks: {apart / len(groups):.0%} of groups have two or "
          f"more copies in one rack")


def rackgrow():
    groups = [f"pg-{i}" for i in range(16384)]
    before = {g: set(crush(g, rack_map(4))) for g in groups}
    print("Four racks of four servers, three copies in three racks. Add servers, and count the moves.")
    for label, grown in (("one server, in rack-1", (1,)), ("one server in every rack", (1, 2, 3, 4))):
        layout = rack_map(4)
        added = {(f"rack-{r}", f"r{r}-s5") for r in grown}
        for rack, server in added:
            layout[rack][server] = 1
        after = {g: set(crush(g, layout)) for g in groups}
        copies = len(groups) * 3
        moved = sum(len(after[g] - before[g]) for g in groups)
        landed = sum(len(after[g] & added) for g in groups)
        print(f"  {label:<26}new servers hold {landed / copies:.1%} of copies. "
              f"Copies that moved: {moved / copies:.1%}, or {moved / landed:.1f}x as many")


def hot():
    servers, runs = dict.fromkeys(names(10), 1), 200
    even = Counter()
    for k in KEYS:
        even[straw2(k, servers)] += 0.90 / len(KEYS)             # 90% of traffic is spread over every key
    print(f"10 servers, {len(KEYS):,} keys. One key takes 10% of the requests. Average of {runs} hot keys.")
    for label, spread in (("the hot key on one server", 1), ("split into 10 keys", 10), ("split into 100 keys", 100)):
        top = 0.0
        for run in range(runs):
            load = Counter(even)
            for i in range(spread):
                load[straw2(f"celebrity-{run}#{i}", servers)] += 0.10 / spread
            top += max(load.values()) / runs
        print(f"  {label:<28}the busiest server takes {top:.1%} of all requests, {top * 10:.1f}x a fair share")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    runs = (grow, tokens, fail, pairs, groups, weights, racks, rackgrow, hot)
    for f in runs:
        p.add_argument(f"--{f.__name__}", action="store_true")
    args = p.parse_args()
    chosen = [f for f in runs if getattr(args, f.__name__)] or runs
    for i, f in enumerate(chosen):
        if i:
            print()
        f()


if __name__ == "__main__":
    main()
