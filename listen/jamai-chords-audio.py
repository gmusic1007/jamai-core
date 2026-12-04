#!/usr/bin/env python3
"""jamai-chords-audio.py — accords, grille et tonalité depuis un ENREGISTREMENT, pas un MIDI.

`jamai-chords.py` lit un fichier MIDI, où chaque hauteur est certaine. Ici la source est une
prise réelle : une guitare, une voix par-dessus, une pièce. Il n'y a pas de vérité exacte à en
tirer, seulement une estimation — et le devoir de dire à quel point elle est sûre.

  jamai-chords-audio.py prise.wav [--temps temps.json | --fenetre 1.0] [--temps-par-mesure 4]
                        [--lissage 0.2] [--debut 0] [--fin 68] [--par-temps] [--json]

    --temps <fichier>      les temps de jamai-measure.py --temps (sinon : détectés ici)
    --fenetre <s>          des fenêtres fixes au lieu des temps
    --temps-par-mesure <n> la grille se compte en n temps (défaut 4 ; 3 pour une valse)
    --lissage <p>          prix d'un changement d'accord (défaut 0,2 ; 0 = chaque temps seul)
    --par-temps            une ligne par temps, en plus des accords et de la grille
    --premiere-barre <s>   impose la barre de la mesure 1 au temps le plus proche de cet instant :
                           les mesures d'avant sont l'introduction, comptées en arrière depuis elle
    --json                 tout en JSON
    --json-out <fichier>   écrit ce JSON dans un fichier, avec un accord par mesure (celui qui la
                           couvre le plus) : jamai-grille.py --accords le lit

Méthode (numpy seulement, lib/jamai_audio.py) : pour chaque temps, un spectre fin (1,35 Hz par
case), la basse (E1–E3) à part de l'accord (C3–C7), un gabarit d'accord par fondamentale, la
basse qui vote pour la fondamentale, puis un chemin de Viterbi qui fait payer chaque
changement. La grille place les barres là où les mesures changent le moins d'accord à
l'intérieur, et permet une mesure d'un temps de plus ou de moins quand l'harmonie le demande :
une prise live ne garde pas la même phase pendant deux minutes. La tonalité se tranche deux
fois : Krumhansl sur la basse et l'aigu, et la fonction des accords (en triades, avec la
cadence V → I et la sensible du mineur). Un majeur et son relatif mineur à moins de 0,1 sont
dits « à trancher ».

Mesuré le 2026-11-27 sur la prise live de « Monde immonde » (140 s), contre la grille
retenue par JamAI après l'écoute, la vidéo et la recette librosa de la session :
                                          fondamentales justes   tonalité
  l'ancienne version (fenêtres 1 s)          30 % mix · 38 % guitare   ré majeur « franc » — faux
  recette librosa de la session (beatchroma)            58 % guitare
  cette version                              68 % mix · 73 % guitare   mi mineur, deux méthodes
  sa grille tombe sur 20 des 35 barres de référence sur la guitare séparée, 2 sur le mix.
L'ancienne départageait deux gabarits faits des mêmes notes (G6 et Em7, Asus4 et Dsus2) par
l'ordre alphabétique : sans basse, elle ne pouvait pas faire autrement.

Ce que l'outil NE fait pas, et qu'il ne faut pas lui faire dire :
  - une voix forte par-dessus pollue l'aigu : sur un mix, regarde la colonne « force », ou
    sépare d'abord la guitare (jamai-separe.py) ;
  - la force est l'écart à la meilleure autre fondamentale. Négative : sur ce temps seul, une
    autre fondamentale gagnait, et le lissage a gardé l'accord de ses voisins ;
  - une 7e, une 9e ou une sus sont des nuances qu'il entend mal ; la fondamentale et le mode
    (majeur, mineur) sont ce qu'il mesure le mieux ;
  - la barre de mesure est une proposition : les mesures irrégulières sont nommées pour
    qu'on puisse les contredire.
"""
import argparse
import json
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "lib"))
import numpy as np  # noqa: E402
import jamai_audio as ja  # noqa: E402

HESITE = 0.03


def segments_from_beats(beats, start, end):
    b = [t for t in beats if start <= t < end]
    if not b:
        return []
    return list(zip(b, b[1:] + [min(end, b[-1] + (b[-1] - b[-2] if len(b) > 1 else 0.5))]))


def bar_lines(per, n, irregular=2.0, first=None):
    """Where the bar lines fall: a segmentation of the beats into bars of n beats, with an
    occasional bar of n−1 or n+1 when the harmony asks for it.

    A live take does not keep a single phase for two minutes: a held breath, a strum added
    before the chorus, and a global phase puts every chord change of the next section on beat
    3. Dynamic programming over the beats: each bar costs the chord changes inside it, an
    irregular bar costs `irregular` more, the first bar may be a pickup of any length.

    `first`: the index of the beat where bar 1 is imposed (--premiere-barre). The beats before
    it are counted back from it in bars of n, the first of them a pickup; the segmentation
    starts there. On « Monde immonde » the tool put bar 1 at 1.62 s, after a pickup of 3 beats,
    and cut the introduction in the middle of a bar; the reference starts bar 1 at 10.1 s.
    Returns the indices of the beats that start a bar."""
    if first is not None and 0 < first < len(per):
        intro = sorted({0} | set(range(first - n, 0, -n)))
        return intro + [first + k for k in _bar_lines(per[first:], n, irregular, pickup=False)]
    return _bar_lines(per, n, irregular, pickup=True)


def _bar_lines(per, n, irregular, pickup):
    m = len(per)
    if m == 0:
        return []
    change = [0] * m
    for k in range(1, m):
        change[k] = int(bool(per[k]["chord"]) and per[k]["chord"] != per[k - 1]["chord"])

    def inside(a, b):
        return sum(change[a + 1:b])

    INF = float("inf")
    cost, prev = [INF] * (m + 1), [-1] * (m + 1)
    cost[0] = 0.0
    for i in range(1, m + 1):
        for L in range(1, n + 2):
            j = i - L
            if j < 0:
                break
            if j == 0 and pickup:
                c = inside(0, i) if L <= n else INF          # a pickup, never longer than a bar
            elif L == n:
                c = cost[j] + inside(j, i)
            elif L in (n - 1, n + 1) and n > 2:
                c = cost[j] + inside(j, i) + irregular
            else:
                c = INF
            if c < cost[i]:
                cost[i], prev[i] = c, j
    starts, i = [], m
    while i > 0:
        j = prev[i]
        starts.append(j)
        i = j
    return sorted(starts)


def bar_cells(per, starts, first=None):
    """One cell per bar, each half of the bar named by the chord that holds most of its beats.
    A cell shows one chord, or two when the halves differ: that is how a musician writes a
    grid, and it hides the passing beats the smoothing kept.

    Each cell carries its bar number: 1 for the bar that starts at the beat `first` (or the
    first full bar), 0 and below for the bars before it."""
    cells = []
    one = starts.index(first) if first in starts else 0
    for k, (a, b) in enumerate(zip(starts, starts[1:] + [len(per)])):
        bar = per[a:b]
        h = max(1, (len(bar) + 1) // 2)
        cell = []
        for half in (bar[:h], bar[h:]):
            names = Counter(p["chord"] for p in half if p["chord"])
            if names:
                top = names.most_common(1)[0][0]
                if not cell or cell[-1] != top:
                    cell.append(top)
        cells.append({"bar": k - one + 1, "t": bar[0]["t"], "beats": len(bar), "cell": cell})
    return cells


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("fichier")
    ap.add_argument("--temps", help="JSON de jamai-measure.py --temps")
    ap.add_argument("--fenetre", type=float, help="fenêtres fixes de tant de secondes")
    ap.add_argument("--temps-par-mesure", type=int, default=4)
    ap.add_argument("--lissage", type=float, default=0.2)
    ap.add_argument("--debut", type=float, default=0.0)
    ap.add_argument("--fin", type=float, default=1e9)
    ap.add_argument("--par-temps", action="store_true")
    ap.add_argument("--premiere-barre", type=float)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--json-out", help="écrit le JSON complet (un accord par mesure compris) dans ce fichier")
    a = ap.parse_args()

    try:
        x, sr = ja.load(a.fichier)
    except (ValueError, OSError) as exc:
        sys.exit("  ✗ %s" % exc)
    dur = len(x) / sr
    fin = min(a.fin, dur)

    bpm = None
    if a.fenetre:
        segs, unit = [], "fenêtre"
        t = a.debut
        while t < fin:
            segs.append((t, min(t + a.fenetre, fin)))
            t += a.fenetre
    else:
        unit = "temps"
        if a.temps:
            with open(a.temps, encoding="utf-8") as fh:
                d = json.load(fh)
            beats, bpm = d["beats"], d.get("bpm")
        else:
            env, fps = ja.onset_envelope(x, sr)
            bpm, _ = ja.tempo(env, fps)
            beats = ja.beats(env, fps, bpm)
        segs = segments_from_beats(beats, a.debut, fin)
    if not segs:
        sys.exit("  ✗ aucun temps entre %.1f et %.1f s" % (a.debut, fin))

    # TRIADES D'ABORD. Le chemin d'accords se trace en triades et en 7e de dominante ; les
    # extensions (sus, add9, maj7, 6, m7) ne viennent qu'en second, sur la même fondamentale.
    # Payé sur les deux tests de la 0.5.0 : Hotel California, 71 % de fondamentales justes mais
    # 62 % avec la qualité, à cause des sus ; Monde immonde, Em7 presque partout, et Dsus4 là où
    # la référence a G (Dsus4 et Gsus2 ont les mêmes trois notes).
    # The path is traced on every template, because a template with four notes finds the root
    # (Em7 and G6 told apart by their bass: 6/6 roots on « Monde immonde »). Each chord is then
    # NAMED as a triad or a dominant seventh: m7 and madd9 read m, maj7, 6 and add9 read major,
    # and a sus, which has no third, the major triad it resolves to. Traced on triads alone, the
    # path put G where Em7 was on half the verse of « Monde immonde ».
    chroma = [ja.bass_treble(x, sr, s, e) for s, e in segs]
    rows = [ja.chord_scores(tr, bs) for bs, tr in chroma]
    path = ja.smooth(rows, a.lissage) if a.lissage > 0 else [
        (int(np.argmax(r)) if r is not None else None) for r in rows]
    per = []
    for (s, e), (bs, tr), r, j in zip(segs, chroma, rows, path):
        if j is None:
            per.append({"t": round(s, 3), "d": round(e - s, 3), "chord": None, "extension": None})
            continue
        k = ja.primary(j)
        per.append({"t": round(s, 3), "d": round(e - s, 3), "chord": ja.label(k),
                    "extension": ja.label(j) if k != j else None,
                    "force": round(ja.force(r, j), 3),
                    "bass": ja.NAMES[int(np.argmax(bs))] if bs.sum() > 1e-9 else None})
    prim_path = [None if p["chord"] is None else ja.index(p["chord"]) for p in per]

    # accords : les temps consécutifs du même accord, fondus
    chords = []
    for p in per:
        if chords and chords[-1]["chord"] == p["chord"]:
            c = chords[-1]
            c["d"] = round(p["t"] + p["d"] - c["t"], 3)
            c["n"] += 1
            c["exts"][p.get("extension")] += 1
            if p.get("force") is not None:
                c["force"] = min(c["force"], p["force"])
                c["basses"][p["bass"]] += 1
        else:
            chords.append({"t": p["t"], "d": p["d"], "n": 1, "chord": p["chord"], "force": p.get("force"),
                           "basses": Counter([p.get("bass")]), "exts": Counter([p.get("extension")])})
    for c in chords:
        c["bass"] = c.pop("basses").most_common(1)[0][0]
        ext, n = c.pop("exts").most_common(1)[0]
        c["extension"] = ext if ext and 2 * n >= c["n"] else None

    # grille
    grid, grid_ext, counts, first = [], [], [], None
    if unit == "temps":
        n = max(1, a.temps_par_mesure)
        if a.premiere_barre is not None:
            first = min(range(len(per)), key=lambda k: abs(per[k]["t"] - a.premiere_barre))
        starts = bar_lines(per, n, first=first)
        if first is None:
            first = starts[1] if len(starts) > 1 and starts[1] - starts[0] < n else starts[0]
        grid = bar_cells(per, starts, first)
        grid_ext = bar_cells([dict(p, chord=p.get("extension") or p["chord"]) for p in per], starts, first)
        counts = [i for i, g in enumerate(grid) if g["beats"] != n and i > 0]
    first_bar = next((g["t"] for g in grid if g["bar"] == 1), None)
    # un accord par mesure : celui qui la couvre le plus, pour relire une mesure sans recompter
    bars = []
    for k, g in enumerate(grid):
        end = grid[k + 1]["t"] if k + 1 < len(grid) else float("inf")
        held, held_ext = Counter(), Counter()
        for p in per:
            if p["chord"] and g["t"] <= p["t"] < end:
                held[p["chord"]] += p["d"]
                held_ext[p.get("extension") or p["chord"]] += p["d"]
        bars.append({"bar": g["bar"], "t": g["t"], "beats": g["beats"],
                     "chord": held.most_common(1)[0][0] if held else None,
                     "with_extension": held_ext.most_common(1)[0][0] if held_ext else None})

    # tonalité
    B = sum(bs / (bs.sum() or 1) for bs, tr in chroma)
    T = sum(tr / (tr.sum() or 1) for bs, tr in chroma)
    krum = ja.key_profile(B + T)
    # The key is judged on the triads and dominant sevenths: a sus or an add9 says nothing of
    # the function (on « Hotel California » the extensions gave D major 0.43 against B minor
    # 0.35; read as triads, B minor 0.68 against 0.43).
    timeline = [(ja.CANDIDATES[j][0], ja.CANDIDATES[j][1], e - s) for (s, e), j in zip(segs, prim_path) if j is not None]
    by_chords = ja.key_from_chords(timeline)
    agree = krum[0][1] == by_chords[0][1]
    key, verdict = ja.key_decision(krum, by_chords)

    doc = {"file": a.fichier, "duration_s": round(dur, 3), "unit": unit,
                          "tempo_bpm": round(bpm, 2) if bpm else None, "smoothing": a.lissage,
                          "chords": chords, "beats_per_bar": a.temps_par_mesure if grid else None,
                          "pickup_beats": grid[0]["beats"] if grid and grid[0]["beats"] < a.temps_par_mesure else 0,
                          "first_bar_s": first_bar, "first_bar_imposed": a.premiere_barre is not None,
                          "irregular_bars": [grid[i]["bar"] for i in counts],
                          "grid": grid, "grid_with_extensions": grid_ext, "bars": bars,
                          "per_unit": per if a.par_temps else None,
                          "key_krumhansl": [[n, round(r, 3)] for r, n, *_ in krum[:4]],
                          "key_from_chords": [[n, round(s, 3), c] for s, n, c in by_chords[:4]],
                          "key_methods_agree": agree, "key": key, "key_verdict": verdict}
    if a.json_out:
        with open(a.json_out, "w", encoding="utf-8") as fh:
            json.dump(dict(doc, per_unit=per), fh, ensure_ascii=False, indent=1)
    if a.json:
        print(json.dumps(doc, ensure_ascii=False, indent=1))
        return

    print(f"# {a.fichier} · {dur:.1f} s · de {a.debut:.1f} à {fin:.1f} s · par {unit}"
          + (f" ({bpm:.1f} BPM)" if bpm else f" ({a.fenetre:.2f} s)" if a.fenetre else "")
          + f" · lissage {a.lissage}")
    if a.par_temps:
        print(f"\n {unit:>8}   accord    force  basse")
        for p in per:
            if p["chord"] is None:
                print(f" {p['t']:7.2f}s     —")
            else:
                print(f" {p['t']:7.2f}s  {p['chord']:>7}   {p['force']:5.3f}  {p['bass'] or '':3}"
                      + ("   ← hésite" if p["force"] < HESITE else ""))
    print(f"\n## accords ({len(chords)} changements) — triades et 7e de dominante d'abord")
    print(f"   début    durée  {unit:>7}   accord   basse  force min   extension proposée")
    for c in chords:
        if c["chord"] is None:
            print(f"  {c['t']:6.1f}s  {c['d']:5.1f}s  {c['n']:6d}        —")
            continue
        print(f"  {c['t']:6.1f}s  {c['d']:5.1f}s  {c['n']:6d}   {c['chord']:>7}  {c['bass'] or '':5}  {c['force']:.3f}"
              + (f"       {c['extension']}" if c.get("extension") else "")
              + ("   ← hésite" if c["force"] < HESITE else ""))

    def show(cells, title):
        n = a.temps_par_mesure
        intro = [g for g in cells if g["bar"] < 1]
        print(title)
        rows = ([intro] if intro else []) + [[g for g in cells if g["bar"] >= 1][k:k + 4]
                                             for k in range(0, len(cells) - len(intro), 4)]
        for line in rows:
            name = "intro" if line[0]["bar"] < 1 else "m.%d" % line[0]["bar"]
            print(f"  {line[0]['t']:6.1f}s  {name:<5} |"
                  + "|".join(f" {' '.join(g['cell']) or '—':<9}" + ("*" if g["beats"] != n else " ") for g in line) + "|")
    if grid:
        n = a.temps_par_mesure
        print(f"\n## grille — {n} temps par mesure, la barre là où les mesures changent le moins d'accord")
        intro = [g for g in grid if g["bar"] < 1]
        if a.premiere_barre is not None:
            print(f"   première barre imposée : m.1 à {first_bar:.2f} s (demandée à {a.premiere_barre:.2f} s),"
                  f" {len(intro)} mesure(s) d'introduction avant elle")
        elif intro:
            print(f"   levée de {grid[0]['beats']} temps, puis la première barre à {first_bar:.2f} s")
        if counts:
            print("   mesures irrégulières (un temps de plus ou de moins, à vérifier à l'oreille) : "
                  + ", ".join(f"m.{grid[i]['bar']} ({grid[i]['beats']} temps)" for i in counts))
        show(grid, "")
        show(grid_ext, "\n## la même grille avec les extensions proposées (en second : 7e, 9e, sus et 6 à vérifier"
                       " à l'oreille)")
    if a.json_out:
        print(f"\n  → {a.json_out}   (un accord par mesure : « bars »)")
    print("\n## tonalité")
    print("   Krumhansl (basse + aigu) : " + " · ".join(f"{n} {r:+.3f}" for r, n, *_ in krum[:3]))
    print("   fonction des accords     : " + " · ".join(f"{n} {s:.2f}" for s, n, _ in by_chords[:3])
          + "   (triades et 7e de dominante, cadence V → I et sensible comptées)")
    print("   → " + verdict)
    print("\n  Fondamentale et mode d'abord : la première grille. Les extensions sont des nuances à vérifier à l'oreille.")


if __name__ == "__main__":
    main()
