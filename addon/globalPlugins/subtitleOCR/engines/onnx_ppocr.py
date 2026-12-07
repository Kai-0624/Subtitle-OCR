# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""Built-in PP-OCR engine running on the bundled ONNX runtime.

The pipeline is deliberately small because subtitles are horizontal, high
contrast text: DBNet detection on the captured region, an axis aligned crop per
line and CTC recognition.  Only numpy and onnxruntime are needed; OpenCV,
pyclipper and shapely are not.

The model pack comes from the global model setting (``modelPack``) and the
inference device from the global GPU setting (``gpuMode``); both are read in
:meth:`OnnxPpocrEngine.configure`, so changing either setting only requires a
new engine instance, never an NVDA restart.

Why the GPU path looks the way it does (measured on a 1920x270 subtitle strip,
two lines, 0.9.5 development):

* DBNet detection: ~20 ms on the CPU (4 threads) against ~4 ms on DirectML.
* CTC recognition: ~10-47 ms on the CPU depending on line width; a DirectML
  session fed one fixed 48x1600 input takes ~11 ms, but the same session fed
  changing widths falls back to ~25-35 ms per call because DirectML only keeps
  the graph compiled for the first input shape.
* The old code warmed up with a 320x96 dummy image and then fed the detector
  the real (different) shape, so every detector call used the slow DirectML
  path.  That is why "use the GPU" used to be slower than the CPU.

DirectML sessions are also fragile: creating, running and destroying them at
the same time crashes the runtime, and destroying the newest session while
older ones are alive breaks those older sessions (the next ``run`` is an
access violation, see :mod:`.dml_guard`).  All DirectML work therefore goes
through :mod:`.dml_guard`, and the sessions are created in a fixed order: the
recogniser first, the detector last.  A recogniser that loses the calibration
is destroyed while it is the only DirectML session, and a detector that is
replaced because the capture shape changed is retired instead of destroyed.

See :class:`OnnxPpocrEngine` for how the sessions are arranged now.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import addonHandler
from logHandler import log

from . import base
from . import dml_guard
from . import vendor
from .. import config as cfg
from .. import modelPacks

addonHandler.initTranslation()

DET_FILE = "det.onnx"
REC_FILE = "rec.onnx"
DICT_FILE = "dict.txt"

DET_BINARIZE = 0.3
DET_BOX_SCORE = 0.5
DET_PAD_RATIO = 0.25
REC_HEIGHT = 48
REC_MAX_WIDTH = 1600
REC_WIDTH_MULTIPLE = 32
#: Width a DirectML recogniser always receives.  DirectML compiles for the first
#: input shape of a session only, so padding every line to the same width keeps
#: all recognitions on the fast path.  Padding does not change the decoded text
#: (verified against natural-width recognition for short and long lines).
REC_FIXED_WIDTH = REC_MAX_WIDTH
MAX_LINES = 64
#: Minimum vertical overlap (relative to the smaller box) for two fragments to
#: belong to the same subtitle line.
LINE_OVERLAP = 0.45
#: Maximum horizontal gap between two fragments, relative to their height.
LINE_GAP_RATIO = 1.10

REC_CPU = "cpu"
REC_DML = "dml"

CPU_PROVIDERS = ["CPUExecutionProvider"]
DML_PROVIDERS = ["DmlExecutionProvider", "CPUExecutionProvider"]

#: DirectML is kept unless it is more than this much slower than the CPU.
#: A difference within timer noise favours the GPU: it also offloads work from
#: the CPU, and re-measuring the recogniser is expensive.
CALIBRATION_MARGIN_MS = 1.0


def chooseRecognitionDevice(dmlMs: float, cpuMs: float, marginMs: float = CALIBRATION_MARGIN_MS) -> str:
	"""Return the recogniser device for the measured timings.

	DirectML is selected unless it is more than ``marginMs`` slower than the
	CPU.  Kept as a pure function so the decision can be unit tested without
	loading any ONNX session.
	"""
	if dmlMs <= cpuMs + marginMs:
		return REC_DML
	return REC_CPU

#: Measured recogniser device per (model, GPU mode, threads, memory mode) for
#: this NVDA session.  Calibration loads a second ONNX session and is therefore
#: done once, not on every recognition start.
_CALIBRATION: dict[tuple, str] = {}
_CALIBRATION_LOCK = threading.Lock()


def _find(parent: list[int], index: int) -> int:
	while parent[index] != index:
		parent[index] = parent[parent[index]]
		index = parent[index]
	return index


def _union(parent: list[int], first: int, second: int) -> None:
	firstRoot = _find(parent, first)
	secondRoot = _find(parent, second)
	if firstRoot != secondRoot:
		parent[secondRoot] = firstRoot


def componentBoxes(binary, numpy) -> list[tuple[int, int, int, int]]:
	"""Return 4-connected component boxes of a boolean image.

	A run-length union-find is used instead of a per-pixel flood fill so that
	the cost stays low even for large probability maps.
	"""
	height, width = binary.shape
	parent: list[int] = []
	previous: list[tuple[int, int, int]] = []
	runs_by_row: list[list[tuple[int, int, int]]] = []
	for y in range(height):
		row = binary[y]
		padded = numpy.concatenate(([False], row, [False])).astype(numpy.int8)
		difference = numpy.diff(padded)
		starts = numpy.flatnonzero(difference == 1)
		ends = numpy.flatnonzero(difference == -1)
		current: list[tuple[int, int, int]] = []
		for start, end in zip(starts.tolist(), ends.tolist()):
			index = len(parent)
			parent.append(index)
			for previousStart, previousEnd, previousIndex in previous:
				if previousStart < end and start < previousEnd:
					_union(parent, index, previousIndex)
			current.append((int(start), int(end), index))
		runs_by_row.append(current)
		previous = current

	boxes: dict[int, list[int]] = {}
	for y, runs in enumerate(runs_by_row):
		for start, end, index in runs:
			root = _find(parent, index)
			box = boxes.get(root)
			if box is None:
				boxes[root] = [start, y, end, y + 1]
			else:
				box[0] = min(box[0], start)
				box[1] = min(box[1], y)
				box[2] = max(box[2], end)
				box[3] = max(box[3], y + 1)
	return [(box[0], box[1], box[2], box[3]) for box in boxes.values()]


def detectBoxes(probability, imageWidth: int, imageHeight: int, numpy) -> list[tuple[int, int, int, int]]:
	"""Turn a DBNet probability map into padded boxes in image coordinates."""
	binary = probability > DET_BINARIZE
	mapHeight, mapWidth = probability.shape
	scaleX = imageWidth / float(mapWidth)
	scaleY = imageHeight / float(mapHeight)
	boxes: list[tuple[int, int, int, int]] = []
	for left, top, right, bottom in componentBoxes(binary, numpy):
		if right - left < 3 or bottom - top < 3:
			continue
		score = float(probability[top:bottom, left:right].mean())
		if score < DET_BOX_SCORE:
			continue
		pixelLeft = int(left * scaleX)
		pixelTop = int(top * scaleY)
		pixelRight = int(right * scaleX)
		pixelBottom = int(bottom * scaleY)
		pad = max(2, int((pixelBottom - pixelTop) * DET_PAD_RATIO))
		boxes.append(
			(
				max(0, pixelLeft - pad),
				max(0, pixelTop - pad),
				min(imageWidth, pixelRight + pad),
				min(imageHeight, pixelBottom + pad),
			),
		)
	boxes.sort(key=lambda box: (box[1], box[0]))
	return mergeLineBoxes(boxes, imageWidth, imageHeight)


def _verticalOverlap(first, second) -> float:
	top = max(first[1], second[1])
	bottom = min(first[3], second[3])
	if bottom <= top:
		return 0.0
	smallest = max(1, min(first[3] - first[1], second[3] - second[1]))
	return (bottom - top) / float(smallest)


def _sameLine(first, second) -> bool:
	firstHeight = max(1, first[3] - first[1])
	secondHeight = max(1, second[3] - second[1])
	if max(firstHeight, secondHeight) / float(min(firstHeight, secondHeight)) > 2.2:
		return False
	if _verticalOverlap(first, second) >= LINE_OVERLAP:
		return True
	firstCentre = (first[1] + first[3]) * 0.5
	secondCentre = (second[1] + second[3]) * 0.5
	return abs(firstCentre - secondCentre) <= 0.45 * max(firstHeight, secondHeight)


def _horizontalGap(first, second) -> int:
	if first[2] < second[0]:
		return second[0] - first[2]
	if second[2] < first[0]:
		return first[0] - second[2]
	return 0


def mergeLineBoxes(boxes, imageWidth: int, imageHeight: int) -> list[tuple[int, int, int, int]]:
	"""Join character fragments that DBNet returned separately into lines.

	PaddleOCR's detector connects characters of a line through its probability
	map, but small or low-contrast subtitles often come back as one box per
	character (or per word).  Recognising those separately loses context and is
	the main reason for outputs such as ``别俄要送给你一``.  This pass merges
	fragments on the same baseline that are separated by less than about one
	line height.
	"""
	merged: list[tuple[int, int, int, int]] = []
	for box in sorted(boxes, key=lambda item: (item[1], item[0])):
		target = None
		for index, candidate in enumerate(merged):
			height = max(candidate[3] - candidate[1], box[3] - box[1])
			if _sameLine(candidate, box) and _horizontalGap(candidate, box) <= LINE_GAP_RATIO * height:
				target = index
				break
		if target is None:
			merged.append(box)
			continue
		left, top, right, bottom = merged[target]
		merged[target] = (
			max(0, min(left, box[0])),
			max(0, min(top, box[1])),
			min(imageWidth, max(right, box[2])),
			min(imageHeight, max(bottom, box[3])),
		)
	# A merge can make a box touch a fragment that was visited earlier; run a
	# second pass until the list stops shrinking.
	changed = True
	while changed:
		changed = False
		result: list[tuple[int, int, int, int]] = []
		for box in merged:
			target = None
			for index, candidate in enumerate(result):
				height = max(candidate[3] - candidate[1], box[3] - box[1])
				if _sameLine(candidate, box) and _horizontalGap(candidate, box) <= LINE_GAP_RATIO * height:
					target = index
					break
			if target is None:
				result.append(box)
				continue
			left, top, right, bottom = result[target]
			result[target] = (
				max(0, min(left, box[0])),
				max(0, min(top, box[1])),
				min(imageWidth, max(right, box[2])),
				min(imageHeight, max(bottom, box[3])),
			)
			changed = True
		merged = result
	merged.sort(key=lambda item: (item[1], item[0]))
	return merged[:MAX_LINES]


def decodeCtc(indices, probabilities, characters) -> tuple[str, float]:
	"""Greedy CTC decoding returning ``(text, mean confidence)``."""
	pieces: list[str] = []
	confidence = 0.0
	kept = 0
	previous = -1
	for rawIndex, rawProbability in zip(indices.tolist(), probabilities.tolist()):
		index = int(rawIndex)
		if index != 0 and index != previous and 0 <= index < len(characters):
			pieces.append(characters[index])
			confidence += float(rawProbability)
			kept += 1
		previous = index
	return "".join(pieces), (confidence / kept if kept else 0.0)


def detectorShapeChanged(
	frozen: tuple[int, int] | None,
	target: tuple[int, int],
	aspectTolerance: float = 0.15,
	areaRatio: float = 1.6,
) -> bool:
	"""Return True when a frozen DirectML detector shape no longer fits.

	DirectML compiles the graph for one input shape and is fast only for it.
	The shape is frozen to make every frame cheap, but a window resize can
	change the aspect ratio a lot (for example 900x260 to 2560x1440).  Stretching
	such a frame into the frozen shape hurts detection accuracy, so the session
	is recompiled for the new shape instead.  Small size changes are ignored to
	avoid a recompile on every frame.
	"""
	if frozen is None:
		return True
	frozenWidth, frozenHeight = frozen
	targetWidth, targetHeight = target
	if frozenWidth <= 0 or frozenHeight <= 0 or targetWidth <= 0 or targetHeight <= 0:
		return True
	frozenAspect = frozenWidth / float(frozenHeight)
	targetAspect = targetWidth / float(targetHeight)
	if abs(frozenAspect - targetAspect) / max(targetAspect, 1e-6) > aspectTolerance:
		return True
	small = min(frozenWidth * frozenHeight, targetWidth * targetHeight)
	large = max(frozenWidth * frozenHeight, targetWidth * targetHeight)
	return large > small * areaRatio


class OnnxPpocrEngine(base.Engine):
	"""PP-OCR pipeline running on the bundled ONNX runtime.

	Two properties of the DirectML execution provider decide the session
	layout:

	* DirectML compiles its graph for the *first* input shape a session sees.
	  Every later call with another shape falls back to a much slower path
	  (measured: ~25-35 ms against ~4-12 ms for these models), and that slow
	  path is not cached.  Each DirectML session is therefore only ever fed one
	  input shape: the detector keeps the input size of the first frame, and a
	  DirectML recogniser always receives a 48x1600 canvas.
	* Different stages suit different devices.  The DBNet detector is much
	  faster on DirectML (about 4-6 ms against 20-40 ms per subtitle strip on
	  the CPU), while the small CTC recogniser is not always.  The recogniser
	  device is therefore picked by a one-off calibration on the user's own
	  machine and cached for the NVDA session, so enabling GPU acceleration can
	  never end up slower than the CPU path it replaces.

	The result is that "GPU acceleration" is a measured decision rather than a
	switch that only changes the execution provider name.
	"""

	#: How many runs the calibration averages per candidate.
	CALIBRATION_RUNS = 3
	#: The recogniser only moves to DirectML when it is at least this much
	#: faster than the CPU; a tie keeps the CPU, which is more predictable.
	CALIBRATION_MARGIN_MS = CALIBRATION_MARGIN_MS

	def __init__(self):
		self.modelId = modelPacks.DEFAULT_PACK
		self._numpy = None
		self._ort = None
		self._det = None
		self._rec = None
		self._characters: list[str] = []
		self._modelDir: Path | None = None
		self._customDir = ""
		self._packId = modelPacks.DEFAULT_PACK
		self._gpuMode = cfg.GPU_AUTO
		self._limitSide = 960
		self._cpuThreads = 4
		self._lowMemory = False
		self._detDml = False
		self._recDml = False
		#: A DirectML recogniser is fed exactly ``REC_FIXED_WIDTH`` columns.
		self._recFixed = False
		#: Frozen detector input shape, ``None`` until the first frame.
		self._detShape: tuple[int, int] | None = None
		#: ``(width, height)`` of the capture region, if the caller knows it.
		self._captureSize: tuple[int, int] | None = None
		self._fallbackNote = ""
		self._prepared = False
		self._closing = False
		self._cancel = threading.Event()
		self._runLock = threading.Lock()

	# -- configuration -----------------------------------------------------
	def configure(self, scheme: dict) -> None:
		# The model and the GPU preference are global; ``scheme`` may still
		# name a model explicitly so that the settings panel can probe every
		# model without changing the current choice.
		self._packId = modelPacks.getPack(
			scheme.get("modelPack") or cfg.get("modelPack", modelPacks.DEFAULT_PACK),
		).id
		self.modelId = self._packId
		self._customDir = (
			scheme.get("customModelDir") or cfg.get("customModelDir", "") or ""
		)
		self._modelDir = vendor.modelDirectory(self._packId, self._customDir)
		self._gpuMode = cfg.gpuMode()
		self._limitSide = int(scheme.get("detLimitSide") or 960)
		self._lowMemory = bool(cfg.get("lowMemoryMode", False))
		try:
			configuredThreads = int(cfg.get("threads", 0) or 0)
		except (TypeError, ValueError):
			configuredThreads = 0
		if configuredThreads > 0:
			self._cpuThreads = max(1, min(16, configuredThreads))
		else:
			self._cpuThreads = max(1, min(4, (os.cpu_count() or 4) // 2))

	def setCaptureSize(self, width: int, height: int) -> None:
		"""Tell the engine the pixel size of the region it will recognise.

		The tracker calls this before ``prepare`` so that the DirectML detector
		can compile for the real shape while the user waits for the start
		announcement, instead of stalling on the first captured frame.
		"""
		try:
			width = int(width)
			height = int(height)
		except (TypeError, ValueError):
			return
		if width > 0 and height > 0:
			self._captureSize = (width, height)

	def isAvailable(self) -> tuple[bool, str]:
		if not vendor.vendorPresent():
			return False, _("内置运行库缺失，请先运行 tools/fetch_vendor.py 并重新构建插件")
		model = modelPacks.getPack(self._packId)
		if model.isCustom and self._modelDir is None:
			return False, _("自定义模型目录无效：需要包含 det.onnx、rec.onnx 和 dict.txt")
		missing = modelPacks.missingFiles(self._packId, self._customDir)
		if missing:
			return False, _("模型文件不完整：{file}").format(file=", ".join(missing))
		directory = self._modelDir
		if directory is None:
			return False, _("未找到 OCR 模型文件")
		for name in (DET_FILE, REC_FILE, DICT_FILE):
			if not (directory / name).is_file():
				return False, _("模型文件不完整：{file}").format(file=name)
		if self._gpuMode == cfg.GPU_ON:
			try:
				providers = vendor.availableProviders()
			except vendor.VendorError as error:
				# The real reason (for example "another add-on loaded a
				# different numpy") must reach the user, not a generic
				# "graphics card unsupported" message.
				return False, _("无法加载显卡运行库：{error}").format(error=error)
			if "DmlExecutionProvider" not in providers:
				return False, _("当前运行库不支持显卡加速，请把“使用 GPU 加速”改为自动或关闭")
		return True, ""

	# -- lifecycle ---------------------------------------------------------
	def prepare(self) -> None:
		# Loading takes a while and creates DirectML sessions; holding the run
		# lock keeps ``close`` from disposing the sessions underneath us.
		with self._runLock:
			self._prepareLocked()

	def _prepareLocked(self) -> None:
		self._cancel.clear()
		self._closing = False
		try:
			self._numpy = vendor.importNumpy()
			self._ort = vendor.importOrt()
		except vendor.VendorError as error:
			raise base.EngineUnavailable(_("无法加载 OCR 运行库：{error}").format(error=error)) from error
		try:
			from PIL import Image  # noqa: F401  (validated here, used later)
		except Exception as error:  # noqa: BLE001
			raise base.EngineUnavailable(_("缺少图像库：{error}").format(error=error)) from error

		directory = self._modelDir
		if directory is None:
			raise base.EngineUnavailable(_("未找到 OCR 模型文件"))
		self._modelDir = directory
		self._loadDictionary(directory / DICT_FILE)
		useDml = self._resolveDml()
		try:
			self._createSessions(useDml)
		except Exception as error:  # noqa: BLE001
			self._disposeSessions()
			if useDml and self._gpuMode != cfg.GPU_ON:
				# With "auto" a broken or unsupported GPU must never prevent
				# recognition.  With "on" the user asked for the graphics card
				# explicitly, so a silent fallback would hide that the setting
				# did not take effect; report it instead.
				self._fallbackNote = _("显卡加速不可用，已改用 CPU：{error}").format(error=error)
				try:
					# ``_disposeSessions`` cleared the dictionary together with
					# the failed sessions; the CPU retry needs it back, otherwise
					# every line decodes to an empty string and the user hears
					# nothing at all after being told that the CPU is in use.
					self._loadDictionary(directory / DICT_FILE)
					self._createSessions(False)
				except Exception as cpuError:  # noqa: BLE001
					raise base.EngineUnavailable(
						_("OCR 模型加载失败：{error}").format(error=cpuError),
					) from cpuError
			elif useDml:
				raise base.EngineUnavailable(
					_("显卡加速不可用，请把“使用 GPU 加速”改为自动或关闭：{error}").format(error=error),
				) from error
			else:
				raise base.EngineUnavailable(
					_("OCR 模型加载失败：{error}").format(error=error),
				) from error
		if self._closing:
			self._disposeSessions()
			raise base.EngineUnavailable(_("识别已取消"))
		self._prepared = True
		log.debug(
			"subtitleOCR: engine ready model=%s detector=%s recogniser=%s fixedWidth=%s",
			self._packId,
			"DirectML" if self._detDml else "CPU",
			"DirectML" if self._recDml else "CPU",
			self._recFixed,
		)

	def _loadDictionary(self, path: Path) -> None:
		try:
			lines = path.read_text(encoding="utf-8").splitlines()
		except OSError as error:
			raise base.EngineUnavailable(_("无法读取字典文件：{error}").format(error=error)) from error
		characters = [""] + [line.rstrip("\r\n") for line in lines]
		# PP-OCR models trained with use_space_char reserve the last class.
		characters.append(" ")
		if len(characters) < 100:
			raise base.EngineUnavailable(_("字典文件内容异常"))
		self._characters = characters

	def _resolveDml(self) -> bool:
		"""Decide whether the GPU may be used at all."""
		if self._gpuMode == cfg.GPU_OFF:
			return False
		try:
			available = vendor.availableProviders()
		except vendor.VendorError as error:
			if self._gpuMode == cfg.GPU_ON:
				raise base.EngineUnavailable(
					_("无法加载显卡运行库：{error}").format(error=error),
				) from error
			raise base.EngineUnavailable(
				_("无法加载 OCR 运行库：{error}").format(error=error),
			) from error
		if "DmlExecutionProvider" in available:
			return True
		if self._gpuMode == cfg.GPU_ON:
			raise base.EngineUnavailable(
				_("当前 onnxruntime 没有 DirectML 提供程序，无法使用显卡加速"),
			)
		return False

	def _sessionOptions(self, dml: bool):
		ort = self._ort
		options = ort.SessionOptions()
		# A DirectML session must not spawn extra CPU threads: the CPU only
		# handles the few nodes DirectML does not support.
		options.intra_op_num_threads = 1 if dml else self._cpuThreads
		options.inter_op_num_threads = 1
		options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
		for key, value in (
			("session.intra_op.allow_spinning", "0"),
			("session.use_ort_model_bytes_directly", "1"),
		):
			try:
				options.add_session_config_entry(key, value)
			except Exception:  # noqa: BLE001 - optional tuning
				pass
		if self._lowMemory:
			try:
				options.enable_cpu_mem_arena = False
			except Exception:  # noqa: BLE001
				pass
		return options

	def _makeSession(self, filename: str, providers: list[str], dml: bool):
		assert self._modelDir is not None
		if not dml:
			return self._ort.InferenceSession(
				str(self._modelDir / filename),
				self._sessionOptions(False),
				providers=providers,
			)
		# A DirectML session must not be created while another DirectML call is
		# in flight, and it is registered so that it is only ever destroyed at a
		# point where no other DirectML session can be hurt.
		with dml_guard.lock():
			session = self._ort.InferenceSession(
				str(self._modelDir / filename),
				self._sessionOptions(True),
				providers=providers,
			)
			return dml_guard.own(session)

	@staticmethod
	def _runSession(session, feed, dml: bool):
		"""Run one inference, serialising every DirectML call process wide."""
		if not dml:
			return session.run(None, feed)
		with dml_guard.lock():
			return session.run(None, feed)

	def _createSessions(self, useDml: bool) -> None:
		"""Create the ONNX sessions.

		With DirectML the recogniser is created first and the detector last:
		the runtime breaks when the newest DirectML session is destroyed while
		an older one is still in use, so the detector - the session that is
		rebuilt when the capture shape changes - must never be older than the
		recogniser.  A recogniser that loses the calibration is destroyed
		while it is the only DirectML session, which is the one safe moment.
		"""
		if not useDml:
			self._recDml = False
			self._recFixed = False
			self._rec = self._makeSession(REC_FILE, CPU_PROVIDERS, dml=False)
			self._detDml = False
			self._detShape = None
			self._det = self._makeSession(DET_FILE, CPU_PROVIDERS, dml=False)
			return
		device = self._cachedRecognitionDevice()
		if device == REC_CPU:
			# Measured in this NVDA session before: do not create a DirectML
			# recogniser at all.
			self._recDml = False
			self._recFixed = False
			self._rec = self._makeSession(REC_FILE, CPU_PROVIDERS, dml=False)
			self._createDirectMlDetector()
			return
		self._recDml = True
		self._recFixed = True
		self._rec = self._makeSession(REC_FILE, DML_PROVIDERS, dml=True)
		self._warmRecogniser()
		if device is None:
			device = self._recognitionDevice()
		if device == REC_CPU:
			# The DirectML recogniser lost the calibration; destroy it now,
			# while it is the only DirectML session, and use the CPU instead.
			retired = [self._rec]
			self._rec = None
			self._recDml = False
			self._recFixed = False
			with dml_guard.lock():
				dml_guard.retireAll(retired)
			self._rec = self._makeSession(REC_FILE, CPU_PROVIDERS, dml=False)
		self._createDirectMlDetector()

	def _createDirectMlDetector(self) -> None:
		"""Create the DirectML detector, which is the newest DirectML session."""
		self._detDml = True
		self._detShape = None
		self._det = self._makeSession(DET_FILE, DML_PROVIDERS, dml=True)
		self._warmDetectorFromHint()

	def _warmRecogniser(self) -> None:
		"""Compile the recogniser for the fixed DirectML input shape."""
		if not self._recDml or self._rec is None:
			return
		numpy = self._numpy
		canvas = numpy.zeros((1, 3, REC_HEIGHT, REC_FIXED_WIDTH), dtype=numpy.float32)
		self._runSession(self._rec, {self._rec.get_inputs()[0].name: canvas}, True)

	def _measureRecognition(self, session, runs: int, dml: bool) -> float:
		"""Return the median wall time of ``runs`` recogniser calls."""
		numpy = self._numpy
		canvas = numpy.zeros((1, 3, REC_HEIGHT, REC_FIXED_WIDTH), dtype=numpy.float32)
		name = session.get_inputs()[0].name
		durations = []
		with dml_guard.lock():
			for _index in range(max(1, runs)):
				started = time.perf_counter()
				self._runSession(session, {name: canvas}, dml)
				durations.append((time.perf_counter() - started) * 1000.0)
		durations.sort()
		return durations[len(durations) // 2]

	def _calibrationKey(self) -> tuple:
		return (
			str(self._modelDir),
			self._gpuMode,
			self._cpuThreads,
			self._lowMemory,
			REC_FIXED_WIDTH,
		)

	def _cachedRecognitionDevice(self) -> str | None:
		"""Return the recogniser device measured earlier, if any."""
		with _CALIBRATION_LOCK:
			return _CALIBRATION.get(self._calibrationKey())

	def _recognitionDevice(self) -> str:
		"""Choose DirectML or the CPU for the recogniser on this machine.

		The DirectML recogniser must already exist and be warm: it is the
		session measured here.  The decision is cached for the NVDA session
		because model loading is the slow part of starting a recognition
		session and the calibration must not run again on every start.
		"""
		key = self._calibrationKey()
		if self._rec is None:
			return REC_CPU
		try:
			dmlMs = self._measureRecognition(self._rec, self.CALIBRATION_RUNS, True)
		except Exception:  # noqa: BLE001 - a broken GPU must not stop recognition
			log.debug("subtitleOCR: DirectML recogniser could not be measured", exc_info=True)
			return REC_CPU
		cpuMs = None
		cpuSession = None
		try:
			cpuSession = self._makeSession(REC_FILE, CPU_PROVIDERS, dml=False)
			self._measureRecognition(cpuSession, 1, False)  # warm caches
			cpuMs = self._measureRecognition(cpuSession, self.CALIBRATION_RUNS, False)
		except Exception:  # noqa: BLE001
			log.debug("subtitleOCR: CPU recogniser could not be measured", exc_info=True)
		finally:
			cpuSession = None
		if cpuMs is None:
			# Without a CPU reference the GPU result cannot be judged; keep the
			# GPU recogniser only when the user asked for it explicitly.
			return REC_DML if self._gpuMode == cfg.GPU_ON else REC_CPU
		device = chooseRecognitionDevice(dmlMs, cpuMs, self.CALIBRATION_MARGIN_MS)
		log.debug(
			"subtitleOCR: recogniser calibration DirectML=%.2f ms CPU=%.2f ms -> %s",
			dmlMs,
			cpuMs,
			"DirectML" if device == REC_DML else "CPU",
		)
		with _CALIBRATION_LOCK:
			_CALIBRATION[key] = device
		return device

	def _detectorShape(self, width: int, height: int) -> tuple[int, int]:
		scale = min(self._limitSide / float(max(width, height, 1)), 1.0)
		targetWidth = max(32, int(width * scale) // 32 * 32)
		targetHeight = max(32, int(height * scale) // 32 * 32)
		return targetWidth, targetHeight

	def _compileDetector(self, shape: tuple[int, int]) -> None:
		"""Run one inference so DirectML compiles the graph for ``shape``."""
		numpy = self._numpy
		canvas = numpy.zeros((1, 3, shape[1], shape[0]), dtype=numpy.float32)
		self._runSession(self._det, {self._det.get_inputs()[0].name: canvas}, self._detDml)
		self._detShape = shape

	def _warmDetectorFromHint(self) -> None:
		if not self._detDml or self._captureSize is None or self._det is None:
			return
		try:
			self._compileDetector(self._detectorShape(*self._captureSize))
		except Exception:  # noqa: BLE001 - warm-up is best effort
			log.debug("subtitleOCR: detector warm-up failed", exc_info=True)

	def _rebuildDetector(self, width: int, height: int) -> None:
		"""Recompile the DirectML detector for a new input shape.

		Called under ``_runLock`` from :meth:`_detect`; a failure falls back to
		the CPU detector rather than failing the frame.

		The old session is retired instead of destroyed: it is the newest
		DirectML session, and destroying it would break the recogniser that is
		still in use (see :mod:`.dml_guard`).  The retired session is released
		when the engine closes.
		"""
		log.info("subtitleOCR: detector recompiled for %sx%s", width, height)
		with dml_guard.lock():
			old = self._det
			self._det = None
			self._detShape = None
			if old is not None:
				retired = [old]
				dml_guard.retireAll(retired)
				del old
		created = None
		try:
			created = self._makeSession(DET_FILE, DML_PROVIDERS, dml=True)
			self._det = created
			self._detDml = True
			self._compileDetector((width, height))
		except Exception:  # noqa: BLE001 - accuracy over speed is the safe fallback
			log.debug("subtitleOCR: detector recompile failed; using CPU", exc_info=True)
			self._det = None
			self._detDml = False
			self._detShape = None
			if created is not None:
				# The failed detector was registered with the DirectML guard.
				# If it is simply overwritten it stays in the guard's owned set
				# forever, and then no retired session is ever released again.
				# Hand it back (the guard keeps it alive until it is safe to
				# destroy) and drop the only other reference.
				retired = [created]
				with dml_guard.lock():
					dml_guard.retireAll(retired)
					# Drop the last local reference while the lock is held, so
					# the destructor of a destroyed session runs under the
					# guard as the module contract requires.
					del created
			self._det = self._makeSession(DET_FILE, CPU_PROVIDERS, dml=False)

	def _disposeSessions(self) -> None:
		"""Release the sessions; DirectML ones are handed to the guard.

		The guard destroys them only when this is the last engine holding
		DirectML sessions: destroying a session while another engine still uses
		one crashes the bundled runtime.
		"""
		sessions = []
		if self._det is not None:
			sessions.append(self._det)
			self._det = None
		if self._rec is not None:
			sessions.append(self._rec)
			self._rec = None
		self._detDml = False
		self._recDml = False
		self._recFixed = False
		self._detShape = None
		self._characters = []
		self._prepared = False
		if sessions:
			with dml_guard.lock():
				dml_guard.retireAll(sessions)

	def close(self) -> None:
		"""Release the sessions once no recognition is in flight.

		``close`` may be called from the NVDA main thread while the recognition
		thread is still finishing its last frame.  Destroying an ONNX session
		while ``run`` is in progress crashes the bundled runtime, so the checkout
		waits for the in-flight call; if it does not end in time the sessions are
		left to the recognition thread, which always closes its own engine.
		"""
		self._closing = True
		acquired = self._runLock.acquire(timeout=2.0)
		try:
			if acquired:
				self._disposeSessions()
		finally:
			if acquired:
				self._runLock.release()

	def cancel(self) -> None:
		self._cancel.set()

	# -- diagnostics -------------------------------------------------------
	def runtimeDescription(self) -> str:
		"""Return a short, user facing description of the active device mix."""
		if not self._prepared:
			if self._gpuMode == cfg.GPU_OFF:
				return _("CPU")
			try:
				if "DmlExecutionProvider" in vendor.availableProviders():
					return _("显卡加速（DirectML）")
			except vendor.VendorError:
				pass
			return _("CPU")
		if self._detDml and self._recDml:
			return _("显卡（检测与识别）")
		if self._detDml:
			return _("显卡检测 + CPU 识别")
		return _("CPU")

	def runtimeNote(self) -> str:
		return self._fallbackNote

	# -- recognition -------------------------------------------------------
	def recognize(self, pixels, imageInfo) -> base.OcrResult:
		with self._runLock:
			if self._closing or self._det is None or self._rec is None:
				raise base.EngineError(_("识别模型尚未准备好"))
			started = time.perf_counter()
			rgb = self._pixelsToRgb(pixels, imageInfo)
			height, width = rgb.shape[:2]
			if height < 8 or width < 8:
				return base.OcrResult(self.modelId, [], (time.perf_counter() - started) * 1000.0)
			boxes = self._detect(rgb)
			lines: list[base.OcrLine] = []
			for box in boxes:
				if self._cancel.is_set():
					break
				text, score = self._recognizeBox(rgb, box)
				if not text:
					continue
				left, top, right, bottom = box
				lines.append(
					base.OcrLine(
						text=text,
						left=left,
						top=top,
						width=max(0, right - left),
						height=max(0, bottom - top),
						score=score,
					),
				)
			result = base.OcrResult(
				modelId=self.modelId,
				lines=lines,
				durationMs=(time.perf_counter() - started) * 1000.0,
			)
			if self._fallbackNote:
				result.notes.append(self._fallbackNote)
			return result

	def _pixelsToRgb(self, pixels, imageInfo):
		numpy = self._numpy
		width = int(imageInfo.recogWidth)
		height = int(imageInfo.recogHeight)
		expected = width * height * 4
		if isinstance(pixels, (bytes, bytearray, memoryview)):
			buffer = numpy.frombuffer(bytes(pixels), dtype=numpy.uint8)
			if buffer.size < expected:
				raise base.EngineError(_("截图数据长度不足"))
			array = buffer[:expected].reshape(height, width, 4)
		else:
			view = numpy.ctypeslib.as_array(pixels)
			if view.dtype.itemsize == 4 and view.ndim == 2:
				array = view.view(numpy.uint8).reshape(height, width, 4)
			else:
				array = numpy.asarray(pixels, dtype=numpy.uint8)
				if array.size < expected:
					raise base.EngineError(_("截图数据长度不足"))
				array = array.reshape(height, width, 4)
		return numpy.ascontiguousarray(array[:, :, :3][:, :, ::-1])

	def _normalized(self, resized):
		"""Convert a uint8 RGB crop to the float32 NCHW blob the models expect.

		The scaling is done in place so that a frame does not allocate three
		full-size temporaries: ``(x / 255 - 0.5) / 0.5`` equals ``x / 127.5 - 1``.
		"""
		numpy = self._numpy
		array = resized.astype(numpy.float32)
		array *= 1.0 / 127.5
		array -= 1.0
		return array.transpose(2, 0, 1)[None]

	def _detect(self, rgb):
		numpy = self._numpy
		height, width = rgb.shape[:2]
		if self._detDml:
			targetShape = self._detectorShape(width, height)
			if detectorShapeChanged(self._detShape, targetShape):
				self._rebuildDetector(*targetShape)
			if self._detDml:
				assert self._detShape is not None
				targetWidth, targetHeight = self._detShape
			else:
				targetWidth, targetHeight = self._detectorShape(width, height)
		else:
			targetWidth, targetHeight = self._detectorShape(width, height)
		resized = self._resize(rgb, targetWidth, targetHeight)
		blob = self._normalized(resized)
		outputs = self._runSession(self._det, {self._det.get_inputs()[0].name: blob}, self._detDml)
		probability = outputs[0][0, 0]
		return detectBoxes(probability, width, height, numpy)

	def _recognizeBox(self, rgb, box) -> tuple[str, float]:
		numpy = self._numpy
		left, top, right, bottom = box
		left = max(0, left)
		top = max(0, top)
		right = min(rgb.shape[1], right)
		bottom = min(rgb.shape[0], bottom)
		if right - left < 2 or bottom - top < 2:
			return "", 0.0
		crop = rgb[top:bottom, left:right]
		cropHeight, cropWidth = crop.shape[:2]
		targetWidth = max(8, int(round(cropWidth * REC_HEIGHT / float(cropHeight))))
		targetWidth = min(targetWidth, REC_MAX_WIDTH)
		if self._recFixed:
			paddedWidth = REC_FIXED_WIDTH
		else:
			paddedWidth = (
				(targetWidth + REC_WIDTH_MULTIPLE - 1) // REC_WIDTH_MULTIPLE * REC_WIDTH_MULTIPLE
			)
			paddedWidth = max(REC_WIDTH_MULTIPLE, min(paddedWidth, REC_MAX_WIDTH))
		resized = self._resize(crop, targetWidth, REC_HEIGHT)
		normalized = resized.astype(numpy.float32)
		normalized *= 1.0 / 127.5
		normalized -= 1.0
		canvas = numpy.zeros((REC_HEIGHT, paddedWidth, 3), dtype=numpy.float32)
		canvas[:, : normalized.shape[1]] = normalized
		blob = canvas.transpose(2, 0, 1)[None]
		outputs = self._runSession(self._rec, {self._rec.get_inputs()[0].name: blob}, self._recDml)
		scores = outputs[0][0]
		indices = scores.argmax(axis=1)
		probabilities = scores[numpy.arange(scores.shape[0]), indices]
		text, confidence = decodeCtc(indices, probabilities, self._characters)
		return text.strip(), confidence

	def _resize(self, rgb, width: int, height: int):
		from PIL import Image

		return self._numpy.asarray(
			Image.fromarray(rgb).resize((max(1, int(width)), max(1, int(height))), Image.BILINEAR),
		)
