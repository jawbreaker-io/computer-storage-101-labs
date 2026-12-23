#!/usr/bin/env bash
# Delete the same photo twice: once as on a hard drive (no TRIM), once as on an SSD (with TRIM).
#
#   sudo bash delete_lab.sh [photo.jpg]
#
# It works only on a 64 MB image file that it makes itself, in a temporary folder, so your own drive is safe.
# Needs Linux, root (to mount the image) and: e2fsprogs, util-linux, python3. Without a photo it makes a stand-in.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run it with sudo: it has to mount a small disk image."; exit 1; }

work=$(mktemp -d); img=$work/disk.img; mnt=$work/mnt; mkdir "$mnt"
cleanup() { umount "$mnt" 2>/dev/null || true; rm -f "$img" "$work/original.jpg"; rmdir "$mnt" "$work"; }
trap cleanup EXIT

if [ $# -gt 0 ]; then cp -- "$1" "$work/original.jpg"
else   # four megabytes of random bytes behind a JPEG's opening bytes
  { printf '\xff\xd8\xff\xe0'; head -c 4194300 /dev/urandom; } > "$work/original.jpg"
fi

truncate -s 64M "$img"; mkfs.ext4 -q -b 4096 "$img"; mount -o loop "$img" "$mnt"
cp "$work/original.jpg" "$mnt/photo.jpg"; sync
inode=$(stat -c %i "$mnt/photo.jpg"); dir=$(debugfs -R 'blocks /' "$img" 2>/dev/null | tr -d ' ')

look() {   # read the raw image, the way a recovery tool would
  sync; echo; echo "== $1"
  debugfs -R "stat <$inode>" "$img" 2>/dev/null | awk '/^Links:/ {print "inode:      links " $2} /Size: [0-9]+$/ && /User:/ {print "inode:      size " $NF}'
  debugfs -R "stat <$inode>" "$img" 2>/dev/null | awk '/^\([0-9]/ {print "inode:      blocks " $0; f=1} END {if (!f) print "inode:      no block list"}'
  python3 - "$img" "$work/original.jpg" "$dir" <<'P'
import sys
disk = open(sys.argv[1], 'rb').read(); photo = open(sys.argv[2], 'rb').read(); d = int(sys.argv[3]) * 4096
print('name:      ', '"photo.jpg" is in the directory block' if b'photo.jpg' in disk[d:d + 4096] else 'gone')
B = 4096; blocks = [photo[i:i + B] for i in range(0, len(photo), B)]
at = disk.find(blocks[0])                              # look for the first block, then compare what follows
left = 0 if at < 0 else sum(disk[at + i * B:at + i * B + len(b)] == b for i, b in enumerate(blocks))
print(f'photo data: {left} of {len(blocks)} blocks still on the disk')
P
}

look "Saved";                                     ls -i "$mnt/photo.jpg" | sed "s|$mnt/||; s/^/ls:         inode /"
rm "$mnt/photo.jpg"; look "Deleted (a hard drive stops here)"
fstrim "$mnt";       look "Deleted, then trimmed (an SSD)"
echo; echo "Your turn: change rm to 'mv' into another folder, or make a hard link with ln first. What changes?"
