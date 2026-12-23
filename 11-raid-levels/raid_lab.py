"""Lose a whole drive and get every byte back.

A lab for Computer Storage 101, episode 11 (RAID Levels Explained). No packages needed:
    python3 raid_lab.py               split a file over four drives, delete one, rebuild it
    python3 raid_lab.py photo.jpg     the same with a copy of your own file
    python3 raid_lab.py --lose 2      delete two drives, and see why one parity block is not enough
    python3 raid_lab.py --write       change one block and count the reads and writes
    python3 raid_lab.py --pairs       lose every possible pair of drives, at each RAID level

The "drives" are ordinary files in a temporary folder, so your own drive is safe. Each holds one block per stripe. The
parity block moves to a different drive in every stripe, as RAID 5 does.
Copyright (c) 2026 Jawbreaker Labs, LLC. MIT license."""
import argparse, hashlib, os, random, tempfile
from itertools import combinations

DRIVES, BLOCK = 4, 4096


def xor(blocks):
    """XOR any number of equal-sized blocks. This one function makes parity and also rebuilds a lost block."""
    total = 0
    for b in blocks: total ^= int.from_bytes(b, 'big')
    return total.to_bytes(len(blocks[0]), 'big')


def parity_drive(stripe): return DRIVES - 1 - stripe % DRIVES
def path(folder, d): return os.path.join(folder, f'drive{d}.img')


def split(data, folder):
    """Write data across the drives, three data blocks and one parity block to a stripe."""
    width = (DRIVES - 1) * BLOCK; files = [open(path(folder, d), 'wb') for d in range(DRIVES)]
    stripes = (len(data) + width - 1) // width
    for s in range(stripes):
        part = data[s * width:(s + 1) * width].ljust(width, b'\0')
        blocks = [part[i:i + BLOCK] for i in range(0, width, BLOCK)]
        blocks.insert(parity_drive(s), xor(blocks))
        for f, b in zip(files, blocks): f.write(b)
    for f in files: f.close()
    return stripes


def join(folder, size):
    """Read the file back, skipping the parity blocks."""
    drives = [open(path(folder, d), 'rb').read() for d in range(DRIVES)]; out = []
    for s in range(len(drives[0]) // BLOCK):
        out += [drives[d][s * BLOCK:(s + 1) * BLOCK] for d in range(DRIVES) if d != parity_drive(s)]
    return b''.join(out)[:size]


def rebuild(folder, lost):
    """Make the lost drive again by XORing the drives that are left."""
    left = [open(path(folder, d), 'rb').read() for d in range(DRIVES) if d != lost]
    with open(path(folder, lost), 'wb') as f: f.write(xor(left))


def digest(b): return hashlib.sha256(b).hexdigest()[:16]


def lose(data, count):
    with tempfile.TemporaryDirectory() as folder:
        stripes = split(data, folder); size = os.path.getsize(path(folder, 0))
        print(f'File: {len(data):,} bytes, checksum {digest(data)}')
        print(f'Split over {DRIVES} drives: {stripes} stripes, {size:,} bytes on each drive')
        gone = random.sample(range(DRIVES), count)
        for d in gone: os.remove(path(folder, d)); print(f'Deleted drive {d}')
        if count > 1:
            print(f'Each stripe is now missing {count} blocks, and has one parity block to solve for them. No rebuild is possible.'); return
        rebuild(folder, gone[0]); back = join(folder, len(data))
        print(f'Rebuilt drive {gone[0]} from the other {DRIVES - 1}')
        print(f'File: {len(back):,} bytes, checksum {digest(back)}  ->  {"IDENTICAL" if back == data else "DIFFERENT"}')


def small_write():
    bits = lambda n: f'{n:04b}'
    a, b, c = 0b1100, 0b1010, 0b1111; p = a ^ b ^ c; new = 0b0110
    print(f'Stripe:  A {bits(a)}   B {bits(b)}   C {bits(c)}   parity {bits(p)}\nChange B to {bits(new)}\n')
    print(f'  read  1  old data    {bits(b)}\n  read  2  old parity  {bits(p)}')
    np = b ^ new ^ p
    print(f'           new parity = {bits(b)} xor {bits(new)} xor {bits(p)} = {bits(np)}')
    print(f'  write 3  new data    {bits(new)}\n  write 4  new parity  {bits(np)}\n')
    print(f'Check with the whole stripe: {bits(a)} xor {bits(new)} xor {bits(c)} = {bits(a ^ new ^ c)}')


def pairs():
    """Four drives. Which pairs of failures does each level survive?"""
    levels = [('RAID 0', 4, lambda g: False), ('RAID 10', 2, lambda g: g not in ((0, 1), (2, 3))),
              ('RAID 5', 3, lambda g: False), ('RAID 6', 2, lambda g: True)]
    every = list(combinations(range(4), 2))
    print('Four drives. RAID 10 mirrors 0 with 1, and 2 with 3.\n\nlevel     space      ' + '  '.join(f'{a}+{b}' for a, b in every) + '   survived')
    for name, space, ok in levels:
        r = [ok(g) for g in every]
        print(f'{name:8s}  {space} drives   ' + '  '.join('ok ' if x else ' - ' for x in r) + f'   {sum(r)} of {len(every)}')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('file', nargs='?'); p.add_argument('--lose', type=int, default=1, choices=range(1, DRIVES + 1))
    p.add_argument('--write', action='store_true'); p.add_argument('--pairs', action='store_true')
    a = p.parse_args()
    if a.write: small_write()
    elif a.pairs: pairs()
    else: lose(open(a.file, 'rb').read() if a.file else os.urandom(3_000_000), a.lose)
