# NOTICE: third-party parts

The Studio itself is GPL-3.0-or-later (see LICENSE), copyright 2026 Scott Carter.

Every licence below was read at its maker's own source on Dec 25, 2026, for the version named, unless the row says otherwise.
**A new version means reading it again** and changing the row. Nobody may ship a release while a row says "to be confirmed".
The licence texts and source addresses for what is shipped are in [packaging/licences](packaging/licences/README.md).

"Ships" means it is inside the installer and the zip. "Downloads" means the app fetches it on first run, from its own
publisher, unchanged. "Yours" means the person installs it themselves and the app only starts it.

## Additional permission under section 7 of the GNU GPL, version 3

If you modify this Program, or any covered work, by linking or combining it with any of the libraries named here (or a modified
version of them), containing parts covered by the terms of their own licences, the licensors of this Program grant you additional
permission to convey the resulting work:

- the Microsoft Visual C++ runtime libraries;
- OpenCV with the Intel Integrated Performance Primitives (IPP ICV);
- PyTorch, Hugging Face Transformers, the regex package, and the NVIDIA CUDA Toolkit libraries, NVIDIA cuDNN, Intel oneMKL and the
  Intel OpenMP runtime that come inside PyTorch.

This includes conveying unmodified copies of the Microsoft and OpenCV libraries together with this Program. The Corresponding
Source of such a work need not include the source code of the parts of these libraries that are not free software. Each library stays
under its own terms, and this permission gives no right to pass on the NVIDIA or Intel libraries beyond what their makers allow.

## Parts in or beside the app

| Part | Used for | How it reaches the person | Licence | Source |
|---|---|---|---|---|
| Python 3.13.17, with OpenSSL 3.5.9, SQLite 3.50.4, libffi 3.4.4, bzip2 1.0.8, XZ (liblzma) 5.2.5, zlib 1.3.1, libmpdec 4.0.0, Expat 2.8.5 | runs the app and the engines | ships | [PSF-2.0](https://github.com/python/cpython/blob/v3.13.17/LICENSE); OpenSSL Apache-2.0; SQLite and liblzma public domain; libffi and Expat MIT; bzip2 its own BSD-style licence; zlib Zlib; libmpdec BSD-2-Clause. Read at tag v3.13.17 and in github.com/python/cpython-source-deps, Dec 25, 2026 | python.org, from nuget.org/packages/python |
| PySide6 6.12.1 (PySide6_Essentials, PySide6_Addons) and shiboken6 6.12.1 | the window | ships | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only; used here under LGPL-3.0. Read at pypi.org and in github.com/pyside/pyside-setup, tag v6.12.1, Dec 25, 2026 | [packaging/licences](packaging/licences/README.md) |
| Qt 6.12.1 (Core, Gui, Widgets, Network, Svg, Multimedia, MultimediaWidgets, plugins) | the window | ships, inside PySide6 | the same choice; used here under LGPL-3.0. Read in github.com/qt (qtbase, qtsvg, qtmultimedia, qtimageformats), tag v6.12.1, Dec 25, 2026. Code by others: packaging/licences/QT-THIRD-PARTY.txt | [packaging/licences](packaging/licences/README.md) |
| FFmpeg 9.0.2 libraries (inside PySide6) | playing video | ships, inside PySide6 | LGPL-2.1-or-later; used here under version 3. Read in the files themselves and at github.com/FFmpeg/FFmpeg, tag n9.0.2, Dec 25, 2026 | https://ffmpeg.org/releases/ffmpeg-9.0.2.tar.gz |
| Mesa llvmpipe 11.2.2 with LLVM 3.6.2 (opengl32sw.dll, inside PySide6) | drawing without a good graphics card | ships, inside PySide6 | MIT, BSL-1.0 and NCSA. Read at doc.qt.io/qt-6.12/qt-attribution-llvmpipe.html and github.com/llvm/llvm-project, tag llvmorg-3.6.2, Dec 25, 2026 | mesa3d.org, llvm.org |
| Microsoft Visual C++ runtime files 14.51, 14.44, 14.40 and 14.24 (from the Python, PySide6, shiboken6 and numpy packages) | Python, Qt and PyTorch need them | ships, unchanged | Microsoft's redistribution terms, not free software; see the additional permission above. Read at learn.microsoft.com/visualstudio/releases/2022/redistribution, Dec 25, 2026 | microsoft.com |
| numpy 2.5.4, with OpenBLAS and the GCC runtime | engines, face detector | ships; also downloads (engine site) | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0; OpenBLAS BSD-3-Clause; GCC runtime GPL-3.0-or-later WITH GCC-exception-3.1. Read in the package, Dec 25, 2026 | [numpy.org](https://pypi.org/project/numpy/2.5.4/) |
| Pillow 13.0.0, with FreeType, HarfBuzz, Raqm, libjpeg-turbo, libtiff, libwebp, libavif, OpenJPEG, Little CMS and others | engines (pictures) | ships; also downloads (engine site) | MIT-CMU; the libraries inside under their own free licences (FreeType: the FreeType License). Read in the package, Dec 25, 2026 | [python-pillow.org](https://pypi.org/project/pillow/13.0.0/) |
| OpenCV 5.1.0 (opencv-python-headless 5.1.0.95) | the face detector | ships | Apache-2.0, the packaging MIT, with the parts in its LICENSE-3RD-PARTY.txt. Read in the package, Dec 25, 2026 | [opencv.org](https://pypi.org/project/opencv-python-headless/5.1.0.95/) |
| Intel IPP ICV 2026.1.0 (inside OpenCV) | fast arithmetic | ships, inside OpenCV, unchanged | Intel Simplified Software License, not free software; see the additional permission above. Read in the package, Dec 25, 2026 | intel.com |
| FFmpeg 9.0.2 library, with libvpx 1.17.0 and libaom 3.15.0 (inside OpenCV) | reading video | ships, inside OpenCV | LGPL-2.1-or-later, used here under version 3; libvpx BSD-3-Clause; libaom BSD-2-Clause. Read in the package, Dec 25, 2026 | [packaging/licences](packaging/licences/README.md) |
| YuNet 2023mar | default face detector | ships | [MIT](studio/faces/model/LICENSE.txt) | [OpenCV Zoo](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) |
| Silero VAD 6.3 | finds speech (the network's weights; our own numpy code follows its published model code) | ships | [MIT](engines/takeeditor/models/silero_vad_LICENSE.txt). Read at tag v6.3, Dec 25, 2026 | [snakers4/silero-vad](https://github.com/snakers4/silero-vad) |
| keyring 25.7.0, jaraco.classes 3.4.0, jaraco.context 6.1.2, jaraco.functools 4.6.0, more-itertools 11.2.1 | keeps keys in the system keychain | ships | MIT. Read in the package, Dec 25, 2026 | pypi.org |
| pywin32-ctypes 0.2.3 | needed by keyring on Windows | ships | BSD-3-Clause. Read in the package, Dec 25, 2026 | pypi.org/project/pywin32-ctypes |
| Geist Bold (fonts/Geist-Bold.ttf in the engines) | caption text | ships | SIL Open Font License 1.1, Copyright (c) 2023 Vercel, in collaboration with basement.studio; Copyright 2024 The Geist Project Authors. Read in engines/takeeditor/fonts/Geist-OFL-LICENSE.txt | vercel.com/font |
| libebur128 | the numbers of the loudness filter in six engine files | ships, as numbers in our own code | MIT, Copyright (c) 2011 Jan Kokemüller. Read at github.com/jiixyj/libebur128, Dec 25, 2026. The text is in packaging/licences/OTHER-NOTICES.txt | github.com/jiixyj/libebur128 |
| PyTorch (torch) 2.8.0 | speech and depth models | downloads (the "engine site", one build per machine) | BSD-3-Clause, with parts under other free licences in its LICENSE file. Read at tag v2.8.0, Dec 25, 2026 | [pytorch.org](https://github.com/pytorch/pytorch/tree/v2.8.0) |
| NVIDIA CUDA 12.8 and cuDNN 9.7 libraries (inside PyTorch for Windows with an NVIDIA card) | running the models on the graphics card | downloads, inside PyTorch, from pytorch.org. **Never ship them** | not free software: NVIDIA's terms for [CUDA](https://docs.nvidia.com/cuda/eula/index.html) and [cuDNN](https://docs.nvidia.com/cudnn/reference/eula). Read in NVIDIA's own packages, Dec 25, 2026. Which files PyTorch holds was read in its build scripts, not in the file itself | developer.nvidia.com |
| Intel oneMKL and Intel OpenMP runtime (inside PyTorch for Windows) | fast arithmetic on the processor | downloads, inside PyTorch, from pytorch.org. **Never ship them** | not free software: the Intel Simplified Software License (oneMKL) and the Intel End User License Agreement for Developer Tools (OpenMP). Read in Intel's packages mkl-static and intel-openmp 2025.2.0, Dec 25, 2026. Which files PyTorch holds: as in the row above | pypi.org/project/mkl-static, pypi.org/project/intel-openmp |
| scipy 1.18.1 | engines (sound) | downloads (engine site) | BSD-3-Clause; OpenBLAS and GCC runtime as in numpy; on a Mac also libquadmath, LGPL-2.1-or-later. Read in the package, Dec 25, 2026 | [scipy.org](https://pypi.org/project/scipy/1.18.1/) |
| transformers 5.2.0 | runs the speech and picture models | downloads (engine site) | Apache-2.0. Read in the package, Dec 25, 2026 | [Hugging Face](https://pypi.org/project/transformers/5.2.0/) |
| huggingface-hub 1.33.0 | fetches the models | downloads (engine site) | Apache-2.0. Read in the package, Dec 25, 2026 | [Hugging Face](https://pypi.org/project/huggingface-hub/1.33.0/) |
| safetensors 0.5.3 | model files | downloads (engine site) | Apache-2.0. Read at tag v0.5.3, Dec 25, 2026 | [Hugging Face](https://pypi.org/project/safetensors/0.5.3/) |
| 31 smaller packages | needed by the ones above | downloads (engine site) | Read in each package, Dec 25, 2026: see the next table | pypi.org |
| Model `openai/whisper-small.en` (0.9 GB) | speech to text, word times | downloads from Hugging Face | Apache-2.0 on its page, MIT in the maker's own repository. Read Dec 25, 2026 | huggingface.co/openai/whisper-small.en, github.com/openai/whisper |
| Model `facebook/wav2vec2-large-960h-lv60-self` (1.2 GB) | a second, word-for-word hearing | downloads from Hugging Face | Apache-2.0 on its page, MIT in the maker's own repository. Read Dec 25, 2026 | huggingface.co/facebook/wav2vec2-large-960h-lv60-self, github.com/facebookresearch/fairseq |
| Model `depth-anything/Depth-Anything-V2-Small-hf` (0.1 GB) | depth for the background blur | downloads from Hugging Face | Apache-2.0. The larger sizes are CC-BY-NC-4.0: never switch to one. Read Dec 25, 2026 | huggingface.co/depth-anything/Depth-Anything-V2-Small-hf |
| Blender 5.2.3 (with its own Python 3.13.13 and FFmpeg 8.1) | grades, renders and encodes the video | downloads from blender.org, unchanged | GPL-3.0-or-later as a whole. Read at blender.org/about/license and in Blender's source at tag v5.2.3, Dec 25, 2026 | blender.org |
| FFmpeg 9.1, Windows "essentials" build by Gyan Doshi (ffmpeg.exe, ffprobe.exe; ffplay.exe comes along unused) | recording, picture styles, captions inside the video | downloads from the maker's GitHub releases, unchanged; Windows only. On a Mac the app uses one the person chooses | [GPL-3.0](LICENSE): read in the README.txt and LICENSE inside the archive, and at gyan.dev/ffmpeg/builds ("All builds are 64-bit, static and licensed as GPLv3"), Dec 24, 2026 | [build](https://www.gyan.dev/ffmpeg/builds/), [FFmpeg source it was built from](https://github.com/FFmpeg/FFmpeg/commit/74e4393595) |
| ONNX Runtime (onnxruntime 1.32.0) | runs the two voice networks and the one that finds the person; its reports to Microsoft are switched off before it starts | downloads from pypi.org ("voice tools") | MIT, Copyright (c) Microsoft Corporation. Other makers' notices are in ThirdPartyNotices.txt inside the package. Read in the package and at tag v1.32.0, Dec 25, 2026 | github.com/microsoft/onnxruntime |
| Model `Ceva-IP/DPDFNet` (dpdfnet2_48khz_hr.onnx, 10 MB) | room noise out of a voice; the way it is run follows the maker's real_time_demo.py | downloads from Hugging Face | Apache-2.0. Read at its page, commit dd6818d and in the LICENSE of the maker's code, Dec 25, 2026 | huggingface.co/Ceva-IP/DPDFNet, github.com/ceva-ip/DPDFNet |
| Model `anvuew/dereverb_room`, converted by audiojs (dereverb-room.fp16.onnx, 60 MB) | room echo out of a voice | downloads from Hugging Face | GPL-3.0. Read at both pages, commits 0b85f5b and b4c2d14, and in the converted copy's LICENSE, Dec 25, 2026. Architecture by Lu, Wang, Kong and Hung (ByteDance); code by Phil Wang and Roman Solovyev (ZFTurbo) | huggingface.co/audiojs/dereverb-room, huggingface.co/anvuew/dereverb_room |
| Model RobustVideoMatting v1.0.0 (rvm_mobilenetv3_fp32.onnx, 15 MB) | finds the person, for a soft background | downloads from the maker's GitHub releases | [GPL-3.0](LICENSE): read in LICENSE at tag v1.0.0, Dec 25, 2026 | github.com/PeterL1n/RobustVideoMatting |
| Model `moonshine-ai/moonshine-streaming-tiny` (0.2 GB) | follows your voice in the script strip | downloads from Hugging Face | MIT, Copyright (c) 2025 Useful Sensors, Inc. The older non-streaming models for other languages are non-commercial: never switch to one. Read at its page, commit f8e9dfd, and in the maker's LICENSE, Dec 25, 2026 | huggingface.co/moonshine-ai/moonshine-streaming-tiny, github.com/moonshine-ai/moonshine |
| MLT (`melt`), any version | only the alternative renderer mlt_render.py; not offered in the app | not shipped | the library LGPL-2.1, the program GPL-2.0-or-later. Read at github.com/mltframework/mlt, main branch, Dec 25, 2026 | mltframework.org |
| Audacity, any version | only audacity_ctl.py | yours | GPL-3.0. Read at github.com/audacity/audacity, main branch, Dec 25, 2026 | audacityteam.org |
| DeepFilterNet (`deep-filter`), any version | a voice clean-up, only if the person has it | yours | MIT or Apache-2.0. Read in its README, main branch, Dec 25, 2026 | github.com/Rikorose/DeepFilterNet |

### The smaller packages of the engine site

| Part | Licence, read in the package or at its tag, Dec 25, 2026 |
|---|---|
| [annotated-doc 0.0.5](https://pypi.org/project/annotated-doc/0.0.5/) | MIT |
| [anyio 4.16.0](https://pypi.org/project/anyio/4.16.0/) | MIT |
| [certifi 2026.10.23](https://pypi.org/project/certifi/2026.10.23/) | MPL-2.0 |
| [click 8.5.0](https://pypi.org/project/click/8.5.0/) | BSD-3-Clause |
| [colorama 0.4.6](https://pypi.org/project/colorama/0.4.6/) | BSD-3-Clause |
| [filelock 4.2.4](https://pypi.org/project/filelock/4.2.4/) | MIT |
| [fsspec 2026.9.0](https://pypi.org/project/fsspec/2026.9.0/) | BSD-3-Clause |
| [h11 0.16.0](https://pypi.org/project/h11/0.16.0/) | MIT |
| [hf-xet 1.8.0](https://pypi.org/project/hf-xet/1.8.0/) | Apache-2.0 (Rust parts inside: mostly MIT/Apache-2.0; `colored` 3.1.1 and `option-ext` 0.2.0 are MPL-2.0) |
| [httpcore 1.0.9](https://pypi.org/project/httpcore/1.0.9/) | BSD-3-Clause |
| [httpx 0.28.1](https://pypi.org/project/httpx/0.28.1/) | BSD-3-Clause |
| [idna 3.20](https://pypi.org/project/idna/3.20/) | BSD-3-Clause |
| [jinja2 3.1.6](https://pypi.org/project/jinja2/3.1.6/) | BSD-3-Clause |
| [markdown-it-py 4.2.0](https://pypi.org/project/markdown-it-py/4.2.0/) | MIT |
| [markupsafe 3.0.3](https://pypi.org/project/markupsafe/3.0.3/) | BSD-3-Clause |
| [mdurl 0.1.2](https://pypi.org/project/mdurl/0.1.2/) | MIT |
| [mpmath 1.3.0](https://pypi.org/project/mpmath/1.3.0/) | BSD-3-Clause |
| [networkx 3.7](https://pypi.org/project/networkx/3.7/) | BSD-3-Clause |
| [packaging 26.3](https://pypi.org/project/packaging/26.3/) | Apache-2.0 OR BSD-2-Clause |
| [pygments 2.21.0](https://pypi.org/project/pygments/2.21.0/) | BSD-2-Clause |
| [pyyaml 6.0.3](https://pypi.org/project/pyyaml/6.0.3/) | MIT |
| [regex 2026.9.29](https://pypi.org/project/regex/2026.9.29/) | Apache-2.0 AND CNRI-Python |
| [rich 15.0.0](https://pypi.org/project/rich/15.0.0/) | MIT |
| [setuptools 78.1.0](https://pypi.org/project/setuptools/78.1.0/) | MIT; vendored: autocommand 2.2.2 (LGPL-3.0), validate-pyproject schemas (MPL-2.0), others MIT, Apache-2.0, BSD, PSF-2.0 |
| [shellingham 1.5.4](https://pypi.org/project/shellingham/1.5.4/) | ISC |
| [sympy 1.14.0](https://pypi.org/project/sympy/1.14.0/) | BSD-3-Clause (one parser file set: MIT) |
| [tokenizers 0.22.2](https://pypi.org/project/tokenizers/0.22.2/) | Apache-2.0 |
| [tqdm 4.70.1](https://pypi.org/project/tqdm/4.70.1/) | MPL-2.0 AND MIT |
| [typer 0.27.3](https://pypi.org/project/typer/0.27.3/) | MIT (holds a copy of Click, BSD-3-Clause) |
| [typer-slim 0.24.0](https://pypi.org/project/typer-slim/0.24.0/) | MIT |
| [typing-extensions 4.16.0](https://pypi.org/project/typing-extensions/4.16.0/) | PSF-2.0 |

## The person's own AI programs and services (never shipped)

| Part | Used for | How | Terms |
|---|---|---|---|
| Claude Code | the person's own signed-in AI app (docs/contracts/AMENDMENTS.md, amendment 1) | yours | [Anthropic's terms](https://code.claude.com/docs/en/legal-and-compliance). Read Dec 25, 2026: they do not say plainly whether an app may start the person's own signed-in program. The owner decided that day to offer it |
| Codex | the person's own signed-in AI app (amendment 1) | yours | [OpenAI's terms](https://openai.com/policies/row-terms-of-use/). Read Dec 25, 2026: as in the row above, and the same decision |
| Anthropic API, OpenAI API, Gemini API | a pasted key (switched off today) | yours | Read Dec 25, 2026: [Anthropic](https://www.anthropic.com/legal/commercial-terms), [OpenAI](https://openai.com/policies/services-agreement/), [Gemini](https://ai.google.dev/gemini-api/terms) (18 or older; not for consumer use; people may read what an unpaid key sends) |
| Ollama, LM Studio | a model on the person's own computer | yours | Read Dec 25, 2026: [Ollama](https://github.com/ollama/ollama/blob/main/LICENSE) MIT, [LM Studio](https://lmstudio.ai/app-terms) its own terms |
| pypi.org (files.pythonhosted.org), pytorch.org, blender.org, GitHub | host the other parts | first-run download, after a press of the button | Nothing of the person's is sent; like any web site they see the computer's internet address. Read in studio/setup, Dec 25, 2026 |
| Hugging Face | hosts the models | first-run download | Read Dec 25, 2026: [its terms](https://huggingface.co/terms-of-service) apply to whoever downloads |
| Wikimedia Commons, the Library of Congress, NASA | picture search (broll_find.py, on the Pictures page), only after a yes | search words are sent | Read Dec 25, 2026: [Wikimedia](https://foundation.wikimedia.org/wiki/Policy:Wikimedia_Foundation_User-Agent_Policy), [Library of Congress](https://www.loc.gov/legal/), [NASA](https://www.nasa.gov/nasa-brand-center/images-and-media/). Each picture has its own licence: only those on the list in media_licences.json are accepted, and it is read again at the download. A server that refuses is left alone for as long as its Retry-After says (10 minutes when it says nothing; the Library of Congress for an hour), the Library of Congress gets at most 10 questions a minute, and a NASA picture is accepted only when every maker its page names is NASA. The credits call it "NASA media, not copyrighted", not public domain. Wikimedia asks for a contact address in the User-Agent: the project's address on GitHub is sent to all three libraries, and nothing about the person. The Library of Congress gave only errors when it was tried on Dec 25, 2026, so its real answers have not been tried. The credits are written beside each video, in a file ending in _CREDITS.txt |
| Incompetech, music by Kevin MacLeod | free music search (studio/rooms/free_music.py, on the Music page), only after a press | the Studio asks for the list and for each track that is played or used; the search runs on this computer | Read Dec 26, 2026: [its page for programs](https://incompetech.com/agent-section/), [its questions and answers](https://incompetech.com/music/royalty-free/faq.html). All tracks are under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/): free in any video as long as the maker is credited. Only a track whose own entry in the list names that license is offered. The project's address on GitHub is sent, and nothing about the person; like any web site it sees the computer's internet address. No track is shipped with the Studio |

## Building and testing only

| Part | Used for | Licence |
|---|---|---|
| pytest | running the tests | MIT. Read at github.com/pytest-dev/pytest, Dec 25, 2026 |
| setuptools | building the package (also among the smaller packages above) | MIT. Read in the package, Dec 25, 2026 |
| pefile 2024.8.26 | building the zip and the installer | MIT. Read at its tag, Dec 25, 2026 |
| Inno Setup 7.1.1 | makes the Windows installer; its setup program is part of the installer, not of the zip | [its own licence](https://github.com/jrsoftware/issrc/blob/is-7_1_1/license.txt), free for any use. Read at its tag, Dec 25, 2026 |
| GitHub Actions checkout v4, setup-python v5, upload-artifact v4 | the test and build machines | MIT. Read at their tags, Dec 25, 2026 |

## Code adapted from others

- `studio/look/spec.py`: white balance and saturation math adapted from Blender, copyright 2001-2002 NaN Holding BV and
  Blender Authors, GPL-2.0-or-later, used here under GPL-3.0-or-later. Read at v5.2.3, Dec 25, 2026.
  projects.blender.org/blender/blender
- `engines/takeeditor/voice_denoise.py`, take_noise(): follows real_time_demo.py of DPDFNet by Ceva, Apache-2.0, rewritten and
  changed. Read Dec 25, 2026. github.com/ceva-ip/DPDFNet
- `engines/takeeditor/voice_denoise.py`, take_echo(): follows demix() in Music-Source-Separation-Training, MIT, copyright 2024
  Roman Solovyev (ZFTurbo), rewritten and changed. Read Dec 25, 2026. github.com/ZFTurbo/Music-Source-Separation-Training
- `engines/takeeditor/voice_spans.py`: follows the model code of Silero VAD 6.3, MIT. The text is beside its model file.

The licence texts for DPDFNet and Music-Source-Separation-Training are in packaging/licences/OTHER-NOTICES.txt.

## The engines

`engines/takeeditor/` is the Take Editor at commit e7a4e03, the owner's own code, with the changes in engines/PATCHES.md. Its old
licence file (MIT with the Commons Clause) is not copied here on purpose: the owner relicenses it under GPL-3.0-or-later in
this repository.
