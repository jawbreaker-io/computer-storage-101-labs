#!/usr/bin/env python3
"""A small Raft cluster in simulated time, plus a leaderless quorum store to compare it with. No packages needed.

Every server, disk and network link is simulated, so a run takes seconds and the same seed always gives the same result.

    python3 raft.py --sizes      how many failures each cluster size survives
    python3 raft.py --split      split five servers 3 to 2, write on both sides, then heal the network
    python3 raft.py --elections  kill the leader many times, with and without random timeouts and lost messages
    python3 raft.py --forget     a server that forgets its vote lets two leaders into one term
    python3 raft.py --slowest    commit time when one follower's disk is slow
    python3 raft.py --slowdisk   a leader whose disk stalls loses its job
    python3 raft.py --quorum     R + W > N: stale reads, a fast clock and a half-finished write
    python3 raft.py --check      random crashes, splits and lost messages, with Raft's safety rules checked throughout
    python3 raft.py              all of them

Left out: snapshots, membership changes, pre-vote and linearizable reads. Don't store anything you care about in it.
Copyright 2026 Jawbreaker Labs, LLC. MIT license."""
import argparse, heapq, random, statistics

HEARTBEAT = 50            # ms between a leader's messages when it has nothing new to say
TIMEOUT = (150, 300)      # ms a follower waits before it stands for election, picked at random each time
FOLLOWER, CANDIDATE, LEADER = "follower", "candidate", "leader"


class Cluster:
    """The clock, the network and the servers. Time is in milliseconds."""
    def __init__(self, n, seed=1, drop=0.0, timeout=TIMEOUT, disk=1.0, forget=False):
        self.rng, self.now, self.events, self.seq = random.Random(seed), 0.0, [], 0
        self.drop, self.timeout, self.disk, self.forget = drop, timeout, disk, forget
        self.groups = None                    # None is a healthy network; otherwise a list of sets that can talk
        self.leaders, self.committed, self.acked = {}, {}, {}   # by term; by index; by command
        self.nodes = [Node(self, i) for i in range(1, n + 1)]
        for node in self.nodes: node.reset_timer()

    def after(self, ms, fn, *args):
        self.seq += 1; heapq.heappush(self.events, (self.now + ms, self.seq, fn, args))

    def run(self, ms=None, until=None):
        """Run for ms, or until a condition holds. Returns False if the condition never came."""
        end = self.now + (ms if ms is not None else 60_000)
        while self.events and self.events[0][0] <= end:
            if until and until(): return True
            self.now, _, fn, args = heapq.heappop(self.events); fn(*args)
        self.now = end
        return bool(until and until())

    def send(self, src, dst, kind, *body):
        linked = self.groups is None or any(src in g and dst in g for g in self.groups)
        if linked and self.rng.random() >= self.drop:
            self.after(self.rng.uniform(0.5, 1.5), self.nodes[dst - 1].work, kind, *body)

    def leader(self):
        """The live leader with the highest term, if there is one."""
        return max((n for n in self.nodes if n.alive and n.role == LEADER), key=lambda n: n.term, default=None)

    def won(self, node):
        other = self.leaders.setdefault(node.term, node.id)
        if other != node.id and not self.forget: raise AssertionError(f"two leaders in term {node.term}: {other} and {node.id}")
        for i, entry in self.committed.items():
            if not self.forget and (len(node.log) < i or node.log[i - 1] != entry): raise AssertionError(f"leader {node.id} lacks committed entry {i}")

    def commit(self, node, i):
        entry = node.log[i - 1]
        if self.committed.setdefault(i, entry) != entry and not self.forget: raise AssertionError(f"two different entries committed at {i}")
        if node.role == LEADER: self.acked.setdefault(entry[1], self.now)


class Node:
    def __init__(self, cluster, id):
        self.c, self.id, self.alive, self.disk = cluster, id, True, None
        self.term, self.voted, self.log = 0, None, []      # must be on disk before this server answers anyone
        self.saved, self.same, self.life = [0, None, []], 0, 0      # what the disk holds, and how much of that log still matches
        self.wake()

    def wake(self):
        """What a server knows when it starts: only what reached its disk."""
        self.role, self.leader, self.commit, self.data = FOLLOWER, None, 0, {}
        self.votes, self.next, self.match = set(), {}, {}
        self.busy, self.dirty, self.queue, self.outbox = False, False, [], []

    def crash(self): self.alive = False; self.life += 1

    def restart(self):
        self.term, self.voted, log = self.saved; self.log = list(log); self.same = len(log)
        if self.c.forget: self.voted = None                # the bug that --forget shows
        self.alive = True; self.wake(); self.reset_timer()

    # ---- one job at a time, and nothing leaves the server until its disk has caught up
    def work(self, kind, *body):
        if not self.alive: return
        if self.busy: self.queue.append((kind, body)); return
        getattr(self, kind)(*body)
        if self.dirty:
            self.busy = True; self.c.after(self.disk() if self.disk else self.c.disk, self.synced, self.life)
        else: self.flush()

    def synced(self, life):
        if life != self.life: return                       # it crashed before the flush finished
        self.saved[:2] = self.term, self.voted; self.saved[2][self.same:] = self.log[self.same:]; self.same = len(self.log)
        self.busy = self.dirty = False
        self.flush(); self.advance()
        while self.queue and not self.busy: kind, body = self.queue.pop(0); self.work(kind, *body)

    def flush(self):
        out, self.outbox = self.outbox, []
        for dst, kind, body in out: self.c.send(self.id, dst, kind, *body)

    def tell(self, dst, kind, *body): self.outbox.append((dst, kind, body))
    def peers(self): return [n.id for n in self.c.nodes if n.id != self.id]
    def majority(self): return len(self.c.nodes) // 2 + 1
    def last(self): return (self.log[-1][0] if self.log else 0, len(self.log))   # term first, then length

    # ---- elections
    def reset_timer(self):
        self.deadline = self.c.now + self.c.rng.uniform(*self.c.timeout); self.c.after(self.deadline - self.c.now, self.work, "tick", self.life)

    def tick(self, life):
        if life == self.life and self.role != LEADER and self.c.now >= self.deadline - 1e-6: self.stand()

    def stand(self):
        self.term += 1; self.voted = self.id; self.dirty = True
        self.role, self.votes = CANDIDATE, {self.id}; self.reset_timer()
        for p in self.peers(): self.tell(p, "ask_vote", self.term, self.id, self.last())

    def newer(self, term):
        """Seeing a higher term, any server steps down and joins it."""
        if term > self.term:
            if self.role == LEADER: self.reset_timer()
            self.term, self.voted, self.role, self.dirty = term, None, FOLLOWER, True

    def ask_vote(self, term, who, their_last):
        self.newer(term)
        yes = term == self.term and self.voted in (None, who) and their_last >= self.last()
        if yes: self.voted, self.dirty = who, True; self.reset_timer()
        self.tell(who, "vote", self.term, self.id, yes)

    def vote(self, term, who, yes):
        self.newer(term)
        if self.role == CANDIDATE and term == self.term and yes:
            self.votes.add(who)
            if len(self.votes) >= self.majority():
                self.role, self.leader = LEADER, self.id; self.c.won(self)
                self.next = {p: len(self.log) + 1 for p in self.peers()}; self.match = {p: 0 for p in self.peers()}
                self.beat(self.life, self.term)

    # ---- replication
    def beat(self, life, term):
        if life == self.life and self.role == LEADER and term == self.term:
            for p in self.peers(): self.replicate(p)
            self.c.after(HEARTBEAT, self.work, "beat", life, term)

    def replicate(self, p):
        prev = self.next[p] - 1
        self.tell(p, "append", self.term, self.id, prev, self.log[prev - 1][0] if prev else 0, self.log[prev:], self.commit)

    def propose(self, command):
        """A client's write. Only a leader takes it."""
        if self.role != LEADER: return
        self.log.append((self.term, command)); self.dirty = True
        for p in self.peers(): self.replicate(p)

    def append(self, term, leader, prev, prev_term, entries, commit):
        self.newer(term)
        if term < self.term: self.tell(leader, "appended", self.term, self.id, False, 0); return
        self.role, self.leader = FOLLOWER, leader; self.reset_timer()
        if len(self.log) < prev or (prev and self.log[prev - 1][0] != prev_term):
            self.tell(leader, "appended", self.term, self.id, False, 0); return
        for i, entry in enumerate(entries, prev):
            if i < len(self.log) and self.log[i][0] != entry[0]: del self.log[i:]; self.same = min(self.same, i)   # a conflict: the leader's log wins
            if i >= len(self.log): self.log.append(entry); self.dirty = True
        self.tell(leader, "appended", self.term, self.id, True, prev + len(entries))
        self.apply(min(commit, prev + len(entries)))

    def appended(self, term, who, ok, match):
        self.newer(term)
        if self.role != LEADER or term != self.term: return
        if ok: self.match[who] = max(self.match[who], match); self.next[who] = self.match[who] + 1; self.advance()
        else: self.next[who] = max(1, self.next[who] - 1); self.replicate(who)

    def advance(self):
        """An entry is committed once a majority has it on disk, and it is from this leader's own term."""
        if self.role != LEADER: return
        have = sorted([len(self.log)] + list(self.match.values()), reverse=True)[self.majority() - 1]
        if have > self.commit and self.log[have - 1][0] == self.term: self.apply(have)

    def apply(self, upto):
        while self.commit < upto:
            self.commit += 1; self.c.commit(self, self.commit); key, _, value = self.log[self.commit - 1][1].partition("="); self.data[key] = value


# -------------------------------------------------------------------- experiments
def elect(c, among=None):
    if not c.run(until=lambda: c.leader() and (among is None or c.leader().id in among)): raise RuntimeError("no leader")
    return c.leader()

def show(c):
    for n in c.nodes:
        log = " ".join(f"{t}:{cmd}{'' if i < n.commit else '?'}" for i, (t, cmd) in enumerate(n.log))
        print(f"   server {n.id}  {n.role:9s} term {n.term}  {log}")

def sizes():
    print("servers  majority  failures survived")
    for n in range(1, 10): print(f"{n:7d}  {n // 2 + 1:8d}  {(n - 1) // 2:17d}")
    for n, dead in ((5, 2), (5, 3), (6, 2), (6, 3)):
        c = Cluster(n); elect(c)
        for node in c.nodes[:dead]: node.crash()
        c.run(2000); lead = c.leader()
        if lead: lead.work("propose", "test=1")
        c.run(500); print(f"{n} servers, {dead} crashed: a write {'commits' if 'test=1' in c.acked else 'never commits'}")

def split():
    c = Cluster(5, seed=3); old = elect(c); old.work("propose", "43=Oslo"); c.run(200)
    print(f"before the split: server {old.id} leads term {old.term}"); show(c)
    pal = next(n.id for n in c.nodes if n.id != old.id); small = {old.id, pal}; big = {n.id for n in c.nodes} - small
    c.groups = [small, big]; start = c.now
    old.work("propose", "43=Lima")
    print(f"\nthe network splits: {sorted(small)} and {sorted(big)}. A client writes 43=Lima to server {old.id}")
    new = elect(c, big); print(f"{c.now - start:.0f} ms later, server {new.id} leads term {new.term}. A client writes 43=Cairo to it")
    t = c.now; new.work("propose", "43=Cairo"); c.run(1000)
    print(f"Lima: {'committed' if '43=Lima' in c.acked else 'no answer'}. Cairo: committed in {c.acked['43=Cairo'] - t:.1f} ms"); show(c)
    print(f"a read served by server {old.id} from its own memory: 43={old.data['43']} (out of date). From server {new.id}: 43={new.data['43']}")
    c.groups = None; c.run(1000); print("\nthe network heals"); show(c)

def elections(trials=1000, limit=10_000):
    print(f"time without a leader after it crashes, five servers, {trials} runs each")
    for name, timeout, drop in (("same timeout, 150 ms", (150, 150), 0), ("random, 150 to 300 ms", TIMEOUT, 0), ("random, 10% of messages lost", TIMEOUT, .1), ("random, 30% of messages lost", TIMEOUT, .3)):
        gaps, terms = [], []
        for s in range(trials):
            c = Cluster(5, seed=s); elect(c); c.timeout = timeout; c.run(400 + c.rng.uniform(0, HEARTBEAT))
            lead = c.leader(); lead.crash(); c.drop = drop; t, term = c.now, lead.term
            found = c.run(limit, until=c.leader); gaps.append(c.now - t if found else limit); terms.append(max(n.term for n in c.nodes) - term)
        gaps.sort(); shown = [f"{g:5.0f} ms" if g < limit else "over 10 s" for g in (gaps[trials // 2], gaps[int(trials * .99)])]
        print(f"  {name:30s} median {shown[0]:>9s}   99th percentile {shown[1]:>9s}   more than one round {sum(x > 1 for x in terms) / trials:6.1%}")

def forget():
    for bug in (False, True):
        c = Cluster(3, forget=bug); a, b, z = c.nodes
        for n in c.nodes: n.deadline = 1e12                 # hold the timers so that we choose who stands
        c.groups = [{1, 2}]; a.work("stand"); c.run(20)      # server 1 asks 2 for its vote, and wins
        first = a.role == LEADER
        b.crash(); b.restart(); b.deadline = 1e12            # server 2 loses power and comes back
        c.groups = [{2, 3}]; z.work("stand"); c.run(20)      # server 3, still in the old term, asks 2 as well
        both = [n.id for n in (a, z) if n.role == LEADER and n.term == 1]
        print(f"server 2 {'forgets its vote' if bug else 'saves its vote to disk'}: leaders in term 1: {both}"); assert first

def slowest():
    print("time to commit one write, five servers, 200 writes. A healthy disk takes 1 ms")
    for name, slow in (("every disk healthy", 0), ("one follower takes 100 ms", 1), ("two followers take 100 ms", 2), ("three followers take 100 ms", 3)):
        c = Cluster(5, seed=2, timeout=(3000, 6000)); lead = elect(c); c.run(200); took = []
        for n in [n for n in c.nodes if n is not lead][:slow]: n.disk = lambda: 100.0
        for i in range(200):
            t = c.now; lead.work("propose", f"k={i}"); c.run(until=lambda: f"k={i}" in c.acked); took.append(c.acked[f"k={i}"] - t); c.run(300)
        print(f"  {name:30s} median {statistics.median(took):6.1f} ms")

def slowdisk(minutes=10):
    print(f"a write every 20 ms for {minutes} minutes. Now and then a flush on the leader's disk stalls (1 in 500)")
    for stall in (0, 10, 100, 500, 1000):
        c = Cluster(5, seed=4); elect(c); c.run(200); first = len(c.leaders); gap = 0.0; last = c.now
        def disk(n): return lambda: stall if stall and n.role == LEADER and c.rng.random() < 1 / 500 else 1.0
        for n in c.nodes: n.disk = disk(n)
        for i in range(minutes * 3000):
            lead = c.leader()
            if lead: lead.work("propose", f"w={i}")
            before = len(c.acked); c.run(20)
            if len(c.acked) > before: gap = max(gap, c.now - last); last = c.now
        print(f"  stalls of {stall:4d} ms: {len(c.leaders) - first:3d} leader changes, longest gap between commits {gap:5.0f} ms")

def quorum(trials=20_000):
    rng = random.Random(7); print("no leader, three copies. Read as soon as the write is acknowledged")
    for w, r in ((1, 1), (2, 1), (1, 2), (2, 2), (3, 1)):
        stale = 0
        for _ in range(trials):
            arrive = sorted(rng.expovariate(1 / 5) for _ in range(3)); done = arrive[w - 1]      # when each copy gets the write
            reads = rng.sample(range(3), r); stale += not any(arrive[i] <= done + 0.5 for i in reads)
        print(f"  W={w} R={r}  R+W {'>' if r + w > 3 else '<='} N   stale reads {stale / trials:6.1%}")
    newest = lambda copies: max(copies)[1]
    print("a fast clock, with W=2 and R=2:")
    copies = [(0, "Oslo")] * 3
    for clock, value in ((1000 + 5000, "Lima"), (2000, "Cairo")): copies = [max(c, (clock, value)) for c in copies]   # the first client's clock runs 5 s fast
    print(f"  Lima is written at 1 s by a client whose clock is 5 s fast. Cairo is written at 2 s. Both succeed. A read returns {newest(copies)}")
    copies = [(2, "Lima"), (1, "Oslo"), (1, "Oslo")]
    print(f"a write that reached one copy of three, so it was reported as failed. Reads of two copies: {newest(copies[:2])}, then {newest(copies[1:])}")

def check(runs=2000):
    commits = crashes = splits = 0
    for s in range(runs):
        rng = random.Random(s); c = Cluster(rng.choice((3, 5)), seed=s, drop=rng.choice((0, .1, .3))); n = 0
        for _ in range(40):
            c.run(rng.uniform(10, 300)); what = rng.random(); node = rng.choice(c.nodes)
            if what < .2 and node.alive: node.crash(); crashes += 1
            elif what < .45 and not node.alive: node.restart()
            elif what < .55: ids = [x.id for x in c.nodes]; rng.shuffle(ids); k = rng.randint(1, len(ids) - 1); c.groups = [set(ids[:k]), set(ids[k:])]; splits += 1
            elif what < .7: c.groups = None
            for x in c.nodes:
                if x.alive and x.role == LEADER: n += 1; x.work("propose", f"k={n}")
        c.groups, c.drop = None, 0
        for x in c.nodes:
            if not x.alive: x.restart()
        c.run(3000); lead = elect(c); lead.work("propose", "end=1"); c.run(1000)
        assert all(x.data == lead.data and x.commit == lead.commit for x in c.nodes), s   # every copy ends up the same
        for cmd in c.acked: assert any(e[1] == cmd for e in lead.log), (s, cmd)            # and no acknowledged write is lost
        commits += len(c.acked)
    print(f"{runs} random runs, {crashes} crashes, {splits} network splits, {commits} acknowledged writes: no rule broken, none lost")

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); tests = (sizes, split, elections, forget, slowest, slowdisk, quorum, check)
    for t in tests: p.add_argument("--" + t.__name__, action="store_true")
    args = p.parse_args(); picked = [t for t in tests if getattr(args, t.__name__)] or tests
    for i, t in enumerate(picked):
        if len(picked) > 1: print(("\n" if i else "") + "== " + t.__name__)
        t()
