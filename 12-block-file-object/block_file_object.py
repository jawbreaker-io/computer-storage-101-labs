#!/usr/bin/env python3
"""Save one file in block, file and object storage, change one byte, and count what crosses the network.

    python3 block_file_object.py          # save a photo, change one byte, rename a folder
    python3 block_file_object.py --clash  # two computers share one block volume

It starts three small servers on this computer (127.0.0.1) and talks to each through a real TCP connection. They are toys
with made-up protocols for block and file, and plain HTTP for objects, so the exact byte counts differ from iSCSI, NFS or
S3, and for objects the received column leaves out the HTTP headers. What each side is asked to do is the same. The
"disks" live in memory, and nothing is written to your drive.

Read the three servers first. The question to ask of each one: who decides which blocks hold the photo?
"""
import http.client, json, os, socket, socketserver, struct, sys, threading, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BLOCK = 4096
BLOCKS = 16384                      # each disk is 64 MB
PHOTO = 8 * 1024 * 1024             # 8 MB is 2,048 blocks
CHANGED = 5_000_000                 # the byte we change
FOLDER_FILES = 100                  # small files in the folder we rename


class Wire:
    """A TCP connection that counts what it sends and receives. A request is counted by the client that makes it."""

    def __init__(self, port):
        self.sock = socket.create_connection(("127.0.0.1", port))
        self.sent = self.received = self.requests = 0

    def send(self, data):
        self.sock.sendall(data)
        self.sent += len(data)

    def recv(self, n):
        data = read_exactly(self.sock, n)
        self.received += n
        return data

    def reset(self):
        self.sent = self.received = self.requests = 0


def read_exactly(sock, n):
    parts = []
    while n:
        part = sock.recv(min(n, 1 << 16))
        if not part:
            raise ConnectionError("connection closed")
        parts.append(part)
        n -= len(part)
    return b"".join(parts)


def start(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.server_address[1]


class TCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = daemon_threads = True


# ------------------------------------------------------------------ block storage
# A request is: R or W, a block number and a count. The server never hears a file name.

class BlockHandler(socketserver.BaseRequestHandler):
    def handle(self):
        disk = self.server.disk
        try:
            while True:
                op, first, count = struct.unpack("!cII", read_exactly(self.request, 9))
                a, b = first * BLOCK, (first + count) * BLOCK
                if op == b"W":
                    disk[a:b] = read_exactly(self.request, b - a)
                    self.request.sendall(b"k")
                else:
                    self.request.sendall(disk[a:b])
        except ConnectionError:
            pass


class BlockClient:
    """A computer with a block volume. The file system runs here: it keeps the map and picks the blocks."""

    MAP, FOLDERS, FILES, FILES_LEN, DATA = 0, 4, 5, 16, 21      # where this tiny file system keeps things on the disk

    def __init__(self, port):
        self.wire = Wire(port)

    def write(self, first, data):
        data += bytes(-len(data) % BLOCK)
        self.wire.send(struct.pack("!cII", b"W", first, len(data) // BLOCK) + data)
        self.wire.recv(1)
        self.wire.requests += 1

    def read(self, first, count=1):
        self.wire.send(struct.pack("!cII", b"R", first, count))
        self.wire.requests += 1
        return self.wire.recv(count * BLOCK)

    def format(self):
        self.used = bytearray(BLOCKS)
        self.used[:self.DATA] = b"\1" * self.DATA
        self.folders, self.files = {}, {}
        self.write(self.MAP, bytes(self.used))
        self.save_tables()

    def mount(self):
        """Read the map and the tables once, then trust this copy, as a normal file system does."""
        self.used = bytearray(self.read(self.MAP, BLOCKS // BLOCK))
        self.folders = json.loads(self.read(self.FOLDERS).rstrip(b"\0"))
        self.files = json.loads(self.read(self.FILES, self.FILES_LEN).rstrip(b"\0"))

    def save_tables(self):
        self.write(self.FOLDERS, json.dumps(self.folders).encode())
        self.write(self.FILES, json.dumps(self.files).encode())

    def mkdir(self, name):
        self.folders[str(len(self.folders) + 1)] = name
        self.write(self.FOLDERS, json.dumps(self.folders).encode())

    def key(self, path):
        folder, name = path.split("/")
        return next(i for i, n in self.folders.items() if n == folder) + "/" + name

    def save(self, path, data):
        count = (len(data) + BLOCK - 1) // BLOCK
        first = self.used.find(bytes(count))                    # the decision: the first free run that is long enough
        self.used[first:first + count] = b"\1" * count
        self.files[self.key(path)] = [first, len(data)]
        self.write(first, data)
        self.write(self.MAP, bytes(self.used))
        self.write(self.FILES, json.dumps(self.files).encode())
        return first

    def change_byte(self, path, position, value):
        first = self.files[self.key(path)][0]
        block = first + position // BLOCK
        data = bytearray(self.read(block))
        data[position % BLOCK] = value
        self.write(block, bytes(data))
        return block

    def rename_folder(self, old, new):
        for i, name in self.folders.items():
            if name == old:
                self.folders[i] = new
        self.write(self.FOLDERS, json.dumps(self.folders).encode())

    def load(self, path):
        first, size = self.files[self.key(path)]
        return self.read(first, (size + BLOCK - 1) // BLOCK)[:size]


# ------------------------------------------------------------------ file storage
# A request is a line of JSON with a path in it, then the data. The server keeps the map.

class FileHandler(socketserver.StreamRequestHandler):
    def handle(self):
        s = self.server
        for line in self.rfile:
            q = json.loads(line)
            if q["do"] == "mkdir":
                s.folders[q["path"]] = {}
            elif q["do"] == "rename":
                s.folders[q["to"]] = s.folders.pop(q["path"])
            else:
                folder, name = q["path"].split("/")
                data = self.rfile.read(q["length"])
                blocks = s.folders[folder].setdefault(name, [])
                end = q["position"] + len(data)
                while len(blocks) * BLOCK < end:
                    blocks.append(s.next_free)                  # the decision, made on the server
                    s.next_free += 1
                done = 0
                while done < len(data):
                    block, inside = divmod(q["position"] + done, BLOCK)
                    part = data[done:done + BLOCK - inside]
                    a = blocks[block] * BLOCK + inside
                    s.disk[a:a + len(part)] = part
                    done += len(part)
            self.wfile.write(b"ok\n")


class FileClient:
    def __init__(self, port):
        self.wire = Wire(port)

    def ask(self, data=b"", **q):
        self.wire.send(json.dumps(q).encode() + b"\n" + data)
        self.wire.recv(3)
        self.wire.requests += 1

    def mkdir(self, name):
        self.ask(do="mkdir", path=name)

    def save(self, path, data):
        self.ask(data, do="write", path=path, position=0, length=len(data))

    def change_byte(self, path, position, value):
        self.ask(bytes([value]), do="write", path=path, position=position, length=1)

    def rename_folder(self, old, new):
        self.ask(do="rename", path=old, to=new)


# ------------------------------------------------------------------ object storage
# HTTP. An object is put, got, copied or deleted as a whole, under a key. A slash in a key means nothing here.

class ObjectHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def reply(self, body=b"", status=200):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_PUT(self):
        key = self.path[1:]
        source = self.headers.get("x-copy-source")
        data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.objects[key] = self.server.objects[source] if source else data
        self.reply()

    def do_GET(self):
        if self.path.startswith("/?prefix="):
            prefix = urllib.parse.unquote(self.path[len("/?prefix="):])
            keys = [k for k in self.server.objects if k.startswith(prefix)]
            return self.reply(json.dumps(keys).encode())
        data = self.server.objects.get(self.path[1:])
        self.reply(data or b"", 200 if data is not None else 404)

    def do_DELETE(self):
        self.server.objects.pop(self.path[1:], None)
        self.reply(status=204)

    def log_message(self, *args):
        pass


class CountingConnection(http.client.HTTPConnection):
    sent = received = requests = 0

    def send(self, data):
        self.sent += len(data)
        super().send(data)


class ObjectClient:
    def __init__(self, port):
        self.wire = CountingConnection("127.0.0.1", port)
        self.wire.connect()
        self.wire.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.wire.reset = lambda: self.wire.__dict__.update(sent=0, received=0, requests=0)

    def ask(self, method, path, body=None, **headers):
        self.wire.request(method, "/" + path, body, {k.replace("_", "-"): v for k, v in headers.items()})
        data = self.wire.getresponse().read()
        self.wire.received += len(data)
        self.wire.requests += 1
        return data

    def mkdir(self, name):
        pass                                                    # there is nothing to make

    def save(self, path, data):
        self.ask("PUT", path, data)

    def change_byte(self, path, position, value):
        data = bytearray(self.ask("GET", path))                 # skip this if you still have the file
        data[position] = value
        self.ask("PUT", path, bytes(data))                      # there is no request for "the middle"

    def rename_folder(self, old, new):
        for key in json.loads(self.ask("GET", "?prefix=" + old + "/")):
            self.ask("PUT", new + key[len(old):], x_copy_source=key)
            self.ask("DELETE", key)


# ------------------------------------------------------------------ the experiments

def servers():
    block = TCPServer(("127.0.0.1", 0), BlockHandler)
    block.disk = bytearray(BLOCKS * BLOCK)
    file = TCPServer(("127.0.0.1", 0), FileHandler)
    file.disk, file.folders, file.next_free = bytearray(BLOCKS * BLOCK), {}, 21
    obj = ThreadingHTTPServer(("127.0.0.1", 0), ObjectHandler)
    obj.objects = {}
    return block, file, obj


def compare():
    block, file, obj = servers()
    b, f, o = BlockClient(start(block)), FileClient(start(file)), ObjectClient(start(obj))
    b.format()
    clients = [("block", b), ("file", f), ("object", o)]
    photo = os.urandom(PHOTO)
    new = photo[CHANGED] ^ 255
    small = os.urandom(BLOCK)

    def table(title, action):
        print(f"\n{title}\n  {'':8}{'requests':>10}{'bytes sent':>14}{'bytes received':>17}")
        for name, c in clients:
            c.wire.reset()
            action(c)
            print(f"  {name:8}{c.wire.requests:>10,}{c.wire.sent:>14,}{c.wire.received:>17,}")

    for _, c in clients:
        c.mkdir("photos")
    table("Save an 8 MB photo", lambda c: c.save("photos/cat.jpg", photo))
    table(f"Change byte {CHANGED:,}", lambda c: c.change_byte("photos/cat.jpg", CHANGED, new))

    first = b.files[b.key("photos/cat.jpg")][0]
    print(f"\n  The sum for block storage: {CHANGED:,} // {BLOCK:,} = {CHANGED // BLOCK:,}, and the photo starts at block {first},")
    print(f"  so our computer rewrote block {first + CHANGED // BLOCK:,}. On file storage, the server did that sum.")

    want = photo[:CHANGED] + bytes([new]) + photo[CHANGED + 1:]
    blocks = file.folders["photos"]["cat.jpg"]
    on_file_server = b"".join(file.disk[n * BLOCK:(n + 1) * BLOCK] for n in blocks)
    same = b.load("photos/cat.jpg") == on_file_server == obj.objects["photos/cat.jpg"] == want
    print(f"  All three now hold the same photo: {'yes' if same else 'NO'}")

    for _, c in clients:
        for i in range(FOLDER_FILES - 1):
            c.save(f"photos/{i:03}.jpg", small)
    table(f"Rename the folder photos to pictures ({FOLDER_FILES} files in it)", lambda c: c.rename_folder("photos", "pictures"))
    print("\n  Try it with FOLDER_FILES = 10. Which row changes?")


def clash():
    block, _, _ = servers()
    port = start(block)
    first = BlockClient(port)
    first.format()
    first.mkdir("notes")
    a, b = BlockClient(port), BlockClient(port)
    a.mount()
    b.mount()
    print("Computers A and B both mount the same block volume, and each reads the map.\n")
    for i in (1, 2, 3):
        print(f"  A saves A{i}.txt in block {a.save(f'notes/A{i}.txt', b'from A')}")
    for i in (1, 2, 3):
        print(f"  B saves B{i}.txt in block {b.save(f'notes/B{i}.txt', b'from B')}")
    print("\nNo errors so far. Now A reads its own files back from the disk:\n")
    for i in (1, 2, 3):
        print(f"  A{i}.txt says: {a.load(f'notes/A{i}.txt').decode()}")
    print("\nBoth computers picked the same blocks, because neither knew the other had changed the map.")


if __name__ == "__main__":
    clash() if "--clash" in sys.argv[1:] else compare()
