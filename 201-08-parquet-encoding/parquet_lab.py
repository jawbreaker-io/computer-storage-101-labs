#!/usr/bin/env python3
"""Parquet's encodings, built by hand, for the lab in Storage Algorithms 201, episode 8.

    python3 parquet_lab.py --example    24 rows into 6 bytes, one run at a time
    python3 parquet_lab.py --columns    one column four ways, then sorted and repeated
    python3 parquet_lab.py --delta      timestamps, and what sorting by country does to them
    python3 parquet_lab.py --skip       pages a filter has to read, before and after sorting
    python3 parquet_lab.py --fallback   a dictionary that fills up
    python3 parquet_lab.py              all five
    python3 parquet_lab.py --real       write the same columns with pyarrow and compare
                                        (needs: pip install pyarrow)

The bytes follow the public Parquet specification (Encodings.md). Every encoded column
is decoded again and checked against the original.

Left out, to keep it short: nulls and nested columns (definition and repetition levels),
page headers, the footer, checksums and block compression. So this does not write a
Parquet file. Sizes count dictionary pages and data only.

Copyright 2026 Jawbreaker Labs, LLC. MIT License.
"""
import argparse
import os
import random
import struct
import tempfile

ROWS = 1_000_000
PAGE_ROWS = 20_000                 # the most rows a data page holds, by default, in Arrow
DICT_LIMIT = 1 << 20               # the largest dictionary, by default: 1 MB
MIN_RUN = 8                        # shorter repeats are bit-packed

# The 193 members of the United Nations, with short names.
COUNTRIES = """Afghanistan|Albania|Algeria|Andorra|Angola|Antigua and Barbuda|Argentina|Armenia
|Australia|Austria|Azerbaijan|Bahamas|Bahrain|Bangladesh|Barbados|Belarus|Belgium|Belize|Benin
|Bhutan|Bolivia|Bosnia and Herzegovina|Botswana|Brazil|Brunei|Bulgaria|Burkina Faso|Burundi
|Cabo Verde|Cambodia|Cameroon|Canada|Central African Republic|Chad|Chile|China|Colombia|Comoros
|Congo|Costa Rica|Cote d'Ivoire|Croatia|Cuba|Cyprus|Czechia|DR Congo|Denmark|Djibouti|Dominica
|Dominican Republic|Ecuador|Egypt|El Salvador|Equatorial Guinea|Eritrea|Estonia|Eswatini|Ethiopia
|Fiji|Finland|France|Gabon|Gambia|Georgia|Germany|Ghana|Greece|Grenada|Guatemala|Guinea
|Guinea-Bissau|Guyana|Haiti|Honduras|Hungary|Iceland|India|Indonesia|Iran|Iraq|Ireland|Israel
|Italy|Jamaica|Japan|Jordan|Kazakhstan|Kenya|Kiribati|Kuwait|Kyrgyzstan|Laos|Latvia|Lebanon
|Lesotho|Liberia|Libya|Liechtenstein|Lithuania|Luxembourg|Madagascar|Malawi|Malaysia|Maldives
|Mali|Malta|Marshall Islands|Mauritania|Mauritius|Mexico|Micronesia|Moldova|Monaco|Mongolia
|Montenegro|Morocco|Mozambique|Myanmar|Namibia|Nauru|Nepal|Netherlands|New Zealand|Nicaragua
|Niger|Nigeria|North Korea|North Macedonia|Norway|Oman|Pakistan|Palau|Panama|Papua New Guinea
|Paraguay|Peru|Philippines|Poland|Portugal|Qatar|Romania|Russia|Rwanda|Saint Kitts and Nevis
|Saint Lucia|Saint Vincent and the Grenadines|Samoa|San Marino|Sao Tome and Principe|Saudi Arabia
|Senegal|Serbia|Seychelles|Sierra Leone|Singapore|Slovakia|Slovenia|Solomon Islands|Somalia
|South Africa|South Korea|South Sudan|Spain|Sri Lanka|Sudan|Suriname|Sweden|Switzerland|Syria
|Tajikistan|Tanzania|Thailand|Timor-Leste|Togo|Tonga|Trinidad and Tobago|Tunisia|Turkey
|Turkmenistan|Tuvalu|Uganda|Ukraine|United Arab Emirates|United Kingdom|United States|Uruguay
|Uzbekistan|Vanuatu|Venezuela|Vietnam|Yemen|Zambia|Zimbabwe""".replace("\n", "").split("|")


# ---------------------------------------------------------------- the encodings
def varint(n):
    """An unsigned integer, 7 bits to a byte. The top bit says that more bytes follow."""
    out = bytearray()
    while n >= 128:
        out.append(n & 127 | 128)
        n >>= 7
    out.append(n)
    return bytes(out)


def read_varint(data, at):
    n = shift = 0
    while True:
        byte = data[at]
        at += 1
        n |= (byte & 127) << shift
        if byte < 128:
            return n, at
        shift += 7


def zigzag(n):
    """Fold negative numbers in among the positive ones: 0, -1, 1, -2 become 0, 1, 2, 3."""
    return n * 2 if n >= 0 else -n * 2 - 1


def pack(values, width):
    """Put each value in width bits, lowest bits first."""
    bits = at = 0
    for v in values:
        bits |= v << at
        at += width
    return bits.to_bytes((at + 7) // 8, "little")


def unpack(data, width, count):
    bits, mask = int.from_bytes(data, "little"), (1 << width) - 1
    return [bits >> i * width & mask for i in range(count)]


def plain(strings):
    """A 4-byte length and then the characters, one value after another."""
    return b"".join(struct.pack("<I", len(s)) + s for s in (v.encode() for v in strings))


def encode_hybrid(codes, width, min_run=MIN_RUN):
    """Runs of one repeated code, and packed groups of eight mixed codes."""
    out, mixed, i, n = bytearray(), [], 0, len(codes)

    def flush():
        for g in range(0, len(mixed), 504):          # up to 63 groups under a 1-byte header
            part = mixed[g:g + 504]
            part += [0] * (-len(part) % 8)
            out.extend(varint(len(part) // 8 << 1 | 1))
            for k in range(0, len(part), 8):
                out.extend(pack(part[k:k + 8], width))
        mixed.clear()

    while i < n:
        end = i
        while end < n and codes[end] == codes[i]:
            end += 1
        if end - i >= min_run:
            flush()
            out += varint(end - i << 1) + codes[i].to_bytes((width + 7) // 8, "little")
            i = end
        else:
            mixed += codes[i:i + 8]
            i += 8
    flush()
    return bytes(out)


def decode_hybrid(data, width, count):
    out, at = [], 0
    while len(out) < count:
        header, at = read_varint(data, at)
        if header & 1:                               # packed groups of eight
            groups = header >> 1
            for _ in range(groups):
                out += unpack(data[at:at + width], width, 8)
                at += width
        else:                                        # one code, repeated
            size = (width + 7) // 8
            code = int.from_bytes(data[at:at + size], "little")
            out += [code] * (header >> 1)
            at += size
    return out[:count]


def encode_delta(numbers, block=128, mini=32):
    """DELTA_BINARY_PACKED: store gaps, less the smallest gap, in as few bits as each 32 need."""
    out = bytearray(varint(block) + varint(block // mini) + varint(len(numbers)) + varint(zigzag(numbers[0])))
    gaps = [b - a for a, b in zip(numbers, numbers[1:])]
    for i in range(0, len(gaps), block):
        part = gaps[i:i + block]
        low = min(part)
        minis = [[g - low for g in part[k:k + mini]] for k in range(0, block, mini)]
        widths = [max(m).bit_length() if m else 0 for m in minis]
        out += varint(zigzag(low)) + bytes(widths)
        for m, w in zip(minis, widths):
            if m:
                out += pack(m + [0] * (mini - len(m)), w)
    return bytes(out)


def decode_delta(data):
    block, at = read_varint(data, 0)
    count_minis, at = read_varint(data, at)
    count, at = read_varint(data, at)
    first, at = read_varint(data, at)
    unzig = lambda z: z >> 1 if z & 1 == 0 else -(z + 1 >> 1)
    out, mini = [unzig(first)], block // count_minis
    while len(out) < count:
        low, at = read_varint(data, at)
        low, widths, at = unzig(low), data[at:at + count_minis], at + count_minis
        for w in widths:
            if len(out) >= count:
                break
            for gap in unpack(data[at:at + mini * w // 8], w, mini):
                out.append(out[-1] + low + gap)
            at += mini * w // 8
    return out[:count]


class DictionaryColumn:
    """One column in one row group: a dictionary, then pages of codes. When the dictionary
    is full, the rest of the column is stored plain."""

    def __init__(self, strings, limit=DICT_LIMIT, min_run=MIN_RUN):
        self.book, self.dict_bytes, self.pages, self.coded_rows = {}, 0, [], 0
        for at in range(0, len(strings), PAGE_ROWS):
            page = strings[at:at + PAGE_ROWS]
            if self.dict_bytes >= limit:
                self.pages.append(("plain", 0, len(page), plain(page)))
                continue
            codes = []
            for s in page:
                if s not in self.book:
                    self.book[s] = len(self.book)
                    self.dict_bytes += 4 + len(s.encode())
                codes.append(self.book[s])
            width = (len(self.book) - 1).bit_length()        # codes run from 0, so 5 values need 3 bits
            self.pages.append(("codes", width, len(page), bytes([width]) + encode_hybrid(codes, width, min_run)))
            self.coded_rows += len(page)

    def size(self):
        return self.dict_bytes + sum(len(p[3]) for p in self.pages)

    def decode(self):
        names, out = list(self.book), []
        for kind, width, count, data in self.pages:
            if kind == "codes":
                out += [names[c] for c in decode_hybrid(data[1:], width, count)]
            else:
                at = 0
                for _ in range(count):
                    size = struct.unpack_from("<I", data, at)[0]
                    out.append(data[at + 4:at + 4 + size].decode())
                    at += 4 + size
        return out


def run_length_plain(strings):
    """Run-length encoding on its own, with no dictionary: a count, then the name. Not a Parquet encoding."""
    size = i = 0
    while i < len(strings):
        end = i
        while end < len(strings) and strings[end] == strings[i]:
            end += 1
        size += len(varint(end - i)) + 4 + len(strings[i].encode())
        i = end
    return size


# ---------------------------------------------------------------- the data
def orders():
    """A million made-up orders in the order they arrived: time in milliseconds, country, email."""
    rng = random.Random(8)
    now, times = 1_790_000_000_000, []
    for _ in range(ROWS):
        now += rng.randrange(200)
        times.append(now)
    countries = [rng.choice(COUNTRIES) for _ in range(ROWS)]
    emails = [f"user{rng.randrange(100_000):06d}@example.com" for _ in range(ROWS)]
    return times, countries, emails


def show(name, size, rows=ROWS):
    print(f"  {name:<44}{size:>12,} bytes {size * 8 / rows:>8.2f} bits a row")


# ---------------------------------------------------------------- the experiments
def example():
    print("Worked example: 24 order statuses")
    status = ["paid"] * 16 + ["shipped", "returned", "paid", "refunded", "shipped", "paid", "cancelled", "returned"]
    book = {}
    codes = [book.setdefault(s, len(book)) for s in status]
    width = (len(book) - 1).bit_length()
    data = encode_hybrid(codes, width)
    assert decode_hybrid(data, width, 24) == codes
    print("  dictionary:", ", ".join(f"{c}={s}" for s, c in book.items()))
    print("  codes:     ", " ".join(map(str, codes)))
    print(f"  width:      {width} bits")
    print("  encoded:   ", data.hex(" "), f"({len(data)} bytes, against {len(plain(status))} plain)")


def columns(country):
    print("One column, a million country names")
    for title, col in (("as the orders arrived", country), ("sorted by country", sorted(country))):
        print(f" {title}:")
        show("1. plain", len(plain(col)))
        show("2. run lengths only, no dictionary", run_length_plain(col))
        packed = DictionaryColumn(col, min_run=ROWS + 1)
        show("3. dictionary + bit-packing", packed.size())
        both = DictionaryColumn(col)
        show("4. dictionary + run lengths or bit-packing", both.size())
        print(f"     of which the dictionary is {both.dict_bytes:,} bytes")
        assert both.decode() == col and packed.decode() == col


def delta(times, country):
    print("A million timestamps, 8 bytes each when plain")
    show("plain", 8 * ROWS)
    order = sorted(range(ROWS), key=lambda i: country[i])
    for title, col in (("delta, in arrival order", times), ("delta, after sorting by country", [times[i] for i in order])):
        pages = [col[i:i + PAGE_ROWS] for i in range(0, ROWS, PAGE_ROWS)]
        data = [encode_delta(p) for p in pages]
        assert all(decode_delta(d) == p for d, p in zip(data, pages))
        show(title, sum(map(len, data)))


def skip(times, country):
    print("Pages to read, using each page's smallest and largest value")
    order = sorted(range(ROWS), key=lambda i: country[i])
    start = times[ROWS // 2]
    asks = (("country = 'Norway'", country, "Norway", "Norway"), ("one hour of orders", times, start, start + 3_600_000))
    for ask, col, low, high in asks:
        for title, c in (("as the orders arrived", col), ("sorted by country", [col[i] for i in order])):
            pages = [c[i:i + PAGE_ROWS] for i in range(0, ROWS, PAGE_ROWS)]
            read = sum(min(p) <= high and max(p) >= low for p in pages)
            print(f"  {ask:<20}{title:<24}{read:>3} of {len(pages)}")


def fallback(emails):
    print(f"A million emails, {len(set(emails)):,} of them distinct")
    show("plain", len(plain(emails)))
    for limit in (DICT_LIMIT, 4 * DICT_LIMIT):
        col = DictionaryColumn(emails, limit)
        assert col.decode() == emails
        show(f"dictionary limit {limit / 2**20:g} MB", col.size())
        print(f"     {len(col.book):,} entries, {col.coded_rows / ROWS:.0%} of rows stored as codes")


def real(times, country, emails):
    import pyarrow as pa
    import pyarrow.parquet as pq
    print(f"The same columns, written by pyarrow {pa.__version__}, with no block compression")
    order = sorted(range(ROWS), key=lambda i: country[i])
    with tempfile.TemporaryDirectory() as d:
        def write(name, values, **options):
            path = os.path.join(d, "t.parquet")
            field = pa.field("c", pa.string() if isinstance(values[0], str) else pa.int64(), nullable=False)
            options = {"compression": "none", "row_group_size": ROWS, **options}
            pq.write_table(pa.table([pa.array(values, field.type)], schema=pa.schema([field])), path, **options)
            meta = pq.ParquetFile(path).metadata.row_group(0).column(0)
            show(name, meta.total_uncompressed_size)
            print("    ", ", ".join(meta.encodings))
        write("country, plain", country, use_dictionary=False)
        write("country, default", country)
        write("country, default, sorted", sorted(country))
        write("time, default", times)
        asked = dict(use_dictionary=False, column_encoding={"c": "DELTA_BINARY_PACKED"})
        write("time, delta", times, **asked)
        write("time, delta, sorted by country", [times[i] for i in order], **asked)
        write("email, plain", emails, use_dictionary=False)
        write("email, default", emails)
        write("email, 4 MB dictionary limit", emails, dictionary_pagesize_limit=4 << 20)


def main():
    p = argparse.ArgumentParser(description="Parquet's encodings, built by hand.")
    for name in ("example", "columns", "delta", "skip", "fallback", "real"):
        p.add_argument("--" + name, action="store_true")
    a = p.parse_args()
    everything = not any(vars(a).values())
    if a.example or everything:
        example()
    if everything or a.columns or a.delta or a.skip or a.fallback or a.real:
        times, country, emails = orders()
    if a.columns or everything:
        columns(country)
    if a.delta or everything:
        delta(times, country)
    if a.skip or everything:
        skip(times, country)
    if a.fallback or everything:
        fallback(emails)
    if a.real:
        real(times, country, emails)


if __name__ == "__main__":
    main()
