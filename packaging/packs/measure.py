"""How much room the archives in packs.json take once unpacked. SPDX-License-Identifier: GPL-3.0-or-later

    python packaging/packs/measure.py          print each build's figure; fail if packs.json holds another one

It reads only the list of files at the end of each archive, a few MB in all. packs.json's "unpacked_bytes" is what the
Studio checks the disk's free room against, so the figure has to be right. A Mac disk image has no such list.
"""
import io
import json
from pathlib import Path
import sys
import urllib.request
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from studio.setup import unpack       # what the Studio itself leaves out is not counted

PACKS = Path(__file__).resolve().parent / "packs.json"


class Remote(io.RawIOBase):
    """A file on a web server, read in pieces."""

    def __init__(self, address, size):
        self.address, self.size, self.at = address, size, 0

    def readable(self): return True
    def seekable(self): return True
    def tell(self): return self.at

    def seek(self, offset, whence=0):
        self.at = (0, self.at, self.size)[whence] + offset
        return self.at

    def readinto(self, into):
        end = min(self.at + len(into), self.size)
        if end <= self.at: return 0
        ask = urllib.request.Request(self.address, headers={"Range": "bytes=%d-%d" % (self.at, end - 1), "User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(ask, timeout=60) as answer:
            if answer.status != 206: raise OSError("%s does not send a part of a file" % self.address)
            got = answer.read()
        into[:len(got)] = got
        self.at += len(got)
        return len(got)


def unpacked(entry):
    with zipfile.ZipFile(io.BufferedReader(Remote(entry["address"], entry["size"]), 1 << 20)) as archive:
        return sum(info.file_size for info, _ in unpack.plan(entry["name"], archive, entry.get("strip", 0), entry["unpack"] == "wheel"))


def main():
    wrong = False
    for pack in json.loads(PACKS.read_text(encoding="utf-8"))["packs"]:
        for build in pack["builds"]:
            kinds = {f["unpack"] for f in build["files"]}
            if "file" in kinds or "dmg" in kinds: continue
            found, said = sum(unpacked(f) for f in build["files"]), build.get("unpacked_bytes")
            print(pack["name"], "+".join(build["machines"]), found, "packs.json says", said, flush=True)
            wrong = wrong or said is not None and said != found
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
