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

---

## Installation

### 1. Arduino / ESP32 firmware

1. Install the Arduino IDE (2.x recommended).
2. In **File → Preferences**, add this Boards Manager URL:
   `[raw.githubusercontent.com](https://raw.githubusercontent.com/espressif/arduino-esp32/gh-pages/package_esp32_index.json)`
3. In **Tools → Board → Boards Manager**, search for "esp32" and install
   the Espressif package.
4. Select **Tools → Board → ESP32 Arduino → ESP32 Dev Module**.
5. Select the correct COM port under **Tools → Port**.
6. Open `LaserKeytar.ino` and click **Upload**.

### 2. Python bridge

Requires Python 3.8+.

```bash
pip install pyserial python-rtmidi
