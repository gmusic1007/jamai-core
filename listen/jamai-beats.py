#!/usr/bin/env python3
"""Mesurer les temps et premiers temps d'une prise avec Beat This!."""
import argparse
import hashlib
import json
import math
from pathlib import Path
from statistics import median, pstdev
import subprocess
import sys
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import jamai_beat_this as model_info
import jamai_extras


def checkpoint():
    from torch.hub import download_url_to_file

    path = model_info.checkpoint_path()
    if not path.is_file():
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            download_url_to_file(model_info.MODEL_URL, path, model_info.MODEL_SHA256, progress=False)
        except (OSError, RuntimeError) as error:
            raise RuntimeError(
                f"modèle {model_info.MODEL} absent du cache ({path}). "
                "Connectez cette machine pour le premier téléchargement."
            ) from error
    with path.open("rb") as weights:
        if hashlib.file_digest(weights, "sha256").hexdigest() != model_info.MODEL_SHA256:
            raise ValueError(f"empreinte inattendue du modèle : {path}")
    return path


def infer(path, device):
    from beat_this.inference import File2Beats
    from torch import cuda

    if device == "cuda" and not cuda.is_available():
        raise RuntimeError("CUDA indisponible. Relancez avec --device cpu.")
    return File2Beats(checkpoint_path=str(checkpoint()), device=device, dbn=False)(str(path))


def audio_duration(path):
    try:
        out = subprocess.check_output([
            "ffprobe", "-v", "error", "-select_streams", "a:0",
            "-show_entries", "stream=duration:format=duration",
            "-of", "json", str(path.resolve()),
        ], text=True, stderr=subprocess.PIPE)
        probe = json.loads(out)
        stream = probe["streams"][0]
        value = stream.get("duration")
        duration = float(value if value not in (None, "N/A") else probe["format"]["duration"])
        if math.isfinite(duration) and duration > 0:
            return duration
    except (OSError, subprocess.CalledProcessError, KeyError, IndexError, ValueError):
        pass
    raise ValueError("durée audio illisible avec ffprobe")


def valid_times(values):
    times = [float(t) for t in values]
    if any(not math.isfinite(t) or t < 0 for t in times) or any(
        a >= b for a, b in zip(times, times[1:])
    ):
        raise ValueError("temps non finis, négatifs ou dans le désordre")
    return times


def describe(beats, downbeats):
    positions = {t: i for i, t in enumerate(beats)}
    down_positions = [positions[t] for t in downbeats]
    intervals = [b - a for a, b in zip(beats, beats[1:])]
    bars = [b - a for a, b in zip(down_positions, down_positions[1:])]
    warnings = [f"consecutive_downbeats@{t:.3f}s" for t, n in zip(downbeats[1:], bars) if n == 1]
    if not downbeats:
        warnings.append("no_downbeats")
    if len(intervals) < 3:
        warnings.append("too_few_beats")
    if intervals and pstdev(intervals) / (sum(intervals) / len(intervals)) > 0.20:
        warnings.append("beat_interval_cv_above_0.20")
    # Compare two runs of four intervals. Require stability on both sides.
    last_warning = -4
    for i in range(4, len(intervals) - 3):
        before, after = intervals[i-4:i], intervals[i:i+4]
        ratio = median(after) / median(before)
        if (i >= last_warning + 4 and (1.8 <= ratio <= 2.25 or 0.44 <= ratio <= 0.56)
                and all(max(x) / min(x) <= 1.25 for x in (before, after))):
            warnings.append(f"persistent_tempo_shift@{beats[i]:.3f}s")
            last_warning = i
    return {
        "beats": beats, "downbeats": downbeats,
        "bpm": 60 / median(intervals) if intervals else None,
        "bpm_method": "median of beat intervals",
        "first_bar_s": downbeats[0] if downbeats else None,
        "beats_per_bar_median": median(bars) if bars else None,
        "warnings": warnings,
    }


def source_type(value):
    if value in ("mix", "stem") or (value.startswith("stem:") and value[5:].strip()):
        return value
    raise argparse.ArgumentTypeError("source attendue : mix, stem ou stem:<nom>")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fichier", type=Path, help="prise ou piste audio à analyser")
    parser.add_argument("--modele", choices=[model_info.MODEL], default=model_info.MODEL)
    parser.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    parser.add_argument("--source", type=source_type, default="mix", help="rôle du fichier fourni")
    parser.add_argument("--json", action="store_true", help="affiche le résultat JSON")
    parser.add_argument("--json-out", type=Path, help="écrit le JSON pour --temps")
    args = parser.parse_args(argv)
    if not args.fichier.is_file():
        parser.exit(2, f"  ✗ fichier audio introuvable : {args.fichier}\n")
    if args.json_out and args.json_out.resolve() == args.fichier.resolve():
        parser.exit(2, "  ✗ le fichier JSON doit différer de la prise audio\n")
    jamai_extras.require(
        ["beat_this", "torch", "torchaudio", "einops", "soxr", "rotary_embedding_torch", "tqdm"],
        "jamai-beats.py",
    )
    try:
        started = perf_counter()
        duration = audio_duration(args.fichier)
        beats, downbeats = infer(args.fichier, args.device)
        beats, downbeats = valid_times(beats), valid_times(downbeats)
        if not set(downbeats).issubset(beats):
            raise ValueError("les premiers temps doivent appartenir à la liste des temps")
        result = describe(beats, downbeats)
        elapsed = perf_counter() - started
        result.update(
            file=str(args.fichier), source="beat_this", audio_source=args.source,
            model=args.modele, device=args.device, duration_s=duration,
            runtime_s=round(elapsed, 3), runtime_s_per_audio_min=round(elapsed * 60 / duration, 3),
        )
        for warning in result["warnings"]:
            print(f"  ⚠ {warning}", file=sys.stderr)
        serialized = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
        if args.json_out:
            args.json_out.write_text(serialized + "\n", encoding="utf-8")
    except (OSError, ImportError, RuntimeError, ValueError) as error:
        parser.exit(4, f"  ✗ Beat This! : {error}\n")
    if args.json:
        print(serialized)
    else:
        print(f"  {len(beats)} temps · {len(downbeats)} premiers temps · {result['bpm'] or 'tempo indéterminé'} BPM")


if __name__ == "__main__":
    main()
