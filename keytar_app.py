#!/usr/bin/env python3
"""Laser keytar window with practice mode, recording and replay.

  python keytar_app.py                 play on screen (no hardware)
  python keytar_app.py --hardware      use the real keytar (auto-detect port)
  python keytar_app.py --port COM5     use the real keytar on a given port

Both sources feed LaserKeytar.handle_command(), so everything here works for either.
"""
import argparse
import os
import queue
import sys
import threading
import time
import tkinter as tk

from laser_keytar import LaserKeytar, MidiOutput, autodetect_serial_port
from practice import SONGS, score, save_session
from recorder import (Recorder, export_midi, restore_state, save_recording)

NOTES = [60, 62, 64, 65, 67, 69, 71, 72]
NAMES = ["C", "D", "E", "F", "G", "A", "B", "C"]
KEYS = "asdfghjk"
BUTTONS = [  # label, command, computer key
    ("Oct +", "OCT_UP", "w"), ("Oct -", "OCT_DOWN", "q"),
    ("Key +", "KEY_UP", "e"), ("Key -", "KEY_DOWN", "r"),
    ("Major", "MAJOR", "z"), ("Minor", "MINOR", "x"),
    ("Inst", "INST", "c"), ("Sustain", "SUSTAIN", "v"),
]
WOOD, DARK, BG, RED, DIM = "#b98d5a", "#1d1a18", "#d9772f", "#ff2b2b", "#7a2020"


class VirtualKeytar:
    def __init__(self, root, keytar, serial_port=None):
        self.root, self.keytar = root, keytar
        self.lines, self.pending, self.mouse_note, self.held = {}, {}, None, set()
        self.events = None          # list of (note, time) while practising, else None
        self.replaying, self.last_recording = False, None
        self.recorder = Recorder(keytar)
        keytar.listeners += [self.on_command, self.recorder.on_command]

        c = self.c = tk.Canvas(root, width=860, height=360, bg=BG, highlightthickness=0)
        c.pack()
        c.create_rectangle(30, 90, 420, 260, fill=DARK, outline=WOOD, width=14)
        c.create_rectangle(420, 70, 490, 300, fill=DARK, outline=WOOD, width=8)
        c.create_rectangle(490, 145, 830, 215, fill=WOOD, outline=DARK, width=2)
        for i, note in enumerate(NOTES):
            x = 60 + i * 47
            self.lines[note] = c.create_line(x, 98, x, 252, fill=RED, width=4)
            c.create_text(x, 285, text=f"{NAMES[i]}  ({KEYS[i].upper()})", fill=DARK)
        for i, (label, cmd, key) in enumerate(BUTTONS):
            x, y, tag = 525 + (i // 2) * 88, 162 + (i % 2) * 36, f"btn{i}"
            c.create_oval(x - 30, y - 14, x + 30, y + 14, fill=DARK, outline="", tags=tag)
            c.create_text(x, y, text=f"{label} {key.upper()}", fill="white",
                          font=("Helvetica", 9), tags=tag)
            c.tag_bind(tag, "<Button-1>", lambda e, m=cmd: self.send(m))
            root.bind(f"<KeyPress-{key}>", lambda e, m=cmd: self.send(m))
        self.status = c.create_text(430, 35, fill=DARK, font=("Helvetica", 13, "bold"))

        tk.Scale(root, from_=0, to=127, orient="horizontal", label="Volume", length=300,
                 variable=tk.IntVar(value=100),
                 command=lambda v: self.send(f"VOL {int(float(v))}")).pack(pady=4)
        tk.Button(root, text="Stop all sound (Esc)",
                  command=lambda: self.send("PANIC")).pack(pady=(0, 8))
        root.bind("<Escape>", lambda e: self.send("PANIC"))
        for note, key in zip(NOTES, KEYS):
            root.bind(f"<KeyPress-{key}>", lambda e, n=note: self.press(n))
            root.bind(f"<KeyRelease-{key}>", lambda e, n=note: self.release_later(n))
        c.bind("<Button-1>", self.mouse, add="+")
        c.bind("<B1-Motion>", self.mouse)
        c.bind("<ButtonRelease-1>", self.mouse_up)

        row = tk.Frame(root)
        row.pack(pady=(0, 6))
        self.song = tk.StringVar(value=next(iter(SONGS)))
        tk.OptionMenu(row, self.song, *SONGS, command=lambda _: self.stop_practice()).pack(side="left")
        self.practice_button = tk.Button(row, text="Start practice", command=self.toggle_practice)
        self.practice_button.pack(side="left", padx=8)
        self.record_button = tk.Button(row, text="Record", command=self.toggle_record)
        self.record_button.pack(side="left", padx=8)
        self.replay_button = tk.Button(row, text="Replay last", command=self.replay)
        self.replay_button.pack(side="left", padx=8)
        self.info = tk.Label(root, font=("Helvetica", 12), wraplength=820)
        self.info.pack(pady=(0, 4))
        self.message = tk.Label(root, font=("Helvetica", 11), fg="#555555", wraplength=820)
        self.message.pack(pady=(0, 10))
        self.stop_practice()
        self.refresh()

        self.alive, self.queue = True, queue.Queue()
        if serial_port is not None:  # real keytar: read lines in a thread
            threading.Thread(target=self.read_serial, args=(serial_port,), daemon=True).start()
            self.poll()
        root.protocol("WM_DELETE_WINDOW", self.close)

    # ---- command flow ----------------------------------------------------
    def send(self, command):
        self.keytar.handle_command(command)
        self.refresh()

    def on_command(self, line):
        """Called for every command, whether it came from the screen or the ESP32."""
        parts = line.split()
        if len(parts) == 2 and parts[0] in ("ON", "OFF") and parts[1].isdigit():
            note, is_on = int(parts[1]), parts[0] == "ON"
            if note in self.lines:
                self.c.itemconfig(self.lines[note], fill=DIM if is_on else RED,
                                  dash=(4, 8) if is_on else ())
            if is_on and self.events is not None and not self.replaying:
                self.events.append((note, time.monotonic()))

    def read_serial(self, ser):
        while self.alive:
            try:
                raw = ser.readline()
            except Exception:
                self.queue.put("PANIC")
                break
            line = raw.decode("utf-8", errors="ignore").strip()
            if line:
                self.queue.put(line)

    def poll(self):
        while not self.queue.empty():
            self.send(self.queue.get())
        if self.alive:
            self.root.after(5, self.poll)

    def close(self):
        self.alive = False
        self.root.destroy()

    # ---- on-screen playing -------------------------------------------------
    def press(self, note):
        if note in self.pending:  # key auto-repeat, not a real release
            self.root.after_cancel(self.pending.pop(note))
        if note not in self.held:
            self.held.add(note)
            self.send(f"ON {note}")

    def release(self, note):
        self.pending.pop(note, None)
        if note in self.held:
            self.held.remove(note)
            self.send(f"OFF {note}")

    def release_later(self, note):
        self.pending[note] = self.root.after(30, self.release, note)

    def mouse(self, event):
        hit = None
        if 90 <= event.y <= 260:
            for i, note in enumerate(NOTES):
                if abs(event.x - (60 + i * 47)) <= 12:
                    hit = note
        if hit != self.mouse_note:
            self.mouse_up()
            self.mouse_note = hit
            if hit is not None:
                self.press(hit)

    def mouse_up(self, event=None):
        if self.mouse_note is not None:
            self.release(self.mouse_note)
            self.mouse_note = None

    # ---- practice ----------------------------------------------------------
    def song_text(self):
        return "  ".join(NAMES[NOTES.index(n)] + (" -" if beats >= 1.5 else "")
                         for n, beats in SONGS[self.song.get()])

    def stop_practice(self):
        self.events = None
        self.practice_button.config(text="Start practice")
        self.info.config(text=self.song_text())

    def toggle_practice(self):
        if self.events is None:
            if self.replaying or self.recorder.recording:
                return
            self.events = []
            self.practice_button.config(text="Finish and score")
            self.info.config(text=self.song_text() + "\nPlay it now. Hold the beat; - means a longer note.")
            return
        name, events = self.song.get(), self.events
        self.stop_practice()
        if not events:
            return
        result = score(SONGS[name], events)
        save_session(name, result)
        timing = "not enough notes" if result["timing"] is None else f"{result['timing']}%"
        self.info.config(text=(
            f"Accuracy: {result['accuracy']}%   Timing: {timing}   "
            f"Extra notes: {result['extra_notes']}\n"
            f"Missed note positions: {result['missed_positions'] or 'none'}"))

    # ---- record and replay -------------------------------------------------
    def toggle_record(self):
        if not self.recorder.recording:
            if self.replaying or self.events is not None:
                return
            self.recorder.start_recording()
            self.record_button.config(text="Stop recording")
            self.message.config(text="Recording...")
            return
        recording = self.recorder.stop_recording()
        self.record_button.config(text="Record")
        if not recording["events"]:
            self.message.config(text="Nothing was recorded.")
            return
        self.last_recording = recording
        os.makedirs("recordings", exist_ok=True)
        base = os.path.join("recordings", time.strftime("rec_%Y%m%d_%H%M%S"))
        save_recording(recording, base + ".json")
        export_midi(recording, base + ".mid")
        self.message.config(text=f"Saved {base}.json and {base}.mid")

    def replay(self):
        if (self.last_recording is None or self.replaying
                or self.recorder.recording or self.events is not None):
            return
        self.replaying = True
        self.send("PANIC")
        restore_state(self.keytar, self.last_recording["state"])
        events = self.last_recording["events"]
        for t, line in events:
            self.root.after(int(t * 1000), self.send, line)
        self.root.after(int(events[-1][0] * 1000) + 300, self.finish_replay)
        self.message.config(text="Replaying...")

    def finish_replay(self):
        self.send("PANIC")
        self.replaying = False
        self.message.config(text="Replay finished.")

    def refresh(self):
        s = self.keytar.state
        name = self.keytar.instruments[s.instrument_index].name
        self.c.itemconfig(self.status, text=(
            f"{name}   Octave {s.octave_shift:+d}   Key {s.key_shift:+d}   "
            f"Chord: {s.chord_mode.name.lower()}   Sustain: {'on' if s.sustain else 'off'}"))


def open_serial(port_arg):
    import serial
    port = port_arg if port_arg != "auto" else autodetect_serial_port()
    if port is None:
        sys.exit("No ESP32 serial port found. Try --port COM5 (or /dev/ttyUSB0).")
    ser = serial.Serial(port, 115200, timeout=1)
    time.sleep(2.0)  # opening the port resets the ESP32
    ser.reset_input_buffer()
    print(f"[SERIAL] Connected to {port}")
    return ser


def main():
    parser = argparse.ArgumentParser(description="Laser keytar window")
    parser.add_argument("--hardware", action="store_true", help="use the real keytar (auto-detect port)")
    parser.add_argument("--port", help="serial port of the real keytar, e.g. COM5")
    args = parser.parse_args()
    ser = open_serial(args.port or "auto") if (args.hardware or args.port) else None

    midi = MidiOutput("Laser Keytar")
    keytar = LaserKeytar(midi)
    root = tk.Tk()
    root.title("Laser Keytar")
    root.resizable(False, False)
    VirtualKeytar(root, keytar, ser)
    try:
        root.mainloop()
    finally:
        keytar.panic()
        midi.close()
        if ser:
            ser.close()


if __name__ == "__main__":
    main()
