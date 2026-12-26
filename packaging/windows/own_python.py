"""Keeps the zip's Python to its own libraries. SPDX-License-Identifier: GPL-3.0-or-later

In the zip, Python's own library is python313.zip. Python then also searches the folders that another Python 3.13 on the
computer wrote in the registry, before its own. build.py puts this file in site-packages as sitecustomize.py, so it runs
at every start, also for the Studio's child processes, and takes those folders out again. What the Studio itself asks
for with PYTHONPATH, such as the downloaded engine, stays.
"""
import os
import sys


def mine(entry, home, asked):
    entry = os.path.normcase(os.path.realpath(entry))
    return entry == home or entry.startswith(home + os.sep) or entry in asked


def main():
    home = os.path.normcase(os.path.dirname(os.path.realpath(sys.executable)))
    wanted = "" if sys.flags.ignore_environment else os.environ.get("PYTHONPATH", "")
    asked = {os.path.normcase(os.path.realpath(p)) for p in wanted.split(os.pathsep) if p}
    sys.path[:] = [entry for entry in sys.path if mine(entry, home, asked)]


if __name__ == "sitecustomize": main()
