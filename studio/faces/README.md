Stream E owns this folder: track_face.py, model/, calibrate.py. Contract: WORKSTREAMS.md stream E and engines/PATCHES.md.

# One face detector for Windows and Mac

| File | What it is |
|---|---|
| `track_face.py` | The drop-in for `engines/takeeditor/track_face.ps1`: `python track_face.py <frames folder> <out.json>`, or `track_face.track(frames, out)`. YuNet through OpenCV. Needs numpy and OpenCV only. |
| `model/face_detection_yunet_2023mar.onnx` | Bundled with [its licence](model/LICENSE.txt). Source [YuNet from OpenCV](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) under the MIT licence. SHA-256 `8f2383e4...` (checked by a test). |
| `calibrate.py` | Runs the old and the new detector on the same frames (Windows only), fits the correction, writes the table and the side-by-side picture. |
| `threshold_impact.py` | Does the engines' own sums again with both sets of boxes: the 42% rule, the hand at the face, each shot's framing, the check's verdicts, the b-roll's "same shot" test. |
| `calibration/` | Where the results go: `calibration.md`, `thresholds.md` and their JSON data. Not in the repository: they measure a person's face. |
| `apply_engine_patch.py`, `engine_patch.diff` | The engine patch, applied on 19 December 2026, now five lines. See `engines/PATCHES.md`. |
| `tests/` | `test_faces_track.py`, `test_faces_engine_patch.py`, and `fixture/` (seven local-only frames and the old script's output for them). |

The frames, both detectors' raw output and `side_by_side.jpg` are outside the repository, in
`<Studio>/reference_media/faces/`.

## The correction
`YUNET_TO_WINDOWS_BOX` in `track_face.py`: the box is made 5.35% wider and 5.22% taller and its centre moves up by
3.56% of its height (and 0.4% of its width to the left). Fitted as medians over the frames of one private
recording that the engines' own prep step made. To fit it again: run `calibrate.py`, read the residuals, paste the line it
prints. A test fails when the constant and `calibration/calibration.json` disagree.

## Choosing the old detector
`STUDIO_FACE_DETECTOR=windows` makes `track_face.py` run `engines/takeeditor/track_face.ps1` itself (Windows only).
That is how the old-against-new golden comparison runs after the patch, with no second patch.

## What was found (19 Dec, one recording, one speaker)
- Both detectors found a face in every frame of the recording and of the finished edit.
- With the correction the two boxes agree closely, and one fixed correction was enough: no shot size and no verdict of the
  check changed.
- It is not exact. The box can still be a few percent taller or shorter, so a number that sits within about 5% of a limit can
  land on the other side.
- On frames with b-roll over the picture the two can disagree about which face is the largest. No engine reads those
  frames today.
- Not measured: other faces, skin tones, beards, hats, profiles, two people, the second camera, a pickup, an upright
  phone video, reliable lip sync (both export estimates had low confidence), the same frames on a Mac.
