"""Sound check: compare the recordings one reading made on every microphone, pick the best, choose its settings.

    <tts>\\.venv\\Scripts\\python.exe sound_check.py --dir <folder> --desc "<n>~<mic>~<raw|default>~<level>|..." [--room 3]
        [--pick <n>] [--fixed-level]

--desc may also be JSON, for names that hold a ~ or a |: [[<n>, "<mic>", "<raw|default>", <level or null>], ...]
--fixed-level: the level cannot be changed for the person, so the advice says where to change it.
The sound check window records chk_<n>.wav for every mic at once (each with and without Windows' own
voice processing), starting with --room seconds of silence, then runs this. Writes into --dir:
  result.json     every recording's measurements, the pick, the mic level to use, advice, and a voice profile per style
  before.wav      the picked recording, only made as loud as the others
  after_<style>.wav    the same reading in each style (natural, warm, bright, professional, jazz, blues)
  blend_<style>.wav    the same, with a second mic blended in for the top end, when one of the mics hears higher
What a person hears here is what their takes get: the noise goes the way voice_clean.py takes it out (voice_chain.quieter,
by the same STUDIO_VOICE_ variables), then come the profile's steps and the same loudness. The tone is chosen from the
cleaned voice, so the saved profile must not have "auto". Its "noise" is what the older noise step needs, for a take
that is cleaned without the trained network.
Lines that start with SOUND say what is happening; the last line is the result, or {"error": "..."} for the person.
"""
import argparse, json, os, sys, time, wave
from concurrent.futures import ThreadPoolExecutor
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import voice_chain as vc

# Styles on top of the measured correction (see voice_chain.design). The genre names are moods, not rules.
TASTES = {
    "natural": dict(),
    "warm": dict(warmth=2.0, bright=-1.0),
    "bright": dict(warmth=-0.5, bright=2.0),
    "professional": dict(warmth=-0.5, presence=1.5, punch=0.7, deess=1.0),            # clear, even, controlled: audiobook
    "jazz": dict(warmth=3.0, bright=-2.0, presence=-1.0, punch=0.3),                  # late-night radio: deep, smooth, soft top
    "blues": dict(warmth=1.0, mid=2.0, bright=-1.0, presence=0.5, punch=0.5, drive=0.6),   # forward mids and a little grit
}
LEAST = 4                                           # seconds of speech, the least to go by


class Unusable(Exception):
    """This recording cannot be used. The text ends "Left out: <mic>, because ..." """


def tell(text): print("SOUND " + text, flush=True)


def quiet_part(x, sr, room):
    """the room noise from the silence at the start: the quieter half of it, in 0.1 s pieces. A cough, a click or a
    chime anywhere in those seconds is left out, so it cannot be mistaken for room noise. None when there is nothing
    to hear yet: a microphone that opened late begins with digital silence, and that is no quiet room."""
    seg = x[int(0.15 * sr):int((room - 0.1) * sr)]; h = int(0.1 * sr); n = len(seg) // h
    if n < 6: return seg
    fr = seg[:n * h].reshape(n, h); e = (fr ** 2).mean(1)
    if e[-6:].max() > 0: fr, e = fr[e > 0], e[e > 0]                      # silent to the end: noise suppression, so it stays
    if len(e) < 6: return None
    keep = np.sort(np.argsort(e)[:max(6, len(e) // 2)])
    return fr[keep].ravel()


def recordings(desc):
    """[(n, mic, mode, level or None)]"""
    rows = json.loads(desc) if desc.lstrip().startswith("[") else [r.split("~") for r in desc.split("|") if r]
    return [(int(n), str(mic), str(mode), int(level) if str(level or "").strip().lstrip("-").isdigit() else None) for n, mic, mode, level in rows]


def listen(folder, room, n, mic, mode, level):
    """one recording, measured. Raises Unusable"""
    path = os.path.join(folder, "chk_%d.wav" % n)
    if not os.path.isfile(path): raise Unusable("it recorded nothing")
    try: x, sr = vc.read_wav(path)
    except (OSError, EOFError, ValueError, wave.Error): raise Unusable("its recording could not be read")
    if sr < 8000 or not len(x): raise Unusable("it recorded nothing")
    if np.abs(x).max() < 1e-4: raise Unusable("it recorded only silence")
    if len(x) < sr * (room + LEAST): raise Unusable("its recording is too short")
    body = x[int(room * sr):]
    try: m = vc.measure(body, sr, quiet_part(x, sr, room))
    except (IndexError, ValueError): raise Unusable("no voice could be heard in it")            # nothing rises above the noise
    if m["seconds"] < LEAST or m["snr"] < 6: raise Unusable("hardly any voice could be heard in it")
    top = float(20 * np.log10(np.percentile(np.abs(body), 99.95) + 1e-9))
    score = (min(m["snr"], 40) + float(np.clip(np.log2(m["reach"] / 8000) * 8, -8, 8)) + (3 if mode == "raw" else 0)
             - (10 if m["clipped"] > 20 else 0) - vc.ECHO_COST[m["room_echo"]] - (6 if m["silent_pauses"] else 0)
             - (2 if m["hum"] > 14 else 0))
    return dict(n=n, mic=mic, mode=mode, level=level, score=round(score, 1), top=round(top, 1), m=m, x=body, full=x, sr=sr)


def new_level(best, fixed):
    """(the level to use, whether to read once more, what to say or None). Loud words should peak around -9 dBFS and
    never touch the top."""
    m, old = best["m"], best["level"]; fixed = fixed or old is None
    loud, low = m["clipped"] > 20 or best["top"] > -3, best["top"] < -22
    if not (loud or low): return old, False, None
    if m["clipped"] > 20 and best["top"] < -3:          # cut flat before its volume was turned down: more turning down cannot mend it
        return old, True, "The loudest words crackle inside the microphone itself. Sit further back or speak more softly, then read once more."
    what = ("Too loud: the loudest words crackle, and that cannot be repaired afterwards." if m["clipped"] > 20 else
            "Almost too loud: a louder word would crackle." if loud else "Too quiet.")
    if fixed:
        return old, True, what + (" Turn the microphone down in your computer's sound settings, then read once more." if loud else
                                  " Turn the microphone up in your computer's sound settings, or move closer to it, then read once more.")
    new = max(5, int(round(old * (0.5 if m["clipped"] > 2000 else 0.7)))) if loud else min(100, int(round(old * 1.5)) + 5)
    if loud and new >= old: return old, False, what + " The microphone is already at its lowest level, so sit further back or speak more softly."
    if new == old: return old, False, what + " The microphone is already at its highest level, so move closer to it."
    return new, True, what + " The microphone's level goes from %d to %d. Read once more to check." % (old, new)


def lost(c, cands):
    """Seconds of speech this recording missed: it was completely silent while another one heard the voice. All start together."""
    hop = int(c["sr"] * 0.02); k = len(c["x"]) // hop
    dead = np.concatenate([[0], np.abs(c["x"][:k * hop]).reshape(k, hop).max(axis=1) == 0, [0]]).astype(int)
    edges = np.flatnonzero(np.diff(dead)); most = 0.0
    for o in cands:
        if o is c: continue
        on, _ = vc.speech_mask(o["x"], o["sr"])
        most = max(most, sum(on[a:b].sum() * 0.02 for a, b in zip(edges[::2], edges[1::2]) if b - a > 15))
    return float(most)


def advise(m, level_words, air, out, used, gone=0.0):
    """plain sentences, the most useful first. gone: seconds of speech it missed"""
    advice = [level_words] if level_words else []
    if gone > 0.3: advice.append("This microphone went silent for about %d second%s while you spoke. Check its cable, or its Bluetooth connection." % (max(1, round(gone)), "" if gone < 1.5 else "s"))
    if m["snr"] < 20: advice.append("The room is loud behind your voice. Switch off fans or heating and move closer to the microphone.")
    elif m["snr"] < 30: advice.append("There is some room noise. Moving closer to the microphone helps.")
    if m["room_echo"] in ("likely", "severe"):
        advice.append("The room %s. Get closer to the microphone, a hand's width away, or record near curtains, a sofa or a bed." % (
            "echoes a lot" if m["room_echo"] == "severe" else "seems to echo"))
    elif m["room_echo"] == "uncertain": advice.append("I could not tell whether the room echoes.")
    if m["hum"] > 14: advice.append("There is a low hum. It often comes from a charger or a lamp near the microphone or its cable.")
    if m["reach"] < 9500:
        advice.append("This microphone does not hear the highest sounds, so a voice sounds a little dull on it.%s Only another microphone changes that." % (
            " The settings add some brightness." if air > 0 else ""))
    if m["silent_pauses"] and m["snr"] > 55:                 # a very weak recording is silent there too, for another reason
        advice.append("The microphone or the computer already removes noise by itself (the pauses are completely silent). That can sound metallic.")
    if not advice: advice.append("Nothing to fix in the room or at the microphone.")
    told = set()
    for o in out:                                       # a microphone that worked in its other mode is not worth a word
        if o["mic"] in used or o["mic"] in told: continue
        told.add(o["mic"]); advice.append("Left out: %s, because %s." % (o["mic"], o["why"]))
    return advice


def prepare(x, sr, m, home):
    """The voice with its noise out, and what follows from it: {y, sr, styles, m, took, own}. m: measured as recorded"""
    p = vc.design(m); how = vc.asked()
    y, p, took = vc.quieter(x.astype(np.float32), sr, p, home=home, say=lambda text: tell("detail " + text), **how)
    try: styles, heard = vc.chosen(y, sr, p["noise"], TASTES)
    except (IndexError, ValueError): styles, heard = {k: vc.design(m, **kw) for k, kw in TASTES.items()}, m
    for q in styles.values(): q["noise"] = p["noise"]
    first = styles["natural"]                           # its low cut and noise step are every style's: done once
    return dict(y=vc.still(y.astype(float), sr, first), sr=sr, styles=styles, m=heard, took=took, own=p["noise"], older=vc.design(m)["noise"])


def sample(v, style):
    """one style of a prepared voice, as loud as a take gets, and its measurements"""
    y = vc.master(vc.shape(v["y"], v["sr"], v["styles"][style]).astype(np.float32), v["sr"], vc.LUFS)
    return y, vc.measure(y, v["sr"])


def saved(v):
    """the profiles to keep, for voice_clean.py --profile"""
    return {k: dict(q, noise=v["older"]) for k, q in v["styles"].items()}


def second_mic(best, cands, room, home):
    """The best recording with another mic's top end (voice_blend.py), prepared; None when no mic hears clearly higher"""
    m, sr = best["m"], best["sr"]
    partners = [c for c in cands if c["mic"] != best["mic"] and c["sr"] == sr and c["m"]["clipped"] <= 20 and c["m"]["room_echo"] != "severe"
                and c["m"]["reach"] >= max(10000, m["reach"] * 1.25)]
    if not partners: return None
    import voice_blend as vb
    pa = max(partners, key=lambda c: (c["mode"] == "raw", c["m"]["reach"], c["m"]["snr"]))
    mix, info = vb.blend(best["full"], pa["full"], sr)
    if not info["ok"]: tell("detail no second microphone: %s" % info["why"]); return None
    body = mix[int(room * sr):]; mb = vc.measure(body, sr, quiet_part(mix, sr, room))
    if mb["reach"] <= m["reach"] or mb["snr"] < min(m["snr"], 40) - 3: return None      # it must add top end without adding room
    v = prepare(body, sr, mb, home); v.update(partner=pa, info=info, before=mb)
    return v


def keep(folder, made):
    """Everything is written beside its place first, so a check that is stopped leaves the one before it whole. A window
    that still plays a sample holds it for a moment on Windows."""
    for name, write in made.items(): write(os.path.join(folder, name + ".part"))
    for name in made:
        for tries in range(20):
            try: os.replace(os.path.join(folder, name + ".part"), os.path.join(folder, name)); break
            except PermissionError:
                if tries == 19: raise
                time.sleep(0.1)


def check(a):
    rows, cands, out = recordings(a.desc), [], []

    def one(row):
        try: return listen(a.dir, a.room, *row)
        except Unusable as why: return dict(n=row[0], mic=row[1], mode=row[2], why=str(why))
        except Exception as why:                        # one bad file must never take the others with it
            tell("detail %d: %r" % (row[0], why)); return dict(n=row[0], mic=row[1], mode=row[2], why="its recording could not be read")
    tell("Listening to %s" % ("your recording" if len(rows) == 1 else "%d recordings" % len(rows)))
    with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:                # numpy and scipy work side by side in threads
        for c in pool.map(one, rows): (out if "why" in c else cands).append(c)
        if not cands:
            whys = {o["why"] for o in out}
            if whys and whys <= {"it recorded only silence", "it recorded nothing"}: return dict(error="No microphone recorded any sound. Check that it is not muted and that this app may use it, then try again.")
            if whys == {"its recording is too short"}: return dict(error="The recording was too short. Read the whole passage.")
            return dict(error="I could hardly hear a voice. Check that the right microphone is ticked and not muted, then read the passage out loud.")
        for c in cands:
            c["lost"] = lost(c, cands)
            if c["lost"] > 0.3: c["score"] = round(c["score"] - 5 - 3 * c["lost"], 1)
        best = next((c for c in cands if c["n"] == a.pick), None) or max(cands, key=lambda c: c["score"])
        m, sr = best["m"], best["sr"]; level, again, words = new_level(best, a.fixed_level)
        tell("Taking out the room noise")
        before = pool.submit(lambda: vc.master(best["x"].astype(np.float32), sr, vc.LUFS))
        other = pool.submit(second_mic, best, cands, a.room, a.dir)
        main = prepare(best["x"], sr, m, a.dir)
        try: two = other.result()
        except Exception as why: tell("detail no second microphone: %r" % why); two = None      # it is an extra, never a reason to fail
        if two and two["m"]["snr"] < min(main["m"]["snr"], 40) - 3: two = None                # still true after the noise went out
        tell("Making the samples in %d styles" % len(TASTES))
        after = {k: pool.submit(sample, main, k) for k in TASTES}; mixed = {k: pool.submit(sample, two, k) for k in TASTES} if two else {}
        wav = lambda y: lambda path: vc.write_wav(path, y, sr)
        made = {"before.wav": wav(before.result())}
        made.update({"after_%s.wav" % k: wav(f.result()[0]) for k, f in after.items()}); made.update({"blend_%s.wav" % k: wav(f.result()[0]) for k, f in mixed.items()})
    profiles, p = saved(main), main["styles"]["natural"]; blend = None
    if two:
        pa, mb = two["partner"], two["before"]; khz = lambda hz: "%g" % round(hz / 1000, 1)
        blend = dict(mic=pa["mic"], n=pa["n"], mode=pa["mode"], reach=mb["reach"], snr=round(mb["snr"], 1), info=two["info"], profiles=saved(two),
                     line="%s adds the high sounds your main microphone misses (up to %s kHz, instead of %s)." % (pa["mic"], khz(mb["reach"]), khz(m["reach"])))
    bands = vc.BANDS; eq = np.array(p["eq"])
    def avg(lo, hi): return float(eq[(bands >= lo) & (bands <= hi)].mean())
    settings = ["Low cut at %d Hz, below your voice (it sits at about %d Hz)" % (p["highpass"], round(main["m"]["pitch"])),
                "Room noise turned down by up to %.0f dB" % (main["took"] or main["own"]) if main["took"] or main["own"] >= 1 else "The room is quiet, so the noise is left alone",
                "Tone: body %+.1f dB, boxiness %+.1f dB, clarity %+.1f dB, brightness %+.1f dB" % (avg(100, 200), avg(250, 630), avg(2000, 4000), avg(5000, 8000)),
                "Sharp S sounds softened by up to %.0f dB" % p["deess"] if p["deess"] >= 1 else "S sounds are not sharp, so they are left alone",
                "Loud and soft words brought closer together (%.1f to 1)" % p["ratio"],
                "A little brightness added above %.0f kHz" % (main["m"]["reach"] / 1000) if p["air"] > 0 and sr >= 32000 else "No added brightness: the microphone hears high enough",
                "Loudness %d LUFS, the same in every sample and every video" % vc.LUFS]

    def brief(c):
        q = c["m"]
        return dict(n=c["n"], mic=c["mic"], mode=c["mode"], level=c["level"], score=c["score"], top=c["top"], snr=round(q["snr"], 1),
                    noise=round(q["noise_db"], 1), reach=q["reach"], echo=q["room_echo"], clipped=q["clipped"], seconds=round(q["seconds"], 1))
    plain = lambda q: {k: v for k, v in q.items() if not k.startswith("band")}
    res = dict(candidates=[brief(c) for c in sorted(cands, key=lambda c: -c["score"])], left_out=out, pick=best["n"], mic=best["mic"], mode=best["mode"],
               level=level, again=again, advice=advise(m, words, p["air"] if sr >= 32000 else 0, out, {c["mic"] for c in cands}, best["lost"]), settings=settings, profiles=profiles, blend=blend,
               measured=dict(before=plain(m), after={k: plain(f.result()[1]) for k, f in after.items()}))
    text = json.dumps(res)

    def write(path):
        with open(path, "w", encoding="utf-8") as f: f.write(text)          # one line: the window can load it again
    made["result.json"] = write
    keep(a.dir, made)
    if not two:                                         # an earlier pick's blend is not this one's
        for k in TASTES:
            try: os.remove(os.path.join(a.dir, "blend_%s.wav" % k))
            except OSError: pass
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True); ap.add_argument("--desc", required=True)
    ap.add_argument("--room", type=float, default=3.0)
    ap.add_argument("--pick", type=int, help="use this recording instead of the best-scoring one")
    ap.add_argument("--fixed-level", action="store_true", help="the microphone's level cannot be changed by the program")
    print(json.dumps(check(ap.parse_args())), flush=True)


if __name__ == "__main__": main()
