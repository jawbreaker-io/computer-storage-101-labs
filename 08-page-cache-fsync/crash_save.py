#!/usr/bin/env python3
"""Cut the power during a file save, and see which version survives.

Computer Storage 101, episode 8. Linux only. Needs root, because it mounts small test disks:

    sudo python3 crash_save.py            the four steps of a safe save, a few seconds
    sudo python3 crash_save.py --watch    also follows two saves with no fsync, about 90 seconds

How it works. The script makes a small ext4 file system inside an ordinary file, and saves essay.txt on it.
At each step it copies that file. The copy holds only what the kernel has sent to the disk so far, so it is
the disk you would find after a power cut at that moment. Then it mounts the copy and reads what is there.

It works in a temporary folder and touches no real disk. It can't model a drive that loses its own cache.
Your timings may differ: they depend on the file system, its options and the kernel's settings.
"""
import collections, os, shutil, subprocess, sys, tempfile, time

OLD, NEW = b'old version\n' * 4000, b'new version\n' * 5000


def sh(*args):
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL)


class Disk:
    """A 64 MB ext4 file system in a file, with a finished, saved essay.txt on it."""

    def __init__(self, folder, options='loop'):
        self.img, self.dir, self.options = f'{folder}/disk.img', f'{folder}/disk', options
        self.copy, self.after = f'{folder}/crashed.img', f'{folder}/crashed'
        os.makedirs(self.dir, exist_ok=True)
        os.makedirs(self.after, exist_ok=True)

    def __enter__(self):
        with open(self.img, 'wb') as f:
            f.truncate(64 << 20)
        sh('mkfs.ext4', '-q', '-F', self.img)
        sh('mount', '-o', self.options, self.img, self.dir)
        with open(f'{self.dir}/essay.txt', 'wb') as f:
            f.write(OLD)
        sh('sync', '-f', self.dir)      # only this disk, so other work can't disturb the test
        return self

    def __exit__(self, *exc):
        sh('umount', self.dir)

    def cut_power(self):
        """What would be on the disk if the power failed right now?"""
        shutil.copyfile(self.img, self.copy)
        sh('mount', '-o', 'loop', self.copy, self.after)      # ext4 repairs itself from its journal here
        try:
            return {n: describe(f'{self.after}/{n}') for n in ('essay.txt', 'essay.tmp')}
        finally:
            sh('umount', self.after)

    def write_tmp(self):
        fd = os.open(f'{self.dir}/essay.tmp', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
        os.write(fd, NEW)
        return fd

    def rename(self):
        os.rename(f'{self.dir}/essay.tmp', f'{self.dir}/essay.txt')

    def fsync_folder(self):
        fd = os.open(self.dir, os.O_RDONLY)
        os.fsync(fd)
        os.close(fd)


def describe(path):
    if not os.path.exists(path):
        return 'missing'
    with open(path, 'rb') as f:
        data = f.read()
    return {OLD: 'old, complete', NEW: 'new, complete', b'': 'EMPTY', bytes(len(NEW)): 'ALL ZEROS'}.get(data, 'DAMAGED')


def show(step, seen):
    print(f"  {step:32s} essay.txt: {seen['essay.txt']:15s} essay.tmp: {seen['essay.tmp']}")


def safe_save(folder):
    print('A safe save, with the power cut after each step')
    with Disk(folder) as d:
        show('before the save', d.cut_power())
        fd = d.write_tmp()
        show('1. write a temporary file', d.cut_power())
        os.fsync(fd)
        os.close(fd)
        show('2. fsync it', d.cut_power())
        d.rename()
        show('3. rename it over the old file', d.cut_power())
        d.fsync_folder()
        show('4. fsync the folder', d.cut_power())


def skip_step_two(folder, runs=20):
    """The same save without the first fsync. ext4 spots this mistake and tries to cover for it, unless told not to."""
    for options, name in (('loop', "ext4's safety net on"), ('loop,noauto_da_alloc', "ext4's safety net off")):
        seen = collections.Counter()
        for _ in range(runs):
            with Disk(folder, options) as d:
                os.close(d.write_tmp())
                d.rename()
                d.fsync_folder()
                seen[d.cut_power()['essay.txt']] += 1
        print(f'  {name:24s}', ', '.join(f'{what}: {n} of {runs}' for what, n in seen.most_common()))


def watch(folder, replace, options='loop', seconds=45):
    """Save with no fsync at all, then keep cutting the power to see what is on the disk as time passes."""
    with Disk(folder, options) as d:
        os.close(d.write_tmp())
        if replace:
            d.rename()
        name, last, t0 = 'essay.txt' if replace else 'essay.tmp', None, time.time()
        while (now := time.time() - t0) < seconds:
            seen = d.cut_power()[name]
            if seen != last:
                print(f'  {now:5.1f} s after the save: {seen}')
                last = seen
            time.sleep(0.5)


if __name__ == '__main__':
    if os.geteuid() != 0:
        sys.exit('This lab mounts test disks, so it needs root: sudo python3 crash_save.py')
    with tempfile.TemporaryDirectory() as folder:
        safe_save(folder)
        print('\nThe same save with step 2 left out, power cut at the end')
        skip_step_two(folder)
        if '--watch' in sys.argv:
            print('\nA brand new file, no fsync')
            watch(folder, replace=False)
            print("\nReplacing a file, no fsync, ext4's safety net off")
            watch(folder, replace=True, options='loop,noauto_da_alloc')
