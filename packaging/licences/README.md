# Licences and source code of what the installer and the zip ship

The Studio itself is under the GNU General Public License, version 3 or later: the full text is in `LICENSE`, in the
folder above `packaging`. `NOTICE.md`, beside it, lists every other part.

**The zip and the installer contain Qt, Qt for Python and FFmpeg, which are covered by the GNU Lesser General Public
License.** You may change them and use your changed copies with the Studio: they are separate files that can be replaced. They are as their makers built
them. The LGPL is in `LGPL-3.0.txt` here; it adds to the GPL, which is in `LICENSE`. In the zip the files are in
`files\python\Lib\site-packages\PySide6` and `shiboken6`. Their commercial licence file (`LicenseRef-Qt-Commercial.txt`) does not apply here.

| Part | Licence used here | Source code |
|---|---|---|
| Qt 6.12.1 (Core, Gui, Widgets, Network, Svg, Multimedia, MultimediaWidgets, and plugins). Copyright (C) The Qt Company Ltd. and other contributors | LGPL-3.0-only | `qtbase`, `qtsvg`, `qtmultimedia` and `qtimageformats` `-everywhere-src-6.12.1.tar.xz` in https://download.qt.io/official_releases/qt/6.12/6.12.1/submodules/ |
| Qt for Python 6.12.1 (PySide6, Shiboken6). Copyright (C) The Qt Company Ltd. | LGPL-3.0-only | https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/pyside-setup-everywhere-src-6.12.1.tar.xz |
| FFmpeg 9.0.2 (avcodec-63, avformat-63, avutil-61, swresample-7, swscale-10). Copyright (C) 2000-2026 FFmpeg Project | LGPL-2.1-or-later, used under version 3 | https://ffmpeg.org/releases/ffmpeg-9.0.2.tar.gz, unchanged |
| FFmpeg 9.0.2 in OpenCV (`cv2\opencv_videoio_ffmpeg510_64.dll`), a second build, with libvpx 1.17.0 and libaom 3.15.0 | LGPL-2.1-or-later, used under version 3 | the same FFmpeg source. OpenCV's build scripts, which name every version: https://github.com/opencv/opencv_3rdparty/tree/11bef4e1575a7f3c1577e726c1d7845ea02bce45/ffmpeg |

Qt built its FFmpeg with this script and its neighbours, and without FFmpeg's GPL or non-free parts:
https://github.com/qt/qt5/blob/v6.12.1/coin/provisioning/common/windows/install-ffmpeg-msvc.ps1
The full `configure` line is inside each FFmpeg file. FFmpeg is a trademark of Fabrice Bellard.
OpenCV's build can use Cisco's OpenH264 if a computer has it. OpenH264 itself is not shipped.

**Code by others inside Qt, FFmpeg and Mesa** (`opengl32sw.dll`): the list and the licence texts are in `QT-THIRD-PARTY.txt` here.
**Python 3.13.17** keeps its licence in `python\LICENSE.txt`. Code by others inside it, and what was changed, is in `PYTHON-THIRD-PARTY.txt` here.
**The other Python libraries** keep their own licence files, in the `.dist-info` folders of `python\Lib\site-packages`.
What those files leave out is in `OTHER-NOTICES.txt` here.

**Intel IPP ICV 2026.1.0** is inside OpenCV's `cv2.pyd`. It is not free software: Intel allows passing it on unchanged, under the
Intel Simplified Software License in OpenCV's `LICENSE-3RD-PARTY.txt`. `NOTICE.md` holds the permission for it.

**Microsoft Visual C++ runtime files** (`vcruntime140*.dll`, `msvcp140*.dll`, `concrt140.dll`, `vcomp140.dll`, `vcamp140.dll`,
`vccorlib140.dll`): copyright Microsoft Corporation. All rights reserved. They are not free software and not under the GPL.
They come unchanged from the Python, PySide6, shiboken6 and numpy packages. You may use them and pass them on only
unchanged, as part of this program, on Microsoft Windows, with their notices kept, and only as Microsoft's terms allow:
https://learn.microsoft.com/visualstudio/releases/2022/redistribution and
https://learn.microsoft.com/visualstudio/releases/2026/redistribution. The permission that lets the Studio ship with them is in `NOTICE.md`.

## Put this on every release page, beside the zip

The licences ask for the source addresses next to the download, not only inside it. They must keep working for as long as the
zip is offered, so attach those source archives to the release too.

> The Studio is free software under GPL-3.0-or-later. Its source code is the "Source code" archive on this page.
> The zip contains Qt 6.12.1, Qt for Python 6.12.1 and FFmpeg 9.0.2 under the LGPL. Their source code:
> - Qt: qtbase, qtsvg, qtmultimedia and qtimageformats at https://download.qt.io/official_releases/qt/6.12/6.12.1/submodules/
> - Qt for Python: https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/
> - FFmpeg (one build in Qt, one in OpenCV): https://ffmpeg.org/releases/ffmpeg-9.0.2.tar.gz
> - How OpenCV built its copy: https://github.com/opencv/opencv_3rdparty/tree/11bef4e1575a7f3c1577e726c1d7845ea02bce45/ffmpeg
>
> Licences and notices are in `files\app\NOTICE.md` and `files\app\packaging\licences` inside the zip.
