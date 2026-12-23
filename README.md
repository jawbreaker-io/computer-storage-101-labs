# Computer Storage 101 labs

Small programs to run alongside the Computer Storage 101 videos. The Python labs need Python 3 and nothing else.

## Episode 1: the memory hierarchy

**Read a file twice.** The first read comes from the drive. The second comes from memory, because the operating system kept a copy.

```
cd 01-memory-hierarchy
python3 read_twice.py
```

This makes a 1 GB test file in the current folder and deletes it at the end. To use a large file you already have, pass its name: `python3 read_twice.py big_file.iso`. The script only reads it. Linux gives the cleanest result. The notes at the top of the script cover macOS and Windows.

**Add up a grid by rows, then by columns.** The sum is the same, but the time is not. You need a C compiler and about 400 MB of free memory.

```
cd 01-memory-hierarchy
cc -O1 rows_cols.c -o rows_cols
./rows_cols
```

## Episode 5: SSD controllers

**A flash translation layer simulator.** It shows how spare space changes write amplification.

```
cd 05-ssd-controllers
python3 ftl_sim.py             # write amplification against spare space
python3 ftl_sim.py --example   # the worked example from the video
python3 ftl_sim.py --trim      # deleted data, with and without TRIM
```

The first and last take up to about half a minute each.

Things to try:

- Change the spare space values in `main()` and watch the number move.
- Make a few pages far busier than the rest, and see what happens.

## Episode 7: file systems

**Count the reads.** The script builds a real 16 MB ext4 disk inside a file, then opens a file on it by hand and prints every block it reads. It needs Linux and `mke2fs`, which comes with most distributions in the `e2fsprogs` package. It does not need root, and it does not touch your own disks.

```
cd 07-file-systems
python3 five_reads.py                             # /foo/bar
python3 five_reads.py /home/sam/photos/cat.jpg   # the one to try yourself
```

Things to try:

- Before you run the second command, count the reads yourself: two for each folder, and one for the file.
- Several inodes share a block here. How many different blocks did the five reads touch?

## Episode 8: page cache and fsync

**Cut the power during a save.** The script saves a file in four steps on a small test disk, takes a copy of that disk after each step, and shows which version survives in the copy. It needs Linux, Python 3 and `e2fsprogs`, and it needs root to mount the test disk. It works in a temporary folder and does not touch your own disks.

```
cd 08-page-cache-fsync
sudo python3 crash_save.py            # the safe save, a few seconds
sudo python3 crash_save.py --watch    # also follows two saves with no fsync, about 90 seconds
```

**Time the cost of a sync.**

```
dd if=/dev/zero of=test.bin bs=4k count=10000
dd if=/dev/zero of=test.bin bs=4k count=10000 oflag=dsync
rm test.bin
```

Things to try:

- Before you run the script, write down which version you expect after each step.
- Take out the first fsync and run it again. ext4 often covers for you, so try it more than once.

## Episode 9: journaling and copy-on-write

**Crash a save at every step.** The simulator appends one block to a file on a toy drive, cuts the power at every possible point, and prints what survives. It does this with no protection, with two kinds of journal and with copy-on-write. It runs anywhere Python does and writes nothing to your drive.

```
cd 09-crash-consistency
python3 crash_sim.py                # every design, every crash point
python3 crash_sim.py --blocks 500   # count the writes for a bigger append
```

Things to try:

- Before you read the first table, pick the one crash you think does the most harm.
- In the metadata-only journal, move the data write after the commit and run it again. What does the file contain?

## Episode 10: deleting files

**Delete the same photo twice.** The first time, it stops where a hard drive would. The second time, it also sends TRIM, as for an SSD. After each step the script reads the raw disk and counts how many of the photo's blocks are left.

```
cd 10-deleting-files
sudo bash delete_lab.sh             # makes its own stand-in photo
sudo bash delete_lab.sh photo.jpg   # or use a copy of yours
```

It needs Linux, `e2fsprogs`, `util-linux` and Python 3. It works only on a 64 MB disk image that it makes in a temporary folder, and it needs `sudo` to mount that image. Your own drive and your photo are not changed.

Your timings will differ from the ones in the videos. They depend on your computer.

## License

[MIT](LICENSE)
