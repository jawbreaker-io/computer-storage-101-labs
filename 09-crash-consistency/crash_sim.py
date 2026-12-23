"""Append one block to a file, cut the power at every possible step, and see what survives.

A lab for Computer Storage 101, episode 9 (Journaling vs Copy-on-Write File Systems). No packages needed:
    python3 crash_sim.py                  every design, every crash point
    python3 crash_sim.py --blocks 100     also count the writes needed to append 100 blocks

The toy drive has eight data blocks. A file owns block 4 and we append block 5, as in chapter 42 of Operating Systems:
Three Easy Pieces. Real file systems have more structures, but they obey the same rules.
Copyright (c) 2026 Jawbreaker Labs, LLC. MIT license."""
import argparse, copy
from itertools import combinations

OLD = {'inode': [4], 'bitmap': [4], 4: 'first block', 5: 'JUNK'}      # block 5 holds leftovers from a deleted file
NEW = {'inode': [4, 5], 'bitmap': [4, 5], 5: 'new data'}
NAMES = {5: 'data', 'inode': 'inode', 'bitmap': 'bitmap'}


def verdict(disk):
    """Compare the records with each other, then look at what the file would read."""
    used, marked = set(disk['inode']), set(disk['bitmap'])
    bad = []
    if used - marked: bad.append('CONFLICT: the file uses a block the bitmap calls free')
    if marked - used: bad.append('CONFLICT: a block is marked taken but no file owns it (leak)')
    if any(disk[b] == 'JUNK' for b in used): bad.append('BAD DATA: the file now contains old junk')
    if not bad: bad.append('new version' if len(used) == 2 else 'old version, append lost')
    return '; '.join(bad)


def no_protection():
    print('\n1. No protection: any subset of the three writes may land')
    for n in range(4):
        for done in combinations((5, 'inode', 'bitmap'), n):
            disk = {**OLD, **{k: NEW[k] for k in done}}
            print(f"  {' + '.join(NAMES[k] for k in done) or 'nothing':24s} {verdict(disk)}")


def journal(mode):
    """Yield the ordered list of writes. mode 'data' logs everything, 'ordered' logs only the inode and the bitmap."""
    logged = ['inode', 'bitmap'] + ([5] if mode == 'data' else [])
    steps = [] if mode == 'data' else [('write data in place', 'place', 5)]
    steps += [('journal: begin', 'log', None)] + [(f'journal: {NAMES[k]}', 'log', k) for k in logged]
    steps += [('journal: COMMIT', 'commit', None)] + [(f'in place: {NAMES[k]}', 'place', k) for k in logged]
    return steps


def run_journal(mode):
    title = {'data': 'data and metadata', 'ordered': 'metadata only, data written first'}[mode]
    steps = journal(mode); print(f'\n{2 if mode == "data" else 3}. Journal ({title}): {len(steps)} writes')
    for crash in range(len(steps) + 1):
        disk, log, committed = copy.deepcopy(OLD), {}, False
        for _, kind, k in steps[:crash]:
            if kind == 'log' and k is not None: log[k] = NEW[k]
            elif kind == 'commit': committed = True
            elif kind == 'place': disk[k] = NEW[k]
        if committed: disk.update(log)                                 # recovery: replay a committed transaction
        done = steps[crash - 1][0] if crash else 'nothing'             # an uncommitted one is thrown away
        print(f'  crash after {done:22s} {"replay " if committed else "discard"}  {verdict(disk)}')


def run_cow():
    """Blocks are never overwritten. One top block says which root is current."""
    disk = {'top': 'root1', 'root1': 'inode1', 'inode1': [4], 4: 'first block', 5: 'JUNK'}
    steps = [('data in free space', 5, 'new data'), ('new inode', 'inode2', [4, 5]), ('new root', 'root2', 'inode2'), ('SWITCH the top block', 'top', 'root2')]
    print(f'\n4. Copy-on-write: {len(steps)} writes (a real tree also copies its free-space records)')
    for crash in range(len(steps) + 1):
        d = {**disk, **{k: v for _, k, v in steps[:crash]}}
        blocks = d[d[d['top']]]                                        # recovery: just follow the top block
        print(f'  crash after {steps[crash - 1][0] if crash else "nothing":22s} no replay  '
              f'{verdict({"inode": blocks, "bitmap": blocks, 4: d[4], 5: d[5]})}')


def count(n):
    full, meta = (1 + 2 + n + 1) + (2 + n), n + (1 + 2 + 1) + 2
    print(f'\nWrites to append {n} blocks (one inode block, one bitmap block)')
    print(f'  journal everything     {1 + 2 + n + 1} in the journal + {2 + n} in place = {full}')
    print(f'  journal metadata only  {n} data + 4 in the journal + 2 in place = {meta}')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0]); p.add_argument('--blocks', type=int, default=100)
    a = p.parse_args(); no_protection(); run_journal('data'); run_journal('ordered'); run_cow(); count(a.blocks)
