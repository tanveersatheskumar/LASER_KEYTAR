"""Practice mode: songs, scoring by sequence alignment, and session saving."""
import json
import time

C, D, E, F, G, A = 60, 62, 64, 65, 67, 69
# Each note is (MIDI note, length in beats). Both melodies are traditional/public domain.
SONGS = {
    "Twinkle Twinkle": [(C,1),(C,1),(G,1),(G,1),(A,1),(A,1),(G,2),
                        (F,1),(F,1),(E,1),(E,1),(D,1),(D,1),(C,2)],
    "Ode to Joy": [(E,1),(E,1),(F,1),(G,1),(G,1),(F,1),(E,1),(D,1),
                   (C,1),(C,1),(D,1),(E,1),(E,1.5),(D,.5),(D,2)],
}


def align(expected, played):
    """Edit-distance alignment. Returns (i, j) pairs; None marks a gap:
    (i, None) is a missed note, (None, j) is an extra note."""
    n, m = len(expected), len(played)
    cost = [[i + j if i == 0 or j == 0 else 0 for j in range(m + 1)] for i in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            cost[i][j] = min(cost[i-1][j-1] + (expected[i-1] != played[j-1]),
                             cost[i-1][j] + 1, cost[i][j-1] + 1)
    pairs, i, j = [], n, m
    while i or j:  # trace back the cheapest path
        if i and j and cost[i][j] == cost[i-1][j-1] + (expected[i-1] != played[j-1]):
            i, j = i - 1, j - 1
            pairs.append((i, j))
        elif i and cost[i][j] == cost[i-1][j] + 1:
            i -= 1
            pairs.append((i, None))
        else:
            j -= 1
            pairs.append((None, j))
    return pairs[::-1]


def score(song, events):
    """events is a list of (note, seconds). Timing is judged against the
    player's own tempo, found with a least-squares line fit."""
    expected = [note for note, _ in song]
    beats = [sum(length for _, length in song[:i]) for i in range(len(song))]
    pairs = align(expected, [note for note, _ in events])
    hits = [(i, j) for i, j in pairs
            if i is not None and j is not None and expected[i] == events[j][0]]
    extra = sum(i is None for i, _ in pairs)
    accuracy = 100 * len(hits) / (len(song) + extra)

    timing = None  # needs at least 3 correct notes to mean anything
    if len(hits) >= 3:
        x = [beats[i] for i, _ in hits]
        y = [events[j][1] for _, j in hits]
        mx, my = sum(x) / len(x), sum(y) / len(y)
        beat = sum((a - mx) * (b - my) for a, b in zip(x, y)) / sum((a - mx) ** 2 for a in x)
        if beat > 0:
            error = sum(abs(b - my - beat * (a - mx)) for a, b in zip(x, y)) / len(x)
            timing = max(0.0, 100 * (1 - 2 * error / beat))  # half a beat off = 0

    hit_indexes = {i for i, _ in hits}
    missed = [i + 1 for i in range(len(song)) if i not in hit_indexes]
    return {"accuracy": round(accuracy), "timing": None if timing is None else round(timing),
            "missed_positions": missed, "extra_notes": extra}


def save_session(name, result, path="sessions.jsonl"):
    with open(path, "a") as f:
        f.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S"),
                            "song": name, **result}) + "\n")
