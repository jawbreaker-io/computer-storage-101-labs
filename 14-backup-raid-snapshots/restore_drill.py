#!/usr/bin/env python3
"""Back up a folder, lose it, restore it, and time the whole job.

    python3 restore_drill.py                      # makes a 500 MB practice folder
    python3 restore_drill.py --mb 2000            # a bigger one
    python3 restore_drill.py --folder ~/Pictures  # practises on a copy of your folder; the original is only read
    python3 restore_drill.py --to /media/usb      # puts the backup on another drive, which is the honest test

It needs only Python 3. Everything it writes or deletes is inside temporary folders that it makes itself."""
import argparse, hashlib, os, shutil, sys, tempfile, time


def files(root):
    for d, _, names in os.walk(root):
        for n in names:
            p = os.path.join(d, n)
            if os.path.isfile(p) and not os.path.islink(p): yield os.path.relpath(p, root), p


def checksums(root):
    out = {}
    for rel, p in files(root):
        h = hashlib.sha256()
        with open(p, 'rb') as f:
            while b := f.read(1 << 20): h.update(b)
        out[rel] = h.hexdigest()
    return out


def flush():
    if hasattr(os, 'sync'): os.sync()      # so the time includes reaching the drive


def step(name, fn):
    t = time.perf_counter(); r = fn(); s = time.perf_counter() - t; print(f'{name:28s}{s:9.2f} s', flush=True); return r, s


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument('--mb', type=int, default=500); a.add_argument('--folder'); a.add_argument('--to'); a = a.parse_args()
    work = tempfile.mkdtemp(prefix='restore-drill-'); away = tempfile.mkdtemp(prefix='restore-drill-backup-', dir=a.to)
    try:
        live, back = os.path.join(work, 'live'), os.path.join(away, 'backup')
        if a.folder: shutil.copytree(os.path.expanduser(a.folder), live, symlinks=True)
        else:
            os.makedirs(live)
            for i in range(max(1, a.mb // 5)):
                with open(os.path.join(live, f'file-{i:04d}.bin'), 'wb') as f: f.write(os.urandom(5_000_000))
        flush(); size = sum(os.path.getsize(p) for _, p in files(live)); n = sum(1 for _ in files(live))
        if not size: sys.exit('That folder has no files in it.')
        print(f'{n} files, {size / 1e6:,.0f} MB\n')
        before, _ = step('take checksums', lambda: checksums(live))
        step('back up', lambda: (shutil.copytree(live, back, symlinks=True), flush()))
        step('lose the folder', lambda: shutil.rmtree(live))
        _, restore = step('restore', lambda: (shutil.copytree(back, live, symlinks=True), flush()))
        after, check = step('check every file', lambda: checksums(live))
        same = sum(after.get(k) == v for k, v in before.items()); total = restore + check
        print(f'\n{same} of {len(before)} files came back identical')
        print(f'recovery time: {total:.2f} s (restore + check)')
        print(f'at this speed, 1 TB would take about {total * 1e12 / size / 3600:.1f} hours')
        print('A real recovery also needs time to notice, decide, and find a working machine.')
        return 0 if same == len(before) else 1
    finally:
        shutil.rmtree(work); shutil.rmtree(away)


if __name__ == '__main__': sys.exit(main())
