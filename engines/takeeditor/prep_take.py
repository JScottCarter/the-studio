"""Frames and audio of a take for the face track and the subtitles (Blender: this Python has the video reader).

blender.exe -b --factory-startup -P prep_take.py -- <take.mp4> <out folder> [--fps 2] [--width 960]

Writes <out>\\frames\\<frame number>.jpg (every take frame at about --fps a second, --width wide) and
<out>\\audio16k.wav (16 kHz mono, what take_srt.py reads). Prints "PREP <take fps> <take width> <take height>".
"""
import bpy, os, sys, glob, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from render_common import old_clock, own_clock

ap = argparse.ArgumentParser()
ap.add_argument("take"); ap.add_argument("out")
ap.add_argument("--fps", type=float, default=2.0)
ap.add_argument("--width", type=int, default=960)
a = ap.parse_args(sys.argv[sys.argv.index("--") + 1:])

take = os.path.abspath(a.take)
frames = os.path.join(a.out, "frames")
os.makedirs(frames, exist_ok=True)
for f in glob.glob(os.path.join(frames, "*.jpg")):
    os.remove(f)                                       # our own frames from the last run

clip = bpy.data.movieclips.load(take); fps = clip.fps or 30.0; w, h = clip.size; bpy.data.movieclips.remove(clip)
sc = bpy.context.scene
sc.render.fps, sc.render.fps_base = int(round(fps)), int(round(fps)) / fps
sc.render.resolution_x, sc.render.resolution_y = a.width, int(a.width * h / w) // 2 * 2
sc.render.resolution_percentage = 100
sed = sc.sequence_editor_create()
st = sed.strips.new_movie("take", take, channel=1, frame_start=1)
st.transform.scale_x = st.transform.scale_y = a.width / w
was_old = old_clock(a.out)
lead, clock = own_clock(take, os.path.join(a.out, "_clock.wav")), os.path.join(a.out, "clock.txt")
if lead != take: open(clock, "w").write("2: the sound starts with the first picture\n")
elif os.path.isfile(clock): os.remove(clock)
if was_old != (lead == take):                          # what was timed on the other clock is measured again
    for f in ("words.json", "voice.json", "sync.json", "sync_events.json"):
        if os.path.isfile(os.path.join(a.out, f)): os.remove(os.path.join(a.out, f))
snd = sed.strips.new_sound("sound", lead, channel=2, frame_start=1)
if not snd.sound.samplerate: sed.strips.remove(snd); snd = None          # no sound track: the Studio's own second camera
sc.frame_start, sc.frame_end = 1, st.frame_final_end - 1
sc.frame_step = max(1, int(round(fps / a.fps)))

wav = os.path.join(a.out, "audio16k.wav")
if snd and snd.sound.channels != "MONO": snd.volume = 0.5        # MONO mixdown sums left and right: half volume makes it the average, not a clipped +6 dB
if snd: bpy.ops.sound.mixdown(filepath=wav, container="WAV", codec="PCM", format="S16", mixrate=16000, channels="MONO")
if not snd and os.path.exists(wav): os.remove(wav)       # an older file's, from the last run
sc.render.image_settings.media_type = "IMAGE"
sc.render.image_settings.file_format = "JPEG"; sc.render.image_settings.quality = 90
sc.render.filepath = frames + "/"
bpy.ops.render.render(animation=True)
if snd: sed.strips.remove(snd)
for s_ in list(bpy.data.sounds): bpy.data.sounds.remove(s_)
try: os.remove(os.path.join(a.out, "_clock.wav"))
except OSError: pass
print("PREP %.6f %d %d" % (fps, w, h))
