"""Record, replay and export performances.

A recording is the list of command lines the keytar received ("ON 60",
"OCT_UP", ...) with the time of each, plus the settings at the start. Replaying
feeds the same lines back in, so octave, chords and instrument behave as before.
"""
import contextlib
import io
import json
import time

from laser_keytar import (CC_SUSTAIN, CC_VOLUME, MIDI_CHANNEL, ChordMode,
                          KeytarState, LaserKeytar)


def snapshot_state(keytar):
    s = keytar.state
    return {"octave_shift": s.octave_shift, "key_shift": s.key_shift,
            "sustain": s.sustain, "volume": s.volume,
            "chord_mode": s.chord_mode.name, "instrument_index": s.instrument_index}


def restore_state(keytar, snap):
    """Put the keytar back into the settings it had when recording began."""
    keytar.state = KeytarState(**{**snap, "chord_mode": ChordMode[snap["chord_mode"]]})
    with contextlib.redirect_stdout(io.StringIO()):
        keytar._send_program_change()
    keytar.midi.send_control_change(MIDI_CHANNEL, CC_SUSTAIN, 127 if snap["sustain"] else 0)
    keytar.midi.send_control_change(MIDI_CHANNEL, CC_VOLUME, snap["volume"])


class Recorder:
    def __init__(self, keytar):
        self.keytar, self.recording = keytar, False
        self.events, self.snapshot, self.start = [], None, 0.0

    def start_recording(self):
        self.snapshot, self.events = snapshot_state(self.keytar), []
        self.start, self.recording = time.monotonic(), True

    def on_command(self, line):  # registered in keytar.listeners
        line = line.strip()
        if self.recording and line and line != "READY":
            self.events.append((round(time.monotonic() - self.start, 4), line))

    def stop_recording(self):
        self.recording = False
        return {"state": self.snapshot, "events": self.events}


def save_recording(recording, path):
    with open(path, "w") as f:
        json.dump(recording, f)


def load_recording(path):
    with open(path) as f:
        return json.load(f)


class _CaptureMidi:
    """Stands in for MidiOutput and remembers each message with its time."""
    def __init__(self):
        self.now, self.messages = 0.0, []

    def _add(self, *message):
        self.messages.append((self.now, bytes(message)))

    def send_note_on(self, channel, note, velocity): self._add(0x90 | channel, note, velocity)
    def send_note_off(self, channel, note, velocity=0): self._add(0x80 | channel, note, velocity)
    def send_control_change(self, channel, controller, value): self._add(0xB0 | channel, controller, value)
    def send_program_change(self, channel, program): self._add(0xC0 | channel, program)
    def close(self): pass


def _vlq(value):
    """MIDI's variable-length number: 7 bits per byte, top bit set on all but the last."""
    out = [value & 0x7F]
    value >>= 7
    while value:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    return bytes(reversed(out))


def export_midi(recording, path, ticks_per_beat=480):
    """Write a standard MIDI file (format 0, 120 bpm) by replaying into a capture."""
    capture = _CaptureMidi()
    with contextlib.redirect_stdout(io.StringIO()):
        keytar = LaserKeytar(capture)
        restore_state(keytar, recording["state"])
        for t, line in recording["events"]:
            capture.now = t
            keytar.handle_command(line)
        if recording["events"]:
            capture.now = recording["events"][-1][0] + 0.05
        keytar.panic()  # release anything still held at the end

    ticks_per_second = ticks_per_beat * 2  # 120 bpm = 2 beats per second
    track = b"\x00\xff\x51\x03\x07\xa1\x20"  # tempo: 500000 microseconds per beat
    last = 0
    for t, message in sorted(capture.messages, key=lambda m: m[0]):
        tick = round(t * ticks_per_second)
        track += _vlq(tick - last) + message
        last = tick
    track += b"\x00\xff\x2f\x00"  # end of track
    header = b"MThd" + (6).to_bytes(4, "big") + (0).to_bytes(2, "big") \
        + (1).to_bytes(2, "big") + ticks_per_beat.to_bytes(2, "big")
    with open(path, "wb") as f:
        f.write(header + b"MTrk" + len(track).to_bytes(4, "big") + track)
