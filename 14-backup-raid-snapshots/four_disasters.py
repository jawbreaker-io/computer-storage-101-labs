#!/usr/bin/env python3
"""Put four kinds of protection through four disasters, and count the files that come back.

    sudo python3 four_disasters.py

A small shop has 200 order files when its nightly copies are made. 40 more orders arrive during the day. Then something
goes wrong. Each setup is built fresh for each disaster:

    mirror    two disks that hold the same data (Btrfs RAID 1)
    sync      one disk, and a second in another building that repeats every change within moments
    snapshot  one disk, with a read-only snapshot on that same disk
    backup    one disk, and a nightly copy on a second disk that is then unplugged and taken elsewhere

It works only on disk images that it makes in a temporary folder, so your own drives are safe. Needs Linux, root (to
mount the images), Python 3, btrfs-progs and rsync."""
import hashlib, os, shutil, subprocess, sys, tempfile

NIGHT, DAY = 200, 40                       # files at the time of the nightly copy, and files added after it
SETUPS = ('mirror', 'sync', 'snapshot', 'backup')
DISASTERS = ('dead disk', 'bad delete', 'ransomware', 'fire')


def run(*cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)


class Disk:
    """A disk image attached as a block device."""
    def __init__(self, folder, name):
        self.img = os.path.join(folder, name + '.img'); self.dev = None
        with open(self.img, 'wb') as f: f.truncate(256 << 20)
        self.dev = subprocess.run(['losetup', '-f', '--show', self.img], check=True, capture_output=True, text=True).stdout.strip()

    def destroy(self):
        """The disk is gone: overwrite every block of it with zeros."""
        with open(self.dev, 'r+b', buffering=0) as f:
            for _ in range(256): f.write(bytes(1 << 20))
            os.fsync(f.fileno())

    def detach(self):
        if self.dev: subprocess.run(['losetup', '-d', self.dev]); self.dev = None


class World:
    """One setup, built fresh, with its disks."""
    def __init__(self, folder, setup):
        self.folder, self.setup, self.mounted, self.want = folder, setup, set(), {}
        self.main = Disk(folder, 'main'); self.second = None if setup == 'snapshot' else Disk(folder, 'second')
        if setup == 'mirror': run('mkfs.btrfs', '-q', '-m', 'raid1', '-d', 'raid1', self.main.dev, self.second.dev)
        else:
            run('mkfs.btrfs', '-q', self.main.dev)
            if self.second: run('mkfs.btrfs', '-q', self.second.dev)
        self.live = self.mount(self.main, 'live', *(['-o', f'device={self.second.dev}'] if setup == 'mirror' else []))
        run('btrfs', '-q', 'subvolume', 'create', f'{self.live}/orders')
        self.orders = f'{self.live}/orders'
        if setup == 'sync': self.copy = self.mount(self.second, 'copy')

    def mount(self, disk, name, *opts):
        path = os.path.join(self.folder, name); os.makedirs(path, exist_ok=True)
        run('mount', *opts, disk.dev, path); self.mounted.add(path); return path

    def unmount(self, path):
        if path in self.mounted: run('umount', path); self.mounted.discard(path)

    def add(self, first, count):
        for i in range(first, first + count):
            data = os.urandom(20000); self.want[f'order-{i:03d}.txt'] = hashlib.sha256(data).digest()
            with open(f'{self.orders}/order-{i:03d}.txt', 'wb') as f: f.write(data)
        self.sync_now()

    def sync_now(self):
        """The sync tool repeats whatever happened on the live disk, deletions included."""
        if self.setup == 'sync': run('rsync', '-a', '--checksum', '--delete', f'{self.orders}/', f'{self.copy}/')

    def nightly(self):
        if self.setup == 'snapshot': run('btrfs', '-q', 'subvolume', 'snapshot', '-r', self.orders, f'{self.live}/snap')
        if self.setup == 'backup':
            away = self.mount(self.second, 'away'); run('rsync', '-a', f'{self.orders}/', f'{away}/'); self.unmount(away)   # and unplug it

    def strike(self, disaster):
        if disaster == 'bad delete':
            for n in os.listdir(self.orders): os.unlink(f'{self.orders}/{n}')
            self.sync_now()
        elif disaster == 'ransomware':     # it runs with admin rights, so it removes the snapshots first, then scrambles the files
            if self.setup == 'snapshot': run('btrfs', '-q', 'subvolume', 'delete', f'{self.live}/snap')
            for n in os.listdir(self.orders):
                with open(f'{self.orders}/{n}', 'r+b') as f: size = len(f.read()); f.seek(0); f.write(os.urandom(size))
            self.sync_now()
        else:                              # a dead disk takes the main disk; a fire takes every disk in the building
            self.unmount(self.live); self.main.destroy()
            if disaster == 'fire' and self.setup == 'mirror': self.second.destroy()

    def places(self):
        """Every place someone would look for the files afterwards."""
        if self.live in self.mounted:
            yield self.orders
            if self.setup == 'snapshot': yield f'{self.live}/snap'
        elif self.setup == 'mirror':       # start the mirror with one disk missing
            path = os.path.join(self.folder, 'rescue'); os.makedirs(path, exist_ok=True)
            if subprocess.run(['mount', '-o', 'degraded', self.second.dev, path], stderr=subprocess.DEVNULL).returncode == 0:
                self.mounted.add(path); yield f'{path}/orders'
        if self.setup == 'sync': yield self.copy
        if self.setup == 'backup': yield self.mount(self.second, 'away')

    def recovered(self):
        best = 0
        for p in self.places():
            if not os.path.isdir(p): continue
            good = sum(os.path.exists(f'{p}/{n}') and hashlib.sha256(open(f'{p}/{n}', 'rb').read()).digest() == h for n, h in self.want.items())
            best = max(best, good)
        return best

    def close(self):
        for p in list(self.mounted): subprocess.run(['umount', p])
        for d in (self.main, self.second):
            if d: d.detach()


def trial(setup, disaster):
    folder = tempfile.mkdtemp(prefix='disaster-'); w = None
    try:
        w = World(folder, setup)
        w.add(0, NIGHT); w.nightly(); w.add(NIGHT, DAY); os.sync()
        w.strike(disaster); return w.recovered()
    finally:
        if w: w.close()
        shutil.rmtree(folder)


if __name__ == '__main__':
    if os.geteuid() != 0: sys.exit('Run it with sudo: it has to mount small disk images.')
    missing = [c for c in ('mkfs.btrfs', 'btrfs', 'rsync', 'losetup') if not shutil.which(c)]
    if missing: sys.exit('Please install: ' + ', '.join(missing))
    print(f'Good files that came back, of {NIGHT + DAY} ({NIGHT} at the nightly copy, {DAY} added after it)\n')
    print(f'{"":10s}' + ''.join(f'{d:>13s}' for d in DISASTERS))
    for s in SETUPS: print(f'{s:10s}' + ''.join(f'{trial(s, d):13d}' for d in DISASTERS), flush=True)
