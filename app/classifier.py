"""Decides whether "I suppose, chap." fits an utterance.

Two backends:
  * RuleClassifier  - local, instant. Scores sentence *structure* (auxiliary-
    first yes/no questions, wh-information questions, suggestions, tag
    questions, evaluative claims, bold capability claims, absurd subjects,
    "hear me out" setups) instead of matching a single trigger word.
  * OllamaClassifier - optional local LLM via Ollama for real contextual
    judgement. Falls back to the rules if Ollama is slow or not running.

Run directly to try phrases:
    python classifier.py "are you getting on minecraft" "what time is it"
"""
from __future__ import annotations

import argparse
import difflib
import json
import logging
import random
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field

log = logging.getLogger("chapinator.classifier")

CATEGORY_QUESTION = "yes/no question"
CATEGORY_AGREEMENT = "invites agreement"
CATEGORY_ABSURD = "absurd / out of pocket"
CATEGORY_NONE = "none"


@dataclass
class Verdict:
    text: str
    score: float
    category: str
    reasons: list[str] = field(default_factory=list)
    blocked: bool = False          # never respond (serious topic, fragment)
    info_question: bool = False    # wh-question asking for specific info
    words: int = 0
    backend: str = "rules"
    clause: str = ""               # busy-call mode: the part of a run-on line that scored best


def normalize(text: str) -> str:
    text = text.lower().replace("’", "'").replace("`", "'")
    text = re.sub(r"[^a-z0-9' ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def is_self_echo(text: str) -> bool:
    """True if the transcript is (a mishearing of) our own phrase."""
    t = normalize(text)
    if not t:
        return False
    if "suppose" in t and re.search(r"\b(chap|chaps|chop|chat|shop|cap|jap|chapp?)\b", t):
        return True
    return difflib.SequenceMatcher(None, t, "i suppose chap").ratio() >= 0.8


# --------------------------------------------------------------------------
# Rule lexicons
# --------------------------------------------------------------------------
_LEAD = (r"^(?:(?:so|and|but|okay|ok|hey|yo|oi|um|uh|like|well|wait|bro|mate|dude|guys|chap|lads|man|right|"
         r"yeah|yes|no|nah|oh|also|anyway|then|bruh|lol|alright)\s+)*")
_AUX = (r"(?:are|is|am|was|were|do|does|did|can|could|will|would|should|shall|have|has|had|may|"
        r"might|must|won't|wouldn't|can't|couldn't|shouldn't|isn't|aren't|wasn't|weren't|don't|"
        r"doesn't|didn't|haven't|hasn't|ain't)")
_SUBJ = (r"(?:you|ya|u|we|i|he|she|they|it|that|this|there|these|those|y'all|anyone|anybody|someone|"
         r"somebody|everyone|everybody|the|your|my|our|his|her|their|we're|you're)")

RE_YES_NO = re.compile(_LEAD + _AUX + r"\s+" + _SUBJ + r"\b")
RE_ELIDED_Q = re.compile(_LEAD + r"(?:you|ya|u|y'all)\s+(?:\w+ing|wanna|want to|gonna|down|up for|good|"
                         r"ready|fancy|think|reckon|keen|in)\b")
RE_INVITE = re.compile(_LEAD + r"(?:want to|wanna|fancy|anyone|anybody|any chance|who wants|who's up for|"
                       r"who's down|who is down|who is up for)\b")
RE_INDIRECT_INFO = re.compile(_LEAD + r"(?:(?:do|does|did) (?:you|ya|u|anyone|anybody|somebody|someone) know "
                              r"(?:what|when|where|who|how(?! to)|which|why|if|whether)|(?:can|could) (?:you|someone|"
                              r"anyone|somebody) tell me)\b")
RE_WH = re.compile(_LEAD + r"(what|when|where|who|whom|whose|which|why|how)\b")
RE_WH_SUGGEST = re.compile(_LEAD + r"(?:how about|what about|why don't we|why not|why don't you|"
                           r"how do we feel about)\b")
RE_WH_WHATIF = re.compile(_LEAD + r"what if\b")
RE_WH_EXCLAIM = re.compile(_LEAD + r"(?:what a|how good|how cool|how crazy|how mad|how wild|how bad|"
                           r"how sick)\b")
RE_TAG = re.compile(r"\b(?:right|innit|isn't it|aren't you|aren't we|aren't they|don't you think|"
                    r"wouldn't you say|eh|correct|yeah|amirite|am i right|agreed|yes or no)$")
RE_SUGGEST = re.compile(r"\b(?:we should|we could|we ought to|let's|lets|let us|shall we|we gotta|"
                        r"we've got to|we need to|we better|we'd better|might as well|maybe we|"
                        r"i think we|we can just|we probably|time to|we must|we have to)\b")
RE_OPINION = re.compile(r"\b(?:i reckon|i think|i bet|i feel like|honestly|to be fair|tbh|pretty sure|"
                        r"i swear|i'm telling you|trust me|no doubt|definitely|obviously|surely|"
                        r"for real|i guess|i'm convinced|i believe)\b")
RE_EVAL = re.compile(r"\b(?:that's|this is|it's|that was|this was|he's|she's|they're|you're|is|are|was|"
                     r"so|too|really)\s+(?:\w+\s+){0,2}(?:good|great|nice|bad|terrible|awful|amazing|insane|"
                     r"crazy|mad|wild|sick|cool|fun|boring|weird|cursed|goated|broken|overrated|"
                     r"underrated|best|worst|beautiful|ugly|stupid|genius|legendary|tragic|hilarious|"
                     r"mid|peak|elite|trash|unreal|lovely|grim|dodgy)\b")
RE_CAPABILITY = re.compile(r"\bi(?: could| can| would| will|'d| bet i could| reckon i could)\s+"
                           r"(?:\w+\s+){0,2}(?:beat|fight|take|eat|outrun|outswim|lift|survive|win|"
                           r"destroy|wrestle|punch|tame|ride|befriend|marry|swallow|drink|outsmart|"
                           r"defeat|out run|knock out|body)\b")
RE_ABSURD_NOUN = re.compile(r"\b(?:goose|geese|swan|swans|duck|ducks|bear|bears|horse|horses|shark|sharks|"
                            r"gorilla|gorillas|toddler|toddlers|kangaroo|raccoon|pigeon|pigeons|seagull|"
                            r"seagulls|crocodile|alligator|ostrich|emu|emus|badger|chimp|chimpanzee|"
                            r"wizard|ghost|alien|aliens|lizard|dinosaur|moose|cow|cows|ferret|hamster|"
                            r"llama|penguin|octopus|squirrel|bees|wasp|wasps|crab|lobster|walrus|hippo|"
                            r"rhino|mayonnaise|mayo|spoon|traffic cone|grandma|nan|toaster|fridge)\b")
RE_COMBAT = re.compile(r"\b(?:hand to hand|bare hands|fistfight|fist fight|fight|arm wrestle|wrestle|"
                       r"one on one|1v1|duel|cage match|combat|scrap|square up)\b")
RE_HYPERBOLE = re.compile(r"\b(?:a hundred|hundred|a thousand|thousand|million|billion|every single|"
                          r"at once|in a row|literally|no cap|on god|blindfolded|with one hand)\b")
RE_OUT_OF_POCKET = re.compile(r"\b(?:hear me out|no offen[cs]e|unpopular opinion|hot take|controversial|"
                              r"don't judge|not gonna lie|ngl|i'm not even joking|this might sound weird|"
                              r"confession|real talk|this is gonna sound|i'm not proud)\b")
RE_WEIRD_VERB = re.compile(r"\b(?:lick|licked|licking|ate a|eat a|marry a|married a|sniff|sniffed|"
                           r"bit a|bite a|smelled|kissed a)\b")
RE_FILLER = re.compile(r"^(?:hi|hello|hey|yo|thanks|thank you|bye|goodbye|good night|night|see ya|"
                       r"later|cheers|ok|okay|yeah|yep|yup|nope|no|yes|sure|lol|lmao|haha|what|huh|"
                       r"hmm|um|uh|oh|ah|nice|wow|alright|right|mhm|the|a|and|so)(?: \w+)?$")
RE_SERIOUS = re.compile(r"\b(?:died|passed away|funeral|hospital|cancer|suicide|suicidal|kill myself|"
                        r"killing myself|self harm|hurt myself|depressed|depression|abuse|abused|"
                        r"assault|assaulted|emergency|ambulance|overdose|crying|grieving|miscarriage|"
                        r"lost my job|got fired|divorce|chemo|diagnosed|terminal|panic attack)\b")


class RuleClassifier:
    name = "rules"

    def classify(self, text: str) -> Verdict:
        t = normalize(text)
        words = len(t.split()) if t else 0
        v = Verdict(text=text, score=0.0, category=CATEGORY_NONE, words=words)
        if words == 0:
            v.blocked = True
            v.reasons.append("empty transcript")
            return v
        if RE_SERIOUS.search(t):
            v.blocked = True
            v.reasons.append("serious-topic guard")
            return v
        if words < 2:
            v.blocked = True
            v.reasons.append("single-word fragment")
            return v

        groups = {CATEGORY_QUESTION: 0.0, CATEGORY_AGREEMENT: 0.0, CATEGORY_ABSURD: 0.0}
        penalty = 0.0

        def add(group: str, amount: float, reason: str) -> None:
            groups[group] += amount
            v.reasons.append(f"+{amount:.2f} {reason}")

        # --- Questions -----------------------------------------------------
        if RE_WH_SUGGEST.search(t):
            add(CATEGORY_AGREEMENT, 0.60, "suggestion phrased as a question")
        elif RE_WH_WHATIF.search(t):
            add(CATEGORY_ABSURD, 0.35, "'what if' hypothetical")
        elif RE_WH_EXCLAIM.search(t):
            add(CATEGORY_AGREEMENT, 0.40, "exclamation inviting agreement")
        elif RE_INVITE.search(t):
            add(CATEGORY_QUESTION, 0.65, "invitation")
        elif RE_INDIRECT_INFO.search(t):
            v.info_question = True
            penalty += 0.50
            v.reasons.append("-0.50 indirect information request")
        elif RE_WH.search(t):
            v.info_question = True
            penalty += 0.70
            v.reasons.append("-0.70 wh-question needs a real answer")
        elif RE_YES_NO.search(t):
            add(CATEGORY_QUESTION, 0.75, "yes/no question (auxiliary first)")
        elif RE_ELIDED_Q.search(t):
            add(CATEGORY_QUESTION, 0.65, "casual yes/no question ('you coming...')")

        if text.rstrip().endswith("?") and not v.info_question:   # Whisper writes question marks
            add(CATEGORY_QUESTION, 0.15, "heard as a question")

        if words >= 4 and RE_TAG.search(t) and not v.info_question:
            add(CATEGORY_AGREEMENT, 0.50, "tag question at end")

        # --- Statements inviting agreement --------------------------------
        if RE_SUGGEST.search(t):
            add(CATEGORY_AGREEMENT, 0.60, "suggestion")
        if RE_OPINION.search(t):
            add(CATEGORY_AGREEMENT, 0.30, "opinion / claim marker")
        if RE_EVAL.search(t):
            add(CATEGORY_AGREEMENT, 0.40, "evaluative statement")

        # --- Absurd / out of pocket ---------------------------------------
        capability = bool(RE_CAPABILITY.search(t))
        absurd_nouns = len(set(RE_ABSURD_NOUN.findall(t)))
        if capability:
            add(CATEGORY_ABSURD, 0.45, "bold capability claim")
        if absurd_nouns:
            add(CATEGORY_ABSURD, min(0.35, 0.25 * absurd_nouns), "absurd subject")
        if RE_COMBAT.search(t):
            add(CATEGORY_ABSURD, 0.15, "combat talk")
        if capability and absurd_nouns:
            add(CATEGORY_ABSURD, 0.15, "claim + absurd subject combo")
        if RE_HYPERBOLE.search(t):
            add(CATEGORY_ABSURD, 0.10, "hyperbole")
        if RE_OUT_OF_POCKET.search(t):
            add(CATEGORY_ABSURD, 0.35, "out-of-pocket setup")
        if RE_WEIRD_VERB.search(t):
            add(CATEGORY_ABSURD, 0.15, "weird action")

        # --- Negatives -----------------------------------------------------
        if RE_FILLER.match(t):
            penalty += 0.50
            v.reasons.append("-0.50 filler / greeting")
        if words < 3:
            penalty += 0.30
            v.reasons.append("-0.30 very short")

        total = 0.05 + sum(groups.values()) - penalty
        v.score = max(0.0, min(1.0, total))
        best = max(groups, key=groups.get)
        v.category = best if groups[best] > 0 else CATEGORY_NONE
        return v


class OllamaClassifier:
    """Optional local LLM judge. Requires Ollama running on this PC."""

    name = "ollama"

    SYSTEM = (
        "You judge whether replying with the deadpan phrase \"I suppose, chap.\" fits as an "
        "instant reaction to a line overheard in a casual voice chat among friends.\n"
        "High fit (0.7-1.0): yes/no questions or invitations (\"are you getting on minecraft\"), "
        "suggestions or opinions that invite agreement (\"we should probably head back\"), and "
        "weird, absurd or out-of-pocket claims where a deadpan reply is funny (\"i reckon i could "
        "beat a goose in hand to hand combat\").\n"
        "Low fit (0.0-0.3): information questions needing a specific answer (\"what time is it\"), "
        "greetings, fragments, instructions, and anything about grief, injury, health, abuse or "
        "other serious topics.\n"
        "Transcripts are lowercase speech recognition output and may contain errors. "
        "Answer only with the JSON object."
    )
    SCHEMA = {
        "type": "object",
        "properties": {
            "fit": {"type": "number"},
            "category": {"type": "string",
                         "enum": ["yes_no_question", "invites_agreement", "absurd", "none"]},
            "reason": {"type": "string"},
        },
        "required": ["fit", "category", "reason"],
    }
    CATEGORY_MAP = {
        "yes_no_question": CATEGORY_QUESTION,
        "invites_agreement": CATEGORY_AGREEMENT,
        "absurd": CATEGORY_ABSURD,
        "none": CATEGORY_NONE,
    }

    def __init__(self, url: str, model: str, timeout_s: float, fallback: RuleClassifier):
        self.url = url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s
        self.fallback = fallback

    def probe(self) -> tuple[bool, str]:
        """Check that Ollama is up and the model is pulled."""
        try:
            with urllib.request.urlopen(self.url + "/api/tags", timeout=3) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return False, f"Ollama not reachable at {self.url} ({exc})"
        names = {m.get("name", "") for m in data.get("models", [])}
        wanted = self.model if ":" in self.model else self.model + ":latest"
        if wanted not in names and self.model not in names:
            return False, f"Ollama is running but model '{self.model}' is not pulled (run: ollama pull {self.model})"
        return True, f"Ollama OK, model '{self.model}' available"

    def warm_up(self) -> None:
        body = {"model": self.model, "prompt": "", "keep_alive": "15m", "stream": False}
        try:
            self._post(body, timeout=30)
        except Exception as exc:  # warm-up is best effort
            log.info("Ollama warm-up failed: %s", exc)

    def _post(self, body: dict, timeout: float) -> dict:
        req = urllib.request.Request(
            self.url + "/api/generate",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def classify(self, text: str) -> Verdict:
        rules = self.fallback.classify(text)
        if rules.blocked:
            return rules  # serious topics and fragments never go to the model
        body = {
            "model": self.model,
            "system": self.SYSTEM,
            "prompt": f"Line: \"{normalize(text)}\"",
            "format": self.SCHEMA,
            "stream": False,
            "keep_alive": "15m",
            "options": {"temperature": 0, "num_predict": 80},
        }
        try:
            data = self._post(body, timeout=self.timeout_s)
            parsed = json.loads(data.get("response", "{}"))
            fit = float(parsed.get("fit", 0.0))
            category = self.CATEGORY_MAP.get(str(parsed.get("category", "none")), CATEGORY_NONE)
            reason = str(parsed.get("reason", "")).strip()[:120]
        except Exception as exc:
            rules.reasons.append(f"(Ollama failed: {type(exc).__name__}; used built-in rules)")
            return rules
        return Verdict(
            text=text,
            score=max(0.0, min(1.0, fit)),
            category=category,
            reasons=[f"LLM: {reason or 'no reason given'}"],
            info_question=rules.info_question,
            words=rules.words,
            backend="ollama",
        )


# --------------------------------------------------------------------------
# Busy calls: run-on lines where people talk over each other
# --------------------------------------------------------------------------
_AUX_WORDS = set(_AUX[3:-1].split("|"))
_SUBJ_WORDS = set(_SUBJ[3:-1].split("|"))
_WH_WORDS = {"what", "when", "where", "who", "why", "how", "which", "whose"}
_STARTER_WORDS = {"let's", "lets", "shall", "fancy", "wanna", "anyone", "anybody", "who's", "hear", "unpopular",
                  "hot", "imagine", "bet", "i", "we", "you"}
_TAG_CUT = re.compile(r"\b(?:right|innit|isn't it|aren't you|aren't we|don't you think|wouldn't you say|eh|"
                      r"amirite|am i right|yes or no)$")


def _starts_clause(word: str, nxt: str, nxt2: str) -> bool:
    """Does a new thought (likely another speaker's) start at `word`?"""
    if word in _AUX_WORDS and nxt in _SUBJ_WORDS:
        return True                                    # "... are you getting on"
    if word in _WH_WORDS and (nxt in _AUX_WORDS or nxt.endswith("'s") or nxt in _SUBJ_WORDS):
        return True                                    # "... what are we doing"
    if word in ("what's", "where's", "who's", "how's", "when's", "why's"):
        return True                                    # "... what's the server called"
    if word in ("let's", "lets", "shall", "fancy", "wanna", "anyone", "anybody"):
        return True                                    # "... let's go", "... anyone up for"
    if word == "hear" and nxt == "me" and nxt2 == "out":
        return True
    if word in ("i", "we") and nxt in ("reckon", "bet", "think", "could", "should", "swear"):
        return True                                    # "... i reckon i could beat"
    if word in ("you", "ya", "u") and (nxt.endswith("ing") or nxt in ("wanna", "gonna", "down", "fancy", "keen")):
        return True                                    # "... you coming tonight"
    return False


def split_clauses(text: str, min_words: int = 3) -> list[str]:
    """Split a run-on transcript into separate thoughts.

    Whisper's punctuation is used first. Long unpunctuated stretches (the live listener writes
    none, and overlapping speakers blur sentences together) are cut where a new question or
    claim plausibly begins, and after tag questions such as "..., right".
    """
    out: list[str] = []
    for sentence in re.split(r"(?<=[.?!])\s+", text.strip()):
        words = sentence.split()
        if not words:
            continue
        if len(words) <= 2 * min_words:
            out.append(sentence)
            continue
        norm = [normalize(w) for w in words]
        cur: list[str] = []
        for i, w in enumerate(words):
            nxt = norm[i + 1] if i + 1 < len(words) else ""
            nxt2 = norm[i + 2] if i + 2 < len(words) else ""
            if len(cur) >= min_words and len(words) - i >= 2 and _starts_clause(norm[i], nxt, nxt2):
                out.append(" ".join(cur))
                cur = []
            cur.append(w)
            if (len(cur) >= 4 and len(words) - i - 1 >= min_words
                    and _TAG_CUT.search(normalize(" ".join(cur)))):
                out.append(" ".join(cur))
                cur = []
        if cur:
            if out and len(cur) < 2 and not re.search(r"[.?!]$", out[-1]):
                out[-1] += " " + " ".join(cur)
            else:
                out.append(" ".join(cur))
    return [c.strip(" ,;") for c in out if normalize(c)]


def classify_wall(classifier, text: str, lead_in: str = "") -> Verdict:
    """Score every thought in a run-on line and keep the best one.

    `lead_in` is the end of the previous chunk when a long stretch of talk was cut in two,
    so a question spoken across the cut is still recognised.
    """
    if RE_SERIOUS.search(normalize(text)):
        return classifier.classify(text)               # the serious-topic guard covers the whole line
    clauses = split_clauses(text)
    candidates = list(clauses)
    if lead_in and clauses:
        candidates.append(lead_in.strip() + " " + clauses[0])
    if len(candidates) <= 1:
        return classifier.classify(text)
    best: Verdict | None = None
    for c in candidates:
        v = classifier.classify(c)
        if v.blocked:
            continue
        if best is None or v.score > best.score:
            best = v
    if best is None:
        return classifier.classify(text)
    best.clause = best.text
    best.reasons.insert(0, f"checked {len(candidates)} parts of a run-on line")
    best.text = text
    return best


def threshold_for(sensitivity: int) -> float:
    """0 -> 0.80 (selective) ... 100 -> 0.25 (frequent)."""
    s = max(0, min(100, sensitivity)) / 100.0
    return 0.80 - 0.55 * s


def chaos_probability(sensitivity: int) -> float:
    """Above 75 sensitivity, random deadpan replies start creeping in."""
    s = max(0, min(100, sensitivity)) / 100.0
    if s <= 0.75:
        return 0.0
    return (s - 0.75) / 0.25 * 0.35


def decide(verdict: Verdict, sensitivity: int, rng: random.Random | None = None) -> tuple[bool, str]:
    rng = rng or random
    if verdict.blocked:
        return False, "blocked: " + "; ".join(verdict.reasons)
    threshold = threshold_for(sensitivity)
    if verdict.score >= threshold:
        return True, f"{verdict.category} (score {verdict.score:.2f} >= {threshold:.2f})"
    p = chaos_probability(sensitivity)
    if verdict.info_question:
        p *= 0.25
    if p > 0 and verdict.words >= 3 and rng.random() < p:
        return True, f"chaos roll (score {verdict.score:.2f}, p={p:.2f})"
    return False, f"score {verdict.score:.2f} < {threshold:.2f}"


def _main() -> int:
    parser = argparse.ArgumentParser(description="Try the Chapinator classifier on phrases.")
    parser.add_argument("phrases", nargs="+", help="phrases to classify")
    parser.add_argument("--sensitivity", type=int, default=50)
    parser.add_argument("--ollama", action="store_true", help="use local Ollama instead of rules")
    parser.add_argument("--model", default="llama3.2:3b")
    parser.add_argument("--url", default="http://localhost:11434")
    args = parser.parse_args()

    rules = RuleClassifier()
    clf = OllamaClassifier(args.url, args.model, 5.0, rules) if args.ollama else rules
    rng = random.Random(0)
    for phrase in args.phrases:
        verdict = clf.classify(phrase)
        fire, why = decide(verdict, args.sensitivity, rng)
        print(f"{'CHAP ' if fire else 'quiet'} | {phrase!r} -> {why}")
        for reason in verdict.reasons:
            print(f"        {reason}")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
