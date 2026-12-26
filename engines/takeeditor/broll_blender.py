"""The Blender half of broll_apply.py. It decides nothing: every place, time and size comes in the job.
    blender -b --factory-startup -P broll_blender.py -- <job.json>
"do": "look"  writes the frames asked for as JPEG, and what the video is (frames, rate, size) to "info".
              Only used where FFmpeg is not there.
"do": "make"  lays the pictures over the video and writes the stretches in "pieces". Frames count from 0 in the job.
Channels: 1 the finished video, 2 and 9 masks (never shown), 3 the pictures, 5 the speaker again, cut to the circle, 6 rings and
frames, 7 the captions drawn again, 8 the sound (only where FFmpeg is not there to copy it).
"""
import bpy, json, os, sys

job = json.load(open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8"))
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
from extras_common import avcc
sc = bpy.context.scene
r = sc.render
sc.view_settings.view_transform = "Standard"
r.use_sequencer, r.use_compositing = True, False
sed = sc.sequence_editor_create()


def stop(why):
    print("BROLL " + why, flush=True); sys.exit(1)


def cut(strip, f0, f1):
    """only frames f0 up to f1 of a strip that starts on the video's first frame"""
    strip.left_handle, strip.right_handle = 1 + f0, 1 + f1
    return strip


def still(name, path, channel, f0, f1):
    s = sed.strips.new_image(name, path, channel=channel, frame_start=1 + f0)
    s.right_handle = 1 + f1; s.blend_type = "ALPHA_OVER"
    return s


def jpeg(path, frame):
    r.image_settings.media_type = "IMAGE"; r.image_settings.file_format = "JPEG"; r.image_settings.quality = 92
    sc.frame_set(1 + frame); r.filepath = path; bpy.ops.render.render(write_still=True)


def curves():
    """every animation curve of the scene. Blender 5 keeps them in the action's layers; action.fcurves is gone."""
    a = sc.animation_data and sc.animation_data.action
    return [c for l in a.layers for s in l.strips for bag in s.channelbags for c in bag.fcurves] if a else []


base = sed.strips.new_movie("video", job["video"], channel=1, frame_start=1)
el = base.elements[0]; total = int(round(base.right_handle - base.left_handle))
W, H = el.orig_width, el.orig_height
r.resolution_x, r.resolution_y, r.resolution_percentage = W, H, 100

if job["do"] == "look":
    for f in job["frames"]:
        if 0 <= f < total: jpeg(os.path.join(job["folder"], "%06d.jpg" % f), f)
    json.dump({"frames": total, "fps": el.orig_fps, "size": [W, H]}, open(job["info"], "w", encoding="utf-8"))
    sys.exit(0)

if [W, H] != job["size"]: stop("the video is %dx%d, not the %dx%d its description says, so no picture was laid in." % (W, H, *job["size"]))
if total != job["total"]: stop("Blender counts %d frames in the video where %d were expected, so no picture was laid in." % (total, job["total"]))
r.fps = int(round(job["fps"])); r.fps_base = r.fps / job["fps"]
sc.frame_start, sc.frame_end = 1, total

# the video shows only where no picture covers it, so it is not read a second time under one
shown, at = [], 0
for m in job["moments"]:
    if m["covers"]:
        if m["f0"] > at: shown.append((at, m["f0"]))
        at = m["f1"]
if at < total: shown.append((at, total))
if not shown: sed.strips.remove(base)
for n, (f0, f1) in enumerate(shown):
    cut(base if n == 0 else sed.strips.new_movie("video_%d" % n, job["video"], channel=1, frame_start=1), f0, f1)

over = []                                  # what lies over the video, to fade with it at the very end
masks = {}
def masked(strip, path, channel, f0, f1):
    """The circle's mask is one for the whole video. The small pictures never overlap, so theirs share a channel, each for
    its own time: Blender has only 128 channels."""
    if path not in masks: masks[path] = still("mask_%d" % len(masks), path, channel, f0, f1); masks[path].mute = True
    md = strip.modifiers.new("shape", "MASK"); md.input_mask_type = "STRIP"; md.input_mask_strip = masks[path]


for n, m in enumerate(job["moments"]):
    f0, f1 = m["f0"], m["f1"]
    pic = still("pic_%02d" % (n + 1), m["png"], 3, f0, f1); t = pic.transform; over.append(pic)
    t.filter = "BILINEAR"
    # the move: (scale, x, y) at the first frame and one past the last. Blender's y points up
    for f, (s, x, y) in ((1 + f0, m["move"][0]), (1 + f1, m["move"][1])):
        t.scale_x = t.scale_y = s; t.offset_x, t.offset_y = x, -y
        for what in ("scale_x", "scale_y", "offset_x", "offset_y"): t.keyframe_insert(what, frame=f)
    if m.get("mask"): masked(pic, m["mask"], 9, f0, f1)
    if m.get("over"): over.append(still("ring_%02d" % (n + 1), m["over"], 6, f0, f1))
for n, s in enumerate(job["speakers"]):
    me = cut(sed.strips.new_movie("speaker_%02d" % (n + 1), job["video"], channel=5, frame_start=1), s["f0"], s["f1"])
    me.transform.scale_x = me.transform.scale_y = s["scale"]; me.transform.offset_x, me.transform.offset_y = s["x"], -s["y"]
    me.blend_type = "ALPHA_OVER"; masked(me, s["mask"], 2, 0, total)

# the captions, exactly as edit_take.py draws them (tests/test_picture_video.py holds the two against each other)
fpath = os.path.join(HERE, "fonts", "Geist-Bold.ttf")
capfont = bpy.data.fonts.load(fpath, check_existing=True) if job["captions"] and os.path.exists(fpath) else None
if capfont: capfont.pack()
vertical = H > W
for n, k in enumerate(job["captions"]):
    c = sed.strips.new_effect("cap%03d" % n, "TEXT", channel=7, frame_start=1 + k["f0"], length=k["f1"] - k["f0"])
    c.text = "\n".join(k["lines"])
    if capfont: c.font = capfont
    c.font_size = int(round(W * 0.045 if vertical else H * 0.044)); c.color = (1, 1, 1, 1)
    c.use_box, c.box_color, c.box_margin = True, (0.03, 0.04, 0.05, 0.62), 0.012
    if hasattr(c, "box_roundness"): c.box_roundness = 0.5
    c.use_shadow, c.shadow_color, c.shadow_blur, c.shadow_offset = True, (0, 0, 0, 0.5), 0.5, 0.01
    c.wrap_width = 0.97 if vertical else 0.9
    c.location = (0.5, 0.162 if vertical else 0.07)
    c.anchor_x, c.anchor_y = "CENTER", "BOTTOM"; c.alignment_x = "CENTER"
    over.append(c)

fade = job.get("fade")                     # the video ends by going to black: what lies over it goes with it
for s in over if fade else []:
    if s.right_handle - 1 <= fade[0]: continue
    a0 = max(1 + fade[0], int(s.left_handle))
    for f in (a0, fade[1]):
        s.blend_alpha = 1 - (f - 1 - fade[0]) / max(1, fade[1] - 1 - fade[0]); s.keyframe_insert("blend_alpha", frame=f)
moving = curves()
for c in moving:
    for k in c.keyframe_points: k.interpolation = "LINEAR"
if job["moments"] and not moving: stop("this Blender keeps its animation in a way the editor does not know, so the slow move cannot be made.")

if job["sound"]: sed.strips.new_sound("sound", job["video"], channel=8, frame_start=1)
for ws in bpy.data.workspaces:
    if hasattr(ws, "sequencer_scene"): ws.sequencer_scene = sc
if job.get("blend"): bpy.ops.wm.save_as_mainfile(filepath=job["blend"], relative_remap=False)
for f, path in job["stills"]: jpeg(path, f)
if not job["pieces"]: sys.exit(0)


def film(path, f0, f1, sound=False):
    r.image_settings.media_type = "VIDEO"; r.image_settings.file_format = "FFMPEG"
    ff = r.ffmpeg                           # the same settings as edit_take.py: a piece can then be joined to its video
    ff.format, ff.codec, ff.constant_rate_factor, ff.ffmpeg_preset, ff.gopsize = "MPEG4", "H264", "HIGH", "GOOD", r.fps
    if sound: ff.audio_codec, ff.audio_bitrate, ff.audio_channels, ff.audio_mixrate = "AAC", 192, "STEREO", 48000
    else: ff.audio_codec = "NONE"
    sc.frame_start, sc.frame_end = 1 + f0, f1; r.filepath = path
    bpy.ops.render.render(animation=True)


pieces = job["pieces"]
if job["header"]:                          # one frame first: are these pieces of the same kind as the video they join?
    trial = pieces[0]["path"] + ".trial.mp4"; film(trial, pieces[0]["f0"], pieces[0]["f0"] + 1)
    same = avcc(trial) == job["header"]; os.remove(trial)
    if not same:
        print("BROLL the video was made with other settings, so all of it is written again", flush=True)
        pieces = [{"f0": 0, "f1": total, "path": pieces[0]["path"]}]
todo, done = sum(p["f1"] - p["f0"] for p in pieces), 0
def count(*_):
    global done
    done += 1
    if done % 15 == 0 or done == todo: print("BROLL frame %d/%d" % (done, todo), flush=True)
bpy.app.handlers.render_post.append(count)
for p in pieces: film(p["path"], p["f0"], p["f1"], job["sound"])
json.dump(pieces, open(job["made"], "w", encoding="utf-8"))
