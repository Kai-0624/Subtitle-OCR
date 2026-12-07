# subtitleOCR 1.0.0 — Pre-release Baseline Code Review

| | |
| --- | --- |
| Project | `subtitleOCR` NVDA add-on (Python 3.13 / wxPython / onnxruntime-DirectML / numpy) |
| Review date | 2026-12-05 (Asia/Shanghai) |
| Reviewer | `reviewer` (independent review agent) |
| Baseline | Released build `dist/subtitleOCR-0.9.4.nvda-addon`, SHA-256 `DADBC6B1DD89830F0B07F03C3C0585C72B81F14FA5B7D0D4FAD3EEE016E67626`, 106,232,253 bytes, plus the working tree as read 12:10–12:31 local time |
| Scope | `addon/globalPlugins/subtitleOCR/**` (first-party code), `tests/**`, `tools/build.py`, `tools/install.py`, `tools/fetch_vendor.py`; release doc/manifest consistency where it matters |
| Out of scope | Bundled third-party `_vendor/**` code internals, `dist/**` binaries, translation wording, full license audit of the bundled wheels |
| Changes to repo | This file only. No source file was modified or executed. |

## 1. Baseline pinning and method

The project is **not under version control** (`git` reports "not a repository"), so the baseline is
pinned by content instead of a commit id: the released 0.9.4 package is a byte-stable snapshot of the
code that is about to become 1.0.0, and the first-party modules were read from the working tree at
the start of the review. While the review was running, other agents started the planned 1.0.0 work
(PP-OCRv3 removal, GPU acceleration rework, a donation window, tracker threading changes). Those
edits are therefore **not** part of the findings below; their status is tracked in §6.

Baseline hashes of the modules cited here (SHA-256 prefix / size, taken from the 0.9.4 add-on ZIP):

| Module | SHA-256 (first 16) | Bytes |
| --- | --- | --- |
| `tracker.py` | `67ac8fcd0155bc1a` | 18,612 |
| `__init__.py` | `4e598a545885ff23` | 29,986 |
| `editor.py` | `48268bb7b35d0f30` | 24,509 |
| `engines/onnx_ppocr.py` | `0ccc3e75f001e3b3` | 18,821 |
| `engines/windows_ocr.py` | `22265d134b12c871` | 7,804 |
| `engines/vendor.py` | `c50f9ac20c4e059a` | 3,958 |
| `config.py` | `d0a29fc1a5e58500` | 7,839 |
| `schemes.py` | `cc9441f362b3b3cd` | 22,006 |
| `modelPacks.py` | `1ce2f21c2b88c31c` | 7,146 |
| `ui/settingsPanel.py` | `b0f8eed139f8687e` | 18,943 |
| `ui/schemeDialog.py` | `795ed9a0aaf182a1` | 23,678 |
| `capture.py` | `2c16796bebe38162` | 16,057 |
| `dedup.py` | `e21c8ba8870de8a2` | 23,278 |
| `highlight.py` | `01d0c4a2769a6060` | 9,083 |

`capture.py`, `dedup.py`, `highlight.py`, `engines/windows_ocr.py`, `engines/vendor.py` and
`ui/schemeDialog.py` were still byte-identical in the working tree at review time, so their line
numbers apply to both. All other modules changed after 12:13; line numbers below refer to the
baseline file of the hash above.

Method: full static read of all 24 first-party modules, both test suites, and the build/fetch
tooling; line-by-line tracing of every `wx` call, thread creation/join, engine lifetime, config and
scheme read/write path; checks of platform contracts against the **installed NVDA 2026.3.0**
(`C:\Program Files\NVDA\library.zip`) and the wxWidgets/wxPython sources:

* `core.callLater` in NVDA 2026.3 documents "This function can be safely called from any thread once
  NVDA has been initialized" and wraps `wx.CallLater` in `wx.CallAfter` when not on the main thread —
  NVDA added this in [nvaccess/nvda@7599717](https://github.com/nvaccess/nvda/commit/759971758e4e640c4a2f8b4763de32eb26dd06b2)
  precisely because creating a `wx.CallLater` on a background thread is not supported.
* wxPython's `wx.CallAfter` docstring says it is "good for making GUI method calls from non-GUI
  threads"; the `wx.CallLater` docstring says no such thing, and `wx/core.py` implements `CallLater`
  on top of `wx.Timer`.
* wxWidgets 3.2.6 MSW timers (`src/msw/timer.cpp`) use one process-wide hidden window and a
  **process-wide, unsynchronised static timer map**; creating/stopping timers from a worker while the
  main thread dispatches them races on that map.
* NVDA 2026.3 APIs used by the add-on were confirmed present: `screenCurtain.screenCurtain`
  `enable/disable(persist=…)`, `contentRecog.uwpOcr.UwpOcr(language) / recognize(pixels, imageInfo,
  callback) / cancel()`, `contentRecog.recogUi._captureImage` / `_captureWithWgc`,
  `screenBitmap.ScreenBitmap.captureImage`, `gui.settingsDialogs.SettingsPanel`
  (`makeSettings/onSave/onDiscard`), and the bundled `PIL` / `psutil`.
* `ctypes.cast(<int address>, POINTER(c_ubyte))` was exercised with the project's Python 3.12
  environment: it is valid, and `numpy.ctypeslib.as_array` on the add-on's nested `RGBQUAD` grid
  returns a 2-D view — the pixel path in `capture.py` / `engines/onnx_ppocr.py` is not buggy.

## 2. Findings

Counts: **Critical 0 · High 5 · Medium 10 · Low 6**. No code-execution or remote-file gadget was
found; every finding is a correctness, reliability or resource-lifecycle problem reachable from normal
user actions or from a shared scheme file.

| ID | Severity | Area | Location (baseline) | Summary | Worth fixing |
| --- | --- | --- | --- | --- | --- |
| H-1 | High | Threading / lifecycle | `tracker.py:135-190, 252-264, 288-330, 392-395` | `stop()` gives up after 5 s but `start()` resets the *shared* stop event; a still-running worker becomes a second recognition loop and closes the new session's engine | yes |
| H-2 | High | wx main-thread rule | `tracker.py:452-479` | `wx.CallLater`/`wx.Timer` created and stopped from the OCR worker thread | yes |
| H-3 | High | Engine lifecycle | `tracker.py:182-190`; `engines/onnx_ppocr.py:418-423, 430-438, 496, 523-527`; `engines/windows_ocr.py:103-153` | Main thread closes an engine while the worker may still be inside `recognize()` | yes |
| H-4 | High | Engine lifecycle | `__init__.py:346-350, 637-648, 756-794`; `editor.py:602-628` | Editor-preview and whole-window picker start a second ONNX session without proving the tracker worker has exited; the author's own comment says this crashed the runtime | yes |
| H-5 | High | Responsiveness | `tracker.py:184`; `editor.py:180-186, 621-645`; `__init__.py:435, 142` | 5 s + 5 s `join()` calls on NVDA's main thread freeze speech/UI (and can delay NVDA unload) | yes |
| M-1 | Medium | Security / DoS | `schemes.py:34, 605-629, 507-516` | Scheme import has no count/size bound and bypasses `MAX_SCHEMES` | yes |
| M-2 | Medium | Security / ReDoS | `schemes.py:141`; `tracker.py:220-226, 404` | Imported `ignoreRegex` is never validated; catastrophic patterns hang the OCR worker; invalid patterns are silently disabled | yes |
| M-3 | Medium | Error handling / data | `schemes.py:223-300`; `__init__.py:107-108` | Corrupt `schemes.json` silently resets all user schemes to presets; the corrupt file is copied but never quarantined, so it repeats on every start | yes |
| M-4 | Medium | Config migration | `config.py:137-169` (esp. 152-157) | `tuningVersion < 2` migration unconditionally overwrites user-tuned threshold/stability/minChars | yes |
| M-5 | Medium | Docs / settings | `config.py:72, 127-128`; `ui/settingsPanel.py:332, 501`; `addon/doc/zh_CN/readme.html:172-173` | "Debug logging" setting is a no-op: `debugLog` is written/read by the UI and documented, `debugLogEnabled()` is never called | yes |
| M-6 | Medium | Persistence robustness | `schemes.py:324-344`; `__init__.py:193-223` (calls at 203/214/223) | `SchemeStore.save()` failure is ignored everywhere; a pending debounced 400 ms save is dropped by `terminate()` | yes |
| M-7 | Medium | Process-global state | `engines/vendor.py:44-48, 50-68, 82, 102, 110-115` | Permanently prepends `_vendor` to `sys.path` and PATH and reuses any already-imported `numpy`/`onnxruntime`, affecting every other add-on in the NVDA process | yes |
| M-8 | Medium | Engine lifecycle | `engines/windows_ocr.py:103-153`; `tracker.py:174-190` | Windows OCR stop path: 12 s recognition wait vs 5 s join, recognizer torn down while a callback is pending, timeout branch can dereference a `None` recognizer | yes |
| M-9 | Medium | Build supply chain | `tools/fetch_vendor.py` (`ensure_wheel`/`download`, main manifest write) | Vendored wheel integrity is trusted from the index at download time; expected SHA-256 values are recorded, not pinned and re-checked in source | yes |
| M-10 | Medium | Release integrity | `tools/build.py:29-30, 140-150` | Build packs whatever is under `addon/` and never verifies bundled models/runtime against `vendor_manifest.json`; baseline shipped a `models/ppocr_v3` pack with no manifest/notice entry | yes |
| L-1 | Low | Model selection | `modelPacks.py:203-229` | A selected-but-incomplete model directory silently falls back to a *different* pack while UI/speech still name the selected model | yes |
| L-2 | Low | Error reporting | `capture.py:535-541`; `tracker.py:507-522` | Memory watchdog silently disabled if `psutil` import fails; `_registerFailure(message)` discards the real reason, user only hears a generic message | yes |
| L-3 | Low | Settings UI | `ui/settingsPanel.py:393-400`; `engines/vendor.py:139-145` | "Re-detect" calls `vendor.reset()`, which only clears cached references, not `sys.modules`/DLL handles — it cannot recover from a failed import and reports stale state | no (rename/remove instead) |
| L-4 | Low | Config robustness | `config.py:84-100` | `_section()` swallows *every* exception and returns `{}`; `setValue()` then writes into a throw-away dict, so a broken config section silently discards settings | yes (narrow + log) |
| L-5 | Low | Editor preview | `editor.py:594-608, 621-645` | Generation-check → assignment race can leak a preview ONNX engine after the editor closed (VRAM retained until GC) | yes |
| L-6 | Low | Platform coupling | `capture.py:417-446` | Private NVDA capture helpers (`recogUi._captureImage`, `_captureWithWgc`) are used directly; guarded by fallbacks, but untested against future NVDA versions | no (monitor, runtime selftest covers) |

### H-1 — Tracker stop/start leaves two recognition loops (worst base-race in the add-on)

Evidence: `tracker.py:168-190` — `stop()` sets `_stop`, cancels the engine, `thread.join(timeout=5.0)`
(line 184) and then **unconditionally** clears `_thread`, closes `self._engine` (line 186) and sets
`_state = STATE_STOPPED` (187). `start()` (lines 135-166) calls `self._stop.clear()` (160) and replaces
`self._engine` (156). The worker (`_run`, lines 288-330) checks `while not self._stop.is_set()` (302),
reads the shared `self._engine` in `_tick` (392), and in its `finally` calls `self._closeEngine()`
(322) and overwrites `_state`/`_thread` (323-325). `applyScheme()` (252-265) is a normal user path that
does `stop()` → `start()` when the model/GPU setting changed.

Scenario: on a machine where the first DirectML/model load takes >5 s (cold driver, slow CPU, big
v6 pack), the user starts recognition and then presses `NVDA+Alt+PageDown`, saves the settings dialog,
or stops and immediately restarts. `stop()` times out, `start()` clears the shared event; the old
worker resumes from `prepare()`/`recognize()`, sees the event cleared at line 302 and becomes a second
recognition loop. Both loops share the deduper, speech config and stats; the old worker's `finally`
closes the **new** engine (line 322 → 549-556) and nulls `_thread`, so the next `stop()` cannot join
either worker. Symptoms: doubled CPU/GPU load, duplicated/interleaved speech, stop command that does
not stop, and an engine destroyed under a live session — a documented crash risk for the bundled
runtime (see the project's own note at `editor.py:626-628`).

Suggested fix: give each run an epoch/generation token and pass its own `threading.Event` and engine
into the worker (never clear a shared event); refuse or wait for `start()` while the previous thread is
alive; the worker closes only the engine it was given and only writes shared state when its epoch is
current; `stop()` must not set `STATE_STOPPED` while the thread is still alive. See §6 — this pattern
is already implemented in the in-progress tree and should be kept.

Worth fixing: **yes** — highest release risk, normal user action, recovery requires restarting NVDA.

### H-2 — `wx.CallLater` created from the OCR worker thread

Evidence: `tracker.py:452-479`. Replace-mode speech stores `_pendingSpeech` and creates
`self._speechCall = wx.CallLater(25, self._flushSpeech)` (line 464) on the worker thread; `stop()`
(line 175) calls `_cancelSpeech()` which runs `call.Stop()` (line 476) on the main thread. `wx.CallLater`
is a thin wrapper over `wx.Timer`; on MSW, timers live in one process-wide hidden window and a
process-wide static timer map (`wxWidgets 3.2.6 src/msw/timer.cpp`), and the wx docs only promise
thread safety for `wx.CallAfter`. NVDA's own `core.callLater` exists to marshal `wx.CallLater` through
`wx.CallAfter` when called from a background thread
([nvaccess/nvda@7599717](https://github.com/nvaccess/nvda/commit/759971758e4e640c4a2f8b4763de32eb26dd06b2);
the installed 2026.3 `core.pyc` still documents "This function can be safely called from any thread
once NVDA has been initialized").

Scenario: replace-mode subtitle bursts. Depending on which thread owns the wx timer window and on
timing, the 25 ms flush can be dropped (subtitle silently never spoken), fire on an unexpected thread,
or race `Stop()` from the main thread against timer-map insertion from the worker — in wx debug builds
this asserts; with the bundled runtime it can surface as `wx.Timer`/log errors and lost speech. It is
also exactly the kind of cross-thread timer ownership that randomly breaks after an unrelated NVDA
upgrade.

Suggested fix: never create/stop a `wx.CallLater` off the main thread. Either use `wx.CallAfter` with a
"pending" box + main-thread debounce, or use `core.callLater` (NVDA's documented thread-safe wrapper)
and keep `_speechCall` main-thread-only. §6: the in-progress tree already switched to `wx.CallAfter`;
keep that and add a regression test (fake worker thread + assert speech ordering/coalescing).

Worth fixing: **yes** — violates a platform contract, affects core speech behaviour, cheap fix.

### H-3 — Engine closed from the main thread while the worker may still be in `recognize()`

Evidence: `tracker.py:182-190` closes the engine after a 5 s join that may have timed out;
`engines/onnx_ppocr.py:418-423` (`close()` under `self._lock` sets `_det = None`, `_rec = None`,
`_characters = []`) while `recognize()` (430-438), `_detect()` (496), `_recognizeBox()` (523-527) read
those attributes without the lock. `engines/windows_ocr.py:143-153` tears the recognizer down on the
main thread while the worker is inside `recognize()` and may still be waiting in
`finished.wait(12)` (line 115); its timeout path then calls `self._recognizer.cancel()` (117) after
`close()` has set `_recognizer = None` → `AttributeError`.

Scenario: user presses stop (or changes model) exactly while a slow frame is being recognised (first
DirectML shader compile, 12 s Windows OCR stall, large detLimitSide). After the 5 s timeout the main
thread nulls the session objects. The worker's next attribute access raises `AttributeError`/produces
empty text; the tracker counts "recognition failures" and can announce "连续识别失败，已停止字幕识别"
although nothing is wrong with the model. In the Windows OCR path the user also gets a spurious error
and a stop that takes up to 12 s.

Suggested fix: ownership rule — only the worker thread may `close()` the engine, after its own
`recognize()` returned; `stop()` may only call `cancel()` (thread-safe by protocol). Because
`InferenceSession.run` is a native call, a timed-out join must not be followed by any engine teardown
(same reasoning as the project's own comment in `editor.py:626-628`). §6: the tracker half is already
fixed in the in-progress tree; the Windows OCR engine still needs the same "close on the recognising
thread" rule, plus polling `cancel()` during the 12 s wait.

Worth fixing: **yes** — silent wrong results, spurious stops, and native-session teardown races.

### H-4 — Preview/picker engines start without proving the tracker worker exited

Evidence: `__init__.py:637` stops the tracker and immediately creates the editor
(639-648); `RegionEditor.start()` launches `_startPreviewEngine()` which creates and prepares a second
ONNX engine in a new thread (`editor.py:597, 602, 618-619`). `script_pickRegion` does the same
(`__init__.py:756, 764, 772-794`). `_cancelPick()` (346-350) only bumps a generation and closes the
result window; it cannot cancel or join the picker thread/engine. The editor's own comment
(`editor.py:626-628`) states: "Two ONNX sessions loading and running at the same time crashed the
bundled runtime, so wait for the preview warm-up to finish first."

Scenario: the user opens the region editor or whole-window OCR while the tracker worker is still
inside a slow `recognize()` (H-1/H-3 window). `tracker.stop()` returns after 5 s, the editor/picker
thread starts a second engine and DirectML session; two sessions are loading/running simultaneously —
exactly the configuration the author already observed crashing. On 2–4 GB GPUs it can also simply OOM.
Whole-window OCR has an extra variant: stop the session mid-pick, then start recognising again — the
picker thread is still capturing (now with the Screen Curtain already restored, so it captures black
frames) and still holds a second engine.

Suggested fix: one owner per engine slot and a barrier between them: only start preview/picker after
the tracker reports "worker exited"; give the picker an engine handle so `_cancelPick()` can
`cancel()`/`close()` and join it; keep the "no two sessions" invariant in a small helper rather than
three ad-hoc call sites.

Worth fixing: **yes** — known native-crash configuration, normal user flow.

### H-5 — `join()` on NVDA's main thread freezes speech and UI

Evidence: `tracker.py:184` joins up to 5 s; `editor.py:180-186` calls `_stopPreviewEngine(wait=True)`
from `finish()`, which joins the warm-up thread up to 5 s (629) and the preview-run thread up to 5 s
(635); `__init__.py:142` stops the tracker during unload and `__init__.py:435` on session stop, both on
the main thread. `RegionEditor.finish()` is called from the editor window's key handling and from
`Plugin.terminate()`.

Scenario: user presses Escape/Enter to close the region editor while the 500 ms live-preview OCR is
running on a slow CPU (or terminates/unloads the add-on while it is running): NVDA's main thread is
blocked for up to 5–10 s (up to ~15 s during unload with tracker + editor). Speech stops, keys are
queued, and NVDA's watchdog logs a main-thread freeze; on NVDA shutdown this delays or prompts Force
Quit.

Suggested fix: no unbounded joins on the GUI thread. Cancel via engine `cancel()`/generation flag,
return immediately, and deliver completion through `wx.CallAfter`; if a synchronous wait is truly
needed, do it only from a worker and never from `terminate()`.

Worth fixing: **yes** — directly observable by users and by NVDA's watchdog.

### M-1 — Scheme import: no count/size bound, `MAX_SCHEMES` bypass

Evidence: `schemes.py:605-629` reads the whole file with `Path(path).read_text()` and
`json.loads`, then appends every valid scheme (line 625) with no `MAX_SCHEMES` check; only `add()`
(507-516) enforces the 100-scheme cap. `_load()` slices to `MAX_SCHEMES` (235) but does not bound the
file size.

Scenario: a user imports a shared "scheme pack" (the only untrusted file input the add-on has). A
file with 20k schemes or a 500 MB JSON makes the GUI block on parse, the list box re-render, and a
subsequent `store.save()` write a huge file; exported IDs/names stay in the JSON. This is a
denial-of-service of the settings UI, not code execution.

Suggested fix: `stat()` the file first (e.g. reject >1 MiB), cap the parsed list before iterating,
and apply `MAX_SCHEMES` in `importFrom` (the in-progress tree already caps the count; add the size
cap too).

Worth fixing: **yes** — cheap hardening of the only file-import path.

### M-2 — Imported `ignoreRegex` is unvalidated (ReDoS / silent disable)

Evidence: `schemes.py:141` stores `ignoreRegex` from any imported scheme (up to 500 chars);
`tracker._configureScheme()` compiles whatever it finds (`tracker.py:220-226`) and `_tick()`
applies `self._ignorePattern.search(text)` to every OCR result (line 404). A bad pattern is only
logged at debug level (`log.debug(f"… invalid ignoreRegex …")`, 226); the user gets no feedback.
The scheme editor (`ui/schemeDialog.py:568-618`) also never compiles/validates the regex.

Scenario: a shared scheme file (or a user typo) contains a catastrophic-backtracking pattern such as
`(a+)+$`. English subtitle text of a few hundred characters is enough to make `re.search` run for
minutes in the OCR worker: capture/OCR stalls, `stop()` times out (H-1/H-5 cascade), and the add-on
appears hung; the only recovery is killing NVDA. Conversely a plain typo (`[`) is silently ignored, so
the user believes an ignore rule is active while it is not.

Suggested fix: validate at import/edit time (`re.compile` in a `try`, show a message on failure), and
either reject constructs known to backtrack catastrophically or evaluate the pattern only against a
bounded string with a hard cost budget (the in-progress tree's `text[:1000]` slice reduces but does not
eliminate exponential behaviour). Do not silently disable an invalid rule.

Worth fixing: **yes** — security-relevant on the one untrusted input path, plus user confusion.

### M-3 — Corrupt/unreadable `schemes.json` silently resets all user schemes

Evidence: `schemes.py:293-300` catches any exception, copies the file to
`schemes.corrupt-<timestamp>.json`, calls `_resetToPresets()`, and sets `loadError` — but the corrupt
file is not renamed/removed, the reset state is not marked `migrated` (so it is not persisted), and the
only consumer is `__init__.py:107-108`, which writes one `log.warning`. The user hears nothing.

Scenario: a half-written `schemes.json` (power loss during save, antivirus partial write, disk
corruption) or a file with an invalid field. On every NVDA start the add-on silently shows only the
built-in presets; the user's schemes appear lost, the same corrupt file is copied again under a new
timestamp, and unless the user creates/edits a scheme nothing overwrites it — so the backup is never
surfaced and the failure repeats forever.

Suggested fix: rename the corrupt file aside (one backup, deterministic name), announce "方案文件损
坏，已备份为 …，已恢复内置方案" via `ui.message`, set `migrated = True` so the reset presets are
persisted, and keep the backup path for support.

Worth fixing: **yes** — user data appears lost without explanation.

### M-4 — Migration overwrites deliberately tuned de-duplication values

Evidence: `config.py:152-157` — when `tuningVersion < 2`, `changeThresholdPct` is set to 30,
`stableFrames` to 2 and `minChars` to 2 **without checking the stored value**, even though the same
docstring (140-149) promises "A stored value is only moved when it still equals the old default, so any
deliberate choice survives". Contrast the v3 block (158-166) and `schemes.py:256-260`, which correctly
test `== oldDefault`.

Scenario: a user who had customised the change threshold (e.g. 50 %) in an older version upgrades;
`tuningVersion` is absent, the unconditional block resets their scheme-relevant global tuning to the
new defaults, silently changing recognition behaviour. Because the block runs once and writes
`tuningVersion = 2`, the preference is gone.

Suggested fix: only migrate values that still equal the old default (as the v3 block already does), or
keep the global values untouched and let scheme values win. Add a unit test with a non-default stored
value.

Worth fixing: **yes** — silent preference loss on upgrade; trivial fix.

### M-5 — "Debug logging" setting is dead, and the documentation says it records results

Evidence: `config.py:72` defines `debugLog`, the panel writes it (`ui/settingsPanel.py:501`) and reads
it (332), `config.debugLogEnabled()` exists (`config.py:127-128`) but **is never called anywhere**;
`addon/doc/zh_CN/readme.html:172-173` tells the user it "records recognition timings and results in
the NVDA log". The only debug logging is unconditional `log.debug` for engine notes
(`tracker.py:400-401`).

Scenario: a user enables "调试日志" to report a problem, reproduces it, sends the NVDA log — and the
log contains nothing extra, so support cannot diagnose it. If the feature is implemented naively per
the documentation, it would also start logging recognised subtitle text, which is private content and
should never be written to the log by default.

Suggested fix: either implement it (`if cfg.debugLogEnabled(): log.debug(...)` for timings/paths, *not*
the recognised text; off by default) or remove the checkbox, the confspec key, the dead accessor, and
the readme bullets. Decide before 1.0.0 and keep settings/docs/tests in sync.

Worth fixing: **yes** — release docs promise a feature that does not exist.

### M-6 — Scheme save failures are silent; pending debounced save is dropped on terminate

Evidence: `SchemeStore.save()` returns `bool` and swallows `OSError` (`schemes.py:324-344`), but every
caller ignores the result (`__init__.py:203, 214, 223`); the debounced path schedules
`wx.CallLater(400, self._saveSchemesNow)` (210), and `terminate()` (111-120) **stops** the pending
call without flushing it.

Scenario: `%APPDATA%\nvda` is read-only/redirected to an unavailable network profile, or the disk is
full → the user edits a region/scheme, hears the normal confirmation, and the edit is gone after
restart. Even on a healthy disk, saving the editor and disabling the add-on/NVDA within 400 ms drops
the debounced save.

Suggested fix: check the return value and announce a failure (once, not per frame); flush a pending
save synchronously in `terminate()`/`_saveSchemesNow()`; consider a read-back or a warning when the
config directory is not writable.

Worth fixing: **yes** — silent data loss path with no user feedback.

### M-7 — `_vendor` import path and PATH mutation are process-global

Evidence: `engines/vendor.py:44-48` inserts `_vendor` at `sys.path[0]` permanently; 50-68 prepend the
vendor DLL directories to `os.environ["PATH"]` permanently; `importNumpy()`/`importOrt()` (82, 102)
prefer any already-imported `numpy`/`onnxruntime` in `sys.modules`, else import the bundled copy by
name.

Scenario: NVDA runs one Python process for all add-ons. If another add-on imports `numpy` first, the
bundled runtime silently uses that version (ABI/behaviour mismatch risk); if subtitleOCR imports its
bundled numpy 2.1.3 first, every later add-on `import numpy` gets 2.1.3, and add-ons written against
numpy 1.x can crash (many 1.x APIs were removed in 2.0). PATH pollution is inherited by any process
those add-ons spawn.

Suggested fix: scope the `sys.path` change to the import call (insert, import, remove), keep
`add_dll_directory` handles (no PATH mutation), and document the numpy version contract for other
add-on authors; if possible, import via a private module name to avoid `sys.modules` collisions (or
reject a foreign already-loaded runtime with a clear message).

Worth fixing: **yes** — cross-add-on interference is a real NVDA support issue and should be decided
before 1.0.0.

### M-8 — Windows OCR stop/close path

Evidence: `engines/windows_ocr.py:103-118` — `recognize()` calls the NVDA recognizer and waits up to
`RECOGNITION_TIMEOUT_S = 12 s` (28, 115); `cancel()` only sets an event and calls
`recognizer.cancel()` (135-141); `close()` (143-153) runs `uninitRecognizer`/`terminate` if present
(absent in NVDA 2026.3, where the handle is released by the wrapper) and clears `_recognizer`. The
tracker's stop join is only 5 s (`tracker.py:184`), and `close()` may be called from the main thread
while the worker is still in `recognize()` (H-3), after which the timeout branch dereferences
`self._recognizer` (117) → `AttributeError`.

Scenario: a user with Windows OCR active stops recognition while the engine is slow to answer (cold
UWP OCR, large region): stop returns after 5 s, the add-on tears the recognizer down, then the worker's
12 s timeout fires and fails with `AttributeError`; the user hears a spurious failure and the stop is
delayed by the remaining wait. Repeated stop/start can call `recognize()` again while the previous UWP
operation has not returned.

Suggested fix: keep the recognizer alive until `recognize()` returns (close only on the worker); wait
in short slices and check `self._cancel` instead of one 12 s `wait`; serialise recognizes (do not start
a new one while a previous callback is outstanding).

Worth fixing: **yes** — slow, noisy stop path on the Windows OCR model.

### M-9 — Build/fetch supply chain: wheel hashes are trusted-on-first-download

Evidence: `tools/fetch_vendor.py` `VENDOR_PACKAGES` pins package names/versions but not SHA-256;
`ensure_wheel()`/`download()` verify against the digest supplied by the *same* PyPI JSON response (or
the mirror/pip path), and `vendor_manifest.json` is written from the downloaded bytes afterwards. Model
files, by contrast, are pinned with constants and verified (good).

Scenario: a compromised PyPI account/project, a typosquat, or a compromised mirror (the script
deliberately falls back to a mirror) delivers a different wheel for the pinned version; the build
verifies the malicious wheel against the attacker's own digest and ships an altered
`onnxruntime`/`numpy` DLL/binary into the add-on. This is maintainer-side, not an end-user attack, but
it is the last line of defence for a 1.0.0 release artifact.

Suggested fix: put the expected wheel SHA-256 constants in `fetch_vendor.py` (like the model
digests), verify before extraction, and have `build.py` re-verify `vendor_manifest.json` against the
shipped files.

Worth fixing: **yes** — release-integrity, cheap, and matches the existing model-file practice.

### M-10 — Build packs unverified contents; model/provenance drift went unnoticed

Evidence: `tools/build.py:29-30` excludes only `.pyc/.po/.log/.part` and cache dirs; `collect_files()`
(140-150) zips everything else under `addon/`; `report_assets()` only prints sizes and `build.py` never
runs the `fetch_vendor.py --check` logic. Baseline 0.9.4 shipped `models/ppocr_v3/**` although
`vendor_manifest.json` had no `ppocr_v3` entry and both `THIRD_PARTY_NOTICES.md` and
`addon/manifest.ini`/readme described only three packs — i.e. a redistributed model with no recorded
provenance/notice, and a user-visible fourth model contradicting the docs.

Scenario: a stale/tampered/partial model directory under `addon/models` (or a leftover generated file)
is shipped silently; for 1.0.0 the planned PP-OCRv3 removal could leave its 13 MB of files in the
package while docs say three packs. There is no automated invariant tying `modelPacks.MODELS`,
`models/`, `vendor_manifest.json`, `THIRD_PARTY_NOTICES.md` and the readme together.

Suggested fix: in `build.py`, verify every file listed in `vendor_manifest.json` (SHA-256/size) and
that `models/` contains exactly the packs listed there; use an allow-list (or at least a deny-list of
schemes/config/log/test artifacts) for packaging; add a test asserting the four inventories agree.

Worth fixing: **yes** — release artifact integrity; the v3 case already proved the drift.

### L-1 — Silent fallback to a different model pack

Evidence: `modelPacks.py:203-229` — if the selected pack's three files are incomplete, `directory()`
loops over the other packs and returns any complete one; `OnnxPpocrEngine.isAvailable()` therefore
returns usable and the engine runs a different model than configured, while `describe()`/UI still name
the selected pack.

Scenario: a partial download/upgrade leaves `models/ppocr_v6/rec.onnx` missing → the add-on runs v5
and announces "当前模型：百度OCR 6.0"; accuracy/speed comparisons the user makes are invalid and no
error is surfaced.

Suggested fix: return `None` with a clear reason when the *selected* pack is incomplete (the UI already
has a status line/announcement path), and only fall back when the selected pack is not bundled at all
(build-time decision), announcing the substitution.

Worth fixing: **yes** — small fix, prevents wrong-model confusion.

### L-2 — Failure reporting hides the actual cause; memory watchdog can silently vanish

Evidence: `capture.processMemoryMb()` (535-541) returns `0.0` on any exception (including missing
`psutil`) and `tracker._checkMemory()` only acts `if usage and usage > limit` (513) — so the memory
guard silently stops working; `_registerFailure(message)` (518-522) ignores its `message` parameter
and the final announcement is always the generic "连续识别失败，已停止字幕识别". All capture-backend
and OCR errors land in `log.exception` only.

Scenario: the user's problem is a failing capture backend (protected content, WGC failure) or an ONNX
error; after three frames recognition stops with a generic message, and the actual cause is only in
the NVDA log — a blind user cannot retrieve it. If `psutil` were ever unavailable, the documented
memory limit simply does nothing.

Suggested fix: log a one-time warning when `psutil`/memory measurement is unavailable; keep the last
failure reason (`self._lastFailure = str(error)`) and speak it once ("连续识别失败：…，已停止") — the
reason strings are short and safe; optionally include the capture backend note from `capture.notes`.

Worth fixing: **yes** — small change with direct support value.

### L-3 — "Re-detect" cannot actually reset the runtime

Evidence: `ui/settingsPanel._onDetect` (393-400) calls `engines.vendor.reset()`, but `vendor.reset()`
(139-145) only clears the cached module references and the error string; `sys.modules`, the
`add_dll_directory` handles and PATH stay as they were. The providers list and `_error` therefore
reflect the original import attempt, not a fresh check.

Scenario: a user with GPU acceleration selects "开", gets a failure, installs/updates a GPU driver, and
presses "重新检测"; the panel can still report the stale failure/provider list until NVDA restarts.

Suggested fix: either implement a real re-check (file checks + `ort.get_available_providers()` are
cheap and can be re-run without a full module re-import; clear `_error` and re-run the same checks) or
rename the button to "检查当前状态" and drop the misleading reset; document that a driver update needs
an NVDA restart.

Worth fixing: **no** — cosmetic/misleading rather than harmful; pick one when touching the GPU rework.

### L-4 — `config._section()` swallows every error and `setValue()` can no-op

Evidence: `config.py:84-90` catches `Exception` and returns `{}`; `setValue()` (97-99) writes into that
dictionary, which is thrown away if the section could not be read. No log, no exception.

Scenario: a failed profile migration/ConfigManager error leaves the section unreadable for a session;
the settings dialog saves model/GPU/tuning values into the throw-away dict, the session behaves as if
saved (in-memory reads still fall back), and after restart the old values return. The failure is
invisible even in the log because nothing is logged.

Suggested fix: catch only the expected exception (`KeyError`/section-missing) and log any other one at
debug/warning; make `setValue()` detect the `_section()` fallback (or have `_section()` return a
marked object) and log at least once per session.

Worth fixing: **yes** — cheap, and silent config loss is exactly what migrations must not do.

### L-5 — Preview engine leak race on editor close

Evidence: `editor.py:594-608` — the warm-up thread checks `generation == self._previewGeneration`
(603) and then assigns `self._previewEngine = engine` (606); `_stopPreviewEngine()` (621-645) bumps the
generation (622) and later reads `self._previewEngine` (638) and closes it if non-`None`. A thread
switch between lines 603 and 606 (or after 606 but before `_stopPreviewEngine` reads it) lets the
engine be stored after the stop path already read `None`; the session is then never closed explicitly.

Scenario: user closes the region editor exactly while the preview engine is finishing its warm-up on a
slow machine; the ONNX/DirectML session and its VRAM stay allocated until the editor object is garbage
collected (undetermined; on a low-VRAM GPU this can contribute to a later session failing).

Suggested fix: after assigning the engine, re-check `generation`/`self._active` and close immediately
if stale; or protect `_previewEngine`/generation with a small lock; make `_stopPreviewEngine` always
own any engine that appears after it ran (e.g. schedule a final close on the worker side).

Worth fixing: **yes** — cheap, prevents GPU-memory retention; only affects the editor.

### L-6 — Reliance on private NVDA capture helpers

Evidence: `capture.py:417-446` uses `contentRecog.recogUi._captureImage` / `_captureWithWgc` (private,
underscore-prefixed) and `screenBitmap.ScreenBitmap`; both exist in NVDA 2026.3 and are guarded by
try/`notes`/fallbacks, and the runtime self-test exercises the real capture path.

Scenario: a future NVDA change to the private signatures would not crash (fallbacks exist) but would
silently degrade to slower/less accurate capture (screenBitmap/Pillow, no WGC/curtain handling). This
is acceptable for a 2026.1+ add-on, but the fallback path should be visible.

Suggested fix: no code change required now; log a one-time info/debug when the private hooks are
missing, and keep the runtime self-test's capture assertion. Revisit at each NVDA release.

Worth fixing: **no** — accepted risk, documented fallbacks, covered by the runtime test.

## 3. Top actionable list (recommended order for 1.0.0)

1. **Keep the in-progress tracker epoch/ownership fix** and finish it: `start()` must not proceed while
   the previous worker thread is alive; worker closes only its own engine; no shared-event clearing
   (H-1).
2. **Never create/stop `wx.CallLater` on the OCR worker**; use `wx.CallAfter`/`core.callLater` and keep
   speech state main-thread-only (H-2).
3. **One owner per engine**: only the recognising thread closes an engine; `stop()` may only `cancel()`
   (H-3, M-8).
4. **Serialise tracker/editor/picker engine starts** behind a "worker exited" barrier; make the
   whole-window picker cancellable and joined on stop (H-4).
5. **Remove 5–10 s `join()` calls from the main thread**, including `terminate()`; use async completion
   (H-5).
6. **Harden scheme import**: file-size cap, count cap (already partially done), regex compile
   validation with user feedback (M-1, M-2).
7. **Fix recovery/persistence**: quarantine + announce corrupt `schemes.json`; check `save()` results;
   flush the debounced save on terminate (M-3, M-6).
8. **Fix migration and the dead setting**: only move untouched old defaults; implement or remove
   `debugLog` and align the readme (M-4, M-5).
9. **Decide the bundled-runtime contract**: scope `sys.path`, drop the PATH mutation, pin wheel hashes
   in `fetch_vendor.py`, verify `vendor_manifest.json` at build time (M-7, M-9, M-10).
10. **Fill the test gaps in §5** before 1.0.0, especially lifecycle/concurrency, GPU fallback, reward
    asset, and v3-removal invariants.

## 4. Things that look suspicious but are actually fine

* **`wx.CallAfter` from the OCR worker** (`_announce`, `_notifyFinished`, queue-mode speech) — this is
  the documented thread-safe way to touch the GUI/speech layer from a non-GUI thread; the problem is
  only `wx.CallLater` (H-2).
* **`wx.CallLater` in `__init__.py:210, 318` and `editor.py:658`** — these are created only from GUI
  events on the main thread (debounced save, overlay auto-hide, preview delay) and are correctly
  `Stop()`ped before re-arming; they are not the H-2 pattern.
* **Raw `user32`/`kernel32` `ctypes` calls from the worker** and the per-thread
  `SetThreadDpiAwarenessContext` — Win32 window queries are thread-safe, and the per-thread
  PMv2 context is exactly what keeps physical-pixel geometry consistent at 125–200 % scaling.
* **`ctypes.cast(<int>, POINTER(c_ubyte))`** in `fingerprint.py:91` / `capture.py` — valid; verified
  with the project's Python that `ctypes.cast` accepts an integer address and that
  `numpy.ctypeslib.as_array` yields a 2-D view of the nested `RGBQUAD` grid (the pixel conversion path
  is not a bug).
* **Scheme files cannot redirect the model path or execute code**: `normalizeScheme()`
  (`schemes.py:116-148`) copies only whitelisted fields, `importFrom()` drops `customModelDir`, and the
  add-on contains no `eval`/`exec`/`pickle`/`yaml`/`subprocess`/network call (verified by grep).
  `customModelDir` is only settable from local config/settings.
* **ONNX runtime custom-model loading is data, not code**: `OnnxPpocrEngine` only creates
  `InferenceSession` with the default providers and registers no custom-op library; a hostile model can
  waste memory/time (and hit ORT parser bugs) but cannot execute Python. The folder is explicitly
  chosen by the local user.
* **`_vendor` DLL directories and bundled numpy/onnxruntime** — the add-on is fully offline; the
  wheels/models are pinned artifacts fetched at build time (the *process-global* side effects are M-7,
  but the mechanism itself is required for a self-contained runtime).
* **Screen Curtain suspend/restore** via `screenCurtain.screenCurtain.enable/disable(persist=False)` —
  matches the NVDA 2026.3 API and never persists a change to the user's setting; the guard also
  verifies `enabled` after disable and announces restoration failure.
* **Windows OCR on a worker thread** — NVDA's `contentRecog.uwpOcr.UwpOcr` is the same API NVDA's own
  content-recognition feature uses from a background thread; `UwpOcr(language)`,
  `recognize(pixels, imageInfo, callback)` and `cancel()` all exist in 2026.3, and the add-on already
  avoids modal dialogs. The issues are its timeout/close handling (M-8), not the use of the API.
* **Pillow and psutil are not vendored** — both are actually shipped by NVDA 2026.3
  (`PIL._imaging.pyd`, `psutil._psutil_windows.pyd`); `THIRD_PARTY_NOTICES.md` documents that Pillow is
  provided by NVDA, and `psutil` is only used for the optional memory check.
* **`QR`/donation asset handling** (new, in progress): the planned design embeds a compressed PNG and
  verifies SHA-256/size/dimensions with a bounded decompression before displaying — that is the right
  shape; the remaining work is test coverage (§5) and a spoken open/close hint, not security.
* **No `installTasks`/install-time code** in the add-on package; the build/install scripts under
  `tools/` are developer tools and are not shipped in the `.nvda-addon`.

## 5. Test gaps relevant to the 1.0.0 changes

The offline tests are a bespoke `check()` script (not pytest/unittest) with NVDA stubs; the runtime
suite (`tests/nvda_selftest`, `tests/run_selftest.ps1`) needs a local NVDA 2026.x install. A real gap is
that **nothing in the baseline suite exercises the concurrency/lifecycle code that the 1.0.0 work is
changing**.

1. **Tracker lifecycle/concurrency (highest priority, ties to H-1/H-3/H-5 and the GPU rework).** Add
   deterministic tests with a fake engine whose `prepare()`/`recognize()` can be blocked by events:
   `start→stop→start` while `prepare()` is blocked must never produce two live workers; `stop()`
   during `recognize()` must leave the engine owned by the worker; exactly one engine must be closed
   per run; `applyScheme()` on a running tracker must not reset a worker's stop event; speech must be
   delivered at most once per subtitle and in order. Current WIP adds a `testTrackerLifecycle`
   (`tests/test_module_load.py:1232+`) — extend it to the stop-timeout and restart cases rather than
   the happy path only.
2. **PP-OCRv3 removal invariants.** Baseline tests hard-coded v3 as offered; the in-progress tests
   already assert its absence (`test_module_load.py:383-394, 1095-1104`, runtime `tsSelftest.py:311`).
   Add one invariant test that `modelPacks.MODELS` ids, `models/` directories,
   `vendor_manifest.json["models"]`, `THIRD_PARTY_NOTICES.md` and the readmes describe the same set,
   plus a config-migration test for `modelPack == "ppocr_v3"` → default (there is a migration test now;
   assert it in the same run as the model list).
3. **GPU acceleration rework.** Existing tests cover `chooseRecognitionDevice`/planned runtime
   descriptions but not the failure paths: `gpuMode=on` with no `DmlExecutionProvider` must refuse with
   a clear message; DirectML session creation failure under `auto` must fall back to CPU exactly once
   and be announced; `cancel()` during session creation; provider list changing between
   settings-save and engine restart. Mock `vendor`/`onnxruntime` (the current tests already monkey-patch
   `vendor.availableProviders`) instead of needing a real GPU.
4. **Reward/donation window.** The new `ui/reward.py` + `rewardData.py` are genuinely testable
   offline: corrupt/replaced payload (done at `test_module_load.py:1155-1170`), wrong size/IHDR,
   zlib-bomb bounds, and malformed metadata constants. Add a runtime selftest step that opens and closes
   the window (focus returns to the settings dialog, window destroyed, no pending timer/`Destroy()`
   errors) and one that unloads the add-on while it is open (`closeRewardWindow()` path in
   `Plugin.terminate`).
5. **Scheme import/fuzz and corrupted-file recovery.** No baseline tests for: >100 imported schemes,
   oversized JSON, catastrophic/invalid `ignoreRegex`, empty/duplicate ids, corrupt `schemes.json`
   recovery (backup created, presets restored, reset persisted, no repeat next start), `save()`
   failure handling. These are the untrusted-input paths and should be table-driven.
6. **Editor preview lifecycle.** No test that closing the editor during warm-up leaves zero live
   engines, or that `finish()` does not block the caller for 5–10 s (can be asserted with a fake
   engine/clock or by measuring join timeouts in the runtime selftest). This is the area H-4/H-5 target.
7. **Windows OCR timeout/cancel.** Add a fake `uwpOcr` module to the stubs and test: late callback after
   timeout, `cancel()` during wait, `close()` while a callback is outstanding (must not raise), and the
   stop path taking <1 s. This protects the M-8 fix.

Additionally, wire `tools/fetch_vendor.py --check` (or equivalent digest verification) and the new
reward-asset check into `tools/build.py` so a release build cannot silently ship mismatched
models/runtime/image, and run `tests/run_selftest.ps1` on the release NVDA version as part of the
release checklist.

## 6. Status in the in-progress 1.0.0 tree (appendix, not part of the baseline findings)

The working tree changed while this review was running. Verified state at 2026-12-05 12:31 (by reading
the current files, not by diffing a commit):

| Baseline finding | Current in-progress tree |
| --- | --- |
| H-1 tracker epoch/ownership | **Addressed in code**: `Tracker.start()` creates a per-run `threading.Event` and `_generation`; `_run(engine, stopEvent, generation)` closes only its own engine and only touches shared state when `generation == self._generation`; `_tick(engine)` uses the owned engine. **Residual:** `start()` still does not wait for/refuse an older live thread, so a timed-out `stop()` + restart can still briefly have two engines (H-4) and the H-5 join remains. |
| H-2 `wx.CallLater` from worker | **Addressed in code**: `_queueSpeech`/`_flushSpeech` now use `wx.CallAfter` only (see the docstring at `tracker.py:501-509` current). Keep it; add the regression test. |
| H-3 close vs run (tracker) | **Addressed for the tracker** (worker-owned engine close). **Still open for Windows OCR** (`engines/windows_ocr.py` unchanged from baseline: 12 s wait, recognizer torn down while a callback may be pending). |
| H-4 two engines (preview/picker) | **Still open**: `_cancelPick()` still cannot cancel/join the picker thread/engine; the editor still starts its preview engine immediately after `tracker.stop()` (5 s timeout) with only join-based mitigation. |
| H-5 main-thread joins | **Still open**: `tracker.stop()` join(5 s) and `editor._stopPreviewEngine(wait=True)` join(5 s)+join(5 s) remain on the GUI thread. |
| M-1 unlimited scheme import | **Partially addressed**: import now caps iterations/`MAX_SCHEMES` (current `schemes.py:631-634`); no file-size cap yet. |
| M-2 ReDoS | **Partially mitigated**: regex is applied to `text[:1000]` (current `tracker.py:467`) but not validated; catastrophic patterns are still exponential. |
| M-3 corrupt schemes recovery | unchanged |
| M-4 migration overwrite | unchanged (baseline block still present; v3 migration was added around it) |
| M-5 dead `debugLog` | unchanged |
| M-6 silent save failure | unchanged |
| M-7 vendor global state | unchanged |
| M-9/M-10 supply chain/build integrity | in progress: `build.py` now verifies the embedded reward image, v3 files/docs were removed and `vendor_manifest.json` now lists only v4/v5/v6. Wheel hashes are still not pinned in `fetch_vendor.py`; build still does not verify models against the manifest. |
| L-1…L-6 | unchanged (except `vendor_manifest`/`models` cleanup removes the shipped-but-unmanifested v3 pack, which was the concrete instance of M-10) |

Also note: the working-tree `addon/manifest.ini` currently says `version = 0.9.5` while the release
target is 1.0.0; the config/model docstrings also mention 0.9.5. That is expected while work is in
flight, but the version/changelog files must be unified before building the release artifact.

## 7. Residual risks / limitations of this review

* This is a static review. No NVDA/add-on instance was executed, no screen capture or ONNX inference was
  run; the runtime self-test (`tests/run_selftest.ps1`) was not executed. Findings are based on code and
  documented platform contracts; probability statements (e.g. "join may time out") should be verified on
  a slow/GPU machine during release testing.
* Third-party `_vendor/**` code was not audited line by line; its integrity depends on the pinned
  wheels and the recorded digests (see M-9/M-10).
* The in-progress 1.0.0 changes were reviewed only at the integration boundaries named in §6; new code
  added after 12:31 (including further reward-window work and tests) is outside this baseline.
