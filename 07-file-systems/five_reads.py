#!/usr/bin/env python3
"""Count the reads it takes to open a file, on a real (but tiny) ext4 disk image.

Computer Storage 101, episode 7: How File Systems Work.

The script makes a 16 MB image file with mke2fs, then finds a path in it the way a file system does: root inode, root
list, next inode, next list, and so on. It prints every block it reads. Nothing outside a temporary folder is touched,
no drive is opened, and you don't need to be root.

    python3 five_reads.py                          opens /foo/bar
    python3 five_reads.py /home/sam/photos/cat.jpg

Needs Linux, Python 3 and mke2fs (part of e2fsprogs, which most distributions install by default)."""
import os, shutil, struct, subprocess, sys, tempfile


class Disk:
    """A disk image that reports every block it is asked for."""

    def __init__(self, path):
        self.f, self.reads = open(path, 'rb'), 0
        self.f.seek(1024)                                  # the superblock always starts 1,024 bytes in
        sb = self.f.read(1024)
        assert struct.unpack_from('<H', sb, 56)[0] == 0xEF53, 'not an ext4 image'
        self.block = 1024 << struct.unpack_from('<I', sb, 24)[0]
        self.per_group = struct.unpack_from('<I', sb, 40)[0]
        self.inode_size = struct.unpack_from('<H', sb, 88)[0]
        desc_size = struct.unpack_from('<H', sb, 254)[0] or 32
        # The group descriptors say where each part of the inode table starts. They are loaded with the superblock.
        self.f.seek(self.block * (2 if self.block == 1024 else 1))
        self.table = struct.unpack_from('<I', self.f.read(desc_size), 8)[0]

    def read(self, n, why):
        self.reads += 1
        print(f'  read {self.reads}: block {n:<6} {why}')
        self.f.seek(n * self.block)
        return self.f.read(self.block)

    def inode(self, number, name):
        """Find an inode with a sum, not a search. This small image has one block group."""
        assert number <= self.per_group, 'this script handles one block group only'
        at = (number - 1) * self.inode_size                # ext4 counts inodes from 1
        data = self.read(self.table + at // self.block, f'inode {number}, the record for {name}')
        return data[at % self.block:][:self.inode_size]


def first_block(inode):
    """The first data block, from the extent list inside the inode."""
    magic, entries, _, depth = struct.unpack_from('<HHHH', inode, 40)
    assert magic == 0xF30A and depth == 0 and entries, 'expected a short extent list'
    return struct.unpack_from('<I', inode, 40 + 12 + 8)[0]


def entries(block):
    """The (name, inode number) pairs in one block of a folder."""
    at = 0
    while at < len(block):
        number, length, name_len = struct.unpack_from('<IHB', block, at)
        if number and name_len:
            yield block[at + 8:at + 8 + name_len].decode(), number
        at += length


def open_path(disk, path):
    number, name = 2, '/'                                  # the root folder is always inode 2
    for part in path.strip('/').split('/'):
        inode = disk.inode(number, name)
        names = dict(entries(disk.read(first_block(inode), f'the list inside {name}')))
        print('          ' + ', '.join(f'{k} = {v}' for k, v in names.items()))
        number, name = names[part], part
    return disk.inode(number, name)


def main():
    path = os.path.normpath('/' + (sys.argv[1] if len(sys.argv) > 1 else 'foo/bar').lstrip('/'))
    if path == '/' or not shutil.which('mke2fs', path=os.environ.get('PATH', '') + ':/sbin:/usr/sbin'):
        sys.exit('Give a path to a file, and install e2fsprogs if mke2fs is missing.')
    with tempfile.TemporaryDirectory() as tmp:
        tree, image = os.path.join(tmp, 'tree'), os.path.join(tmp, 'disk.img')
        file = tree + path
        os.makedirs(os.path.dirname(file))
        with open(file, 'w') as f:
            f.write('Hello from ' + path + '\n')
        with open(image, 'wb') as f:
            f.truncate(16 * 2 ** 20)
        env = dict(os.environ, PATH=os.environ.get('PATH', '') + ':/sbin:/usr/sbin')
        subprocess.run(['mke2fs', '-q', '-t', 'ext4', '-b', '4096', '-I', '256', '-d', tree, image], check=True, env=env)
        disk = Disk(image)
        print(f'Opening {path}')
        inode = open_path(disk, path)
        opened = disk.reads
        data = disk.read(first_block(inode), 'the first block of your file')
        print(f'\n{opened} reads to open it, then 1 for the data: {data[:60].split(chr(10).encode())[0].decode()!r}')
        folders = path.count('/')
        print(f'The rule: 2 x {folders} folders + 1 = {2 * folders + 1}')


if __name__ == '__main__':
    main()
