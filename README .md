# Laser Keytar

An ESP32-based laser keytar controller. The ESP32 reads 8 laser "strings"
(BPW34 photodiodes), 8 push buttons, and a potentiometer, then streams a
simple ASCII protocol over USB serial. A Python bridge on the host computer
reads that protocol and converts it into real MIDI (notes, CC, program
change) using `python-rtmidi`.

The Arduino firmware **never** generates MIDI itself — all musical logic
(octave/key shifting, chords, instruments, sustain, volume, panic) lives in
the Python program.

---

## Wiring

### Laser strings (photodiode inputs, analog)

| String   | ESP32 Pin | MIDI Note | Note Name |
|----------|-----------|-----------|-----------|
| String 1 | GPIO32    | 60        | C4        |
| String 2 | GPIO33    | 62        | D4        |
| String 3 | GPIO34    | 64        | E4        |
| String 4 | GPIO35    | 65        | F4        |
| String 5 | GPIO36    | 67        | G4        |
| String 6 | GPIO39    | 69        | A4        |
| String 7 | GPIO25    | 71        | B4        |
| String 8 | GPIO26    | 72        | C5        |

Each BPW34 should be wired in a photoconductive bias network (photodiode +
resistor forming a voltage divider) so that the ADC pin reads **low** while
the laser beam is shining on the sensor and **high** when the beam is
blocked. This matches the hysteresis thresholds used in firmware.

> **Note:** GPIO34/35/36/39 are input-only pins with no internal pull
> resistors — that's fine here since the sensor's own bias resistor
> provides the reference. GPIO25/26 are ADC2 channels, which are safe to
> use because this firmware never enables Wi-Fi.

### Buttons (active LOW, internal pull-ups enabled in firmware)

| Function            | ESP32 Pin |
|---------------------|-----------|
| Octave Up           | GPIO13    |
| Octave Down         | GPIO14    |
| Instrument Change   | GPIO27    |
| Sustain             | GPIO18    |
| Major Chord         | GPIO19    |
| Minor Chord         | GPIO21    |
| Key Up              | GPIO22    |
| Key Down            | GPIO23    |

Wire each button between its GPIO pin and GND. No external resistors are
needed — `INPUT_PULLUP` is configured in firmware.

### Potentiometer

| Function  | ESP32 Pin |
|-----------|-----------|
| Volume    | GPIO4     |

Wire the potentiometer as a standard voltage divider: outer legs to 3.3V
and GND, wiper to GPIO4.

### Panic gesture

There is no dedicated panic button in the wiring. Instead, **hold Octave
Up and Octave Down together for about 0.8 seconds** to trigger `PANIC`,
which forces an immediate All Notes Off / All Sound Off / sustain-off on
the Python side.

---

## Libraries

### Arduino / ESP32

- No third-party libraries required — only the standard ESP32 Arduino core
  (`Arduino.h`, built-in `analogRead`/`digitalRead`).
- Board package: **ESP32 by Espressif Systems** installed via the Arduino
  IDE Boards Manager.

### Python

- [`pyserial`](https://pypi.org/project/pyserial/) — serial communication
- [`python-rtmidi`](https://pypi.org/project/python-rtmidi/) — MIDI output
- [`tkinter`](https://docs.python.org/3/library/tkinter.html) — the on-screen keytar window (included with most Python installs;
  on Linux you may need `sudo apt install python3-tk`)

---

## Installation

### 1. Arduino / ESP32 firmware

1. Install the Arduino IDE (2.x recommended).
2. In **File → Preferences**, add this Boards Manager URL:
   `https://raw.githubusercontent.com/espressif/arduino-esp32/gh-pages/package_esp32_index.json`
3. In **Tools → Board → Boards Manager**, search for "esp32" and install
   the Espressif package.
4. Select **Tools → Board → ESP32 Arduino → ESP32 Dev Module**.
5. Select the correct COM port under **Tools → Port**.
6. Open `LaserKeytar.ino` and click **Upload**.

### 2. Python

Requires Python 3.8+.

```bash
pip install pyserial python-rtmidi
```

Keep `keytar_app.py`, `laser_keytar.py`, `practice.py` and `recorder.py` in the same folder.

**MIDI output:** on macOS/Linux the program creates a virtual MIDI port named
"Laser Keytar" that you connect to any synth. On Windows it opens the first
available MIDI output (usually the built-in synth); if you use a loopback
driver such as loopMIDI, make sure the port you want is the first one listed.

---

## Running

| Command | What it does |
|---------|--------------|
| `python keytar_app.py` | Opens the keytar window; play on screen with the mouse or keyboard |
| `python keytar_app.py --hardware` | Same window, driven by the real keytar (serial port auto-detected) |
| `python keytar_app.py --port COM5` | Same, with the serial port given manually (e.g. `/dev/ttyUSB0` on Linux) |
| `python laser_keytar.py` | Original headless bridge: serial to MIDI, no window |

Run only one of these at a time, since they all use the same MIDI output (and the real keytar's serial port).

### On-screen controls

| Input | Action |
|-------|--------|
| `A S D F G H J K` | The 8 laser strings (C4 to C5) |
| Click / drag across the lasers | Play and strum |
| `W` / `Q` | Octave up / down |
| `E` / `R` | Key up / down |
| `Z` / `X` | Major / minor chord |
| `C` | Change instrument |
| `V` | Sustain |
| Volume slider | Volume |
| `Esc` | Stop all sound (panic) |

---

## Features

### Practice mode

Pick a song (Twinkle Twinkle or Ode to Joy), press **Start practice**, play it,
then press **Finish and score**. It reports:

- **Accuracy:** how many notes you played correctly, penalising missed, wrong
  and extra notes.
- **Timing:** how steady your beat is. Your tempo is estimated with a
  least-squares fit, so playing slower or faster than the song is not penalised.
- **Missed positions:** which notes of the song you missed.

Played notes are matched to the song with an edit-distance alignment
(dynamic programming), so skipping one note does not make every following
note count as wrong. Each attempt is appended to `sessions.jsonl` for later
analysis.

### Record and replay

Press **Record**, play, then **Stop recording**. Each recording is saved in the
`recordings/` folder as:

- a `.json` file (the commands with their times, plus the settings at the start), and
- a standard `.mid` file you can open in any music program.

**Replay last** plays the most recent recording back through the same pipeline.

---

## How it works

```
laser blocked -> ESP32 -> "ON 60" -> Python (LaserKeytar) -> MIDI -> synth
```

The on-screen keytar and the real ESP32 both send the same text commands to
`LaserKeytar.handle_command()`. That method passes every command to a list of
listeners (the screen, the recorder and practice mode) before handling it, so
every feature works the same whether you play on screen or on the hardware.

| File | Role |
|------|------|
| `LaserKeytar.ino` | ESP32 firmware: reads sensors, buttons and the pot, sends text commands |
| `laser_keytar.py` | Serial-to-MIDI engine: octave, key, chords, instruments, sustain, volume, panic |
| `keytar_app.py` | The window: on-screen keytar, practice controls, record and replay |
| `practice.py` | Songs, sequence alignment, scoring, session saving |
| `recorder.py` | Recording, replay, and MIDI file export |

---

## Known limitations

- In chord mode, overlapping chords can share a note (for example C major and
  E major both contain E). Releasing one string sends Note Off for that shared
  note even if the other string is still held.
- Practice scoring compares pitches only, so if you skip one of two identical
  repeated notes, the alignment cannot tell which one you skipped and the
  timing score can be slightly unfair.
