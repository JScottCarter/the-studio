"""SPDX-License-Identifier: GPL-3.0-or-later"""
import os
import sys

from studio.core import paths

WIN_ENV = {"APPDATA": r"C:\Users\ann\AppData\Roaming", "LOCALAPPDATA": r"C:\Users\ann\AppData\Local", "USERPROFILE": r"C:\Users\ann"}
MAC_ENV = {"HOME": "/Users/ann"}
W = dict(system="windows", env=WIN_ENV)
M = dict(system="mac", env=MAC_ENV)


def test_windows_folders_as_the_contracts_give_them():
    assert paths.config_dir(**W) == r"C:\Users\ann\AppData\Roaming\Studio"
    assert paths.settings_file(**W) == r"C:\Users\ann\AppData\Roaming\Studio\settings.json"
    assert paths.data_dir(**W) == r"C:\Users\ann\AppData\Local\Studio"
    assert paths.cache_dir(**W) == r"C:\Users\ann\AppData\Local\Studio\cache"
    assert paths.logs_dir(**W) == r"C:\Users\ann\AppData\Local\Studio\logs"
    assert paths.app_log(**W) == r"C:\Users\ann\AppData\Local\Studio\logs\app.log"
    assert paths.engine_site_dir(**W) == r"C:\Users\ann\AppData\Local\Studio\runtime\engine-site"
    assert paths.hf_home(**W) == r"C:\Users\ann\AppData\Local\Studio\models\hf-cache"
    assert paths.depth_cache(**W) == r"C:\Users\ann\AppData\Local\Studio\cache\depth"
    assert paths.ffmpeg_dir(**W) == r"C:\Users\ann\AppData\Local\Studio\runtime\ffmpeg"
    assert paths.voice_tools_dir(**W) == r"C:\Users\ann\AppData\Local\Studio\runtime\voice"
    assert paths.blender_dir("5.2.3", **W) == r"C:\Users\ann\AppData\Local\Studio\runtime\blender\5.2.3"
    assert paths.blender_binary("5.2.3", **W).endswith(r"\runtime\blender\5.2.3\blender.exe")
    assert paths.projects_dir(**W) == r"C:\Users\ann\Documents\Studio"


def test_mac_folders_as_the_contracts_give_them():
    assert paths.config_dir(**M) == "/Users/ann/Library/Application Support/Studio"
    assert paths.settings_file(**M) == "/Users/ann/Library/Application Support/Studio/settings.json"
    assert paths.data_dir(**M) == "/Users/ann/Library/Application Support/Studio"
    assert paths.cache_dir(**M) == "/Users/ann/Library/Caches/Studio"
    assert paths.logs_dir(**M) == "/Users/ann/Library/Application Support/Studio/logs"
    assert paths.hf_home(**M) == "/Users/ann/Library/Application Support/Studio/models/hf-cache"
    assert paths.depth_cache(**M) == "/Users/ann/Library/Caches/Studio/depth"
    assert paths.blender_binary("5.2.3", **M) == \
        "/Users/ann/Library/Application Support/Studio/runtime/blender/5.2.3/Blender.app/Contents/MacOS/Blender"
    assert paths.projects_dir(**M) == "/Users/ann/Documents/Studio"


def test_windows_without_the_variables_falls_back_to_the_user_folder():
    env = {"USERPROFILE": r"C:\Users\ann"}
    assert paths.config_dir("windows", env) == r"C:\Users\ann\AppData\Roaming\Studio"
    assert paths.data_dir("windows", env) == r"C:\Users\ann\AppData\Local\Studio"


def test_a_chosen_projects_folder_wins():
    assert paths.projects_dir(r"D:\Videos", **W) == r"D:\Videos"
    assert paths.projects_dir("", **M) == "/Users/ann/Documents/Studio"


def test_studio_home_moves_everything_under_one_folder():
    env = dict(WIN_ENV, STUDIO_HOME=r"D:\portable")
    assert paths.config_dir("windows", env) == r"D:\portable\config"
    assert paths.data_dir("windows", env) == r"D:\portable\data"
    assert paths.cache_dir("windows", env) == r"D:\portable\data\cache"
    assert paths.projects_dir("", "windows", env) == r"D:\portable\projects"
    env = dict(MAC_ENV, STUDIO_HOME="/Volumes/stick")
    assert paths.cache_dir("mac", env) == "/Volumes/stick/data/cache"
    assert paths.app_log("mac", env) == "/Volumes/stick/data/logs/app.log"


def test_tool_layout_has_the_keys_of_job_json():
    for kw in (W, M):
        t = paths.tool_layout(python="PY", **kw)
        assert sorted(t) == sorted(["python", "engines", "blender", "ffmpeg", "engine_site", "voice_tools", "matte", "hf_home", "depth", "cache"])
        assert t["python"] == "PY" and t["ffmpeg"] is None
        assert t["depth"] == paths.depth_cache(**kw) and t["cache"] == paths.cache_dir(**kw)
    assert paths.tool_layout()["python"] == sys.executable


def test_this_computer_gives_real_absolute_paths():
    for f in (paths.config_dir, paths.data_dir, paths.cache_dir, paths.logs_dir, paths.projects_dir, paths.documents_dir):
        assert os.path.isabs(f()), f.__name__
    assert os.path.basename(paths.config_dir()) == "Studio"


def test_app_root_and_engines_dir_are_this_repository():
    root = paths.app_root()
    assert os.path.isfile(os.path.join(root, "pyproject.toml"))
    assert os.path.isfile(os.path.join(paths.engines_dir(), "make_edit.py"))


def test_project_paths_are_relative_with_forward_slashes():
    project = os.path.join(paths.app_root(), "some project")
    full = os.path.join(project, "edit_v001", "My_take_01_16x9.mp4")
    assert paths.to_project_path(project, full) == "edit_v001/My_take_01_16x9.mp4"
    assert paths.from_project_path(project, "edit_v001/My_take_01_16x9.mp4") == os.path.normpath(full)


def test_no_function_creates_a_folder():
    env = dict(WIN_ENV, STUDIO_HOME=os.path.join(paths.app_root(), "tests", "_tmp", "never_made"))
    paths.config_dir("windows", env); paths.tool_layout("windows", env)
    assert not os.path.exists(env["STUDIO_HOME"])
