"""Does every file the Studio downloads still exist, at its address and with its size? SPDX-License-Identifier: GPL-3.0-or-later

    python packaging/packs/check_downloads.py [--no-release]

It looks at the parts of this copy (packs.json) and, because that is what people have, at the newest release on GitHub: its zip and
its own packs.json. It asks each server for the first byte only, so the whole check moves a few hundred KB. It ends with exit code 1 when
something is wrong. .github/workflows/downloads.yml runs it every week. It does not compare SHA-256: that needs the whole files, and the
Studio does it at each download.
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = "JScottCarter/the-studio"
LATEST = "https://github.com/%s/releases/latest" % PROJECT
ZIP = "https://github.com/%s/releases/download/%s/Studio-%s.zip"
PACKS = "https://raw.githubusercontent.com/%s/%s/packaging/packs/packs.json"
AGENT = "Mozilla/5.0 (compatible; setup-downloader)"             # what the Studio itself says: a server may treat programs differently
WAITS = (5, 20, 60)                                              # seconds before another try
SMALL = 5 << 20
GONE, SIZE, SILENT = "GONE", "ANOTHER SIZE", "NO ANSWER"


def files(data):
    """{address: size} of every file in a packs.json, each once."""
    return {f["address"]: f.get("size") for p in data["packs"] for b in p["builds"] for f in b["files"] if f.get("address")}


def _open(address, **headers):
    return urllib.request.urlopen(urllib.request.Request(address, headers={"User-Agent": AGENT, "Accept-Encoding": "identity", **headers}), timeout=60)


def size_there(address):
    """The file's size as its server tells it, or None when it does not."""
    with _open(address, Range="bytes=0-0") as answer:
        whole = re.fullmatch(r"bytes \d+-\d+/(\d+)", answer.headers.get("Content-Range") or "")
        if answer.status == 206: return int(whole.group(1)) if whole else None
        length = answer.headers.get("Content-Length")            # this server sends the file from its start
        if length and length.isdigit(): return int(length)
        got = len(answer.read(SMALL + 1))
        return got if got <= SMALL else None


def patiently(ask, waits=WAITS, sleep=time.sleep):
    """ask(), again after a wait when the server or the line is at fault. "Not found" is an answer."""
    for wait in (*waits, None):
        try: return ask()
        except urllib.error.HTTPError as e:
            if wait is None or e.code in (401, 403, 404, 410, 451): raise
        except OSError:
            if wait is None: raise
        sleep(wait)


def look(address, size, waits=WAITS, sleep=time.sleep):
    """"" when the file is there, else what is wrong."""
    try: there = patiently(lambda: size_there(address), waits, sleep)
    except urllib.error.HTTPError as e: return "%s (the server answered %d)" % (GONE if e.code in (401, 403, 404, 410, 451) else SILENT, e.code)
    except Exception as e: return "%s (%s)" % (SILENT, e)
    if size is not None and there is not None and there != size: return "%s (%d bytes, not %d)" % (SIZE, there, size)
    return ""


def newest_release():
    """{address: size} of what people have: the newest release's zip and the parts it asks for."""
    def tag():
        with _open(LATEST) as answer: return answer.geturl().rstrip("/").rpartition("/")[2]      # it leads to .../releases/tag/v1.0.0
    name = patiently(tag)
    if not re.fullmatch(r"v\d+(\.\d+)+", name): raise ValueError("%s leads to %r, not to a version" % (LATEST, name))

    def listed():
        with _open(PACKS % (PROJECT, name)) as answer: return json.load(answer)
    return {ZIP % (PROJECT, name, name[1:]): None, **files(patiently(listed))}


def main(argv=()):
    with open(os.path.join(HERE, "packs.json"), encoding="utf-8") as f: wanted = [files(json.load(f))]
    faults = []
    if "--no-release" not in argv:
        try: wanted.append(newest_release())
        except Exception as e: faults.append("%s  %s (%s)" % (LATEST, SILENT, e))
    todo = sorted({(address, size) for some in wanted for address, size in some.items()}, key=str)
    with ThreadPoolExecutor(8) as pool: said = list(pool.map(lambda x: look(*x), todo))
    faults += ["%s  %s" % (address, wrong) for (address, _), wrong in zip(todo, said) if wrong]
    for line in faults: print("FAULT " + line)
    print("%d files asked for, %d fault%s" % (len(todo), len(faults), "" if len(faults) == 1 else "s"))
    return 1 if faults else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
