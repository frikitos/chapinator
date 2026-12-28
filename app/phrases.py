"""Phrase packs: a different deadpan line for different kinds of moment.

The line list is shared by the app and by the build script (build/render_voices.py), which
pre-renders every line in each bundled British voice. Keep this module free of app imports.
"""
from __future__ import annotations

import random
import threading
from collections import deque
from dataclasses import dataclass, field

QUESTION, AGREE, BOLD, RARE = "question", "agree", "bold", "rare"
CATEGORIES = (QUESTION, AGREE, BOLD, RARE)
CATEGORY_LABELS = {
    QUESTION: "Yes/no questions",
    AGREE: "Agreement bait (\"..., right?\")",
    BOLD: "Bold claims",
    RARE: "Rare drops",
}
SIGNATURE = "suppose"


@dataclass(frozen=True)
class Line:
    id: str
    category: str
    text: str
    weight: float = 1.0


LINES: tuple[Line, ...] = (
    Line(SIGNATURE, QUESTION, "I suppose, chap.", 3.0),
    Line("possibly", QUESTION, "Possibly, chap."),
    Line("daresay", QUESTION, "I daresay."),
    Line("one_would_hope", QUESTION, "One would hope so."),
    Line("quite_right", AGREE, "Quite right, chap.", 2.0),
    Line("indeed", AGREE, "Indeed."),
    Line("rather", AGREE, "Rather."),
    Line("cant_argue", AGREE, "Can't argue with that."),
    Line("bold_claim", BOLD, "Bold claim, chap.", 2.0),
    Line("steady_on", BOLD, "Steady on."),
    Line("if_you_say", BOLD, "If you say so, chap."),
    Line("remarkable", BOLD, "Remarkable."),
    Line("jolly_good", RARE, "Jolly good show, chap. Jolly good show."),
    Line("splendid", RARE, "Splendid. Absolutely splendid."),
    Line("tally_ho", RARE, "Tally ho, chap."),
)
LINES_BY_ID = {line.id: line for line in LINES}

# Classifier categories (classifier.CATEGORY_*) -> pack categories.
_FROM_CLASSIFIER = {
    "yes/no question": QUESTION,
    "invites agreement": AGREE,
    "absurd / out of pocket": BOLD,
}


def pack_category(classifier_category: str | None) -> str:
    return _FROM_CLASSIFIER.get(classifier_category or "", QUESTION)


def custom_key(path: str) -> str:
    return "custom:" + path


@dataclass
class Choice:
    key: str            # line id, or "custom:<path>"
    label: str          # what the transcript shows
    category: str
    rare: bool = False


@dataclass
class PhrasePicker:
    """Weighted random pick without repeating the last line or two; occasional rare drops."""
    rng: random.Random = field(default_factory=random.Random)
    recent: deque = field(default_factory=lambda: deque(maxlen=2))
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def pick(self, category: str, available: set[str], disabled: set[str], custom: dict[str, list[str]],
             rare_chance: float = 0.0) -> Choice | None:
        """`available`: line ids that have a clip ready. `custom`: category -> recording paths (ready)."""
        with self._lock:
            if rare_chance > 0 and self.rng.random() < rare_chance:
                pool = self._pool(RARE, available, disabled, custom)
                if pool:
                    return self._take(pool, RARE, rare=True)
            pool = self._pool(category, available, disabled, custom)
            if not pool and category != QUESTION:
                pool = self._pool(QUESTION, available, disabled, custom)    # fall back to the classic set
            if not pool:
                return None
            return self._take(pool, category)

    def _pool(self, category, available, disabled, custom) -> list[tuple[str, str, float]]:
        pool = [(ln.id, ln.text, ln.weight) for ln in LINES
                if ln.category == category and ln.id in available and ln.id not in disabled]
        for path in custom.get(category, []):
            name = path.replace("\\", "/").rsplit("/", 1)[-1]
            pool.append((custom_key(path), f"your recording: {name}", 1.5))
        return pool

    def _take(self, pool, category, rare=False) -> Choice:
        fresh = [p for p in pool if p[0] not in self.recent]
        if len(pool) > 3:
            candidates = fresh or pool
        else:
            candidates = [p for p in pool if not self.recent or p[0] != self.recent[-1]] or pool
        keys, labels, weights = zip(*candidates)
        i = self.rng.choices(range(len(keys)), weights=weights, k=1)[0]
        self.recent.append(keys[i])
        return Choice(keys[i], labels[i], category, rare)
