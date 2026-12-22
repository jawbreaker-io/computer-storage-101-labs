"""Lab for "The Memory Hierarchy Explained" (Computer Storage 101, episode 1): see caching with your own files.

Part 1 reads a file twice. The first read comes from the drive, and the operating system keeps a copy in spare memory,
so the second read never touches the drive. Part 2 reads random 4 KB blocks, mixing hits and misses, and compares the
average time with the formula from the video: average = hit time + miss rate x miss penalty.

    python3 read_twice.py                 makes a 1 GB test file, uses it and deletes it (needs 1 GB of free disk)
    python3 read_twice.py big_file.iso    uses a file you already have; it is only read, never changed

Linux gives the cleanest result, because the script can ask the system to forget the file first (posix_fadvise).
On macOS run `sudo purge` first and then pass your own file; on Windows, restart first and then pass your own file."""
import os, random, sys, time

BLOCK = 4096
CAN_FORGET = hasattr(os, 'posix_fadvise')

def forget(fd):
    """Ask Linux to drop this file's pages from memory. Returns False where that isn't possible."""
    if not CAN_FORGET: return False
    os.fsync(fd) if os.access(PATH, os.W_OK) and MADE else None
    os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED); return True

def read_all(fd):
    os.lseek(fd, 0, os.SEEK_SET); n = 0; t = time.perf_counter()
    while True:
        b = os.read(fd, 1 << 20)
        if not b: break
        n += len(b)
    return n, time.perf_counter() - t

def time_blocks(fd, offsets):
    """Average nanoseconds to read one 4 KB block at each offset."""
    t = time.perf_counter_ns()
    for o in offsets: os.lseek(fd, o, os.SEEK_SET); os.read(fd, BLOCK)
    return (time.perf_counter_ns() - t) / len(offsets)

MADE = len(sys.argv) < 2
PATH = 'read_twice_test.bin' if MADE else sys.argv[1]
if MADE:
    if os.path.exists(PATH): sys.exit(PATH + ' already exists; move it away first')
    print('Making a 1 GB test file...')
    with open(PATH, 'wb') as f:
        for _ in range(1024): f.write(os.urandom(1 << 20))
try:
    fd = os.open(PATH, (os.O_RDWR if MADE else os.O_RDONLY) | getattr(os, 'O_BINARY', 0)); size = os.path.getsize(PATH)
    if size < 64 << 20: sys.exit('Use a file of at least 64 MB, or the timings are mostly noise.')
    clean = forget(fd)
    n, a = read_all(fd); n, b = read_all(fd)
    print(f'\nPart 1: read {n / 1e9:.2f} GB twice')
    print(f'  first read   {a:7.3f} s  {n / a / 1e9:6.2f} GB/s' + ('' if clean else '   (may already be partly in memory)'))
    print(f'  second read  {b:7.3f} s  {n / b / 1e9:6.2f} GB/s   {a / b:.1f} times faster')
    if clean:
        rng = random.Random(1); blocks = size // BLOCK
        if hasattr(os, 'POSIX_FADV_RANDOM'): os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_RANDOM)   # no read-ahead, so a miss is one block
        # the first quarter of the file goes in memory; blocks from the rest are misses, each used only once
        hot = blocks // 4; cold = rng.sample(range(hot, blocks), min(4000, (blocks - hot) // 8))
        def warm():
            forget(fd); os.lseek(fd, 0, os.SEEK_SET)
            for _ in range(hot * BLOCK >> 20): os.read(fd, 1 << 20)
        warm(); hits = [rng.randrange(hot) * BLOCK for _ in range(20000)]
        hit = time_blocks(fd, hits); miss = time_blocks(fd, [c * BLOCK for c in cold[:1000]])
        print(f'\nPart 2: random 4 KB blocks\n  hit {hit:,.0f} ns, miss {miss:,.0f} ns\n  hit rate   measured      formula')
        used = 1000
        for rate in (0.9, 0.99, 0.999):
            n = 10000; m = round(n * (1 - rate)); seq = [c * BLOCK for c in cold[used:used + m]] + [rng.randrange(hot) * BLOCK for _ in range(n - m)]; used += m; rng.shuffle(seq)
            print(f'  {rate:7.1%}  {time_blocks(fd, seq):8,.0f} ns  {hit + (1 - rate) * (miss - hit):8,.0f} ns')
finally:
    try: os.close(fd)
    except NameError: pass
    if MADE and os.path.exists(PATH): os.remove(PATH)
