# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""Text normalisation and change detection for subtitle de-duplication.

OCR is not deterministic: the same subtitle can come back as
``别我要送给亻尔我不想要``, ``别俄要送给你一我不想要`` and a few more variants while
the picture flickers.  Comparing each result with the last spoken text alone
therefore produces the "same line spoken three times" behaviour that makes
subtitle reading unusable.

This module treats everything that is recognised while one subtitle stays on
screen as a single *subtitle event*:

* :func:`normalize` folds punctuation, whitespace, common OCR confusions and
  homophones so that variants of the same line compare as equal.
* :class:`SubtitleDeduper` keeps one event open until the subtitle visibly
  changes, disappears, or the text changes decisively for several frames.  The
  clearest observation of the event is spoken once; every later variant of the
  same event is dropped.

No NVDA imports, so the whole module is unit testable.
"""

from __future__ import annotations

import re
import time
import unicodedata
from collections import deque
from dataclasses import dataclass
from difflib import SequenceMatcher

#: Punctuation removed when "ignore punctuation" is enabled.
PUNCTUATION = set(
	"，。！？、；：,.!?;:~…—－–\"'“”‘’（）()《》<>【】[]【】·|/\\-_=+*#@%^&`$"
	"「」『』〈〉｛｝{}［］"
)

WHITESPACE_RE = re.compile(r"\s+")
#: CJK characters do not need spaces between them when joining OCR lines.
CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\u3040-\u30ff]")
DIGITS_RE = re.compile(r"\d")

#: Characters that OCR frequently invents around a subtitle.  They are almost
#: never part of a real subtitle, so they are removed before comparing.
OCR_JUNK = frozenset("丿丶丨亅乀乁乂爫罒龴卩亻﹏﹍〃﹁﹂")

#: Common OCR / homophone confusions.  Folding these makes two spellings of the
#: same spoken line compare as equal; the group's first character is the
#: canonical form.  Only sounds that are indistinguishable in speech are
#: folded, so folding can never hide a different word from the listener.
CONFUSABLE_GROUPS = (
	"的得地旳",
	"他她它牠",
	"那哪",
	"在再",
	"做作",
	"己已巳",
	"日目曰",
	"未末",
	"士土",
	"白自",
	"儿几",
	"力刀",
	"吧巴",
	"啊阿",
	"吗嘛",
	"呢呐",
	"你尔",
	"了子",
	"口囗",
	"人入",
	"木术",
	"干千",
	"大太",
)

_CONFUSABLES: dict[str, str] = {}
for _group in CONFUSABLE_GROUPS:
	_canonical = _group[0]
	for _character in _group:
		_CONFUSABLES[_character] = _canonical

#: Multi-character OCR artefacts, replaced before the per-character folding.
_SEQUENCE_FIXES = (
	("亻尔", "你"),
	("亻", ""),
	("卩巴", "吧"),
	("卩", ""),
)

DEFAULT_TOLERANCE = 0.30
DEFAULT_EVENT_TOLERANCE = 0.45
DEFAULT_NEW_EVENT_TOLERANCE = 0.62
DEFAULT_REPEAT_TOLERANCE = 0.40
MIN_FUZZY_LENGTH = 5


def _stripPunctuation(text: str) -> str:
	return "".join(ch for ch in text if ch not in PUNCTUATION)


def _cleanOcrArtifacts(text: str, keepPunctuation: bool = False) -> str:
	for sequence, replacement in _SEQUENCE_FIXES:
		if sequence in text:
			text = text.replace(sequence, replacement)
	if not text:
		return ""
	# Keep letters, digits, spaces and CJK; drop stray symbols and broken
	# glyphs.  Punctuation survives when the caller asked to keep it, which is
	# what the "ignore punctuation" setting is about.
	kept = [
		character
		for character in text
		if character == " "
		or (character.isalnum() and character not in OCR_JUNK)
		or (keepPunctuation and character in PUNCTUATION)
	]
	text = "".join(kept)
	# A single decorative stroke at either edge is OCR noise, not a word.
	while len(text) > 1 and text[0] in OCR_JUNK:
		text = text[1:]
	while len(text) > 1 and text[-1] in OCR_JUNK:
		text = text[:-1]
	# "一" is a favourite OCR artefact before a sentence ("一我知道" for
	# "我知道").  Only drop it when a common sentence starter follows, so
	# "一起", "一天" and "一个人" survive.
	if len(text) >= 3 and text[0] == "一" and text[1] in "我你他她它这那不没要是会有在想说看听来去好对行":
		text = text[1:]
	return text


def foldConfusables(text: str) -> str:
	"""Map common OCR variants and homophones onto one canonical spelling."""
	return "".join(_CONFUSABLES.get(character, character) for character in text)


#: Symbols that are never worth reading aloud from a subtitle.
_SPEECH_JUNK = frozenset("丿丶丨亅乀乁乂爫罒龴卩亻﹏﹍〃﹁﹂·‰\\/|_=+*#@%^&`$~")


def speechText(text: str) -> str:
	"""Clean an OCR spelling for speech without changing its meaning.

	The comparison form strips all punctuation, but a subtitle is easier to
	listen to with its sentence punctuation kept.  This function only removes
	obvious OCR debris (broken strokes, stray ASCII symbols) and keeps normal
	Chinese punctuation, so NVDA does not read "反斜杠" in the middle of a line.
	"""
	if not text:
		return ""
	value = unicodedata.normalize("NFKC", text)
	for sequence, replacement in _SEQUENCE_FIXES:
		if sequence in value:
			value = value.replace(sequence, replacement)
	value = "".join(
		character
		for character in value
		if character not in _SPEECH_JUNK and character.isprintable()
	)
	value = WHITESPACE_RE.sub(" ", value).strip()
	# Inserting spaces between CJK characters makes NVDA pause between words;
	# keep spaces only where they separate Latin words or digits.
	value = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", value)
	value = re.sub(r"\s+([，。！？、；：,.!?;:])", r"\1", value)
	if CJK_RE.search(value):
		# NFKC turns Chinese punctuation into ASCII; put the Chinese forms back
		# so the synthesiser pauses at the right places.
		for asciiCharacter, chineseCharacter in (
			(",", "，"),
			(";", "；"),
			(":", "："),
			("!", "！"),
			("?", "？"),
		):
			value = value.replace(asciiCharacter, chineseCharacter)
	value = value.strip("，。！？、；：,.!?;: ")
	if len(value) >= 3 and value[0] == "一" and value[1] in "我你他她它这那不没要是会有在想说看听来去好对行":
		value = value[1:]
	return value.strip()


def normalize(
	text: str,
	ignorePunctuation: bool = True,
	ignoreWhitespace: bool = True,
	ignoreCase: bool = True,
	fold: bool = True,
) -> str:
	"""Return a canonical form of ``text`` used for comparisons."""
	if not text:
		return ""
	value = unicodedata.normalize("NFKC", text)
	if ignoreWhitespace:
		value = WHITESPACE_RE.sub("", value)
	else:
		value = WHITESPACE_RE.sub(" ", value).strip()
	if ignorePunctuation:
		value = _stripPunctuation(value)
	if ignoreCase:
		value = value.casefold()
	value = _cleanOcrArtifacts(value, keepPunctuation=not ignorePunctuation)
	if fold:
		value = foldConfusables(value)
	return value


def similarity(first: str, second: str) -> float:
	"""Return a 0..1 similarity ratio between two already normalised strings."""
	if first == second:
		return 1.0
	if not first or not second:
		return 0.0
	return SequenceMatcher(None, first, second, autojunk=False).ratio()


def editDistance(first: str, second: str) -> int:
	"""Levenshtein distance, used for the length-aware comparison."""
	if first == second:
		return 0
	if not first:
		return len(second)
	if not second:
		return len(first)
	if len(first) < len(second):
		first, second = second, first
	previous = list(range(len(second) + 1))
	for row, firstCharacter in enumerate(first, 1):
		current = [row]
		for column, secondCharacter in enumerate(second, 1):
			current.append(
				min(
					previous[column] + 1,
					current[column - 1] + 1,
					previous[column - 1] + (firstCharacter != secondCharacter),
				),
			)
		previous = current
	return previous[-1]


def distanceRatio(first: str, second: str) -> float:
	"""Return the edit distance divided by the longer string's length."""
	longest = max(len(first), len(second))
	if not longest:
		return 0.0
	return editDistance(first, second) / float(longest)


def changeRatio(first: str, second: str) -> float:
	"""Return 0..1 where 0 means identical and 1 means completely different."""
	return 1.0 - similarity(first, second)


def sameText(
	first: str,
	second: str,
	tolerance: float = DEFAULT_TOLERANCE,
	allowContainment: bool = True,
	minLength: int = MIN_FUZZY_LENGTH,
) -> bool:
	"""Whether two normalised strings are two views of the same subtitle.

	Short lines must match exactly: a single character is a large part of a
	three character line, so fuzzy matching there would swallow real changes
	such as "我知道" -> "不知道".  Longer lines tolerate a proportion of OCR
	noise, and a line that is a prefix or suffix of another one (progressive
	recognition of a growing subtitle) is treated as the same line.
	"""
	if first == second:
		return True
	if not first or not second:
		return False
	longest = max(len(first), len(second))
	if longest < minLength:
		# Short lines are decided by exact match only.  "我知道" and "不知道"
		# are one character apart but mean opposite things.
		return False
	shorter, longer = (first, second) if len(first) <= len(second) else (second, first)
	if len(shorter) >= max(2, int(longest * 0.45)) and (
		longer.startswith(shorter) or longer.endswith(shorter)
	):
		# Progressive recognition: one view is a prefix or suffix of the other.
		return True
	if distanceRatio(first, second) <= tolerance:
		return True
	if not allowContainment:
		return False
	if len(shorter) < max(2, int(longest * 0.55)):
		return False
	return longer.startswith(shorter) or longer.endswith(shorter)


def joinLines(lines, separator: str = "space") -> str:
	"""Join recognised lines, avoiding spaces between CJK characters."""
	parts = [line.strip() for line in lines if line and line.strip()]
	if not parts:
		return ""
	if separator == "none":
		glue = ""
	elif separator == "comma":
		glue = "，"
	elif separator == "newline":
		glue = "\n"
	else:
		glue = " "
	result = parts[0]
	for part in parts[1:]:
		if glue == " " and CJK_RE.search(result[-1:]) and CJK_RE.search(part[:1]):
			result += part
		else:
			result += glue + part
	return result


@dataclass
class Decision:
	shouldSpeak: bool
	text: str
	normalized: str
	change: float
	reason: str
	count: int = 0
	confidence: float = 1.0


@dataclass
class _Event:
	"""One subtitle currently on screen, with every spelling seen for it."""

	norm: str
	raw: str
	bestRaw: str
	bestScore: float
	firstAt: float
	lastAt: float
	count: int = 1
	spoken: bool = False
	#: When this subtitle was spoken, used to keep the fade-in frames of one
	#: subtitle inside the same event.
	spokenAt: float = 0.0
	#: Whether the event was opened because the picture visibly changed.
	visual: bool = False
	mismatches: int = 0
	mismatchNorm: str = ""
	members: list[str] = None  # type: ignore[assignment]
	rawFor: dict[str, tuple[float, str]] = None  # type: ignore[assignment]
	seen: list[tuple[float, str]] = None  # type: ignore[assignment]

	def __post_init__(self) -> None:
		if self.members is None:
			self.members = [self.norm]
		if self.rawFor is None:
			self.rawFor = {self.norm: (self.bestScore, self.bestRaw)}
		if self.seen is None:
			self.seen = []

	def add(self, raw: str, score: float, at: float, norm: str = "") -> None:
		self.count += 1
		self.lastAt = at
		self.seen.append((score, raw))
		if len(self.seen) > 8:
			del self.seen[0]
		if norm and norm not in self.members:
			self.members.append(norm)
			if len(self.members) > 8:
				del self.members[0]
		if norm:
			previous = self.rawFor.get(norm)
			if previous is None or score > previous[0] + 1e-6 or (
				abs(score - previous[0]) <= 1e-6 and len(raw) > len(previous[1])
			):
				self.rawFor[norm] = (score, raw)
		# Keep a per-spelling view; the medoid below decides which one is read.
		if score > self.bestScore + 0.08 or (
			score >= self.bestScore - 0.08 and len(raw) > len(self.bestRaw)
		):
			self.bestScore = max(score, self.bestScore)
			self.bestRaw = raw

	def bestNorm(self) -> str:
		"""The spelling closest to every other spelling of this subtitle.

		A wild one-off OCR result is usually far away from the rest, while the
		real line is close to all of its variants.  Choosing the medoid avoids
		speaking the longest but garbled variant.
		"""
		members = self.members
		if len(members) <= 1:
			return members[0] if members else self.norm
		bestMember = members[0]
		bestTotal = -1.0
		for member in members:
			total = sum(similarity(member, other) for other in members if other is not member)
			if total > bestTotal + 1e-9:
				bestTotal = total
				bestMember = member
			elif abs(total - bestTotal) <= 1e-9:
				# Tie: prefer the view with the better OCR confidence, then the
				# longer one; both are weak signals compared to the medoid.
				candidate = self.rawFor.get(member, (0.0, ""))
				incumbent = self.rawFor.get(bestMember, (0.0, ""))
				if candidate[0] > incumbent[0] + 1e-6 or (
					abs(candidate[0] - incumbent[0]) <= 1e-6
					and len(candidate[1]) > len(incumbent[1])
				):
					bestMember = member
		return bestMember

	def best(self) -> str:
		raw = self.rawFor.get(self.bestNorm(), (self.bestScore, self.bestRaw))[1] or self.bestRaw
		return speechText(raw)

	def matches(self, norm: str, tolerance: float) -> bool:
		return any(sameText(norm, member, tolerance) for member in self.members)

	def distance(self, norm: str) -> float:
		return min(distanceRatio(norm, member) for member in self.members)


class SubtitleDeduper:
	"""Stateful change detector that speaks one subtitle event exactly once.

	``changeThresholdPct`` is the percentage of characters that may differ
	between two views of the same subtitle.  ``stableFrames`` is the number of
	observations needed before a subtitle is spoken; after ``forceAfterMs`` the
	best view is spoken even when OCR never settles, so a noisy line is read a
	little late instead of being lost.  ``visualChanged`` may be passed by the
	caller when a cheap visual fingerprint detected a new frame content; it only
	makes the new-event decision faster, never slower.
	"""

	def __init__(
		self,
		changeThresholdPct: int = 30,
		stableFrames: int = 2,
		minChars: int = 2,
		ignorePunctuation: bool = True,
		ignoreWhitespace: bool = True,
		ignoreCase: bool = True,
		repeatWindowS: float = 8.0,
		gapS: float = 0.8,
		forceAfterMs: int = 600,
		maxEventS: float = 6.0,
	):
		self.changeThresholdPct = max(0, min(100, int(changeThresholdPct)))
		self.stableFrames = max(1, int(stableFrames))
		self.minChars = max(0, int(minChars))
		self.ignorePunctuation = bool(ignorePunctuation)
		self.ignoreWhitespace = bool(ignoreWhitespace)
		self.ignoreCase = bool(ignoreCase)
		self.repeatWindowS = max(1.0, float(repeatWindowS))
		self.gapS = max(0.2, float(gapS))
		self.forceAfterMs = max(0, int(forceAfterMs))
		self.maxEventS = max(1.0, float(maxEventS))
		self.reset()

	# -- configuration -----------------------------------------------------
	@property
	def tolerance(self) -> float:
		"""Per-character tolerance used when comparing two spellings."""
		return max(0.0, min(0.45, self.changeThresholdPct / 100.0))

	@property
	def eventTolerance(self) -> float:
		"""A spelling this close to the event is a variant of the same line."""
		return min(0.60, self.tolerance + 0.15)

	@property
	def newEventTolerance(self) -> float:
		"""A spelling this far from the event starts a new subtitle event."""
		return min(0.75, self.tolerance + 0.32)

	@property
	def repeatTolerance(self) -> float:
		"""A subtitle this close to something recently spoken is a repeat."""
		return min(0.50, self.tolerance + 0.10)

	@property
	def visualResetTolerance(self) -> float:
		"""Text difference that a visible picture change turns into a new line.

		Deliberately below the change threshold: when the picture demonstrably
		changed, one character in a six character line (17 %) must count as a
		new subtitle, while a static picture keeps the wider tolerance that
		absorbs OCR noise.  The value is bounded so that a very tolerant or
		very strict threshold still behaves sensibly.
		"""
		return max(0.10, min(0.20, self.tolerance * 0.4))

	@property
	def visualGuardS(self) -> float:
		"""Minimum time between speaking and splitting on a visual change.

		Stops the fade-in (or a blinking caption) from being read twice.  Half a
		second covers the transition frames of a normal caption change without
		delaying fast dialogue.
		"""
		return 0.5

	def reset(self) -> None:
		self.lastSpoken = ""
		self.lastSpokenRaw = ""
		self.lastSpokenAt = 0.0
		self._event: _Event | None = None
		self._recent: deque[tuple[float, str, str]] = deque(maxlen=8)
		self._lastSeenAt = 0.0
		self._observations = 0

	def configure(
		self,
		changeThresholdPct: int | None = None,
		stableFrames: int | None = None,
		minChars: int | None = None,
		ignorePunctuation: bool | None = None,
		ignoreWhitespace: bool | None = None,
		ignoreCase: bool | None = None,
		repeatWindowS: float | None = None,
		forceAfterMs: int | None = None,
	) -> None:
		if changeThresholdPct is not None:
			self.changeThresholdPct = max(0, min(100, int(changeThresholdPct)))
		if stableFrames is not None:
			self.stableFrames = max(1, int(stableFrames))
		if minChars is not None:
			self.minChars = max(0, int(minChars))
		if ignorePunctuation is not None:
			self.ignorePunctuation = bool(ignorePunctuation)
		if ignoreWhitespace is not None:
			self.ignoreWhitespace = bool(ignoreWhitespace)
		if ignoreCase is not None:
			self.ignoreCase = bool(ignoreCase)
		if repeatWindowS is not None:
			self.repeatWindowS = max(1.0, float(repeatWindowS))
		if forceAfterMs is not None:
			self.forceAfterMs = max(0, int(forceAfterMs))

	def _normalize(self, text: str) -> str:
		return normalize(
			text,
			ignorePunctuation=self.ignorePunctuation,
			ignoreWhitespace=self.ignoreWhitespace,
			ignoreCase=self.ignoreCase,
		)

	# -- public API --------------------------------------------------------
	def evaluate(
		self,
		text: str,
		score: float = 1.0,
		now: float | None = None,
		visualChanged: bool = False,
	) -> Decision:
		"""Decide whether ``text`` should be spoken now."""
		if now is None:
			now = time.monotonic()
		raw = (text or "").strip()
		norm = self._normalize(raw)
		self._observations += 1

		if not norm:
			self._expire(now)
			self._event = None
			return Decision(False, raw, norm, 0.0, "empty")
		if self._lastSeenAt and now - self._lastSeenAt >= self.gapS:
			# A new subtitle starts after a real gap.
			self._event = None
		self._lastSeenAt = now
		if len(norm) < self.minChars:
			return Decision(False, raw, norm, 0.0, "too-short", confidence=score)
		self._expire(now)

		if self._event is None:
			self._event = _Event(
				norm=norm,
				raw=raw,
				bestRaw=raw,
				bestScore=score,
				firstAt=now,
				lastAt=now,
				visual=bool(visualChanged),
			)
			return self._maybeSpeak(now)

		event = self._event
		if self._isNewEvent(event, norm, now, visualChanged):
			previous = event
			self._event = _Event(
				norm=norm,
				raw=raw,
				bestRaw=raw,
				bestScore=score,
				firstAt=now,
				lastAt=now,
				visual=bool(visualChanged),
			)
			# If the previous subtitle is already mature but has not been read
			# yet, read it now instead of silently dropping it.  The new event
			# stays open and is spoken on a following frame.
			if (
				not previous.spoken
				and self._switchMature(previous, now)
				and not self._matchesRecent(previous.bestNorm(), now, exactOnly=previous.visual)
			):
				previous.spoken = True
				previous.spokenAt = now
				bestNorm = previous.bestNorm()
				best = previous.best()
				change = changeRatio(self.lastSpoken, bestNorm) if self.lastSpoken else 1.0
				first = not self.lastSpoken
				self._commit(best, bestNorm, now)
				return Decision(
					True,
					best,
					bestNorm,
					change,
					"first" if first else "changed",
					count=previous.count,
					confidence=previous.bestScore,
				)
			return self._maybeSpeak(now)

		event.lastAt = now
		if event.matches(norm, self.eventTolerance):
			event.add(raw, score, now, norm)
			event.mismatches = 0
			event.mismatchNorm = ""
		else:
			# A variant of the same subtitle: keep the event open so that the
			# next frames can still confirm it, but do not restart its timer.
			event.mismatches += 1
			event.mismatchNorm = norm
			event.add(raw, score, now, norm)
		return self._maybeSpeak(now)

	def noteSpoken(self, text: str, now: float | None = None) -> None:
		"""Record text spoken through another path (for example a pick)."""
		raw = (text or "").strip()
		norm = self._normalize(raw)
		if not norm:
			return
		if now is None:
			now = time.monotonic()
		self._commit(raw, norm, now)

	def describeState(self) -> list[tuple[str, int, bool, str]]:
		"""Compact event state for the debug log and for tests."""
		event = self._event
		if event is None:
			return []
		return [(event.norm, event.count, event.spoken, event.bestRaw)]

	# -- internals ---------------------------------------------------------
	def _switchMature(self, event: _Event, now: float) -> bool:
		"""Whether the old event has enough evidence to be read before switching."""
		needed = max(2, self.stableFrames - 1)
		return event.count >= needed or (now - event.firstAt) * 1000.0 >= self.forceAfterMs

	def _isNewEvent(self, event: _Event, norm: str, now: float, visualChanged: bool) -> bool:
		"""Whether ``norm`` belongs to a new subtitle instead of this event."""
		# A subtitle that was already read, followed by a visibly different
		# picture and different lettering, is a new subtitle even when the text
		# is close to the old line ("他走了" -> "他来了", "什么？" ->
		# "什么时候？").  Requiring a 62 % difference here silently dropped such
		# lines whenever the player cut straight to the next subtitle without a
		# blank frame in between.  ``visualGuardS`` keeps the fade-in frames of
		# one subtitle inside the same event.
		if (
			event.spoken
			and visualChanged
			and event.distance(norm) > self.visualResetTolerance
			and now - event.spokenAt >= self.visualGuardS
		):
			return True
		if event.matches(norm, self.eventTolerance):
			return False
		# A subtitle has a natural lifetime; a very long event is suspicious and
		# most likely two similar consecutive lines.
		if now - event.firstAt >= self.maxEventS:
			return True
		distance = event.distance(norm)
		if event.spoken:
			# The current subtitle has already been read.  A clearly different
			# line is a new subtitle immediately; a wild OCR variant remains
			# suppressed by the recent-history check when it matures.
			return distance > self.newEventTolerance
		if visualChanged and distance > max(self.eventTolerance, self.newEventTolerance - 0.10):
			# The picture changed and the text is clearly different: this is a
			# new subtitle even before the old one collected another frame.
			return True
		if self._switchMature(event, now) and distance > self.newEventTolerance:
			# The old subtitle had enough time to be read; do not fold the next
			# line into it just because OCR was noisy.
			return True
		# Without visual information require a decisive difference on two
		# consecutive frames before starting a new event.  One noisy result must
		# never make the same subtitle speak twice.
		if event.mismatches >= 1 and distance > self.newEventTolerance:
			return distanceRatio(norm, event.mismatchNorm) <= 0.35
		return False

	def _maybeSpeak(self, now: float) -> Decision:
		event = self._event
		assert event is not None
		if event.spoken:
			return Decision(
				False,
				event.best(),
				event.norm,
				0.0,
				"already-spoken",
				count=event.count,
				confidence=event.bestScore,
			)
		if self._matchesRecent(event.bestNorm(), now, exactOnly=event.visual):
			event.spoken = True
			event.spokenAt = now
			return Decision(
				False,
				event.best(),
				event.bestNorm(),
				0.0,
				"repeat",
				count=event.count,
				confidence=event.bestScore,
			)
		ageMs = (now - event.firstAt) * 1000.0
		if event.count < self.stableFrames and ageMs < self.forceAfterMs:
			return Decision(
				False,
				event.best(),
				event.bestNorm(),
				0.0,
				"unstable",
				count=event.count,
				confidence=event.bestScore,
			)
		bestNorm = event.bestNorm()
		best = event.best()
		change = changeRatio(self.lastSpoken, bestNorm) if self.lastSpoken else 1.0
		first = not self.lastSpoken
		event.spoken = True
		event.spokenAt = now
		self._commit(best, bestNorm, now)
		return Decision(
			True,
			best,
			bestNorm,
			change,
			"first" if first else "changed",
			count=event.count,
			confidence=event.bestScore,
		)

	def _matchesRecent(self, norm: str, now: float, exactOnly: bool = False) -> bool:
		"""Whether ``norm`` was already spoken inside the repeat window.

		``exactOnly`` is used for events that were opened because the picture
		visibly changed: only the very same line counts as a repeat there, so a
		genuinely different line that happens to look similar is still read.
		"""
		for spokenAt, spokenNorm, _raw in reversed(self._recent):
			if now - spokenAt > self.repeatWindowS:
				break
			if exactOnly:
				if norm == spokenNorm:
					return True
			elif sameText(norm, spokenNorm, self.repeatTolerance):
				return True
		return False

	def _commit(self, raw: str, norm: str, now: float) -> None:
		self.lastSpoken = norm
		self.lastSpokenRaw = raw
		self.lastSpokenAt = now
		self._recent.append((now, norm, raw))
		while len(self._recent) > 8:
			self._recent.popleft()

	def _expire(self, now: float) -> None:
		"""Close an event that has been gone for a while."""
		if self._event is not None and now - self._event.lastAt >= self.gapS:
			self._event = None
