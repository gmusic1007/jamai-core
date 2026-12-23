"""Electro-house synthesis from the Assembly's A1X beat engine."""

import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, sosfilt

RATE = 44100
TAU = 2 * np.pi
STEMS = ('Kick', 'Bass', 'Hats-Clap', 'Pads', 'Pluck', 'Lead', 'FX')


def seconds(n):
    return np.arange(round(n * RATE), dtype=np.float64) / RATE


def pitch(midi):
    return 440 * 2 ** ((midi - 69) / 12)


def envelope(t, attack, release):
    return np.minimum(1, t / attack) * np.clip((len(t) / RATE - t) / release, 0, 1)


BASS_PATTERN = ((.5, .5, 0), (1.5, .25, 0), (2, .5, 0),
                (2.75, .25, 12), (3.5, .5, 0))
VERSE_PLUCK = ((.75, .25, 0), (2.5, .5, 2), (3.5, .25, 1))
HOOK_PLUCK = ((.5, .25, 0), (1.25, .25, 1), (1.75, .25, 2),
              (2.5, .25, 1), (3, .25, 3), (3.5, .25, 2))


class ElectroHouse:
    def __init__(self, bpm, harmony, sections, lead, seed):
        self.bpm = bpm
        self.beat = 60 / bpm
        self.harmony = harmony
        self.sections = sections
        self.lead = lead
        self.rng = np.random.default_rng(seed)
        self.bars = sum(len(chords) for _, chords in sections)
        self.length = int((self.bars * 4 * self.beat + 2) * RATE)
        self.stems = {name: np.zeros((self.length, 2), dtype=np.float32) for name in STEMS}

    def filtered_noise(self, t, lo, hi):
        band = butter(2, [lo, hi], btype='bandpass', fs=RATE, output='sos')
        return sosfilt(band, self.rng.standard_normal(t.size))

    def put(self, stem, beat, sound, volume, pan=0):
        start = round(beat * self.beat * RATE)
        count = min(len(sound), self.length - start)
        if count <= 0:
            return
        angle = (pan + 1) * np.pi / 4
        self.stems[stem][start:start + count, 0] += sound[:count] * (volume * np.cos(angle))
        self.stems[stem][start:start + count, 1] += sound[:count] * (volume * np.sin(angle))

    def pump(self, t, offset=0, depth=.60):
        phase = (t / self.beat + offset) % 1
        return 1 - depth * np.exp(-phase / .21)

    def kick(self):
        t = seconds(.36)
        phase = TAU * (47*t + 112*.019*(1 - np.exp(-t/.019)))
        body = np.tanh(1.45 * np.sin(phase)) * np.exp(-t/.096)
        tick = self.filtered_noise(t, 1500, 5750) * np.exp(-t/.008) * .10
        return (body + tick) * envelope(t, .0015, .040)

    def hat(self, open_hat):
        t = seconds(.26 if open_hat else .073)
        cymbal = self.filtered_noise(t, 5900, 14000)
        metal = sum(np.sin(TAU * hz * t) for hz in (7490, 9281, 10993)) * .085
        decay = .076 if open_hat else .019
        return (cymbal + metal) * np.exp(-t / decay) * envelope(t, .002, .010)

    def clap(self):
        t = seconds(.24)
        bursts = sum(np.exp(-((t - when) / .0035)**2) for when in (.005, .014, .024))
        tail = .47 * np.exp(-np.maximum(t - .031, 0)/.058) * (t > .031)
        return self.filtered_noise(t, 700, 6000) * (bursts + tail) * envelope(t, .001, .025)

    def bass(self, midi, duration, offset):
        t = seconds(duration * self.beat)
        f = pitch(midi)
        angle = TAU * f * t
        brightness = np.exp(-t/.12)
        tone = .83*np.sin(angle) + .22*np.sin(2*angle) + .15*brightness*np.sin(3*angle)
        tone += .09*brightness*np.sin(5*angle)
        return np.tanh(1.25*tone) * envelope(t, .006, .055) * self.pump(t, offset, .47)

    def pad(self, midi, detune):
        t = seconds(4 * self.beat)
        f = pitch(midi + detune)
        angle = TAU * f * t
        slow = .80 + .20*np.sin(TAU * .38 * t + midi)
        tone = np.sin(angle) + .27*np.sin(2*angle) + .10*slow*np.sin(3*angle)
        tone += .11*np.sin(TAU * pitch(midi - detune) * t)
        return tone * envelope(t, .24, .37) * self.pump(t, depth=.59)

    def synth(self, midi, duration, lead=False):
        t = seconds(duration * self.beat)
        f = pitch(midi)
        angle = TAU * f * t + (0.12 * np.sin(TAU * 5 * t) if lead else 0)
        tone = .68*np.sin(angle) + .15*np.sin(2*angle) + .11*np.sin(3*angle)
        tone += .16*np.sin(TAU * f * 1.003 * t)
        return tone * envelope(t, .013 if lead else .004, .10) * np.exp(-t / (.68 if lead else .16))

    def sweep(self, beat, duration, volume, rising):
        t = seconds(duration * self.beat)
        phase = t / (duration * self.beat)
        if rising:
            shape = phase ** 1.7
            tone = .22 * np.sin(TAU * (59 * t + 19 * t**3))
        else:
            shape = np.exp(-5.2 * phase)
            tone = .31 * np.sin(TAU * (36*t + 39*.22*(1-np.exp(-t/.22))))
        wave = self.filtered_noise(t, 740 if rising else 250, 7500) * .52 + tone
        self.put('FX', beat, wave * shape * envelope(t, .045, .1), volume, -.26)

    def arrange_bar(self, section, bar, local_bar, chord, section_length):
        start = bar * 4
        root, voices, arpeggio = self.harmony[chord]
        intro = section == 'intro'
        bridge = section == 'break'
        lift = section == 'build'
        hook = section in ('chorus', 'outro')
        full_drums = hook or lift
        kick_beats = range(4) if not (intro and local_bar < 2 or bridge and local_bar < 4) else ()
        if local_bar == section_length - 1 and (lift or bridge or section == 'outro'):
            kick_beats = range(3)
        for beat in kick_beats:
            self.put('Kick', start + beat, self.kick(), .66)
        if not (intro and local_bar < 2 or bridge and local_bar < 4):
            for beat in (1, 3):
                self.put('Hats-Clap', start + beat, self.clap(), .175 if full_drums else .135, -.08)
            for beat in range(4):
                self.put('Hats-Clap', start + beat + .5, self.hat(full_drums), .105 if full_drums else .073, .24)
                if full_drums:
                    self.put('Hats-Clap', start + beat + .75, self.hat(False), .038, -.29)
        level = .075 if bridge else (.056 if hook else .047)
        for index, note in enumerate(voices):
            pan = (index - (len(voices) - 1)/2) * .37
            self.put('Pads', start, self.pad(note, .035 + index*.006), level, pan)

        if kick_beats and not (intro and local_bar < 4):
            bass_notes = [(at, length, root + interval) for at, length, interval in BASS_PATTERN
                          if at < 3 or len(kick_beats) == 4]
            if local_bar % 4 == 3 and len(kick_beats) == 4:
                bass_notes[-1] = (3.5, .5, root + 7)
            for at, length, note in bass_notes:
                self.put('Bass', start + at, self.bass(note, length, at), .32 if hook else .26)

        if not (intro and local_bar == 0):
            pattern = HOOK_PLUCK if full_drums else VERSE_PLUCK
            pluck_notes = [(at, length, arpeggio[voice]) for at, length, voice in pattern]
            for at, length, note in pluck_notes:
                wave = self.synth(note, length + .22)
                self.put('Pluck', start + at, wave, .13 if full_drums else .105, -.35)
                self.put('Pluck', start + at + .75, wave, .032, .58)

        lead_notes = ()
        if self.lead and hook and (local_bar % 8 < 4 or section == 'outro'):
            lead_notes = self.lead[local_bar % 4]
        if self.lead and intro and local_bar == 7:
            lead_notes = self.lead[0][:3]
        for at, length, note in lead_notes:
            wave = self.synth(note, length + .20, lead=True)
            self.put('Lead', start + at, wave, .15, .18)
            self.put('Lead', start + at + .75, wave, .036, -.53)

        if local_bar == 0 and section != 'intro':
            self.sweep(start, 4, .23, False)
        if local_bar == section_length - 1:
            self.sweep(start, 4, .26, True)
        if lift and local_bar >= 6:
            step = .25 if local_bar == 7 else .5
            for at in np.arange(2, 4, step):
                self.put('Hats-Clap', start + at, self.clap(), .06 + .02 * (at - 2), -.14)

    def render(self, out):
        bar = 0
        for section, chords in self.sections:
            for local, chord in enumerate(chords):
                self.arrange_bar(section, bar, local, chord, len(chords))
                bar += 1

        mix = np.zeros((self.length, 2), dtype=np.float32)
        for stem in self.stems.values():
            mix += stem
        peak = float(np.max(np.abs(mix)))
        gain = .88 / peak
        gain_out = max(float(np.max(np.abs(stem))) for stem in self.stems.values()) * gain
        if gain_out > 1:
            raise ValueError(f'Gain would clip a stem: {gain_out}')
        stem_dir = out / 'stems'
        stem_dir.mkdir()
        for name, stem in self.stems.items():
            wavfile.write(stem_dir / f'{name}.wav', RATE, np.rint(stem * gain * 32767).astype(np.int16))
        wavfile.write(out / 'beat.wav', RATE, np.rint(mix * gain * 32767).astype(np.int16))
        return f'{self.bars} bars at {self.bpm:g} BPM | {self.length / RATE:.3f} seconds'
