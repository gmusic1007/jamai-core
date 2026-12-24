#!/usr/bin/env python3
"""Caler un MIDI de performance sur les temps mesurés avant la gravure."""
import argparse
from bisect import bisect_right
from collections import defaultdict, deque
import json
import math
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import jamai_extras

TPQ = 960
REPLACED = {"set_tempo", "key_signature", "time_signature", "end_of_track"}


class Timeline:
    """Positions in beat subdivisions, with interpolation at both ends."""

    def __init__(self, beats, division, units_per_bar, meter, origin_s):
        self.beats = [float(t) for t in beats]
        if (len(self.beats) < 2 or any(not math.isfinite(t) or t < 0 for t in self.beats)
                or any(b <= a for a, b in zip(self.beats, self.beats[1:]))):
            raise ValueError("--temps doit contenir au moins deux temps strictement croissants")
        numerator, denominator = meter
        if (division < 1 or units_per_bar < 1 or numerator < 1 or denominator < 1
                or denominator & (denominator - 1)):
            raise ValueError("mesure ou subdivision invalide")
        self.division = division
        self.units_per_bar = units_per_bar
        self.quarters_per_bar = numerator * 4 / denominator
        self.ticks_per_bar = round(TPQ * self.quarters_per_bar)
        self.origin = round(self.unit_at(origin_s))

    def unit_at(self, seconds):
        i = min(max(bisect_right(self.beats, seconds) - 1, 0), len(self.beats) - 2)
        a, b = self.beats[i:i+2]
        return (i + (seconds - a) / (b - a)) * self.division

    def time_at(self, unit):
        beat = unit / self.division
        i = min(max(math.floor(beat), 0), len(self.beats) - 2)
        a, b = self.beats[i:i+2]
        return a + (beat - i) * (b - a)

    def bar_time(self, bar):
        return self.time_at(self.origin + bar * self.units_per_bar)

    def tempo(self, bar):
        return round((self.bar_time(bar + 1) - self.bar_time(bar)) * 1e6 / self.quarters_per_bar)

    def grid_tick(self, unit):
        return round((unit - self.origin) * self.ticks_per_bar / self.units_per_bar)

    def real_tick(self, seconds):
        bar = math.floor((self.unit_at(seconds) - self.origin) / self.units_per_bar)
        delta = seconds - self.bar_time(bar)
        return bar * self.ticks_per_bar + round(delta * 1e6 * TPQ / self.tempo(bar))


def tracks_in_seconds(midi, clock):
    for track in midi.tracks:
        tick, events = 0, []
        for msg in track:
            tick += msg.time
            if msg.type not in REPLACED:
                events.append((float(clock.tick_to_time(tick)), msg))
        yield events


def note_pairs(events):
    pending = defaultdict(deque)
    for i, (_, msg) in enumerate(events):
        if msg.type == "note_on" and msg.velocity:
            pending[msg.channel, msg.note].append(i)
        elif msg.type in ("note_on", "note_off") and pending[msg.channel, msg.note]:
            yield pending[msg.channel, msg.note].popleft(), i


def quantize(source, beats, decision, chords, threshold, output):
    import mido
    import pretty_midi

    midi = mido.MidiFile(source)
    if midi.type == 2 or midi.ticks_per_beat <= 0:
        raise ValueError("le MIDI doit avoir une horloge de temps commune")
    clock = pretty_midi.PrettyMIDI(str(source))
    tracks = list(tracks_in_seconds(midi, clock))
    pairs = [list(note_pairs(events)) for events in tracks]
    starts = [events[i][0] for events, notes in zip(tracks, pairs) for i, _ in notes]
    if not starts:
        raise ValueError("aucune note complète dans le MIDI")
    grid = decision["retenue"]
    numerator, denominator = map(int, grid["mesure"].split("/"))
    timeline = Timeline(
        beats["beats"], int(grid["div"]), int(grid["par_mesure"]),
        (numerator, denominator), float(decision["mesure_1_s"]),
    )
    first_unit = timeline.unit_at(min(starts))
    first_snap = round(first_unit)
    if abs(timeline.time_at(first_snap) - min(starts)) > threshold:
        first_snap = math.floor(first_unit)
    if first_snap < timeline.origin:
        prior_bars = (timeline.origin - first_snap + timeline.units_per_bar - 1) // timeline.units_per_bar
        timeline.origin -= prior_bars * timeline.units_per_bar

    key = chords.get("key")
    key_source = "chords" if key else None
    warnings = []
    if not key:
        warnings.append("tonalité des accords à trancher")
        if clock.key_signature_changes:
            key = pretty_midi.key_number_to_key_name(clock.key_signature_changes[0].key_number)
            key_source = "performance"
        else:
            profile = chords.get("key_krumhansl") or []
            harmony = chords.get("key_from_chords") or []
            if profile and harmony and profile[0][0] == harmony[0][0]:
                key = profile[0][0]
                key_source = "chords_proposal"
    result = mido.MidiFile(type=1, ticks_per_beat=TPQ, charset=midi.charset)
    conductor = result.add_track()
    conductor.append(mido.MetaMessage("time_signature", numerator=numerator, denominator=denominator))
    if key:
        key_pitch, mode = pretty_midi.key_number_to_key_name(pretty_midi.key_name_to_key_number(key)).split()
        signature = key_pitch + ("m" if mode == "minor" else "")
        conductor.append(mido.MetaMessage("key_signature", key=signature))
    count = 0
    max_tick = 0
    guarded = []
    for events, score_pairs in zip(tracks, pairs):
        new_track = result.add_track()
        ticks = [max(0, timeline.real_tick(t)) for t, _ in events]
        for i, j in score_pairs:
            start, msg = events[i]
            end, _ = events[j]
            onset = timeline.unit_at(start)
            unit = round(onset)
            error = abs(timeline.time_at(unit) - start)
            if error > threshold:
                guarded.append({"time_s": round(start, 6), "pitch": msg.note, "error_ms": round(error * 1000, 2)})
            else:
                duration = max(1, round(timeline.unit_at(end) - onset))
                ticks[i] = timeline.grid_tick(unit)
                ticks[j] = timeline.grid_tick(unit + duration)
            ticks[j] = max(ticks[i] + 1, ticks[j])
            count += 1
        previous = 0
        for index in sorted(range(len(events)), key=ticks.__getitem__):
            tick = ticks[index]
            new_track.append(events[index][1].copy(time=tick - previous))
            previous = tick
        max_tick = max(max_tick, previous)

    bars = max(1, math.ceil(max_tick / timeline.ticks_per_bar))
    for bar in range(bars):
        conductor.append(mido.MetaMessage(
            "set_tempo", tempo=timeline.tempo(bar), time=timeline.ticks_per_bar if bar else 0,
        ))
    with tempfile.NamedTemporaryFile(dir=output.parent, prefix=".jamai-midi-", delete=False) as staged:
        staged_path = Path(staged.name)
        try:
            result.save(file=staged)
            staged.close()
            staged_path.replace(output)
        finally:
            staged_path.unlink(missing_ok=True)

    return {
        "origin_s": timeline.bar_time(0), "measure": grid["mesure"],
        "key": key, "key_source": key_source, "warnings": warnings,
        "beats_per_bar": timeline.units_per_bar / timeline.division, "tempo_events": bars,
        "notes": count, "snapped": count - len(guarded), "guarded": guarded,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("performance", type=Path, help="MIDI non quantifié")
    parser.add_argument("--temps", type=Path, required=True, help="JSON des temps")
    parser.add_argument("--grille", type=Path, required=True, help="JSON de jamai-grille.py")
    parser.add_argument("--accords", type=Path, required=True, help="JSON de jamai-chords-audio.py")
    parser.add_argument("--mid", type=Path, required=True, help="MIDI de sortie")
    parser.add_argument("--json-out", type=Path, help="bilan de quantification")
    parser.add_argument("--ecart-max-ms", type=float, default=100)
    args = parser.parse_args()
    if not math.isfinite(args.ecart_max_ms) or args.ecart_max_ms < 0:
        parser.error("--ecart-max-ms doit être positif ou nul")
    inputs = {p.resolve() for p in (args.performance, args.temps, args.grille, args.accords)}
    outputs = [p.resolve() for p in (args.mid, args.json_out) if p is not None]
    if len(set(outputs)) != len(outputs) or inputs.intersection(outputs):
        parser.error("les fichiers de sortie doivent être distincts des entrées et entre eux")
    jamai_extras.require(["pretty_midi", "mido"], "jamai-quantize.py")
    try:
        beats, decision, chords = (json.loads(p.read_text(encoding="utf-8"))
                                   for p in (args.temps, args.grille, args.accords))
        report = quantize(args.performance, beats, decision, chords, args.ecart_max_ms / 1000, args.mid)
        if args.json_out:
            args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (OSError, EOFError, OverflowError, RuntimeError, ValueError, KeyError, TypeError) as error:
        parser.exit(4, f"  ✗ quantification impossible : {error}\n")
    for warning in report["warnings"]:
        print(f"  ⚠ {warning}", file=sys.stderr)
    print(f"  {report['snapped']}/{report['notes']} notes calées · {len(report['guarded'])} hors tolérance · {args.mid}")


if __name__ == "__main__":
    main()
