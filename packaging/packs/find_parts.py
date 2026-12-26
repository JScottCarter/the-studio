"""List the Python parts the editing engine needs, with sizes and SHA-256, from PyPI's public listings.
SPDX-License-Identifier: GPL-3.0-or-later

    python packaging\\packs\\find_parts.py <versions.txt> <out.json>

It DOWNLOADS NO PACKAGE. It reads one small listing per part (https://pypi.org/pypi/<name>/<version>/json),
which gives each file's address, size and SHA-256 and the part's own list of what it needs. It sends a part's
name and version and nothing else.

<versions.txt>: one "name==version" per line: the versions the engines are known to run with. A part that is
needed but not in that file is taken at PyPI's newest version and marked "version_from": "newest on PyPI".

Start: the lines of engines/takeeditor/requirements.txt plus what torch itself needs (torch's own file comes
from the PyTorch index and is written into packs.json by hand). The walk follows "requires_dist", leaves out
optional extras, and works out each "only on Windows" style condition for three machines.

The result is a list worked out from published lists. Nobody has yet installed exactly this set this way, so
packs.json carries "tested": false for the engine site until stream D's spike does it on a clean machine.
"""
import json
import re
import sys
import urllib.request

AGENT = "generic-client/1.0"
START = ["numpy", "scipy", "pillow", "transformers", "huggingface-hub", "safetensors", "torch"]
TORCH = "2.8.0"                      # only its list of needs is read here
MACHINES = {
    "windows_nvidia": {"sys_platform": "win32", "platform_system": "Windows", "platform_machine": "AMD64", "os_name": "nt"},
    "windows_cpu": {"sys_platform": "win32", "platform_system": "Windows", "platform_machine": "AMD64", "os_name": "nt"},
    "mac_arm": {"sys_platform": "darwin", "platform_system": "Darwin", "platform_machine": "arm64", "os_name": "posix"},
}
COMMON = {"python_version": "3.13", "python_full_version": "3.13.0", "implementation_name": "cpython",
          "platform_python_implementation": "CPython", "extra": ""}


def norm(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def ver(text):
    return tuple(int(x) for x in re.findall(r"\d+", text)[:4])


def marker_true(marker, env):
    """A small reader for the conditions PyPI lists ('sys_platform == "win32" and python_version < "3.14"')."""
    if not marker: return True
    text = marker
    for key in ("python_full_version", "python_version"):
        text = re.sub(key + r"\s*(==|!=|<=|>=|<|>)\s*[\"']([^\"']+)[\"']",
                      lambda m: "%r %s %r" % (ver(env[key]), m.group(1), ver(m.group(2))), text)
        text = re.sub(r"[\"']([^\"']+)[\"']\s*(==|!=|<=|>=|<|>)\s*" + key,
                      lambda m: "%r %s %r" % (ver(m.group(1)), m.group(2), ver(env[key])), text)
    names = dict(env)
    try:
        return bool(eval(text, {"__builtins__": {}}, names))
    except Exception as e:
        raise ValueError("cannot read the condition %r (%s)" % (marker, e))


def listing(name, version=None):
    url = "https://pypi.org/pypi/%s/json" % name if not version else "https://pypi.org/pypi/%s/%s/json" % (name, version)
    req = urllib.request.Request(url, headers={"User-Agent": AGENT})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r), url


def pick_wheel(files, machine):
    """The file pip would take for Python 3.13 on this machine. None when only source is published."""
    if machine.startswith("windows"):
        wants = [r"-cp313-cp313-win_amd64\.whl$", r"-cp3\d+-abi3-win_amd64\.whl$", r"-py3-none-win_amd64\.whl$"]
    else:
        wants = [r"-cp313-cp313-macosx_[\d_]+_arm64\.whl$", r"-cp313-cp313-macosx_[\d_]+_universal2\.whl$",
                 r"-cp3\d+-abi3-macosx_[\d_]+_arm64\.whl$", r"-cp3\d+-abi3-macosx_[\d_]+_universal2\.whl$",
                 r"-py3-none-macosx_[\d_]+_arm64\.whl$"]
    wants += [r"-py3-none-any\.whl$", r"-py2\.py3-none-any\.whl$"]
    for want in wants:
        hits = [f for f in files if re.search(want, f["filename"])]
        if hits: return sorted(hits, key=lambda f: f["filename"])[-1]
    return None


def main(versions_file, out_file):
    pinned = {}
    for line in open(versions_file, encoding="utf-8"):
        line = line.strip()
        if line and "==" in line:
            n, v = line.split("==", 1); pinned[norm(n)] = v.split("+")[0]
    cache, out = {}, {}
    for machine, extra_env in MACHINES.items():
        env = dict(COMMON, **extra_env)
        todo, seen, parts = [norm(n) for n in START], set(), []
        while todo:
            name = todo.pop(0)
            if name in seen: continue
            seen.add(name)
            version = TORCH if name == "torch" else pinned.get(name)
            key = (name, version)
            if key not in cache: cache[key] = listing(name, version)
            data, page = cache[key]
            for req in data["info"].get("requires_dist") or []:
                spec, _, marker = req.partition(";")
                if marker_true(marker.strip(), env):
                    todo.append(norm(re.match(r"[A-Za-z0-9_.\-]+", spec.strip()).group(0)))
            if name == "torch": continue
            f = pick_wheel(data["urls"], machine)
            parts.append({
                "name": name, "version": data["info"]["version"],
                "version_from": "the working environment" if version else "newest on PyPI",
                "file": f["filename"] if f else None, "address": f["url"] if f else None,
                "size": f["size"] if f else None, "sha256": f["digests"]["sha256"] if f else None,
                "page": page, "note": "" if f else "not verified: no ready-built file for this machine on PyPI",
            })
        out[machine] = sorted(parts, key=lambda p: p["name"])
        print("%s: %d parts, %d bytes, %d without a file" % (
            machine, len(parts), sum(p["size"] or 0 for p in parts), sum(1 for p in parts if not p["file"])))
    with open(out_file, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(out, fh, indent=2); fh.write("\n")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
