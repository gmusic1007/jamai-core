#!/usr/bin/env python3
"""jamai-measure.py — mesure d'un enregistrement : structure, tempo, temps, hauteurs, timbre.

  jamai-measure.py <prise.wav|.m4a|.mp3|.mp4> [--temps temps.json] [--json]

    --temps <fichier>   écrit les temps détectés (secondes) en JSON, pour jamai-chords-audio.py
    --json              tout en JSON au lieu du rapport
    --json-out <fichier>  écrit ce JSON dans un fichier (activité, candidats de tempo, temps,
                        tonalité), en plus du rapport

Numpy seulement. Tout passe par lib/jamai_audio.py, que jamai-chords-audio.py partage.

Ce qui a changé le 2026-11-27, mesuré sur la prise live de « Monde immonde » (140 s, stéréo) :
  - l'ancienne version lisait un WAV stéréo comme du mono : 279,98 s, 64,6 BPM et des hauteurs
    fausses. La lecture passe maintenant par ffmpeg, qui mélange les canaux ;
  - son chroma venait d'une FFT de 2048 points à 44,1 kHz (21,5 Hz par case) : sous 500 Hz,
    une note tombait sur la classe de la case voisine. Le profil se calcule maintenant à
    1,35 Hz par case ;
  - elle donne les TEMPS, pas seulement un tempo : 301 temps sur cette prise, le même compte
    que librosa.beat.beat_track, et un tempo de 129,4 BPM contre 129,2 pour librosa.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "lib"))
import numpy as np  # noqa: E402
import jamai_audio as ja  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("fichier")
    ap.add_argument("--temps", help="écrit les temps (secondes) dans ce fichier JSON")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--json-out")
    a = ap.parse_args()

    try:
        x, sr = ja.load(a.fichier)
    except (ValueError, OSError) as exc:
        sys.exit("  ✗ %s" % exc)
    dur = len(x) / sr

    # ── enveloppe RMS par 100 ms : où ça joue, où c'est silencieux
    # Le plancher est RELATIF AU MORCEAU : 30 dB sous son niveau médian. La première version
    # supposait des silences (actif = 12 dB au-dessus du 10e centile) : une prise jouée d'un bout
    # à l'autre n'en a pas, et « Monde immonde » sortait 2 segments actifs de 0,4 s sur 140 s
    # de musique ; sur « Hotel California » toute l'intro à la 12 cordes (0 à 55 s, 11 dB sous
    # la médiane) était marquée silencieuse. Un trou de moins de 0,3 s n'est pas un silence.
    hop = sr // 10
    env_rms = np.array([np.sqrt(np.mean(x[i:i + hop] ** 2)) for i in range(0, max(len(x) - hop, 1), hop)])
    db = 20 * np.log10(env_rms + 1e-9)
    median_db = float(np.median(db)) if len(db) else -90.0
    floor = median_db - 30.0
    active = db > floor
    gap = None
    for i, act in enumerate(list(active) + [True]):
        if not act and gap is None:
            gap = i
        elif act and gap is not None:
            if 0 < gap and i < len(active) and i - gap < 3:
                active[gap:i] = True
            gap = None
    segs, on = [], None
    for i, act in enumerate(active):
        if act and on is None:
            on = i
        elif not act and on is not None:
            if i - on >= 3:
                segs.append((on / 10, i / 10))
            on = None
    if on is not None:
        segs.append((on / 10, len(active) / 10))
    played = sum(e - s for s, e in segs)
    throughout = bool(segs) and played >= 0.95 * dur and len(segs) <= 2

    # ── timbre, sur la prise entière
    p_sum = None
    for _, mag in ja.frames(x, 2048, 512):     # hop of a quarter, as the first version (scipy stft)
        p_sum = mag ** 2 if p_sum is None else p_sum + mag ** 2
    f = np.arange(len(p_sum)) * sr / 2048
    tot = float(p_sum.sum()) + 1e-12
    centroid = float((f * p_sum).sum() / tot)
    bands = [(0, 250), (250, 1000), (1000, 4000), (4000, 8000), (8000, sr / 2)]
    band_share = [(lo, hi, 100 * float(p_sum[(f >= lo) & (f < hi)].sum()) / tot) for lo, hi in bands]

    # ── classes de hauteur, basse et aigu à part
    bass, treble = ja.bass_treble(x, sr)
    pc = (bass / (bass.sum() or 1)) + (treble / (treble.sum() or 1))
    pc = pc / (pc.sum() or 1)

    # ── tempo et temps
    env, fps = ja.onset_envelope(x, sr)
    bpm, cands = ja.tempo(env, fps)
    beat_times = ja.beats(env, fps, bpm)
    local = ja.local_tempi(beat_times)
    keys = ja.key_profile(pc)
    # Krumhansl alone hears overtones and the bass: A major on « Hotel California », whose
    # F#7 → Bm comes back in every loop. The function of the chords, beat by beat, hears it.
    segs_b = list(zip(beat_times, beat_times[1:]))
    by_chords = ja.function_key(x, sr, segs_b) if len(segs_b) >= 4 else []
    key, verdict = ja.key_decision(keys, by_chords) if len(by_chords) > 1 else (keys[0][1], "Krumhansl seul")

    if a.temps:
        with open(a.temps, "w", encoding="utf-8") as fh:
            json.dump({"source": a.fichier, "bpm": round(bpm, 2), "beats": [round(t, 4) for t in beat_times]}, fh)

    doc = {
            "file": a.fichier, "duration_s": round(dur, 3), "sample_rate": sr,
            "peak": round(float(np.max(np.abs(x))) if len(x) else 0.0, 4),
            "rms": round(float(np.sqrt(np.mean(x ** 2))) if len(x) else 0.0, 5),
            "active_segments": [[s, e] for s, e in segs], "silence_floor_db": round(floor, 1),
            "played_throughout": throughout,
            "centroid_hz": round(centroid), "bands_percent": [[lo, hi, round(s, 2)] for lo, hi, s in band_share],
            "pitch_classes_percent": {ja.FR[k]: round(100 * float(pc[k]), 2) for k in range(12)},
            "key_profile": [[n, round(r, 3)] for r, n, *_ in keys[:4]],
            "key_from_chords": [[n, round(v, 3), c] for v, n, c in by_chords[:4]],
            "key": key, "key_verdict": verdict,
            "tempo_bpm": round(bpm, 2), "tempo_candidates": [[round(b, 2), round(s, 3)] for b, s in cands],
            "tempo_same_music": [[round(b, 2), round(s, 3)] for b, s in ja.same_music(bpm, cands)],
            "beats": [round(t, 4) for t in beat_times],
            "local_tempo": [[s, e, round(b, 1)] for s, e, b in local],
        }
    if a.json_out:
        with open(a.json_out, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, ensure_ascii=False, indent=1)
    if a.json:
        print(json.dumps(doc, ensure_ascii=False, indent=1))
        return

    print(f"# {a.fichier}")
    print(f"durée      : {dur:.2f} s   lu à {sr} Hz, mono")
    print(f"pic        : {np.max(np.abs(x)):.4f}   RMS global : {np.sqrt(np.mean(x ** 2)):.5f}")
    print(f"\n# enveloppe (100 ms/case), silence sous {floor:.1f} dB (médiane {median_db:.1f} dB − 30)")
    if throughout:
        print(f"joué d'un bout à l'autre : {played:.1f} s sur {dur:.1f}, aucun silence de plus de 0,3 s")
    else:
        print(f"segments actifs (>0,3 s) : {len(segs)}, {played:.1f} s joués sur {dur:.1f}")
        for s, e in segs[:40]:
            print(f"   {s:6.1f} → {e:6.1f} s   ({e - s:.1f} s)")
    sym = ''.join('#' if act else '.' for act in active)
    print("\n# carte temporelle, 1 caractère = 100 ms")
    for i in range(0, len(sym), 100):
        print(f"  {i / 10:6.1f}s |{sym[i:i + 100]}|")
    print(f"\n# timbre\ncentroïde spectral : {centroid:.0f} Hz")
    for lo, hi, s in band_share:
        print(f"   {lo:5.0f}–{hi:5.0f} Hz : {s:5.2f} %")
    print("\n# profil de classes de hauteur (basse E1–E3 et aigu C3–C7, à parts égales)")
    for k in np.argsort(-pc):
        print(f"   {ja.FR[k]:4s} {100 * pc[k]:5.2f} %  {'█' * int(pc[k] * 200)}")
    print("   tonalité qu'il suggère (Krumhansl) : "
          + " · ".join(f"{n} {r:+.3f}" for r, n, *_ in keys[:3]))
    if by_chords:
        print("   fonction des accords, temps par temps : "
              + " · ".join(f"{n} {v:.2f}" for v, n, _ in by_chords[:3]))
    print(f"   → {verdict}   (jamai-chords-audio.py la tranche sur la piste séparée)")
    print("\n# tempo (autocorrélation du flux spectral, a priori autour de 120 BPM)")
    pair = ja.same_music(bpm, cands)
    if len(pair) > 1:
        print("   la même musique comptée autrement, la plus forte en tête :")
        for b, s in pair:
            print(f"     {b:6.1f} BPM   force {s:.3f}" + ("   ← retenu par l'a priori" if abs(b - bpm) < 0.05 else ""))
        if abs(pair[0][0] - bpm) >= 0.05:
            print(f"   ⚠ {pair[0][0]:.1f} BPM est plus fort que le tempo retenu. Les temps écrits sont ceux de"
                  f" {bpm:.1f} ; pour")
            print(f"     compter à {pair[0][0]:.1f}, passe bpm {pair[0][0]:.1f} à jamai_grid"
                  + (" et le double du nombre de temps par mesure à jamai_chords_audio."
                     if pair[0][0] < bpm else "."))
        print("   C'est la carrure qui décide, pas l'outil : un changement d'accord tous les 8 temps veut")
        print("   souvent dire la moitié.")
    print(f"   retenu : {bpm:.1f} BPM   autres candidats : "
          + " · ".join(f"{b:.1f} ({s:.3f})" for b, s in cands if all(abs(b - x) >= 0.05 for x, _ in pair)))
    print(f"\n# temps détectés : {len(beat_times)}"
          + (f"   (premier {beat_times[0]:.2f} s, dernier {beat_times[-1]:.2f} s)" if beat_times else ""))
    if local:
        print("   tempo local par 10 s : " + " · ".join(f"{s:.0f}s {b:.0f}" for s, e, b in local))
    print("   " + ' '.join(f"{t:.2f}" for t in beat_times[:48]) + (" …" if len(beat_times) > 48 else ""))
    if a.temps:
        print(f"\n  → {a.temps}")
    if a.json_out:
        print(f"  → {a.json_out}")


if __name__ == "__main__":
    main()
