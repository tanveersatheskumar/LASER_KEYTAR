#!/usr/bin/env python3
"""On-screen laser keytar. Sends the same text commands as the ESP32
into the LaserKeytar class from laser_keytar.py (keep both in one folder)."""
import time
import tkinter as tk
from laser_keytar import LaserKeytar, MidiOutput
from practice import SONGS, score, save_session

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
    def __init__(self, root, keytar):
        self.root, self.keytar = root, keytar
        self.lines, self.pending, self.mouse_note = {}, {}, None
        c = self.c = tk.Canvas(root, width=860, height=360, bg=BG, highlightthickness=0)
        c.pack()

        # laser frame, centre box and neck
        c.create_rectangle(30, 90, 420, 260, fill=DARK, outline=WOOD, width=14)
        c.create_rectangle(420, 70, 490, 300, fill=DARK, outline=WOOD, width=8)
        c.create_rectangle(490, 145, 830, 215, fill=WOOD, outline=DARK, width=2)
        for i, note in enumerate(NOTES):
            x = 60 + i * 47
            self.lines[note] = c.create_line(x, 98, x, 252, fill=RED, width=4)
            c.create_text(x, 285, text=f"{NAMES[i]}  ({KEYS[i].upper()})", fill=DARK)

        for i, (label, cmd, key) in enumerate(BUTTONS):
            x = 525 + (i // 2) * 88
            y = 162 + (i % 2) * 36
            tag = f"btn{i}"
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
        self.held = set()

        self.events = None  # a list while practising, otherwise None
        row = tk.Frame(root)
        row.pack(pady=(0, 6))
        self.song = tk.StringVar(value=next(iter(SONGS)))
        tk.OptionMenu(row, self.song, *SONGS, command=lambda _: self.stop_practice()).pack(side="left")
        self.practice_button = tk.Button(row, text="Start practice", command=self.toggle_practice)
        self.practice_button.pack(side="left", padx=8)
        self.info = tk.Label(root, font=("Helvetica", 12), wraplength=820)
        self.info.pack(pady=(0, 10))
        self.stop_practice()
        self.refresh()

    def song_text(self):
        return "  ".join(NAMES[NOTES.index(n)] + (" -" if beats >= 1.5 else "")
                         for n, beats in SONGS[self.song.get()])

    def stop_practice(self):
        self.events = None
        self.practice_button.config(text="Start practice")
        self.info.config(text=self.song_text())

    def toggle_practice(self):
        if self.events is None:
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

    def send(self, command):
        self.keytar.handle_command(command)
        self.refresh()

    def press(self, note):
        if note in self.pending:  # key auto-repeat, not a real release
            self.root.after_cancel(self.pending.pop(note))
        if note not in self.held:
            self.held.add(note)
            if self.events is not None:
                self.events.append((note, time.monotonic()))
            self.c.itemconfig(self.lines[note], fill=DIM, dash=(4, 8))
            self.send(f"ON {note}")

    def release(self, note):
        self.pending.pop(note, None)
        if note in self.held:
            self.held.remove(note)
            self.c.itemconfig(self.lines[note], fill=RED, dash=())
            self.send(f"OFF {note}")

    def release_later(self, note):
        self.pending[note] = self.root.after(30, self.release, note)

    def mouse(self, event):
        """Click or drag across the lasers to strum."""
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

    def refresh(self):
        s = self.keytar.state
        name = self.keytar.instruments[s.instrument_index].name
        self.c.itemconfig(self.status, text=(
            f"{name}   Octave {s.octave_shift:+d}   Key {s.key_shift:+d}   "
            f"Chord: {s.chord_mode.name.lower()}   Sustain: {'on' if s.sustain else 'off'}"))


def main():
    midi = MidiOutput("Laser Keytar")
    keytar = LaserKeytar(midi)
    root = tk.Tk()
    root.title("Virtual Laser Keytar")
    root.resizable(False, False)
    VirtualKeytar(root, keytar)
    try:
        root.mainloop()
    finally:
        keytar.panic()
        midi.close()


if __name__ == "__main__":
    main()
