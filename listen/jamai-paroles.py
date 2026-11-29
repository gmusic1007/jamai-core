#!/usr/bin/env python3
"""jamai-paroles.py — les paroles d'une prise, mot à mot, avec l'heure de chaque mot.

  jamai-paroles.py <voix.wav|prise.m4a> [--langue fr] [--modele large-v3] [--invite "…"]
                   [--enchaine] [--device cpu|cuda] [--json sortie.json] [--mots]

    --langue <code>   impose la langue (fr, en…). Sans elle, Whisper la détecte : c'est le
                      bon choix pour une note parlée (Jerry passe du français à l'anglais),
                      et fr est le bon choix pour une chanson en français
    --modele <nom>    large-v3 (défaut), medium, small, base : plus petit = plus vite, moins juste
    --invite <texte>  quelques mots attendus (le titre, un nom) : Whisper les orthographie mieux
    --enchaine        conditionne chaque phrase sur la précédente (plus fluide, mais une erreur
                      se propage : faire une passe avec et une sans)
    --device cpu      défaut. cuda seulement quand le GPU est libre et qu'on te l'a permis
    --json <fichier>  écrit les segments et les mots, avec leur probabilité
    --mots            affiche chaque mot et sa probabilité sous sa phrase

Demande faster-whisper : `jamai listen-setup` l'installe. Le modèle se télécharge une fois
(large-v3 : 3 Go) dans le cache Hugging Face.

La recette qui a marché sur « Monde immonde » (2026-11-27), à refaire plutôt que croire une
seule passe : une chanson live n'est pas une dictée.
  1. sépare d'abord la voix : jamai-separe.py prise.wav ;
  2. plusieurs passes : la voix seule et le mix, avec et sans --enchaine, avec et sans
     --invite. Sept passes ont donné le texte retenu ;
  3. garde une ligne quand les passes s'accordent, et note les autres [incertain] avec
     l'heure : ne complète jamais un vers qu'aucune passe n'entend.
Mesuré : 3 min 15 s de calcul pour 140 s d'audio, large-v3 sur 6 cœurs, int8.

Le doute se dit en tête du résultat, puis ligne par ligne. lp (la log-probabilité moyenne du
segment) sous −0,8 ne suffit pas : les sorties fausses des tests de la 0.5.0 (2026-11-27) ne
le déclenchaient pas. L'outil signale donc aussi :
  - une sortie DÉGÉNÉRÉE : la même ligne 3 fois de suite ou 4 fois en 8 lignes (« Levez-vous
    et aidez-nous » 7 fois à lp −0,13 et des mots à 0,99), le texte de l'invite, ou une
    majorité de formules de générique (14 « Thank you. » et aucune parole) ;
  - les formules que Whisper invente sur une zone sans parole (« Thank you. », « Sous-titrage
    ST' 501 », « Merci d'avoir regardé »…) ;
  - une ligne dont les mots sont peu sûrs (moyenne sous 0,5), la probabilité de chaque mot
    étant déjà dans le JSON ; ns (pas de parole) à 0,7 ou plus en second signal ;
  - une ligne trop courte pour ses mots (plus de 4,5 mots par seconde) ;
  - une ligne qui reprend une ligne antérieure : un refrain, ou une boucle.
--enchaine n'échoue pas toujours : sur la voix de « Monde immonde » c'était la passe la plus
complète. C'est pourquoi l'outil signale au lieu d'interdire.
"""
import argparse
import json
import os
import re
import sys
import unicodedata

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "lib"))
import jamai_extras  # noqa: E402

# Ce que Whisper écrit sur une zone sans parole : des génériques de vidéos, appris avec elles.
FORMULES = ["thank you", "thanks for watching", "we'll be right back", "we'll see you next time",
            "sous-titrage st' 501", "sous-titres réalisés par", "merci d'avoir regardé"]
MOTS_PEU_SURS = 0.5      # moyenne des probabilités des mots
PAS_DE_PAROLE = 0.7      # no_speech_prob, second signal
MOTS_PAR_SECONDE = 4.5   # « A changer ce monde » en 0,7 s : 5,7 ; un vers chanté, 1 à 3


def norme(t):
    t = unicodedata.normalize("NFC", t).lower().replace("’", "'")
    return re.sub(r"\s+", " ", re.sub(r"[^\w' -]", " ", t)).strip()


def examiner(segments, invite=None):
    """Les doutes d'une passe. `segments` : [{start, end, text, avg_logprob, no_speech_prob,
    words: [{w, s, e, p}]}], comme le JSON écrit. Rend (verdict, doutes) : le verdict est une
    liste de phrases pour la tête du résultat, `doutes[i]` la liste des raisons de la ligne i."""
    txt = [norme(s["text"]) for s in segments]
    inv = norme(invite) if invite else None
    doutes = [[] for _ in segments]
    formule = [any(t.startswith(f) and len(t.split()) <= len(f.split()) + 6 for f in FORMULES) for t in txt]
    boucle = [False] * len(segments)
    for i, t in enumerate(txt):
        if not t or formule[i]:          # une formule a son propre signal
            continue
        if i >= 2 and txt[i - 1] == t and txt[i - 2] == t:
            boucle[i] = boucle[i - 1] = boucle[i - 2] = True
        fen = txt[max(0, i - 7):i + 1]
        if fen.count(t) >= 4:
            for k in range(max(0, i - 7), i + 1):
                boucle[k] = boucle[k] or txt[k] == t
    for i, s in enumerate(segments):
        w = s.get("words") or []
        if formule[i]:
            doutes[i].append("formule de générique de Whisper, pas une parole")
        if inv and txt[i] and (txt[i] == inv or (len(txt[i].split()) >= 3 and txt[i] in inv)):
            doutes[i].append("c'est le texte de l'invite")
        if boucle[i]:
            doutes[i].append("répétée en boucle")
        if s.get("avg_logprob", 0) < -0.8:
            doutes[i].append("lp %.2f" % s["avg_logprob"])
        moy = sum(x["p"] for x in w) / len(w) if w else None
        if moy is not None and moy < MOTS_PEU_SURS:
            doutes[i].append("mots peu sûrs (moyenne %.2f, min %.2f)" % (moy, min(x["p"] for x in w)))
        elif moy is not None and moy < 0.7 and s.get("no_speech_prob", 0) >= PAS_DE_PAROLE:
            doutes[i].append("ns %.2f et mots à %.2f" % (s["no_speech_prob"], moy))
        if len(w) >= 3:
            d = w[-1]["e"] - w[0]["s"]
            if d > 0 and len(w) / d > MOTS_PAR_SECONDE:
                doutes[i].append("trop courte pour ses mots (%d en %.1f s)" % (len(w), d))
        if txt[i] and not boucle[i] and not formule[i]:
            avant = next((k for k in range(i - 1, -1, -1) if txt[k] == txt[i]), None)
            if avant is not None and segments[i]["start"] - segments[avant]["start"] > 15:
                doutes[i].append("reprend la ligne de %.1f s : un refrain, ou une boucle" % segments[avant]["start"])
    verdict = []
    n = len(segments)
    nb = sum(boucle)
    nf = sum(formule)
    ninv = sum(1 for d in doutes if "c'est le texte de l'invite" in d)
    if n and (nb or nf * 2 >= n or ninv >= 3):
        raisons = ([f"{nb} lignes en boucle"] if nb else []) + ([f"{nf} formules de générique sur {n} lignes"]
                                                                 if nf * 2 >= n else []) \
                  + ([f"{ninv} lignes qui recopient l'invite"] if ninv >= 3 else [])
        verdict.append("⚠ SORTIE DÉGÉNÉRÉE : " + ", ".join(raisons) + ". Ne garde pas cette passe telle"
                       " quelle ; refais-la sans --enchaine, ou sur l'autre piste.")
    elif nf:
        verdict.append("⚠ %d formule(s) de générique (%s) : pas des paroles, et ce qui est chanté là"
                       " manque peut-être" % (nf, ", ".join("%.1f s" % segments[i]["start"]
                                                          for i in range(n) if formule[i])))
    autres = sum(1 for i, d in enumerate(doutes) if d and not formule[i] and not boucle[i]
                 and not all(x.startswith("reprend") for x in d))
    if autres:
        verdict.append("%d ligne(s) douteuse(s) sur %d, marquées ← ci-dessous" % (autres, n))
    return verdict, doutes


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("fichier")
    ap.add_argument("--langue")
    ap.add_argument("--modele", default="large-v3")
    ap.add_argument("--invite")
    ap.add_argument("--enchaine", action="store_true")
    ap.add_argument("--device", default="cpu", choices=["cpu", "cuda"])
    ap.add_argument("--json")
    ap.add_argument("--mots", action="store_true")
    a = ap.parse_args()
    if not os.path.exists(a.fichier):
        sys.exit("  ✗ introuvable : %s" % a.fichier)
    jamai_extras.require(["faster_whisper"], "jamai-paroles.py")
    from faster_whisper import WhisperModel

    model = WhisperModel(a.modele, device=a.device, compute_type="int8_float16" if a.device == "cuda" else "int8")
    segs, info = model.transcribe(a.fichier, language=a.langue, beam_size=5, word_timestamps=True,
                                  condition_on_previous_text=a.enchaine, vad_filter=False,
                                  initial_prompt=a.invite, temperature=[0.0, 0.2, 0.4],
                                  no_speech_threshold=0.5)
    print(f"# {a.fichier} · langue {info.language} ({info.language_probability:.2f})"
          f"{' imposée' if a.langue else ' détectée'} · {a.modele} · {a.device}"
          f" · {'enchaîné' if a.enchaine else 'phrases indépendantes'}" + (f" · invite « {a.invite} »" if a.invite else ""))
    out = []
    for s in segs:
        words = [{"w": w.word, "s": round(w.start, 2), "e": round(w.end, 2), "p": round(w.probability, 3)}
                 for w in (s.words or [])]
        out.append({"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip(),
                    "avg_logprob": round(s.avg_logprob, 3), "no_speech_prob": round(s.no_speech_prob, 3),
                    "words": words})
        print(f"  … {s.end:6.1f} s", file=sys.stderr, flush=True)
    verdict, doutes = examiner(out, a.invite)
    for v in verdict or ["aucun doute signalé"]:
        print(v)
    print()
    for s, d in zip(out, doutes):
        print(f"[{s['start']:6.2f}–{s['end']:6.2f}] lp={s['avg_logprob']:+.2f} ns={s['no_speech_prob']:.2f}  {s['text']}"
              + (f"   ← {' ; '.join(d)}" if d else ""))
        if a.mots:
            print("      " + " ".join(f"{w['w'].strip()}({w['p']:.2f})" for w in s["words"]))
    if a.json:
        for s, d in zip(out, doutes):
            s["doutes"] = d
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump({"file": a.fichier, "language": info.language, "model": a.modele,
                       "condition_on_previous_text": a.enchaine, "prompt": a.invite, "verdict": verdict,
                       "segments": out}, fh, ensure_ascii=False, indent=1)
        print(f"\n  → {a.json}")


if __name__ == "__main__":
    main()
