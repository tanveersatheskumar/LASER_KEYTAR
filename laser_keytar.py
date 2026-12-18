#!/usr/bin/env python3
"""
laser_keytar.py
================

Serial-to-MIDI bridge for the ESP32 Laser Keytar.

Reads the ASCII serial protocol emitted by LaserKeytar.ino and converts it
into real MIDI messages using python-rtmidi. The Arduino side never touches
MIDI directly - all note/CC/program-change logic lives here.

Requirements:
    pip install pyserial python-rtmidi

Usage:
    python laser_keytar.py [--port PORT] [--baud 115200] [--midi-name NAME]
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Dict, List, Optional, Tuple

import serial
from serial.tools import list_ports

import rtmidi

# ============================================================================
# MIDI CONSTANTS
# ============================================================================

NOTE_OFF = 0x80
NOTE_ON = 0x90
CONTROL_CHANGE = 0xB0
PROGRAM_CHANGE = 0xC0

CC_VOLUME = 7
CC_SUSTAIN = 64
CC_ALL_SOUND_OFF = 120
CC_ALL_NOTES_OFF = 123

MIDI_CHANNEL = 0          # single-channel keytar (channel 1 in 1-indexed terms)
DEFAULT_VELOCITY = 100    # laser strings have no velocity sensing

# Semitone limits, chosen defensively so shifted notes always stay within
# the valid 0-127 MIDI note range even at the extremes.
OCTAVE_SHIFT_MIN = -4
OCTAVE_SHIFT_MAX = 4
KEY_SHIFT_MIN = -12
KEY_SHIFT_MAX = 12


# ============================================================================
# CHORD MODES
# ============================================================================

class ChordMode(Enum):
    """Chord playback mode applied to every laser-string trigger."""
    NONE = auto()
    MAJOR = auto()
    MINOR = auto()


CHORD_INTERVALS: Dict[ChordMode, Tuple[int, ...]] = {
    ChordMode.NONE: (0,),
    ChordMode.MAJOR: (0, 4, 7),
    ChordMode.MINOR: (0, 3, 7),
}


# ============================================================================
# INSTRUMENTS (General MIDI program numbers, 0-indexed)
# ============================================================================

@dataclass(frozen=True)
class Instrument:
    """A single selectable General MIDI instrument."""
    name: str
    program: int


DEFAULT_INSTRUMENTS: Tuple[Instrument, ...] = (
    Instrument("Grand Piano", 0),
    Instrument("Bright Piano", 1),
    Instrument("Electric Piano", 4),
    Instrument("Organ", 16),
    Instrument("Nylon Guitar", 24),
    Instrument("Steel Guitar", 25),
    Instrument("Bass", 32),
    Instrument("Violin", 40),
    Instrument("Strings", 48),
    Instrument("Choir", 52),
    Instrument("Trumpet", 56),
    Instrument("Sax", 65),
    Instrument("Flute", 73),
    Instrument("Synth Lead", 80),
    Instrument("Synth Pad", 88),
)


# ============================================================================
# STATE
# ============================================================================

@dataclass
class KeytarState:
    """All mutable performance state for the keytar."""
    octave_shift: int = 0
    key_shift: int = 0
    sustain: bool = False
    volume: int = 100
    chord_mode: ChordMode = ChordMode.NONE
    instrument_index: int = 0


# ============================================================================
# MIDI OUTPUT WRAPPER
# ============================================================================

class MidiOutput:
    """Thin, clean wrapper around python-rtmidi for sending raw MIDI messages."""

    def __init__(self, port_name: str = "Laser Keytar") -> None:
        self.midi_out = rtmidi.MidiOut()
        self._open_output(port_name)

    def _open_output(self, port_name: str) -> None:
        """
        Try to create a virtual MIDI port (works on macOS/Linux). On
        Windows, python-rtmidi cannot create virtual ports, so fall back to
        opening the first available physical/loopback port instead.
        """
        try:
            self.midi_out.open_virtual_port(port_name)
            print(f"[MIDI] Virtual port '{port_name}' created.")
            return
        except (NotImplementedError, RuntimeError):
            pass

        ports = self.midi_out.get_ports()
        if not ports:
            raise RuntimeError(
                "No MIDI output ports are available and this platform does "
                "not support virtual MIDI ports. On Windows, install a "
                "loopback driver such as loopMIDI, create a port named "
                f"'{port_name}', and re-run this program."
            )

        print("[MIDI] Available output ports:")
        for idx, name in enumerate(ports):
            print(f"  [{idx}] {name}")

        self.midi_out.open_port(0)
        print(f"[MIDI] Opened port '{ports[0]}'.")

    def send_note_on(self, channel: int, note: int, velocity: int) -> None:
        self.midi_out.send_message(
            [NOTE_ON | (channel & 0x0F), note & 0x7F, velocity & 0x7F]
        )

    def send_note_off(self, channel: int, note: int, velocity: int = 0) -> None:
        self.midi_out.send_message(
            [NOTE_OFF | (channel & 0x0F), note & 0x7F, velocity & 0x7F]
        )

    def send_control_change(self, channel: int, controller: int, value: int) -> None:
        self.midi_out.send_message(
            [CONTROL_CHANGE | (channel & 0x0F), controller & 0x7F, value & 0x7F]
        )

    def send_program_change(self, channel: int, program: int) -> None:
        self.midi_out.send_message(
            [PROGRAM_CHANGE | (channel & 0x0F), program & 0x7F]
        )

    def close(self) -> None:
        try:
            self.midi_out.close_port()
        except Exception:
            pass


# ============================================================================
# LASER KEYTAR CONTROLLER
# ============================================================================

class LaserKeytar:
    """
    Owns all keytar performance state and translates ESP32 serial commands
    into MIDI output. Active notes are tracked per physical string so that
    releasing a string always turns off exactly the notes that were turned
    on for it, even if octave/key/chord settings change while it is held.
    """

    def __init__(
        self,
        midi: MidiOutput,
        instruments: Tuple[Instrument, ...] = DEFAULT_INSTRUMENTS,
    ) -> None:
        self.midi = midi
        self.instruments = instruments
        self.state = KeytarState()
        self.active_notes: Dict[int, List[int]] = {}  # base_note -> sounding MIDI notes
        self.listeners = []  # functions called with every raw command line (recorder, practice)

        self._send_program_change()  # announce the default instrument

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def handle_command(self, line: str) -> None:
        """Parse and dispatch a single line received from the ESP32."""
        parts = line.split()
        if not parts:
            return

        for listener in self.listeners:
            listener(line)

        cmd = parts[0]

        if cmd == "READY":
            print("[ESP32] Ready.")
        elif cmd == "ON" and len(parts) == 2:
            self._safe_int(parts[1], self._note_on)
        elif cmd == "OFF" and len(parts) == 2:
            self._safe_int(parts[1], self._note_off)
        elif cmd == "OCT_UP":
            self._shift_octave(1)
        elif cmd == "OCT_DOWN":
            self._shift_octave(-1)
        elif cmd == "KEY_UP":
            self._shift_key(1)
        elif cmd == "KEY_DOWN":
            self._shift_key(-1)
        elif cmd == "MAJOR":
            self._set_chord_mode(ChordMode.MAJOR)
        elif cmd == "MINOR":
            self._set_chord_mode(ChordMode.MINOR)
        elif cmd == "INST":
            self._next_instrument()
        elif cmd == "SUSTAIN":
            self._toggle_sustain()
        elif cmd == "VOL" and len(parts) == 2:
            self._safe_int(parts[1], self._set_volume)
        elif cmd == "PANIC":
            self.panic()
        else:
            print(f"[WARN] Unrecognized or malformed command: {line!r}")

    def panic(self) -> None:
        """Public panic handler: stop every sounding note, clear sustain."""
        print("[STATE] PANIC - sending All Notes Off.")

        for base_note in list(self.active_notes.keys()):
            self._release_notes(base_note)

        self.midi.send_control_change(MIDI_CHANNEL, CC_SUSTAIN, 0)
        self.midi.send_control_change(MIDI_CHANNEL, CC_ALL_NOTES_OFF, 0)
        self.midi.send_control_change(MIDI_CHANNEL, CC_ALL_SOUND_OFF, 0)

        self.state.sustain = False

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _safe_int(text: str, handler) -> None:
        """Parse an integer argument defensively and forward it to handler."""
        try:
            value = int(text)
        except ValueError:
            print(f"[WARN] Expected an integer argument, got {text!r}")
            return
        handler(value)

    @staticmethod
    def _clamp_midi(note: int) -> int:
        return max(0, min(127, note))

    def _compute_notes(self, base_note: int) -> List[int]:
        """Compute the MIDI note(s) to sound for a given base note, applying
        current octave shift, key shift, and chord mode."""
        transposed = base_note + (self.state.octave_shift * 12) + self.state.key_shift
        intervals = CHORD_INTERVALS[self.state.chord_mode]
        return [self._clamp_midi(transposed + interval) for interval in intervals]

    def _note_on(self, base_note: int) -> None:
        if base_note in self.active_notes:
            # Stray ON without a matching OFF - release the stale notes
            # first so we never leave duplicate/stuck notes sounding.
            self._release_notes(base_note)

        midi_notes = self._compute_notes(base_note)
        for note in midi_notes:
            self.midi.send_note_on(MIDI_CHANNEL, note, DEFAULT_VELOCITY)
        self.active_notes[base_note] = midi_notes

    def _note_off(self, base_note: int) -> None:
        self._release_notes(base_note)

    def _release_notes(self, base_note: int) -> None:
        notes = self.active_notes.pop(base_note, None)
        if not notes:
            return
        for note in notes:
            self.midi.send_note_off(MIDI_CHANNEL, note)

    def _shift_octave(self, direction: int) -> None:
        new_value = self.state.octave_shift + direction
        if OCTAVE_SHIFT_MIN <= new_value <= OCTAVE_SHIFT_MAX:
            self.state.octave_shift = new_value
            print(f"[STATE] Octave shift: {self.state.octave_shift:+d}")
        else:
            print(f"[STATE] Octave shift limit reached ({self.state.octave_shift:+d}).")

    def _shift_key(self, direction: int) -> None:
        new_value = self.state.key_shift + direction
        if KEY_SHIFT_MIN <= new_value <= KEY_SHIFT_MAX:
            self.state.key_shift = new_value
            print(f"[STATE] Key shift: {self.state.key_shift:+d} semitone(s)")
        else:
            print(f"[STATE] Key shift limit reached ({self.state.key_shift:+d}).")

    def _set_chord_mode(self, mode: ChordMode) -> None:
        # Pressing the currently active chord button toggles chords off.
        if self.state.chord_mode == mode:
            self.state.chord_mode = ChordMode.NONE
            print("[STATE] Chord mode: off")
        else:
            self.state.chord_mode = mode
            print(f"[STATE] Chord mode: {mode.name.lower()}")

    def _next_instrument(self) -> None:
        self.state.instrument_index = (self.state.instrument_index + 1) % len(self.instruments)
        self._send_program_change()

    def _send_program_change(self) -> None:
        instrument = self.instruments[self.state.instrument_index]
        self.midi.send_program_change(MIDI_CHANNEL, instrument.program)
        print(f"[STATE] Instrument: {instrument.name} (Program {instrument.program})")

    def _toggle_sustain(self) -> None:
        self.state.sustain = not self.state.sustain
        value = 127 if self.state.sustain else 0
        self.midi.send_control_change(MIDI_CHANNEL, CC_SUSTAIN, value)
        print(f"[STATE] Sustain: {'on' if self.state.sustain else 'off'}")

    def _set_volume(self, value: int) -> None:
        value = max(0, min(127, value))
        self.state.volume = value
        self.midi.send_control_change(MIDI_CHANNEL, CC_VOLUME, value)
        print(f"[STATE] Volume: {value}")


# ============================================================================
# SERIAL PORT AUTO-DETECTION
# ============================================================================

def autodetect_serial_port() -> Optional[str]:
    """Attempt to find an ESP32-like USB-serial adapter automatically."""
    keywords = ("cp210", "ch340", "silicon labs", "usb-serial", "esp32", "usb2.0-serial")
    for port in list_ports.comports():
        description = (port.description or "").lower()
        manufacturer = (port.manufacturer or "").lower()
        if any(keyword in description or keyword in manufacturer for keyword in keywords):
            return port.device
    return None


# ============================================================================
# MAIN
# ============================================================================

def main() -> None:
    parser = argparse.ArgumentParser(description="Laser Keytar serial-to-MIDI bridge")
    parser.add_argument(
        "--port", type=str, default=None,
        help="Serial port connected to the ESP32 (auto-detected if omitted)",
    )
    parser.add_argument(
        "--baud", type=int, default=115200,
        help="Serial baud rate (must match the ESP32 firmware, default 115200)",
    )
    parser.add_argument(
        "--midi-name", type=str, default="Laser Keytar",
        help="Name of the virtual MIDI output port to create",
    )
    args = parser.parse_args()

    port = args.port or autodetect_serial_port()
    if port is None:
        print("[ERROR] No ESP32 serial port found automatically.")
        print("        Specify one manually, e.g. --port COM5 or --port /dev/ttyUSB0")
        sys.exit(1)

    print(f"[SERIAL] Connecting to {port} at {args.baud} baud...")
    try:
        ser = serial.Serial(port, args.baud, timeout=1)
    except serial.SerialException as exc:
        print(f"[ERROR] Could not open serial port {port}: {exc}")
        sys.exit(1)

    # Opening the port toggles DTR, which resets the ESP32. Give it a
    # moment to boot and flush any garbage bytes from the reset.
    time.sleep(2.0)
    ser.reset_input_buffer()

    midi = MidiOutput(args.midi_name)
    keytar = LaserKeytar(midi)

    print("[READY] Laser Keytar bridge running. Press Ctrl+C to exit.")

    try:
        while True:
            try:
                raw_line = ser.readline()
            except serial.SerialException as exc:
                print(f"[ERROR] Serial connection lost: {exc}")
                break

            if not raw_line:
                continue

            line = raw_line.decode("utf-8", errors="ignore").strip()
            if not line:
                continue

            keytar.handle_command(line)

    except KeyboardInterrupt:
        print("\n[EXIT] Interrupted by user.")

    finally:
        print("[EXIT] Sending panic to clear any stuck notes...")
        keytar.panic()
        ser.close()
        midi.close()
        print("[EXIT] Clean shutdown complete.")


if __name__ == "__main__":
    main()
