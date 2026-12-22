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

Your timings will differ from the ones in the videos. They depend on your computer.

## License

[MIT](LICENSE)
