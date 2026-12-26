"""SPDX-License-Identifier: GPL-3.0-or-later"""
import os
import re

from studio.core import paths, version


def test_version_numbers():
    assert version.APP_NAME == "The Studio"
    assert version.version_tuple() == tuple(int(x) for x in version.__version__.split("."))
    assert version.version_tuple("1.2.3rc1") == (1, 2, 3) and version.version_tuple("2.x") == (2, 0)
    assert version.PROTOCOL == 1 and version.PROJECT_SCHEMA == 1 and version.SETTINGS_SCHEMA == 1
    assert version.LICENSE == "GPL-3.0-or-later"


def test_schema_rule_opens_older_refuses_newer():
    assert version.schema_ok(1, 1) and version.schema_ok(1, 2)
    assert not version.schema_ok(2, 1)
    assert not version.schema_ok("1", 1) and not version.schema_ok(True, 1) and not version.schema_ok(0, 1)


def test_pyproject_has_the_same_version_and_licence():
    text = open(os.path.join(paths.app_root(), "pyproject.toml"), encoding="utf-8").read()
    assert re.search(r'^version = "%s"' % re.escape(version.__version__), text, re.M)
    assert 'license = "GPL-3.0-or-later"' in text


def test_engines_commit_matches_the_hash_file():
    first = open(os.path.join(paths.engines_dir(), "HASHES.txt"), encoding="utf-8").readline()
    assert version.ENGINES_COMMIT in first
