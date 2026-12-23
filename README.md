# Computer Storage 101 labs

Small programs to run alongside the Computer Storage 101 videos, and the Storage Algorithms 201 deep dives for software engineers. The Python labs need Python 3 and nothing else.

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

## Episode 11: RAID

**Lose a whole drive and get every byte back.** The script splits a file over four "drives" the way RAID 5 does, deletes one, rebuilds it from the other three and compares checksums. It runs anywhere Python does. The drives are ordinary files in a temporary folder, so your own drive and your file are not changed.

```
cd 11-raid-levels
python3 raid_lab.py              # random data, one drive lost
python3 raid_lab.py photo.jpg    # the same with your own file
python3 raid_lab.py --lose 2     # two drives lost, and why it gives up
python3 raid_lab.py --write      # one small write, step by step
python3 raid_lab.py --pairs      # which levels survive which two drives
```

Things to try:

- Work out the new parity for `--write` by hand before you run it.
- The rebuild is one call to `xor`. Where does the code know which drive was lost?

## Episode 12: block, file and object storage

**Change one byte, three ways.** The script starts three small practice servers on your own computer: one takes block numbers, one takes paths and one takes keys over HTTP. It saves an 8 MB photo in each, changes one byte, renames a folder, and counts every request and every byte. It runs anywhere Python does.

```
cd 12-block-file-object
python3 block_file_object.py           # save, change one byte, rename a folder
python3 block_file_object.py --clash   # two computers share one block volume
```

Things to try:

- Before you run it, guess which one needs the most requests to rename a folder of 100 files.
- Set `FOLDER_FILES = 10` and run it again. Which row changes?

## Episode 13: erasure coding

**Lose every possible set of pieces.** The script builds the codes from the video, including a small Reed-Solomon code, then removes every possible set of pieces and tries to rebuild the data. It ends with a table that compares three full copies with 4 + 2, 10 + 4 and 17 + 3. It runs anywhere Python does and writes nothing to your drive.

```
cd 13-erasure-coding
python3 erasure_lab.py               # every demo and the comparison table
python3 erasure_lab.py --code 6 3    # test a code of your own
python3 erasure_lab.py --chance 1    # a 1% chance that a piece fails before repair
```

Things to try:

- Before you run it, work out the extra space for 4 + 2 and 10 + 4.
- You have three buildings and a 6 + 3 code. How many pieces go in each, and what is left if one building goes dark?

## Episode 14: backup, RAID and snapshots

**Time your own restore.** The first script makes a practice folder, backs it up, deletes it, brings it back, checks every file and tells you how long that took. It runs anywhere Python does, and it only deletes its own practice copy.

```
cd 14-backup-raid-snapshots
python3 restore_drill.py                      # a 500 MB practice folder
python3 restore_drill.py --folder ~/Pictures  # practise on a copy of your own folder
python3 restore_drill.py --to /media/usb      # put the backup on another drive
```

**Run the four disasters.** The second script puts 240 small files behind a mirror, a sync, a snapshot and a backup. Then it runs a dead disk, a bad delete, ransomware and a fire against each one, and counts the files that come back.

```
sudo python3 four_disasters.py
```

It needs Linux, `btrfs-progs`, `rsync` and Python 3. It works only on small disk images in a temporary folder, and it needs `sudo` to mount them. Your own drive is not changed.

Things to try:

- Cover the results and predict all sixteen numbers first.
- Run the drill with `--to` and a USB drive. How long would your whole computer take at that speed?

## Storage Algorithms 201, episode 1: B+ trees

**Build a B+ tree and race a split.** The script grows a tree page by page, then reads it while pages are splitting, with and without the links between pages. It also counts what random keys do to page fill and to a small cache. It runs anywhere Python does and writes nothing to your drive.

```
cd 201-01-b-plus-trees
python3 btree.py --example   # eleven keys in tiny pages, and every split on the way
python3 btree.py --fanout    # how many rows each extra level can reach
python3 btree.py --race      # read during a split, with and without right-links
python3 btree.py --fill      # sorted keys against random keys: how full are the pages?
python3 btree.py --cache     # the same keys with a small cache: how many page reads?
```

**Try it on a real PostgreSQL.** The second script fills two tables, one with random UUIDs and one with ordered ones, then compares index size, levels and log. Use a test server that you own, with nothing else running on it. It needs PostgreSQL 14 or later and a superuser. The full run takes a few minutes and about 2.5 GB of disk, and it drops its own schema at the end.

```
psql -v rows=1000000 -f random_keys.sql   # a quick look
psql -f random_keys.sql                   # ten million rows, as in the video
```

Things to try:

- Before you run `--example`, work out how many pages the last insert has to write.
- Run `python3 btree.py --fill --key-bytes 100`. What happens to the number of levels, and why?

## Storage Algorithms 201, episode 2: write-ahead logging

**Build a write-ahead log, then crash it at every byte.** The script keeps account balances in 8 KB pages, logs every payment first, and recovers with redo. It cuts the log after each byte and checks every balance, measures group commit with a flush that takes 1 ms, tears a page in half, counts what full-page copies cost, and shows why a failed fsync must not be tried again. The disk is simulated, except with `--real`, which flushes a temporary file on your own disk.

```
cd 201-02-write-ahead-log
python3 wal.py              # all five tests, in about 20 seconds
python3 wal.py --crash      # only the crash test
python3 wal.py --real       # group commit again, on your own disk
```

Things to try:

- Delete the two lines that compare the page's number with the record's (`if page[0] >= lsn:` and its `return`), then run `--crash`. Why is the grand total still right?
- Before you run `--group`, guess how many of 50 sessions share one flush.

## Storage Algorithms 201, episode 3: LSM trees

**Build a small LSM tree.** The script has a log, a table in memory, sorted files and a merge, in under 300 lines. It runs anywhere Python does, and it works in a temporary folder. It has no manifest, so do not keep real data in it.

```
cd 201-03-lsm-trees
python3 lsm.py --example   # one key: write, overwrite, delete, and what each read costs
python3 lsm.py --writes    # bytes written, against updating 8 KB pages in place
python3 lsm.py --queue     # a queue, and the deleted records a scan has to cross
python3 lsm.py --crash     # lose power halfway through a log record, then recover
```

Things to try:

- Before you run `--example`, count the records on disk for the key before the merge and after it.
- Change the size of the table in memory. What happens to the bytes written, and to the cost of a read?

## Storage Algorithms 201, episode 4: LSM compaction

**Merge the same LSM tree three ways.** `compaction.py` adds levels to the tree from episode 3, then runs leveled, tiered and hybrid compaction on the same writes. It counts how often each byte is written, how many files a read checks and how much disk is used, and it shows merging fall behind until writes stop. It needs only Python and works in a temporary folder. Don't keep real data in it.

```
cd 201-04-lsm-compaction
python3 compaction.py            # every demo, in about three minutes
python3 compaction.py --costs    # write, read and space costs of each strategy
python3 compaction.py --stall    # limit the disk, and watch level 0 fill up
```

`lsm.py` in this folder is a copy of the script from episode 3, so the lab runs on its own.

Things to try:

- Change leveled so each level is 4 times the size of the one above, not 10: set `fanout, trigger = 4, 4`. Guess what happens to the writes, then run `--costs`.

## Storage Algorithms 201, episode 5: Bloom and Ribbon filters

**Build both filters and measure them.** The script builds a Bloom filter and a small Ribbon filter, checks their error rates against the formula, and counts the file reads they save. The last test simulates filters that outgrow the cache. It runs anywhere Python does and writes nothing to your drive.

```
cd 201-05-bloom-filters
python3 filters.py             # all five tests, about half a minute
python3 filters.py --formula   # measured false positives, against the formula
python3 filters.py --blocked   # what keeping each key in one cache line costs
python3 filters.py --ribbon    # a Ribbon filter against a Bloom filter
python3 filters.py --files     # file reads for a missing key, with and without filters
python3 filters.py --cache     # what happens when the filters outgrow the cache
```

Things to try:

- Before you run `--formula`, work out the error rate for 10 bits and 7 probes by hand.
- Build a filter for 100,000 keys, then add a million. What does it say about a key you never added?

## Storage Algorithms 201, episode 6: Cache eviction beyond LRU

**Replay one trace through six eviction policies.** The script holds LRU, CLOCK, ARC, W-TinyLFU, S3-FIFO and SIEVE in about 400 lines, plus the best possible policy to compare them with. It shows what a loop and a table scan do to each one, counts the hits that have to change a shared list, and runs the read-twice pattern that beats the newer policies. It needs only Python and writes nothing to your drive.

```
cd 201-06-cache-eviction
python3 cache_lab.py                       # every demo
python3 cache_lab.py --loop                # the five-page loop from the video
python3 cache_lab.py --scan                # what a full scan leaves behind
python3 cache_lab.py --trace my_keys.txt   # your own trace, one key on each line
```

Things to try:

- Before you run `--loop`, guess which policies get any hits. Then make the loop bigger and guess again.
- Log the keys your own app asks its cache for, and replay them with `--trace`. Which policy wins, and by how many misses?

## Storage Algorithms 201, episode 7: LZ4 and Zstandard

**Build a working LZ4 compressor, then see what Zstandard adds.** The script writes the real LZ4 block format, so the real library can read its output. It shows every step for four short lines of text, compares its sizes with real LZ4 and Zstandard, looks at the bytes LZ4 leaves behind, and packs 10,000 small records alone, in blocks and with a dictionary. It writes nothing to your drive.

```
cd 201-07-lz4-zstandard
pip install lz4 zstandard        # only for the comparisons
python3 tinylz4.py               # every demo, in a few seconds
python3 tinylz4.py --example     # the four lines from the video
python3 tinylz4.py yourfile      # compress your own file and check it comes back
```

Things to try:

- Change `HASH_BITS` from 12 to 8, then run `--compare`. How much bigger is the output?
- Before you run `--load`, work out which one loads 1 GB first from a disk that reads 100 MB/s.

## Storage Algorithms 201, episode 8: how Parquet encodes data

**Build Parquet's encodings by hand, then check them against real files.** The script turns 24 rows into six bytes, stores a million country names four ways, shrinks timestamps by keeping only the gaps, counts the pages a filter has to read, and fills up a dictionary. It decodes everything again to check it. With `--real` it writes the same columns with PyArrow and compares the sizes, using a temporary folder.

```
cd 201-08-parquet-encoding
python3 parquet_lab.py               # every demo, in under a minute
python3 parquet_lab.py --example     # the 24 rows from the video
pip install pyarrow                  # only for the comparison
python3 parquet_lab.py --real        # the same columns in real Parquet files
```

Things to try:

- Change `MIN_RUN` from 8 to 2, then run `--columns`. Before you do, guess whether the shuffled column shrinks or grows.
- Run `--delta` and explain why sorting by country makes the times bigger.
- Change `DICT_LIMIT` to `1 << 19`, then run `--fallback`. How many rows keep their codes now?

## Storage Algorithms 201, episode 9: content-defined chunking

**Build a small deduplicating backup tool.** It cuts files into chunks, stores each different chunk once, and restores any snapshot byte for byte. It shows why one added byte ruins fixed-size blocks, what deleting a backup really frees, and how chunk sizes alone can name a file. The demos work on practice files in a temporary folder and delete them at the end. It needs only Python. Don't keep real backups in it.

```
cd 201-09-content-defined-chunking
python3 dedup.py                        # every demo
python3 dedup.py --example              # add one byte, count the changed chunks
python3 dedup.py --compare OLD NEW      # two versions of your own file or folder
```

Things to try:

- Run `--compare` on two versions of something you back up. It only reads them. Which chunk size saves the most, and how many chunks does that leave you to index?

## Storage Algorithms 201, episode 10: checksums and Merkle trees

**Damage data in different ways and see which checks notice.** The script compares a byte sum with CRC-32, forges a message that keeps its CRC, tests three places to keep a checksum, and uses a Merkle tree to find one flipped bit in a 64 MB file. It needs only Python. The practice file goes in a temporary folder and is deleted at the end.

```
cd 201-10-merkle-trees
python3 merkle.py               # every demo
python3 merkle.py --place       # four disk faults, three places for the checksum
python3 merkle.py --replicas    # compare a million keys on two machines
```

Things to try:

- Raise `LEAF_BITS` from 15 to 16 near the top of the file, which doubles the leaves, and run `--replicas`. Then double them again. How many keys get sent?

## Storage Algorithms 201, episode 11: Reed-Solomon coding

**Build an erasure code, then find the losses that break it.** The script does arithmetic on single bytes, encodes the word DISK with two parity bytes, and rebuilds any two that go missing. Then it counts the losses that a common matrix can't undo, compares Reed-Solomon 12 + 4 with a local code of the same size, and shows what one silent wrong byte does. It runs anywhere Python does and writes nothing to your drive.

```
cd 201-11-reed-solomon
python3 rs.py                       # every demo, in a few seconds
python3 rs.py --example             # the DISK example from the video
python3 rs.py --check powers 6 5    # try every loss from a code of your own
```

Things to try:

- Two of the 462 ways to lose five pieces from `powers 6 5` can't be undone. Which two? Then try `cauchy 6 5`.
- Before you run `--field`, work out seven times three by doubling and adding.

## Storage Algorithms 201, episode 12: Consistent Hashing vs CRUSH

Folder: `201-12-consistent-hashing-crush`. Python 3, no packages to install.

`placement.py` places the same keys with `hash % n`, a ring with tokens and a CRUSH-style draw of straws, then breaks each one.

    python3 placement.py --grow     # add an 11th server and count the keys that move
    python3 placement.py --racks    # lose a rack
    python3 placement.py            # all nine experiments, about 20 seconds

To try the exercise from the video, change `RACKS = (3, 4)` to `RACKS = (3, 4, 5)` and run `--racks`.

It's a small simulation. Ceph's own hash, logarithm and retry rules differ, so a real cluster gives other numbers.

## Storage Algorithms 201, episode 13: Raft and quorums

**Crash a Raft cluster as often as you like.** Every server, disk and network link is simulated, so a run takes seconds and the same seed gives the same result. You can split the network, stall the leader's disk, make a server forget its vote, and compare it all with a leaderless store that uses R + W > N. It needs only Python and writes nothing to your drive.

```
cd 201-13-raft-quorums
python3 raft.py               # every demo, up to about two minutes
python3 raft.py --split       # split five servers 3 to 2, then heal the network
python3 raft.py --slowdisk    # a leader whose disk stalls
```

Things to try:

- Change `TIMEOUT = (150, 300)` to `(1000, 2000)` and run `--slowdisk` again. How many leader changes are there now, and how long do writes stop for?

The network and disk times are made up, so the results show how the rules behave, not how fast a real product is.

Your timings will differ from the ones in the videos. They depend on your computer.

## License

[MIT](LICENSE)
