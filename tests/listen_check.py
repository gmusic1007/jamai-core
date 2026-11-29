#!/usr/bin/env python3
"""listen_check.py — the selftest's judge for the listen/ tools on tests/listen-grid.abc.

  listen_check.py measure <measure.json> <real-duration-s>     length right, tempo 120 ± 2
  listen_check.py beats   <beats.json>                          about two beats a second
  listen_check.py roots   <chords-audio.json> <min-share>       chord roots, beat by beat
  listen_check.py key     <chords-audio.json>                   E minor, by both methods
  listen_check.py grid    <chords-audio.json> <min-bars>        bar cells of the grid
  listen_check.py make    <case> <out.mid>                      write a MIDI line whose notes are known
  listen_check.py sign    <file.abc> <token> <n>                the token (^D) is written n times
  listen_check.py same    <a.mid> <b.mid>                       both play the same pitches, in order
  listen_check.py bars    <file.abc> <n>                        the score has n bars
  listen_check.py lyrics  loop|clean                            jamai-paroles flags a looping pass, not a clean one
  listen_check.py melody                                        jamai-melodie merges glides and names octave jumps
  listen_check.py triads  <chords-out.json>                     one chord per bar, the first grid in triads
  listen_check.py activity <measure.json>                       the 32 s of music active, the silent tail not

Exit 0 when the check holds, 1 when it does not, and say what was found either way.
The fixture: 16 bars of 4/4 at 120 BPM (2 s a bar), E minor,
| Em Em B7 B7 | Em Em B7 B7 | G G A A | G G B7 B7 |, a voice singing over the guitar.
"""
import json
import os
import re
import struct
import subprocess
import sys

GRID = "Em Em B7 B7 Em Em B7 B7 G G A A G G B7 B7".split()
NAMES = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']
BAR_S = 2.0


def root(chord):
    return NAMES.index(chord[:2] if len(chord) > 1 and chord[1] == '#' else chord[0])


# MIDI lines for jamai-grille.py, at 120 BPM: one unit of « 4/4 · croche » is 0.25 s.
E, Fs, G, A, B, C5, D, Ds = 64, 66, 67, 69, 71, 72, 62, 63
CASES = {
    # E harmonic minor: two leading tones (D#4) and one D natural. mi mineur harm. comes first
    # (31 notes of 32), mi mineur three points behind: the D natural is a near reading, kept.
    "harm": [E, G, B, G, E, G, B, G, Fs, A, B, A, Ds, Fs, A, B,
             E, G, B, G, E, D, E, G, C5, B, A, G, Fs, Ds, E, E],
    # D major and B minor tie (30 notes of 32 each), with two A# from an F#7: no note may move,
    # and the A# stay A#. Measured on « Hotel California »: 76 of 610 notes moved, A# became B.
    "tie": [71, 62, 66, 62, 71, 62, 66, 62, 70, 73, 66, 73, 69, 62, 66, 71,
            67, 71, 62, 71, 69, 73, 64, 73, 70, 73, 66, 73, 69, 66, 62, 71],
}
# Four bars of eighths, and a soft short note 50 ms after each of the 32: 32 collisions in a
# grid of 0.25 s. Each one used to push the rest of the score by an eighth: 8 bars instead of 4.
REGULAR = [(i * 0.25, 0.25, m, 90) for i, m in enumerate(CASES["harm"])]
CASES["collide"] = sorted(REGULAR + [(t + 0.05, 0.06, 76, 40) for t, _, _, _ in REGULAR])


def write_midi(path, notes):
    """A format-0 MIDI file at 120 BPM. `notes`: MIDI numbers, one every 0.25 s held 0.25 s, or
    (start s, duration s, midi, velocity)."""
    div, ev = 480, []
    tick = lambda s: int(round(s * 2 * div))          # 120 BPM: two quarters a second
    for i, n in enumerate(notes):
        t, d, m, vel = n if isinstance(n, tuple) else (i * 0.25, 0.25, n, 90)
        ev += [(tick(t), 0x90, m, vel), (tick(t + d) - 1, 0x80, m, 0)]
    ev.sort(key=lambda e: (e[0], e[1] == 0x90))
    data, last = b"\x00\xff\x51\x03\x07\xa1\x20", 0
    for t, st, m, v in ev:
        d, buf = t - last, [t - last & 0x7f]
        d >>= 7
        while d:
            buf.insert(0, 0x80 | (d & 0x7f))
            d >>= 7
        data += bytes(buf) + bytes([st, m, v])
        last = t
    data += b"\x00\xff\x2f\x00"
    with open(path, "wb") as fh:
        fh.write(b"MThd" + struct.pack(">IHHH", 6, 0, 1, div) + b"MTrk" + struct.pack(">I", len(data)) + data)


def pitches(path):
    here = os.path.dirname(os.path.abspath(__file__))
    out = subprocess.run([sys.executable, os.path.join(here, "..", "listen", "jamai-midi.py"), path],
                         capture_output=True, text=True).stdout
    notes = sorted((float(p[1]), int(p[4])) for p in (l.split() for l in out.splitlines())
                   if len(p) >= 8 and p[0].isdigit())
    return [m for _, m in notes]


def main():
    what, path = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else None)
    if what == "make":
        write_midi(sys.argv[3], CASES[path])
        print("%d notes in %s" % (len(CASES[path]), sys.argv[3]))
        return True
    if what == "sign":
        body = "".join(l for l in open(path, encoding="utf-8") if l.startswith("[V:"))
        n = len(re.findall(re.escape(sys.argv[3]) + r"(?![,'])", body))
        print("%s written %d times, expected %s" % (sys.argv[3], n, sys.argv[4]))
        return n == int(sys.argv[4])
    if what == "activity":
        d = json.load(open(path, encoding="utf-8"))
        segs = d["active_segments"]
        played = sum(e - s for s, e in segs)
        print("%d active segments, %.1f s played of %.1f, floor %s dB" % (len(segs), played, d["duration_s"],
                                                                         d.get("silence_floor_db")))
        return bool(segs) and segs[0][0] < 0.5 and 30 <= played <= 34 and not d.get("played_throughout")
    if what == "triads":
        d = json.load(open(path, encoding="utf-8"))
        q = lambda c: c[2:] if len(c) > 1 and c[1] == '#' else c[1:]
        cells = [c for g in d["grid"] for c in g["cell"]]
        right = sum(1 for b in d["bars"] if b["chord"] and 0 <= int(round(b["t"] / BAR_S)) < len(GRID)
                    and root(b["chord"]) == root(GRID[int(round(b["t"] / BAR_S))]))
        print("%d bars, %d with the right root; grid qualities %s" % (len(d["bars"]), right, sorted({q(c) for c in cells})))
        return right >= 14 and all(q(c) in ("", "m", "7", "dim") for c in cells)
    if what == "melody":
        import importlib.util
        here = os.path.dirname(os.path.abspath(__file__))
        spec = importlib.util.spec_from_file_location("melodie", os.path.join(here, "..", "listen", "jamai-melodie.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        # 58.55 s on « Monde immonde »: A#4 for 0.15 s, then B4. Then a leap of two octaves.
        notes = [{"s": 58.55, "e": 58.70, "midi": 70, "force": 0.5}, {"s": 58.70, "e": 59.40, "midi": 71, "force": 0.7},
                 {"s": 59.50, "e": 60.00, "midi": 69, "force": 0.6}, {"s": 60.10, "e": 60.60, "midi": 51, "force": 0.6},
                 {"s": 60.70, "e": 61.00, "midi": 66, "force": 0.6}, {"s": 61.00, "e": 61.80, "midi": 67, "force": 0.6}]
        out, n = mod.fondre_glisses([dict(x) for x in notes])
        jumps = mod.sauts(out)
        print("%d notes, %d glides merged, B4 starts at %.2f s, %d octave jumps" % (len(out), n, out[0]["s"], len(jumps)))
        # F#4 lasts 0.30 s, longer than a glide: it stays
        return n == 1 and out[0]["midi"] == 71 and out[0]["s"] == 58.55 and len(out) == 5 and len(jumps) == 2
    if what == "lyrics":
        import importlib.util
        here = os.path.dirname(os.path.abspath(__file__))
        spec = importlib.util.spec_from_file_location("paroles", os.path.join(here, "..", "listen", "jamai-paroles.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        seg = lambda t, a, text, p: {"start": a, "end": a + 2.5, "text": text, "avg_logprob": -0.15,
                                     "no_speech_prob": 0.05,
                                     "words": [{"w": x, "s": a + 0.5 * k, "e": a + 0.5 * k + 0.4, "p": p}
                                               for k, x in enumerate(text.split())]}
        lines = ["Levez-vous et aidez-nous", "A changer ce monde", "Change ce monde"]
        if path == "loop":      # the end of « Monde immonde », mix with condition: very sure of itself
            segs = [seg(0, 3 * i, lines[0] if i % 2 == 0 else lines[1 + i % 4 // 2], 0.95) for i in range(12)]
            segs += [seg(0, 40 + 3 * i, "Thank you.", 0.5) for i in range(3)]
        else:
            segs = [seg(0, 3 * i, t, 0.95) for i, t in enumerate(["C'est facile à dire", "Que la vie est facile",
                                                               "Mais regardez avec un autre oeil"] + lines)]
        verdict, doutes = mod.examiner(segs, "Monde immonde")
        print(verdict)
        bad = any("DÉGÉNÉRÉE" in v for v in verdict)
        return bad if path == "loop" else (not verdict and not any(doutes))
    if what == "bars":
        n = sum(1 for l in open(path, encoding="utf-8") if l.startswith("[V:1]"))
        print("%d bars, expected %s" % (n, sys.argv[3]))
        return n == int(sys.argv[3])
    if what == "same":
        a, b = pitches(path), pitches(sys.argv[3])
        print("%d and %d notes, %d pitches differ" % (len(a), len(b), sum(x != y for x, y in zip(a, b))))
        return a == b
    d = json.load(open(path, encoding="utf-8"))
    if what == "measure":
        real = float(sys.argv[3])
        print("duration %.2f s (real %.2f), tempo %.2f BPM" % (d["duration_s"], real, d["tempo_bpm"]))
        return abs(d["duration_s"] - real) <= 0.02 * real and abs(d["tempo_bpm"] - 120) <= 2
    if what == "beats":
        print("%d beats" % len(d["beats"]))
        return 60 <= len(d["beats"]) <= 80
    if what == "roots":
        ok = tot = 0
        for p in d["per_unit"]:
            bar = int((p["t"] + p["d"] / 2) // BAR_S)
            if not p["chord"] or bar >= len(GRID):
                continue
            tot += 1
            ok += root(p["chord"]) == root(GRID[bar])
        print("%d of %d beats on the right root" % (ok, tot))
        return tot > 0 and ok / tot >= float(sys.argv[3])
    if what == "key":
        k, c = d["key_krumhansl"][0][0], d["key_from_chords"][0][0]
        print("Krumhansl %s, chords %s" % (k, c))
        return k == "E minor" and c == "E minor"
    if what == "grid":
        right = 0
        for g in d["grid"]:
            bar = int(round(g["t"] / BAR_S))
            if bar < len(GRID) and len(g["cell"]) == 1 and root(g["cell"][0]) == root(GRID[bar]):
                right += 1
        print("%d bars of %d hold one chord with the right root" % (right, len(GRID)))
        return right >= int(sys.argv[3])
    raise SystemExit("unknown check: %s" % what)


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
