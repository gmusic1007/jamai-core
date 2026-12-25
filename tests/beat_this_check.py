"""Offline adapter checks with known click times and a short MIDI fixture."""
from array import array
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import subprocess
import sys
from types import ModuleType
from unittest.mock import patch
import wave

ROOT = Path(__file__).resolve().parent.parent


def create_click(path):
    rate = 16000
    pulse = [24000, 18000, 9000, 4000]
    frames = array("h", [0]) * (rate * 8)
    for i in range(15):
        j = (i + 1) * rate // 2
        frames[j:j+len(pulse)] = array("h", pulse)
    if sys.byteorder != "little":
        frames.byteswap()
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        audio.writeframes(frames.tobytes())


def beats_check(folder):
    wav = folder / "click.wav"
    create_click(wav)
    spec = spec_from_file_location("jamai_beats", ROOT / "listen/jamai-beats.py")
    cli = module_from_spec(spec)
    spec.loader.exec_module(cli)
    fake = ModuleType("beat_this.inference")
    torch = ModuleType("torch")
    torch.cuda = None
    hub = ModuleType("torch.hub")

    def offline(*args, **kwargs):
        raise OSError("offline fixture")

    hub.download_url_to_file = offline
    with (patch.dict(sys.modules, {"torch.hub": hub}),
          patch.dict(os.environ, {"TORCH_HOME": str(folder / "empty-model-cache")})):
        try:
            cli.checkpoint()
        except RuntimeError as error:
            assert "absent du cache" in str(error) and "premier téléchargement" in str(error)
        else:
            raise AssertionError("a missing offline model should be refused")

    class File2Beats:
        def __init__(self, checkpoint_path, device, dbn):
            assert checkpoint_path == "fixture.ckpt" and device == "cpu" and dbn is False

        def __call__(self, path):
            with wave.open(path, "rb") as audio:
                rate = audio.getframerate()
                data = array("h", audio.readframes(audio.getnframes()))
            if sys.byteorder != "little":
                data.byteswap()
            times = [i / rate for i, sample in enumerate(data) if sample > 20000]
            return times, times[::4]

    fake.File2Beats = File2Beats
    output = folder / "click-beats.json"
    with (patch.dict(sys.modules, {"beat_this.inference": fake, "torch": torch}),
          patch.object(cli.jamai_extras, "require"), patch.object(cli, "checkpoint", return_value="fixture.ckpt")):
        cli.main([str(wav), "--source", "stem:click", "--json-out", str(output)])
    result = json.loads(output.read_text())
    truth = [(i + 1) / 2 for i in range(15)]
    assert len(result["beats"]) == len(truth)
    assert all(abs(a - b) <= 0.070 for a, b in zip(result["beats"], truth))
    assert result["downbeats"] == truth[::4]
    assert result["first_bar_s"] == 0.5 and result["bpm"] == 120
    assert result["source"] == "beat_this" and result["audio_source"] == "stem:click"
    assert result["warnings"] == []
    changed = cli.describe([0, .5, 1, 1.5, 2, 3, 4, 5, 6], [0, .5, 2])
    assert any(w.startswith("persistent_tempo_shift@") for w in changed["warnings"])
    assert any(w.startswith("consecutive_downbeats@") for w in changed["warnings"])


def quantize_check(folder):
    import mido
    import pretty_midi

    original = folder / "quantize-input.mid"
    perf = pretty_midi.PrettyMIDI(initial_tempo=120)
    part = pretty_midi.Instrument(24)
    part.notes.extend(pretty_midi.Note(80, pitch, a, b) for pitch, a, b in [
        (60, .53, .75), (62, 1.02, 1.27), (64, 1.88, 2.11), (65, 2.96, 3.29),
    ])
    part.control_changes.append(pretty_midi.ControlChange(64, 0, 2.8))
    perf.instruments.append(part)
    perf.write(str(original))
    identity = original.read_bytes()
    beats = folder / "quantize-beats.json"
    beats.write_text(json.dumps({"beats": [0, .5, 1, 1.5, 2, 2.6, 3.2, 3.8, 4.4], "first_bar_s": 2}))
    grille = folder / "quantize-grid.json"
    grille.write_text(json.dumps({"retenue": {"mesure": "4/4", "div": 2, "par_mesure": 8},
                                  "mesure_1_s": 0, "premiere_barre_s": 2, "levee": 2}))
    chords = folder / "quantize-chords.json"
    chords.write_text(json.dumps({"key": "F# minor"}))
    output = folder / "quantized-test.mid"
    report = folder / "quantized-test.json"
    command = [
        sys.executable, str(ROOT / "listen/jamai-quantize.py"), str(original),
        "--temps", str(beats), "--grille", str(grille), "--accords", str(chords),
        "--mid", str(output), "--json-out", str(report), "--ecart-max-ms", "80",
    ]
    subprocess.run(command, check=True)
    assert original.read_bytes() == identity
    checked = json.loads(report.read_text())
    assert checked["origin_s"] == 0 and checked["snapped"] == 3 and len(checked["guarded"]) == 1
    midi = mido.MidiFile(output)
    assert [(m.time, m.tempo) for m in midi.tracks[0] if m.type == "set_tempo"] == [(0, 500000), (3840, 600000)]
    assert [m.key for m in midi.tracks[0] if m.type == "key_signature"] == ["F#m"]
    assert [(m.numerator, m.denominator) for m in midi.tracks[0] if m.type == "time_signature"] == [(4, 4)]
    result = pretty_midi.PrettyMIDI(str(output)).instruments[0]
    assert [n.pitch for n in result.notes] == [60, 62, 64, 65]
    assert all(abs(n.start - t) < .002 for n, t in zip(result.notes, (.5, 1, 1.88, 2.9)))
    assert any(cc.number == 64 for cc in result.control_changes)

    # Relative major/minor ambiguity is a normal chords-audio result.
    chords.write_text(json.dumps({"key": None, "key_krumhansl": [["A major", .8]],
                                  "key_from_chords": [["A major", .6], ["F# minor", .59]]}))
    subprocess.run(command, check=True)
    checked = json.loads(report.read_text())
    assert checked["key_source"] == "chords_proposal" and checked["warnings"]
    midi = mido.MidiFile(output)
    assert [m.key for m in midi.tracks[0] if m.type == "key_signature"] == ["A"]


if __name__ == "__main__":
    {"beats": beats_check, "quantize": quantize_check}[sys.argv[1]](Path(sys.argv[2]))
