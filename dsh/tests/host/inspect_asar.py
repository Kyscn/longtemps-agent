"""List or inspect installed DSH ASAR modules for version-specific host integration."""
import json
from pathlib import Path
import re
import struct
import sys

bundle = Path(sys.argv[1])
pattern = re.compile(sys.argv[2])
lines = sys.argv[3] if len(sys.argv) > 3 else None

def entries(folder, prefix=""):
    for name, entry in folder.get("files", {}).items():
        key = prefix + name
        if "files" in entry:
            yield from entries(entry, key + "/")
        else:
            yield key, entry

with bundle.open("rb") as reader:
    _, header_block, _, length = struct.unpack("<IIII", reader.read(16))
    header = json.loads(reader.read(length))
    for key, value in entries(header):
        if not pattern.search(key):
            continue
        if lines is None:
            print(key)
        elif "offset" in value:
            reader.seek(8 + header_block + int(value["offset"]))
            source = reader.read(value["size"]).decode()
            for i, line in enumerate(source.splitlines(), start=1):
                if re.search(lines, line):
                    print(key.split("/lib/")[-1], i, line)
