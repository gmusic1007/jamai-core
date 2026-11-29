#!/usr/bin/env python3
"""jamai-grille.py — CHOISIR LA GRILLE AVANT D'ÉCRIRE LA PARTITION.

Sa règle, le 2026-09-07, après avoir refusé trois écritures de suite :
« la comparaison avec les bonnes grilles doit se faire AVANT d'écrire la
partition ».

Ce que ça donnait sans outil : sa prise du 7 septembre écrite en 4/4 sur une
grille de doubles-croches. Ses 43 notes s'étalaient sur SIX valeurs différentes
avec des liaisons partout. Ses mots : « si un musicien recevait cette
partition-là, est-ce qu'il se mettrait à rire de moi ? […] c'est comme s'il y a
beaucoup de silence […] dur à lire ». La même ligne en 6/8, croche = 0,379 s,
tient en TROIS valeurs et 40 notes sur 43 valent une simple croche — pour une
erreur de quantification IDENTIQUE (79 ms contre 81).

La grille ne se devine pas. Elle se mesure, et il y a rarement une seule
réponse : l'outil affiche le tableau et dit laquelle il retient, et pourquoi.

  jamai-grille.py <prise.m4a|.wav|.mid> [options]

    --tonalite <nom>   impose la tonalité au lieu de la proposer (« si♭ mineur »)
    --grille <nom>     impose la grille au lieu de la retenir (« 6/8 croche »)
    --levee <n>        impose la levée en unités de grille
    --bpm <n>          impose le pouls, mesuré par jamai-measure.py sur la prise entière
    --temps <json>     les temps de jamai-measure.py --temps : le pouls ET la place de chaque
                       attaque se mesurent sur les temps entendus, pas depuis la première note
    --premiere-barre <s>  impose la barre de la mesure 1 (celle de jamai-chords-audio.py) : les
                       barres tombent à partir d'elle, la levée s'en déduit
    --accords <json>   la sortie --json de jamai-chords-audio.py : sa première barre, et ses
                       changements d'accords pour départager deux grilles égales (4/4 et 3/4)
    --abc <fichier>    écrit la partition (sinon : analyse seulement)
    --titre <texte>    titre de la partition
    --auteur <texte>   la ligne C: de la partition, qui a joué et qui a relevé (« Gérico Tremblay
                       et Kimberley Bédard la prise · JamAI le relevé ») ; sans elle, pas de C:
    --json             sort tout en JSON
    --json-out <fichier>  écrit ce JSON (tableaux des grilles et des levées) dans un fichier

L'outil REFUSE d'écrire un ABC portant une valeur non notable. C'est voulu :
5/8 et 7/8 n'existent pas, abcm2ps les grave à trois points, et personne ne
lève d'erreur. Le compte qui tombe juste n'est pas une preuve — regarde l'image.
"""
import argparse, json, math, os, re, subprocess, sys, tempfile, wave
from collections import Counter

NOMS = ['do', 'do#', 'ré', 'ré#', 'mi', 'fa', 'fa#', 'sol', 'sol#', 'la', 'la#', 'si']
FR2ABC = {'do': 'C', 'ré': 'D', 'mi': 'E', 'fa': 'F', 'sol': 'G', 'la': 'A', 'si': 'B'}

# ─────────────────────────────────────────────────────────── lecture de la prise

def charger(chemin):
    """Rend (échantillons mono, fréquence). Passe par ffmpeg : le .m4a de son
    téléphone n'est pas lisible autrement, et wave ne connaît que le PCM."""
    if chemin.lower().endswith(('.mid', '.midi')):
        return None, None
    tmp = tempfile.mktemp(suffix='.wav')
    r = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', chemin,
                        '-map', '0:a:0', '-ac', '1', '-ar', '22050', tmp],
                       capture_output=True)
    if r.returncode or not os.path.exists(tmp):
        sys.exit(f"  ✗ pas de piste audio exploitable dans {chemin}")
    w = wave.open(tmp)
    import numpy as np
    a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(float) / 32768.0
    sr = w.getframerate()
    w.close(); os.unlink(tmp)
    return a, sr


def relever(a, sr, mini=0.12):
    """Les notes tenues, par FFT fine et produit harmonique.

    PIÈGE 11, payé sur l'opus 013 : sur une prise très grave le chromagramme
    ordinaire ne dit RIEN — douze classes entre 4,8 et 13,3 %. Une FFT de
    16 384 points (2,7 Hz de résolution) sur les fondamentales 70–700 Hz résout
    les hauteurs au cent près.

    Le produit harmonique existe parce qu'un pic sur l'harmonique 2 ou 3 est
    souvent plus fort que la fondamentale : sans lui, le relevé monte d'une
    octave sans prévenir. C'est le même défaut que l'avertissement fa#4/fa#3 de
    la cartouche id-0003.
    """
    import numpy as np
    N, HOP = 16384, 1024
    trace = []
    for st in range(0, max(1, len(a) - N), HOP):
        seg = a[st:st + N] * np.hanning(N)
        S = np.abs(np.fft.rfft(seg))
        f = np.fft.rfftfreq(N, 1 / sr)
        if S.max() < 1e-4:
            trace.append((st / sr, None, 0.0)); continue
        idx = np.where((f >= 70) & (f <= 700))[0]
        hps = S[idx].copy()
        for h in (2, 3):
            ih = idx * h
            ih = ih[ih < len(S)]
            hps[:len(ih)] *= S[ih]
        k = idx[int(np.argmax(hps))]
        trace.append((st / sr, 69 + 12 * math.log2(f[k] / 440), float(S[k])))

    amps = [x[2] for x in trace if x[1] is not None]
    seuil = float(np.percentile(amps, 45)) if amps else 0.0
    notes, cur = [], None
    for t, mi, amp in trace:
        ok = mi is not None and amp >= seuil
        if ok and cur and abs(mi - cur['m']) < 0.7:
            cur['m'] = (cur['m'] * cur['n'] + mi) / (cur['n'] + 1)
            cur['n'] += 1; cur['fin'] = t
        else:
            if cur and cur['fin'] - cur['deb'] >= mini:
                notes.append(cur)
            cur = {'deb': t, 'fin': t, 'm': mi, 'n': 1} if ok else None
    if cur and cur['fin'] - cur['deb'] >= mini:
        notes.append(cur)
    return [{'deb': x['deb'], 'duree': x['fin'] - x['deb'], 'midi': x['m']} for x in notes]


def relever_midi(chemin):
    """Un MIDI se lit note pour note — aucune raison de le deviner à l'oreille."""
    d = os.path.dirname(os.path.abspath(__file__))
    out = subprocess.run(['python3', os.path.join(d, 'jamai-midi.py'), chemin],
                         capture_output=True, text=True).stdout
    notes, tempo = [], 120.0
    for l in out.split('\n'):
        m = re.match(r'^\s*\[t=\d+\] tempo ([\d.]+) BPM', l)
        if m:
            tempo = float(m.group(1))
        p = l.split()
        if len(p) >= 7 and re.match(r'^\d+$', p[0]) and re.match(r'^[\d.]+$', p[1]):
            # colonnes : début(ticks) temps durée canal midi nom abc vel
            # PIÈGE 7 : la colonne « temps » est en NOIRES, pas en secondes.
            notes.append({'deb': float(p[1]) * 60.0 / tempo,
                          'duree': float(p[2]) * 60.0 / tempo,
                          'midi': float(p[4]), 'force': int(p[7]) / 127})
    return notes


# ───────────────────────────────────────────────────────────── justesse et pouls

def justesse(notes):
    """L'écart au tempérament égal. Un demi-ton fait 100 cents ; une médiane
    au-dessus de 25 veut dire que le relevé se promène sur la grille des
    demi-tons, et que les noms de notes sont des approximations. Le dire est la
    moitié du travail : une dictée présentée comme sûre coûte plus cher qu'une
    dictée annoncée douteuse."""
    ec = sorted(abs((n['midi'] - round(n['midi'])) * 100) for n in notes)
    if not ec:
        return 0.0, 0
    med = ec[len(ec) // 2]
    return med, sum(1 for x in ec if x > 35)


def pouls(notes):
    """Les pouls CANDIDATS, pas un seul.

    L'intervalle d'attaque médian d'une prise chantée est presque toujours une
    SUBDIVISION du pouls, pas le pouls. Mesuré le 2026-09-07 sur comp-0001 :
    l'intervalle médian donne 0,557 s alors que l'autocorrélation du flux
    spectral donne 1,138 s — exactement le double. Un outil qui se fixe sur le
    premier ne testera jamais la grille qui gagne, et il le fera en silence.

    On rend donc l'intervalle médian ET ses multiples 2 et 3. Toutes les
    grilles sont ensuite comparées sur chacun ; c'est le tableau qui tranche,
    pas une hypothèse choisie d'avance.
    """
    ioi = [notes[i + 1]['deb'] - notes[i]['deb'] for i in range(len(notes) - 1)]
    dedans = sorted(x for x in ioi if 0.05 < x < 2.5)
    if not dedans:
        return None
    base = dedans[len(dedans) // 2]
    return [base, base * 2, base * 3]


def phrases(notes, souffle=1.6):
    """Découpe aux respirations. Une phrase, c'est ce qui tient entre deux
    souffles ; c'est l'unité que l'oreille entend et celle sur laquelle une
    levée se calcule."""
    out, cur = [], [notes[0]]
    for a, b in zip(notes, notes[1:]):
        if b['deb'] - (a['deb'] + a['duree']) > souffle:
            out.append(cur); cur = []
        cur.append(b)
    out.append(cur)
    return [p for p in out if p]


# ──────────────────────────────────────────────────────────────────── tonalité

MAJ = [0, 2, 4, 5, 7, 9, 11]
MIN_NAT = [0, 2, 3, 5, 7, 8, 10]
MIN_HARM = [0, 2, 3, 5, 7, 8, 11]


def tonalites(notes):
    """Les 36 gammes classées par couverture des notes TENUES.

    Compter les notes tenues, pas les images du chromagramme : une note longue
    et une note brève pèsent pareil dans l'oreille qui suit une mélodie.

    Deux gammes de même armure sortent à égalité — majeur et son relatif
    mineur. Ce qui les départage est la FRÉQUENCE DE LA TONIQUE, et c'est
    écrit dans le rapport pour que le choix soit relisible.
    """
    cnt = Counter(NOMS[int(round(n['midi'])) % 12] for n in notes)
    tot = sum(cnt.values()) or 1
    res = []
    for i, t in enumerate(NOMS):
        for lab, iv in (('majeur', MAJ), ('mineur', MIN_NAT), ('mineur harm.', MIN_HARM)):
            g = [NOMS[(i + x) % 12] for x in iv]
            res.append({'nom': f"{t} {lab}", 'tonique': t, 'degres': g,
                        'couverture': sum(cnt.get(n, 0) for n in g) / tot * 100,
                        'poids_tonique': cnt.get(t, 0)})
    res.sort(key=lambda r: (-r['couverture'], -r['poids_tonique']))
    return res, cnt


# ────────────────────────────────────────────────────────────────── les grilles

GRILLES = [
    # nom,              mesure, unités/mesure, unité = pouls / n, L: de l'ABC
    ("4/4 · double-croche", "4/4", 16, 4, "1/16"),
    ("4/4 · croche",        "4/4",  8, 2, "1/8"),
    ("6/8 · croche",        "6/8",  6, 3, "1/8"),
    ("12/8 · croche",      "12/8", 12, 3, "1/8"),
    ("3/4 · croche",        "3/4",  6, 2, "1/8"),
    ("2/4 · double-croche", "2/4",  8, 4, "1/16"),
]


class Temps:
    """Les temps mesurés par jamai-measure.py (--temps), pour placer une note en temps ABSOLU :
    son indice de temps, fractionnaire, interpolé entre les deux temps qui l'entourent. Une
    prise live ne garde pas un tempo fixe (126 à 129 BPM sur « Monde immonde ») : une grille
    tirée d'un seul pouls dérive, une grille posée sur les temps entendus ne dérive pas."""

    def __init__(self, beats):
        self.b = sorted(beats)
        if len(self.b) < 2:
            raise ValueError("il faut au moins deux temps")

    def pouls(self):
        d = sorted(y - x for x, y in zip(self.b, self.b[1:]))
        return d[len(d) // 2]

    def indice(self, t):
        b = self.b
        if t <= b[0]:
            return (t - b[0]) / (b[1] - b[0])
        if t >= b[-1]:
            return len(b) - 1 + (t - b[-1]) / (b[-1] - b[-2])
        lo, hi = 0, len(b) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            lo, hi = (mid, hi) if b[mid] <= t else (lo, mid)
        return lo + (t - b[lo]) / (b[hi] - b[lo])


def comparer(phr, pouls_candidats, temps=None):
    """Le tableau que Jerry a demandé : chaque grille jugée sur trois axes.

    - erreur médiane : de combien chaque attaque doit bouger pour tomber sur la
      grille. Au-delà de ~100 ms la dérive s'entend.
    - silence interne : la part de la phrase qui n'est pas jouée. Les
      respirations ENTRE phrases n'y sont pas comptées — elles sont réelles et
      elles resteront ; c'est le vide À L'INTÉRIEUR qui rend illisible.
    - valeurs distinctes : combien de durées différentes le lecteur doit
      décoder. C'est le chiffre que son œil a vu avant moi. Six valeurs = une
      partition dont il a dit qu'un musicien rirait.

    Sans les temps, chaque phrase se mesure depuis sa première note. Avec eux
    (`temps`), chaque attaque se mesure sur les temps entendus.

    Rend (lignes, retenue, égales) : les égales sont les grilles que le tableau
    ne distingue pas de la retenue. Sur « Monde immonde », 4/4 et 3/4 en
    croches sortaient identiques (52 ms, 5 valeurs, 91 %) et l'ordre du tableau
    décidait en silence : le tableau mesure la SOUS-DIVISION, pas la mesure.
    """
    lignes = []
    for p in pouls_candidats:
      for nom, mes, par_mes, div, L in GRILLES:
        U = p / div
        if not (0.10 <= U <= 0.90):      # hors de ça, ni lisible ni jouable
            continue
        errs, sil, span, vals = [], 0, 0, []
        for ph in phr:
            if temps:
                u = [temps.indice(n['deb']) * div for n in ph]
            else:
                u = [(n['deb'] - ph[0]['deb']) / U for n in ph]
            g = [(round(x), max(1, round(n['duree'] / U))) for x, n in zip(u, ph)]
            errs += [abs(x - round(x)) * U * 1000 for x in u]
            vals += [v for _, v in g]
            s = g[-1][0] + g[-1][1] - g[0][0]
            occ = sum(min(g[k][1], (g[k + 1][0] - g[k][0]) if k + 1 < len(g) else g[k][1])
                      for k in range(len(g)))
            span += s; sil += s - occ
        errs.sort()
        lignes.append({'nom': f"{nom} · pouls {p:.2f}s", 'mesure': mes, 'par_mesure': par_mes, 'unite': U, 'L': L,
                       'pouls': p, 'div': div, 'temps_par_mesure': par_mes // div,
                       'err_ms': errs[len(errs) // 2] if errs else 0,
                       'silence': 100 * sil / span if span else 0,
                       'valeurs': len(set(vals)),
                       'part_unite': 100 * sum(1 for v in vals if v == 1) / len(vals)})
    # Le retenu : le moins de valeurs distinctes, à erreur acceptable. La
    # lisibilité est le critère que Jerry a nommé ; la précision est le
    # garde-fou qui l'empêche de tout écraser.
    ok = [l for l in lignes if l['err_ms'] <= 100] or lignes
    ok.sort(key=lambda l: (l['valeurs'], l['err_ms']))
    cle = lambda l: (l['valeurs'], round(l['err_ms']), round(l['silence'], 1), round(l['part_unite']))
    egales = [l for l in ok if cle(l) == cle(ok[0])]
    return lignes, ok[0], egales


def periode_accords(accords, pouls):
    """La part des changements d'accords qui tombent sur une barre, pour chaque
    nombre de temps par mesure, dans la meilleure phase. `accords` est le JSON de
    jamai-chords-audio.py ; ses temps sont convertis au pouls de la grille."""
    ch = [c for c in accords.get('chords', []) if c.get('chord')]
    if len(ch) < 3 or accords.get('unit') != 'temps':
        return {}
    ratio = 1.0
    if accords.get('tempo_bpm'):
        ratio = (60.0 / pouls) / accords['tempo_bpm']          # temps de la grille par temps des accords
    pos, t = [], 0.0
    for c in accords['chords']:
        pos.append(round(t))
        t += c['n'] * ratio
    out = {}
    for n in (2, 3, 4):
        out[n] = max(sum(1 for x in pos if x % n == ph) for ph in range(n)) / len(pos)
    return out


def departager(egales, accords):
    """Entre des grilles égales au tableau, la mesure se tranche par la période
    des changements d'accords. Une mesure courte reçoit toujours au moins autant
    de changements sur ses barres qu'une mesure qui en est le multiple (2/4 et
    4/4) : la plus longue l'emporte à 90 % près. Rend (grille, explication)."""
    if len(egales) < 2:
        return egales[0], ''
    noms = ' et '.join(l['nom'].split(' · pouls')[0] for l in egales)
    if not accords:
        return egales[0], (f"égalité entre {noms} : le tableau mesure la sous-division, pas la "
                           f"mesure. Donne les accords (jamai_chords_audio) pour départager, ou "
                           f"impose la grille à l'oreille. Gardée faute de mieux : {egales[0]['nom']}")
    part = periode_accords(accords, egales[0]['pouls'])
    if not part:
        return egales[0], f"égalité entre {noms}, et trop peu d'accords pour départager"
    best = max(part.get(l['temps_par_mesure'], 0) for l in egales)
    cand = [l for l in egales if part.get(l['temps_par_mesure'], 0) >= 0.9 * best]
    choix = max(cand, key=lambda l: l['temps_par_mesure'])
    detail = ' · '.join(f"{n} temps {100 * v:.0f} %" for n, v in sorted(part.items()))
    return choix, (f"égalité entre {noms}, départagée par les changements d'accords sur les barres "
                   f"({detail}) : {choix['nom']}")


def levee(unites, par_mes, forts):
    # forts = l'écart entre deux TEMPS, pas entre deux unités. En 4/4 écrit en
    # croches il y a 4 temps de 2 croches ; en 6/8 deux temps de 3. Le premier
    # essai comptait un temps toutes les 2 unités en 4/4, donc la moitié de la
    # grille était « forte » et le tableau des levées alternait sans rien dire.
    """« Il n'y aurait pas une manière de commencer sur le troisième ou
    quatrième temps ? » — sa question du 7 septembre. Elle se répond en
    comptant : pour chaque décalage possible, combien d'attaques tombent sur un
    temps fort. On rend le meilleur, et le compte de chacun pour qu'il puisse
    contredire.

    `unites` : la place de chaque attaque, en unités, depuis la première note,
    telle que la partition l'écrira. La première version recomptait chaque
    phrase depuis sa première note : la levée mesurée n'était pas celle écrite.

    Ce compte ne distingue qu'un temps d'un contretemps : sur « Monde immonde »
    les levées 0, 2, 4 et 6 faisaient toutes 183. Rend aussi les égales : dans
    ce cas la mesure 1 n'est pas mesurée, il faut la première barre de
    jamai-chords-audio.py (--premiere-barre)."""
    scores = []
    for off in range(par_mes):
        scores.append((sum(1 for u in unites if (round(u) + off) % forts == 0), off))
    scores.sort(key=lambda s: (-s[0], s[1]))
    egales = [o for n, o in scores if n == scores[0][0]]
    return scores[0][1], [{'levee': o, 'sur_temps': n, 'sur': len(unites)} for n, o in
                          sorted(scores, key=lambda s: s[1])], egales


# ────────────────────────────────────────────────────────────────── écrire l'ABC

# 5/8 et 7/8 N'EXISTENT PAS. abcm2ps les grave à trois points, sans une seule
# erreur affichée. Payé le 2026-09-04 sur l'opus 019, refusé à l'écoute.
VAL_NOTE_BINAIRE = (16, 12, 8, 6, 4, 3, 2, 1)
VAL_NOTE_TERNAIRE = (6, 3, 2, 1)
# Un silence ne se pointe pas et se pose sur un multiple de lui-même. C'est la
# règle qu'il a refusée en premier : « des pauses triple pointées, ça fait dur ».
VAL_SIL_BINAIRE = (16, 8, 4, 2, 1)
VAL_SIL_TERNAIRE = (6, 3, 2, 1)


def morceaux(p, L, note, ternaire):
    out = []
    while L > 0:
        if note:
            src = VAL_NOTE_TERNAIRE if ternaire else VAL_NOTE_BINAIRE
            k = next((c for c in src if c <= L and (not ternaire or c < 3 or p % 3 == 0)), None)
        else:
            src = VAL_SIL_TERNAIRE if ternaire else VAL_SIL_BINAIRE
            k = next((c for c in src if c <= L and (
                (ternaire and ((c == 6 and p % 6 == 0) or (c == 3 and p % 3 == 0)
                               or (c == 2 and p % 2 == 0) or c == 1))
                or (not ternaire and p % c == 0))), None)
        if k is None:
            raise ValueError(f"valeur impossible : {L} unités à la position {p}")
        out.append((p, k)); p += k; L -= k
    return out


def armure(tonalite):
    """L'armure ÉCRITE, en ABC (« Em », « Bbm »).

    ARMURE PRATIQUE, pas théorique. « la# mineur » demande sept dièses et ne
    s'écrit jamais : c'est si bémol mineur, cinq bémols. Un lecteur à qui on
    tend du la# mineur rit avant d'avoir lu la première note."""
    BEMOLS = {'do#': 'Db', 'ré#': 'Eb', 'fa#': 'Gb', 'sol#': 'Ab', 'la#': 'Bb'}
    EXOTIQUE_MAJ = {'do#', 'ré#', 'sol#', 'la#'}
    EXOTIQUE_MIN = {'ré#', 'sol#', 'la#'}
    tonique = tonalite.split()[0]
    mineur = 'mineur' in tonalite
    if tonique in (EXOTIQUE_MIN if mineur else EXOTIQUE_MAJ):
        k = BEMOLS[tonique]
    else:
        k = FR2ABC[tonique.rstrip('#')] + ('#' if tonique.endswith('#') else '')
    return k + ('m' if mineur else '')


LETTRES = 'CDEFGAB'
NATUREL = {'C': 0, 'D': 2, 'E': 4, 'F': 5, 'G': 7, 'A': 9, 'B': 11}
QUINTES = {'C': 0, 'G': 1, 'D': 2, 'A': 3, 'E': 4, 'B': 5, 'F#': 6, 'C#': 7,
           'F': -1, 'Bb': -2, 'Eb': -3, 'Ab': -4, 'Db': -5, 'Gb': -6, 'Cb': -7}
SIGNE = {-2: '__', -1: '_', 0: '=', 1: '^', 2: '^^'}


class Orthographe:
    """Chaque note écrite par rapport à l'armure RÉELLEMENT ÉCRITE.

    Payé le 2026-11-28 sur « Monde immonde » : la première version comparait
    chaque note aux degrés de la gamme retenue (« mi mineur harm. », qui
    contient ré#) alors que l'armure écrite était K:Em, un seul dièse. Les 24
    ré#4 sont sortis `D`, qui se joue ré naturel, et le fichier ne portait
    aucune altération. Ici :
      - une note de l'armure s'écrit lettre nue ;
      - la sensible du mineur harmonique est la 7e haussée, sur la lettre qui
        précède la tonique, et elle porte TOUJOURS son signe (`^D` sous K:Em,
        `=A` sous K:Bbm) ;
      - toute autre note hors de l'armure porte son signe, en dièse dans une
        armure à dièses, en bémol dans une armure à bémols ;
      - en ABC une altération vaut jusqu'à la barre, et abc2midi la propage à
        TOUTES les octaves de la lettre (vérifié le 2026-11-29 : `^A, … A`
        s'y joue la#4). Une note qui suit, dans la même mesure, une note de la
        même lettre autrement altérée reprend donc son signe, quelle que soit
        l'octave (`^D … =D`, `=F, … ^F`). C'est aussi la lecture sûre pour un
        musicien.
    """

    def __init__(self, tonalite):
        k = armure(tonalite)
        self.mineur = k.endswith('m')
        base = k[:-1] if self.mineur else k
        self.harm = 'harm' in tonalite
        q = QUINTES[base] - (3 if self.mineur else 0)
        self.sig = {l: 0 for l in LETTRES}
        for l in 'FCGDAEB'[:max(0, q)]:
            self.sig[l] = 1
        for l in 'BEADGCF'[:max(0, -q)]:
            self.sig[l] = -1
        self.dieses = q >= 0
        self.lettre_tonique = base[0]
        self.tonique = (NATUREL[base[0]] + (1 if '#' in base else -1 if 'b' in base[1:] else 0)) % 12
        self.etat = {}

    def nouvelle_mesure(self):
        self.etat = {}

    def epeler(self, pc):
        """(lettre, altération) d'une classe de hauteur."""
        for l in LETTRES:
            if (NATUREL[l] + self.sig[l]) % 12 == pc:
                return l, self.sig[l]
        if self.mineur and self.harm and pc == (self.tonique - 1) % 12:
            l = LETTRES[(LETTRES.index(self.lettre_tonique) - 1) % 7]
            return l, ((pc - NATUREL[l] + 6) % 12) - 6
        for l in LETTRES:                     # une lettre de l'armure, ramenée au naturel
            if NATUREL[l] == pc:
                return l, 0
        if self.dieses:
            l = next(l for l in LETTRES if (NATUREL[l] + 1) % 12 == pc)
            return l, 1
        l = next(l for l in LETTRES if (NATUREL[l] - 1) % 12 == pc)
        return l, -1

    def jeton(self, midi):
        m = int(round(midi))
        lettre, alt = self.epeler(m % 12)
        o = (m - alt) // 12 - 1                # l'octave de la LETTRE : si#3 sonne do4
        courant = self.etat.get(lettre, self.sig[lettre])
        signe = ''
        if alt != self.sig[lettre] or courant != alt:
            signe = SIGNE[alt]
        self.etat[lettre] = alt
        if o < 4:
            return signe + lettre + ',' * (4 - o)
        if o == 4:
            return signe + lettre
        return signe + lettre.lower() + "'" * (o - 5)


# Le recalage n'a lieu que si la tonalité ne fait pas de doute, et il ne
# touche que les notes qu'aucune lecture voisine n'explique. Mesuré sur les
# deux prises de la 0.5.0 (2026-11-27) :
#  - Hotel California : ré majeur, si mineur, mi mineur et sol majeur se
#    tenaient en 0,3 point ; 76/610 notes ont été poussées vers ré majeur et
#    les la# du F#7 sont devenus si ;
#  - Monde immonde : mi mineur harm. 90,8 %, mi mineur 83,0 % ; les deux ré
#    naturels (25,06 et 25,20 s) ont été poussés vers ré#. Le ré n'est pas
#    dans B7, donc « jamais une note de l'accord » ne les aurait pas gardés :
#    ce qui les garde, c'est qu'une lecture voisine (mi mineur) les contient.
DOUTE_TONALITE = 2.0     # points de couverture entre la 1re et la 2e : égalité
LECTURE_VOISINE = 10.0   # une gamme à moins de tant de points est une lecture possible


def relatif_a_trancher(gammes, accords=None):
    """Un majeur et son relatif mineur couvrent les mêmes notes : la couverture ne les
    départage pas, et le poids de la tonique ne suffit pas (sur « Hotel California », ré majeur
    et si mineur à 87,5 % chacun, ré gardé parce que la voix chante plus de ré). À moins de
    DOUTE_TONALITE points, la tonalité des accords (jamai-chords-audio.py) tranche ; sans elle,
    l'outil dit « à trancher ». Rend (tonalité, phrase)."""
    g = gammes[0]
    i = NOMS.index(g['tonique'])
    rel = (i - 3) % 12 if 'majeur' in g['nom'] else (i + 3) % 12
    autre = next((x for x in gammes[1:] if NOMS.index(x['tonique']) == rel
                  and ('majeur' in x['nom']) != ('majeur' in g['nom'])), None)
    if not autre or g['couverture'] - autre['couverture'] >= DOUTE_TONALITE:
        return g['nom'], ''
    cle = (accords or {}).get('key') or ''
    if cle:
        r, mode = cle.split()
        t = NOMS[['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B'].index(r)]
        choix = next((x for x in (g, autre) if x['tonique'] == t
                      and ('majeur' in x['nom']) == (mode == 'major')), None)
        if choix:
            return choix['nom'], (f"{g['nom']} et {autre['nom']} à égalité, tranché par les accords"
                                  f" ({cle}) : {choix['nom']}")
    return g['nom'], (f"{g['nom']} ou {autre['nom']} : relatif majeur ou mineur, à trancher (même"
                      f" armure). Donne les accords (jamai_chords_audio) ou impose key")


def recaler(notes, gammes, ton):
    """Poser chaque note sur le degré le plus proche de la gamme retenue,
    seulement quand le doute n'existe pas. Rend (notes, déplacées, raison).

    Ce n'est PAS anodin et le compte doit être dit : sur comp-0001, 7 notes
    sur 43 ont bougé et les 36 autres tombaient déjà dedans — c'est ce
    chiffre qui a confirmé la tonalité APRÈS l'avoir choisie. Si la moitié
    des notes doit bouger, c'est la tonalité qui est fausse, pas la prise.
    """
    g = next((x for x in gammes if x['nom'] == ton), gammes[0])
    autres = [x for x in gammes if x is not g]
    if autres and g['couverture'] - autres[0]['couverture'] < DOUTE_TONALITE:
        return notes, 0, (f"aucune note recalée : {g['nom']} et {autres[0]['nom']} sont à "
                          f"{g['couverture'] - autres[0]['couverture']:.1f} point, la tonalité fait doute")
    cls = {NOMS.index(d) for d in g['degres']}
    voisines = [x for x in autres if g['couverture'] - x['couverture'] < LECTURE_VOISINE]
    gardees = set()
    for x in voisines:
        gardees |= {NOMS.index(d) for d in x['degres']}
    n2, bouge, garde = [], 0, 0
    for n in notes:
        m = int(round(n['midi']))
        if m % 12 not in cls:
            if m % 12 in gardees:
                garde += 1
            else:
                for k in (1, -1, 2, -2):
                    if (m + k) % 12 in cls:
                        m += k
                        break
                bouge += 1
        n2.append(dict(n, midi=float(m)))
    raison = (f"{garde} note(s) hors de la gamme gardée(s) telle(s) qu'entendue(s) : une lecture "
              f"voisine les contient ({', '.join(x['nom'] for x in voisines[:3])})") if garde else ''
    return n2, bouge, raison


def une_par_unite(notes, place):
    """Une attaque par unité de grille. Rend (notes gardées, positions, collisions).

    Payé sur les deux prises de la 0.5.0 : quand deux attaques tombaient dans
    la même unité, l'écart vers la suivante valait 0, le test `if lim` le
    lisait comme « pas de suivante », et la première note gardait sa durée
    entière. La partition s'écrivant en additionnant les durées, toute la
    suite était repoussée d'autant : 60 collisions et 81 mesures pour 73 sur
    « Monde immonde », 188 collisions et 139 mesures pour 114 sur « Hotel
    California ». Dans une collision on garde la note la plus forte (la
    vélocité du MIDI), à force égale la plus longue."""
    garde, pos, coll = [], [], 0
    for n in notes:
        p = round(place(n['deb']))
        if pos and p == pos[-1]:
            coll += 1
            g = garde[-1]
            if (n.get('force', 0), n['duree']) > (g.get('force', 0), g['duree']):
                garde[-1] = n
            continue
        garde.append(n); pos.append(p)
    return garde, pos, coll


def ecrire_abc(notes, grille, place, lev, tonalite, titre, tempo_bpm, auteur=None):
    """`place(t)` : la position d'un instant en unités de grille, la mesure 1 à 0."""
    par_mes = grille['par_mesure']
    U = grille['unite']
    ternaire = grille['mesure'] in ('6/8', '12/8', '9/8')
    t0 = notes[0]['deb']
    gardees, places, coll = une_par_unite(notes, place)
    ev = []
    for i, (n, pos) in enumerate(zip(gardees, places)):
        lim = places[i + 1] - pos if i + 1 < len(places) else None
        d = max(1, round(n['duree'] / U))
        ev.append((pos, n['midi'], max(1, min(d, lim)) if lim is not None else d))
    total = -(-(ev[-1][0] + ev[-1][2]) // par_mes) * par_mes

    plat, cur, eid = [], 0, 0
    for pos, m, d in ev:
        if pos > cur:
            plat.append((None, pos - cur, -1)); cur = pos
        plat.append((m, d, eid)); eid += 1; cur = pos + d
    if cur < total:
        plat.append((None, total - cur, -1))

    pieces, pos = [], 0
    for m, v, i in plat:
        reste = v
        while reste > 0:
            prend = min(reste, par_mes - (pos % par_mes))
            for pp, k in morceaux(pos % par_mes, prend, m is not None, ternaire):
                pieces.append({'mes': pos // par_mes, 'm': m, 'k': k, 'pp': pp, 'id': i})
            pos += prend; reste -= prend

    # La dernière mesure se compte sur les MORCEAUX réellement produits, pas
    # sur une prévision : une note finale plus longue que son intervalle pousse
    # au-delà du total prévu, et l'index sortait du tableau.
    #
    # ET ELLE SE COMPLETE. Sans ce rembourrage la derniere mesure sort courte :
    # abc2midi previent (« Track 2 is 44 quarter notes long not 43 ») mais
    # ecrit quand meme, et les voix d'accompagnement debordent d'un temps sur
    # une mesure que personne ne regarde. Mesure sur comp-0001 le 2026-09-07.
    fin = pieces[-1]['pp'] + pieces[-1]['k']
    if fin % par_mes:
        manque = par_mes - (fin % par_mes)
        for pp, k in morceaux(fin % par_mes, manque, False, ternaire):
            pieces.append({'mes': pieces[-1]['mes'], 'm': None, 'k': k,
                           'pp': pp, 'id': -1})
    barres = [[] for _ in range(max(pc['mes'] for pc in pieces) + 1)]
    ortho = Orthographe(tonalite)
    for j, pc in enumerate(pieces):
        if j == 0 or pc['mes'] != pieces[j - 1]['mes']:
            ortho.nouvelle_mesure()
        # UNE LIAISON NE JOINT QUE DES MORCEAUX DU MÊME ÉVÉNEMENT. Sans cette
        # règle, deux attaques voisines sur la même hauteur fondent en une seule
        # note : 43 deviennent 40, sans une erreur affichée.
        lie = pc['id'] >= 0 and j + 1 < len(pieces) and pieces[j + 1]['id'] == pc['id']
        tok = ('z' if pc['m'] is None else ortho.jeton(pc['m']))
        tok += '' if pc['k'] == 1 else str(pc['k'])
        tok += '-' if lie else ''
        barres[pc['mes']].append((pc['pp'], tok))

    groupe = 3 if ternaire else (4 if grille['L'] == '1/16' else 2)
    mesures = []
    for b in barres:
        s = ''
        for k, (pp, tok) in enumerate(b):
            # Les ESPACES DE LA SOURCE décident de la ligature. Un espace par
            # temps : ses croches sont groupées par temps, sa préférence n° 1.
            if k > 0 and pp % groupe == 0:
                s += ' '
            s += tok
        mesures.append(s)

    med = sorted(n['midi'] for n in notes)[len(notes) // 2]
    cle = 'bass' if med < 60 else 'treble'

    L = ["% Partition écrite par jamai-grille.py — la grille a été MESURÉE avant",
         "% d'écrire, jamais devinée. Le tableau des grilles candidates est dans",
         "% la sortie de l'outil ; celle-ci a été retenue sur le nombre de valeurs",
         "% distinctes à erreur acceptable.",
         f"% grille retenue : {grille['nom']} · unité {U:.3f} s · erreur médiane"
         f" {grille['err_ms']:.0f} ms · {grille['valeurs']} valeurs distinctes",
         f"% levée : {lev} unités",
         f"% tonalité : {tonalite}",
         "X:1", f"T:{titre}"] + ([f"C:{auteur}"] if auteur else []) + [
         f"M:{grille['mesure']}", f"L:{grille['L']}",
         # PIÈGE 5 : abc2midi TRONQUE un tempo décimal sans avertir. 90.18 → 90.
         f"Q:{'3/8' if ternaire else '1/4'}={int(round(tempo_bpm))}",
         "%%measurenb 1", f"K:{armure(tonalite)}",
         f'V:1 name="Sa ligne" sname="Mél" clef={cle}',
         "%%MIDI gchordoff", "%%MIDI program 74",
         # FluidSynth réverbère par défaut et le publieur ne passe pas -R 0.
         "%%MIDI control 91 0", "%%MIDI control 93 0", "%"]
    for i, m in enumerate(mesures, 1):
        L.append(f"[V:1] {m}{' |]' if i == len(mesures) else ' |'}")
        # PIÈGE 1 : une LIGNE VIDE termine le morceau. MIDI valide, zéro note,
        # zéro avertissement. On sépare par un pour-cent, jamais par du vide.
        L.append("%")
    # Le compte qui doit tomber juste : la durée jouée divisée par la longueur
    # d'une mesure, plus la levée et la dernière mesure complétée.
    fin = max(n['deb'] + n['duree'] for n in notes)
    attendu = -(-round(place(fin)) // par_mes)
    return '\n'.join(L) + '\n', len(mesures), {'collisions': coll, 'ecrites': len(gardees),
                                               'attendues': attendu, 'duree': fin - t0}


# ────────────────────────────────────────────────────────────────────── rapport

def main():
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument('prise')
    ap.add_argument('--tonalite'); ap.add_argument('--grille')
    ap.add_argument('--levee', type=int); ap.add_argument('--abc')
    ap.add_argument('--titre', default='sans titre'); ap.add_argument('--json', action='store_true')
    ap.add_argument('--brut', action='store_true')
    ap.add_argument('--bpm', type=float)
    ap.add_argument('--temps'); ap.add_argument('--premiere-barre', type=float)
    ap.add_argument('--accords'); ap.add_argument('--json-out'); ap.add_argument('--auteur')
    a = ap.parse_args()

    if a.prise.lower().endswith(('.mid', '.midi')):
        notes = relever_midi(a.prise); source = 'MIDI, lu note pour note'
    else:
        sig, sr = charger(a.prise)
        notes = relever(sig, sr); source = 'audio, relevé par FFT fine 16384'
    if len(notes) < 4:
        sys.exit(f"  ✗ seulement {len(notes)} notes tenues — rien à mesurer ici")

    med_c, hors = justesse(notes)
    temps = accords = None
    try:
        if a.temps:
            with open(a.temps, encoding='utf-8') as fh:
                temps = Temps(json.load(fh)['beats'])
        if a.accords:
            with open(a.accords, encoding='utf-8') as fh:
                accords = json.load(fh)
    except (OSError, ValueError, KeyError) as e:
        sys.exit(f"  ✗ illisible : {e}")
    barre1 = a.premiere_barre
    if barre1 is None and accords and accords.get('first_bar_s') is not None:
        barre1 = float(accords['first_bar_s'])
    # Le pouls d'une ligne chantée se devine mal sur ses seules attaques : sur « Monde immonde »
    # (2026-11-27) les candidats tirés de la voix étaient 0,21 · 0,42 · 0,63 s, et aucun n'était
    # le temps de la guitare (0,464 s, 129 BPM, que jamai-measure.py mesure sur la prise).
    # --bpm l'impose : la grille se compare alors sur le vrai temps. --temps fait mieux : il
    # donne aussi la place de chaque temps.
    p = [temps.pouls()] if temps else [60.0 / a.bpm] if a.bpm else pouls(notes)
    if not p:
        sys.exit("  ✗ pouls introuvable : les attaques sont trop espacées")
    phr = phrases(notes)
    gammes, cnt = tonalites(notes)
    lignes, retenue, egales = comparer(phr, p, temps)
    retenue, egalite = departager(egales, accords)
    if a.grille:
        retenue = next((l for l in lignes if a.grille in l['nom']), retenue)
        egalite = ''
    p_ret = retenue['pouls']
    par_mes, U, div = retenue['par_mesure'], retenue['unite'], retenue['div']
    # un temps = par_mesure / nombre de temps de la mesure
    TEMPS = {'4/4': 4, '2/4': 2, '3/4': 3, '6/8': 2, '12/8': 4, '9/8': 3}
    forts = max(1, par_mes // TEMPS.get(retenue['mesure'], 4))

    # La place de chaque instant, en unités. La mesure 1 est ANCRÉE : sur la barre imposée
    # (ou celle de jamai-chords-audio.py), sinon sur la levée comptée en temps absolu.
    t0 = notes[0]['deb']
    ref = barre1 if barre1 is not None else t0
    u = (lambda t: temps.indice(t) * div) if temps else (lambda t: (t - ref) / U)
    premiere = round(u(t0))
    lev, tab_lev, lev_egales = levee([u(n['deb']) - u(t0) for n in notes], par_mes, forts)
    mesure_barre1 = None
    if barre1 is not None and a.levee is None:
        base = round(u(barre1))
        origine = base + ((premiere - base) // par_mes) * par_mes
        lev = premiere - origine
        mesure_barre1 = (base - origine) // par_mes + 1
    else:
        if a.levee is not None:
            lev = a.levee
        origine = premiere - lev
    place = lambda t: u(t) - origine

    def instant(x):
        """L'instant d'une position en unités (place 0 = la barre de la mesure 1)."""
        if not temps:
            return ref + (x + origine) * U
        k = (x + origine) / div
        b, i = temps.b, int(math.floor(k))
        i = min(max(i, 0), len(b) - 2)
        return b[i] + (k - i) * (b[i + 1] - b[i])

    ton = a.tonalite or gammes[0]['nom']
    relatif = ''
    if not a.tonalite:
        ton, relatif = relatif_a_trancher(gammes, accords)
    doc = {'notes': len(notes), 'justesse_cents': med_c, 'hors_35c': hors,
                          'pouls_candidats': p, 'pouls_retenu': p_ret, 'phrases': [len(x) for x in phr],
                          'gammes': gammes[:6], 'grilles': lignes, 'retenue': retenue,
                          'grilles_egales': [l['nom'] for l in egales] if len(egales) > 1 else [],
                          'egalite': egalite, 'levee': lev, 'levees': tab_lev,
                          'levees_egales': lev_egales if len(lev_egales) > 1 and mesure_barre1 is None else [],
                          'mesure_1_s': round(instant(0), 3), 'premiere_barre_s': barre1,
                          'mesure_de_la_premiere_barre': mesure_barre1, 'tonalite': ton,
                          'tonalite_a_trancher': relatif}
    if a.json_out:
        with open(a.json_out, 'w', encoding='utf-8') as fh:
            json.dump(doc, fh, ensure_ascii=False, indent=1)
    if a.json:
        print(json.dumps(doc, ensure_ascii=False, indent=1))
    else:
        print(f"# {a.prise} — {len(notes)} notes tenues ({source})")
        print(f"\n## justesse")
        print(f"  écart médian au tempérament égal : {med_c:.0f} cents"
              f"   ({hors}/{len(notes)} au-delà de 35)")
        if med_c > 25:
            print("  ⚠ au-delà de 25 cents les noms de notes sont des APPROXIMATIONS,")
            print("    pas une dictée. Dis-le à qui lit la partition.")
        print(f"\n## pouls\n  " + (f"les temps de {a.temps} : {len(temps.b)} temps, médiane {p[0]:.3f} s"
                                     f" ({60 / p[0]:.1f} BPM), chaque attaque placée sur eux" if temps else
              f"imposé : {p[0]:.3f} s ({a.bpm:.1f} BPM)" if a.bpm else
              f"intervalle d'attaque médian {p[0]:.3f} s ; candidats testés : "
              + " · ".join(f"{x:.3f}s ({60/x:.0f} BPM)" for x in p)))
        print(f"  {len(phr)} phrases : " + " · ".join(str(len(x)) for x in phr) + " notes")
        print(f"\n## tonalité — l'outil PROPOSE, il ne tranche pas")
        for g in gammes[:4]:
            print(f"  {g['nom']:22s} {g['couverture']:5.1f} %   tonique entendue {g['poids_tonique']} fois")
        print(f"  → retenue : {ton}"
              + ("  (imposée)" if a.tonalite else "  (proposée — ton oreille peut la contredire)"))
        if relatif:
            print(f"  ⚖ {relatif}")
        print(f"\n## les grilles, AVANT d'écrire")
        print(f"  {'grille':22s} {'unité':>7} {'err.méd':>8} {'sil.int':>8} {'valeurs':>8} {'sur 1 unité':>12}")
        for l in lignes:
            m = ' ←' if l is retenue else ''
            print(f"  {l['nom']:22s} {l['unite']:6.3f}s {l['err_ms']:7.0f}ms"
                  f" {l['silence']:7.1f}% {l['valeurs']:8d} {l['part_unite']:11.0f}%{m}")
        if egalite:
            print(f"  ⚖ {egalite}")
        print(f"\n## levée — « commencer sur le troisième ou quatrième temps ? »")
        for t in tab_lev:
            print(f"  levée {t['levee']} : {t['sur_temps']}/{t['sur']} attaques sur un temps fort"
                  + ("  ←" if t['levee'] == lev and mesure_barre1 is None else ""))
        if mesure_barre1 is not None:
            print(f"  → ancrée sur la première barre, {barre1:.2f} s : levée de {lev} unités,"
                  f" la mesure 1 à {instant(0):.2f} s, la barre imposée en m.{mesure_barre1}")
        elif len(lev_egales) > 1 and a.levee is None:
            print(f"  ⚖ égalité entre les levées {', '.join(map(str, lev_egales))} : ce compte distingue un temps"
                  f" d'un contretemps, pas le 1er temps. La mesure 1 n'est pas mesurée : donne la"
                  f" première barre de jamai_chords_audio (first_bar). Gardée faute de mieux : {lev},"
                  f" la mesure 1 à {instant(0):.2f} s")

    if a.abc:
        try:
            jouees, bouge, raison = (notes, 0, '') if a.brut else recaler(notes, gammes, ton)
            if bouge:
                alerte = '   ⚠ au-delà du quart : doute de la tonalité' if bouge > len(notes) // 4 else ''
                print('\n  recalage sur %s : %d/%d notes déplacées%s'
                      % (ton, bouge, len(notes), alerte))
            if raison:
                print(f"\n  {raison}")
            texte, n, bilan = ecrire_abc(jouees, retenue, place, lev, ton, a.titre, 60 / p_ret, a.auteur)
        except ValueError as e:
            sys.exit(f"\n  ✗ REFUS D'ÉCRIRE : {e}\n"
                     "    Une valeur non notable serait gravée à trois points sans\n"
                     "    qu'aucune erreur ne s'affiche. Change de grille.")
        open(a.abc, 'w').write(texte)
        if bilan['collisions']:
            print(f"\n  {bilan['collisions']}/{len(jouees)} attaques tombent dans l'unité d'une autre"
                  f" ({retenue['unite']:.3f} s) : la plus forte est gardée, {bilan['ecrites']} notes écrites")
        print(f"\n  → {a.abc} · {n} mesures pour {bilan['duree']:.1f} s jouées,"
              f" ≈ {bilan['attendues']} attendues")
        if abs(n - bilan['attendues']) > 1:
            print(f"  ⚠ {n} mesures écrites pour ≈ {bilan['attendues']} : la partition dérive, ne la livre pas")
        print("    Regarde l'image avant de livrer : " + (
            "jamai_render (l'ABC donne la partition en SVG, le MIDI et le MP3)." if os.environ.get("JAMAI_VIA_MCP")
            else "jamai-render " + a.abc + " (la partition en SVG, le MIDI et le MP3)."))


if __name__ == '__main__':
    main()
