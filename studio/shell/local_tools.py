# SPDX-License-Identifier: GPL-3.0-or-later
"""Use a specified Windows development installation without downloading packs."""
from pathlib import Path
import shutil

from studio.core import paths
from studio.setup.api import Need, PackStatus, Signals
from studio.setup.packs import VOICE_CLEANER, VOICE_FOLLOWER


class LocalTools:
    def __init__(self, root, blender):
        root = Path(root).resolve()
        python = root / "tts/.venv/Scripts/python.exe"
        self._tools = paths.tool_layout(python=str(python))
        home = root / "tts/hf-cache"
        voice = Path(self._tools["voice_tools"])
        cleaner = (voice / "onnx/onnxruntime/__init__.py").is_file() and (voice / "models").is_dir()
        blur = (voice / "onnx/onnxruntime/__init__.py").is_file() and Path(self._tools["matte"]).is_file()
        if not cleaner: self._tools["voice_tools"] = None
        if not blur: self._tools["matte"] = None
        self._tools.update(face_python=paths.python_program(), blender=str(Path(blender).resolve()), engine_site=None, hf_home=str(home))
        for file in (python, Path(self._tools["blender"]), Path(self._tools["engines"]) / "make_edit.py"):
            if not file.is_file():
                raise FileNotFoundError(f"Missing local editor tool: {file}")
        packs = [("engine_site", "Editing tools"), ("blender", "Blender")]
        for name, label, folder in (
            ("model_whisper", "Speech recognition", "openai--whisper-small.en"),
            ("model_wav2vec2", "Word timing", "facebook--wav2vec2-large-960h-lv60-self"),
            ("model_depth", "Depth model", "depth-anything--Depth-Anything-V2-Small-hf"),
        ):
            cache = home / "hub" / ("models--" + folder) / "snapshots"
            if not cache.is_dir() or not any(cache.iterdir()):
                raise FileNotFoundError(f"Missing local model: {cache}")
            packs.append((name, label))
        self._packs = [PackStatus(name, label, "", "ready", 0, 0, "this computer", "editing",
                                  "Using the existing local installation.") for name, label in packs]
        self._packs += [PackStatus(name, "Voice cleaner", "", "ready" if cleaner else "missing", 0, 0, "this computer", "a clean voice",
                                   "Using the existing local installation." if cleaner else "Not here.") for name in VOICE_CLEANER]
        cache = home / "hub/models--moonshine-ai--moonshine-streaming-tiny/snapshots"
        follower = cache.is_dir() and any(cache.iterdir())
        self._packs.append(PackStatus(VOICE_FOLLOWER, "Following your voice", "", "ready" if follower else "missing", 0, 0, "this computer",
                                      "following your voice faster", "Using the existing local installation." if follower else "Not here."))
        self._packs.append(PackStatus("matte_model", "Background blur", "", "ready" if blur else "missing", 0, 0, "this computer", "a soft background",
                                      "Using the existing local installation." if blur else "Not here."))
        self.signals = Signals()
        self._free = shutil.disk_usage(root).free

    def status(self):
        return list(self._packs)

    def need(self):
        return Need(0, 0, 0, self._free, True)

    def tools(self):
        return self._tools.copy()

    def busy(self):
        return False

    def missing_for(self, kind):
        return []
