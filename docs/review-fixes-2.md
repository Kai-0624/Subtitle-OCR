# subtitleOCR 0.9.5 第三轮复审（聚焦 N-1..N-5 与已接受 Low 项）

- 复审时间：2026-12-05 14:27 +08:00（Asia/Shanghai）
- 复审范围：仅验证第二轮报告 `docs/review-fixes.md` 的 N-1..N-5 修复与已接受 Low 项；不做全量重审，不重复基线矩阵。
- 复审对象：未提交工作树（项目无 VCS），`addon/manifest.ini` 版本 0.9.5。所有行号为当前工作树行号。
- 复审方式：只读走查；**未运行任何测试/运行时自测**（lead 正在运行）；仅对 45 个第一方 `.py` 做语法编译（2026-12-05 14:25:52，0 错误）。未修改源码。
- 工作树快照：本轮引用文件见附录；13:56–14:21 之间 N-1..N-5 与 Low 项均有改动，本文按当前版本复核。

## 结论

**GATE FAIL**：N-2、N-3、N-4、N-5 已闭环；Low 项基本落实；但 **N-1 只算 PARTIAL**——editor 预览屏障在实现上失效（`previewAlive` 永远为 False），且 editor 与 picker 之间仍存在未加锁的引擎重叠路径。N-1 是上一轮明确的 0.9.5 gate，故本轮静态 gate 不通过。

未发现除 N-1 以外的新 High/Medium；N-2..N-5 的残余均为 Low（见 §3）。

## 1. 逐项结论

| 编号 | 第二轮严重度 | 本轮结论 | 关键证据（当前工作树） | 一句话理由 |
| --- | --- | --- | --- | --- |
| N-1 双引擎窗口 | High | **PARTIAL（GATE 未过）** | `editor.py:169-179`、`648-669`、`198-215`；`__init__.py:422-438`、`480-488`、`730-759`；`editor.py:395-404` | `previewAlive` 依据的线程引用在 `_stopPreviewEngine` 里先被置 None，`finish()` 回调后插件永远读到 False，等待/重试屏障不生效；另有 editor 无视 `_pickerBusy`、editor 内 `refreshFromScheme` 两个残留重叠窗口（详见 §2） |
| N-2 refused-start 死胡同 | Medium | **CLOSED** | `__init__.py:503-524`（3×350 ms 重试）、`275-291`（apply 路径重试）、`490-501`（`_abandonSession` 不再二次 join）、`754-759`/`891-900`（editor/picker 改用 abandon） | 旧 worker 存活时不再静默结束会话，也不再二次 `tracker.stop()`；残余仅是重试期间可能重复播报“请稍候”（Low） |
| N-3 GPU 冻结检测器形状 | Medium | **CLOSED** | `engines/onnx_ppocr.py:286-313`（`detectorShapeChanged`，宽高比 >15% 或面积 >1.6×）、`821-839`（`_detect` 使用判定）、`681-699`（`_rebuildDetector` 在 `recognize` 的 `_runLock` 内，失败降级 CPU）、`751-752` | 形状变化会重建 DirectML 检测器，失败则 CPU 回退；窗口缩放失真路径已消除 |
| N-4 恢复覆盖好备份 | Medium | **CLOSED** | `schemes.py:303-327`（先复制时间戳备份、`unlink` 损坏文件再 `save()`；save 失败仅警告）、`351-366`（`save` 的 `.bak` 轮转保持原语义） | 恢复时 `save()` 不再把损坏文件写成 `.json.bak`，上一份好备份得以保留 |
| N-5 运行库诊断失真 | Medium | **CLOSED** | `engines/vendor.py:154-162`（`availableProviders` 抛 `VendorError`）、`engines/onnx_ppocr.py:428-438`（GPU=开报真实加载错误）、`441-448`、`508-528`（`_resolveDml` 翻译为 `EngineUnavailable`）、`engines/__init__.py:100-121`（planned 描述安全降级）、`engines/vendor.py:170-187`（status 收集 error）、`ui/settingsPanel.py:436-447`（重新检测捕获并记录） | GPU=开时不再错报“显卡不支持”；各 UI/规划入口均安全降级 |

## 2. N-1：为什么仍是 PARTIAL（必需修复）

### 2.1 editor 预览屏障失效（核心问题）

- `editor.py:169-179` 的 `previewAlive` 只检查 `self._previewThread` / `self._previewRunThread`：
  ```python
  for worker in (self._previewThread, self._previewRunThread):
      if worker is not None and worker.is_alive():
          return True
  ```
- 但 `finish()`（`editor.py:198-215`）先调用 `_stopPreviewEngine(wait=True)`，而 `_stopPreviewEngine`（`editor.py:648-669`）在 join 之前/同时就把两个属性清空：
  ```python
  thread, self._previewThread = self._previewThread, None
  runThread, self._previewRunThread = self._previewRunThread, None
  ...
  worker.join(timeout=PREVIEW_JOIN_TIMEOUT_S)   # 各 2 s；超时后线程仍存活
  ```
  join 超时后线程继续在 `prepare()`/`recognize()` 中运行，但属性已是 None，`previewAlive` 永远返回 False。
- 插件 `_onEditorFinished`（`__init__.py:422-438`）在 `editor.previewAlive` 为 False 时立即 `_resumeRecognition()`（`503-524`）→ tracker 新引擎 `prepare()` 与旧预览线程的引擎并行。
- 这正是第二轮 N-1 的场景 A：GPU 首次 DirectML 编译/校准超过 2 s 时，关闭编辑器即触发两个 ONNX 会话同时加载；`_scheduleEditorResume`/`_checkEditorResume`（`__init__.py:471-488`，12×300 ms）因此**永远走不到**（其实是第一次就误判为“已安静”）。

**修复建议（任选其一，二选一即可）**
1. `_stopPreviewEngine` 保留存活线程引用（例如新增 `self._previewWorkers` 列表，先 join 再决定是否清空；属性清空但列表保留 alive 线程），`previewAlive` 检查该列表；或
2. `finish()` 在 join 后计算 `self._previewAlive = any(w.is_alive())` 并让 `previewAlive` 返回该缓存值；或把 `alive` 作为 `finish()` 回调参数/由 `_stopPreviewEngine` 返回给插件，插件按返回值调度 resume。

### 2.2 `_startEditor` 无视图窗取词仍在运行

- `__init__.py:730-759` 的 `_startEditor` 只做 `_cancelPick()`（`408-411`，仅 generation++/关结果窗），然后 `tracker.stop()` 并检查 `tracker.workerAlive`；**没有检查 `_pickerBusy`**。
- 整窗取词 worker（`__init__.py:908-929`）在 `_pickerBusy=True` 期间可能仍在 `engine.prepare()`/`recognize()`；此时用户按“进入区域编辑”（`script_editRegion`，`721-728`）→ `_startEditor` 取消旧结果但启动新的 editor 预览引擎 → 两个引擎并行。
- 这是 N-1 场景 B 的未覆盖分支（`_stopSession`/`script_toggleRecognition` 已在 busy 时拒绝启动，但 editor 路径漏了）。

**修复建议**：`_startEditor` 开头检查 `_pickerBusy`，播报“正在识别整个窗口，请稍候”并 return；或把 editor 启动排到 `_onPickerReady`（引擎关闭、busy 清零）之后。

### 2.3 editor 自己的 `refreshFromScheme` 也会重叠预览

- `editor.py:395-404` 在模型/GPU 变化时 `_stopPreviewEngine(wait=True)` 后立即 `_startPreviewEngine()`。
- 同 §2.1：`_stopPreviewEngine` 的 join 上限 2 s，超时后旧预览线程仍可能在 `prepare()`；由于属性已清空，`_startPreviewEngine` 的入口检查（`editor.py:606`：`if self._previewThread is not None ...`）看不到它，直接又建一个预览引擎 → 两个预览引擎并行。
- 场景：编辑器中切换模型/改 GPU 设置（或方案刷新）且冷启动 DirectML >2 s。

**修复建议**：与 §2.1 同一套“存活线程登记”，`_startPreviewEngine` 在存在存活旧 worker 时等待/延后启动。

### 2.4 补充：`_checkEditorResume` 不检查新 editor

- `__init__.py:480-488` 的 `_checkEditorResume` 只检查 `_sessionActive`/`_suppressAutoResume` 和 `_lastEditor.previewAlive`，不检查 `self.editor` 是否又处于 active。
- 关掉编辑器后在 300 ms 内再次打开编辑器（按键可达），旧 `_lastEditor` 的 resume 定时器可能在新 editor 预览引擎准备期间启动 tracker。修好 §2.1 后这是次生竞态，建议一并加 `if self.editor is not None and self.editor.active: return`（或取消定时器）。

**N-1 结论**：主修复方向正确（插件侧等待、picker 取消语义、refused-start 改 abandon），但 editor 侧的“存活判定”没有真正接上，且两条 editor 入口没有统一资源槽；按第二轮定义的 gate 标准 **不能判 CLOSED**。

## 3. N-2..N-5 与 Low 项核对细节（均无 High/Medium 新问题）

### N-2（CLOSED）
- `_resumeRecognition(attempt)`：`tracker.start()` 返回 False 且 `workerAlive` 时 350 ms×3 重试，之后 `_abandonSession()` + 播报（`__init__.py:503-524`）。
- `_applyToTracker`：applyScheme 触发重启且 workerAlive 时走 `_resumeRecognition(0)`（`275-291`）。
- `_abandonSession`：只清会话/幕帘，不再 `tracker.stop()`（`490-501`）；editor barrier（`754-759`）与 picker barrier（`891-900`）改用它，消除了二次 3 s GUI join。
- 残余 Low：重试期间 `tracker.start` 每次拒绝都播报“正在停止上一次识别，请稍候再试”，可能连播 3–4 次，之后又播报同一句；建议只在第一次/最终放弃时播报。

### N-3（CLOSED）
- `detectorShapeChanged`（`onnx_ppocr.py:286-313`）：宽高比偏差 >15% 或面积比 >1.6 判定需重建；小变化不重建。
- `_detect`（`821-839`）：DML 下形状变化调用 `_rebuildDetector`；重建后使用新 `_detShape`。
- `_rebuildDetector`（`681-699`）：创建 DML 检测器并编译；任何异常降级为 CPU 检测器（`_detDml=False`）。
- 调用时机：`recognize` 已持 `_runLock`（`751-752`），重建与推理互斥；`close()` 仍用同一把锁（2 s）。
- 测试已覆盖：`tests/test_module_load.py:1337-1346`（小变化不重建、宽高比变化重建、面积变化重建）。
- 残余 Low：① 极少数首次帧无 `setCaptureSize` 提示时会经 `_rebuildDetector` 重建（会话被创建两次而非在已有 session 上编译），仅首帧一次开销；② 重建失败转 CPU 时没有给用户提示（`runtimeDescription` 会如实显示 CPU，但用户可能不会主动查看）。

### N-4（CLOSED）
- `schemes.py:303-327`：损坏路径先 `copyfile` 到 `schemes.corrupt-<ts>.json`，再 `self.path.unlink()`，然后 `save()`；save 失败 `log.warning`。由于 `save()` 轮转 `.bak` 时源文件已不存在，上一份好 `schemes.json.bak` 不再被损坏内容覆盖。
- 残余 Low：若第一步 `copyfile` 失败（磁盘问题），代码不会 unlink，随后 `save()` 仍可能把损坏文件复制成 `.bak`；但此时备份本身已不可得，属降级路径。
- **测试缺口**：`tests/test_module_load.py:1041-1063` 仍只验证“备份存在 + 持久化”，未断言 `.bak` 保留旧内容。

### N-5（CLOSED）
- `vendor.availableProviders()` 现在抛 `VendorError`（`vendor.py:154-162`）；`status()` 捕获并填 `error`（`170-187`）。
- onnx：
  - `isAvailable()` GPU=开时捕获 `VendorError` 并报“无法加载显卡运行库：{error}”（`onnx_ppocr.py:428-438`）；
  - `prepare()` 把 numpy/onnxruntime 导入失败翻译成 `EngineUnavailable`（`441-448`）；
  - `_resolveDml()` 区分 GPU=开/自动的失败文案（`508-528`）；
  - `runtimeDescription()` 未 prepare 时捕获 `VendorError` 并回退 CPU（`730-745`）。
- `plannedRuntimeDescription` 捕获 `VendorError` 返回 CPU（`engines/__init__.py:113-118`）；settings “重新检测”捕获并记录错误（`ui/settingsPanel.py:436-447`）。
- 残余 Low：GPU=自动/关时 `isAvailable()` 仍只查文件存在，“重新检测”可能报“可用/CPU”，真正 start 时才在 worker 播报加载失败（`_statusText` `369-397` 也未显示 `vendor.status()["error"]`）。不影响本轮 gate。

### 第二轮 Low 项
| Low 项 | 状态 | 证据 |
| --- | --- | --- |
| 打赏窗口在停止/开始识别时关闭 | CLOSED | `__init__.py:529`（_stopSession）、`596`（script_toggleRecognition）、`184`（terminate） |
| readme 调试日志隐私句 | CLOSED | `addon/doc/zh_CN/readme.html:172`、`addon/doc/en/readme.html:173` 均含“可能包含字幕原文/recognised subtitle text” |
| 校准注释 + 测试名 | **半闭环（Low）** | 函数 docstring 已改为“除非比 CPU 慢超过 margin”（`onnx_ppocr.py:80-89`），测试名改为“difference within the calibration margin favours DirectML”（`tests/test_module_load.py:1295-1299`）；但类常量处旧注释仍写“a tie keeps the CPU”（`onnx_ppocr.py:341-342`），与实现相反 |
| 删除 v6 迁移分支 | CLOSED | `config.py:200-234` 已无 `model == "ppocr_v6"` 分支（grep 无 ppocr_v6） |
| 非法 ignoreRegex 警告 | CLOSED | `tracker.py:293` `log.warning(... the filter is disabled)` |
| stop/start 播报竞态 | CLOSED | `tracker.py:369-372` 在置 RUNNING 后再检查一次 `stopEvent`，停止后不再播报“已开始” |
| 剩余直接 `store.save()` 告警 | CLOSED | plugin init 迁移 `__init__.py:87-88`（warning）、`afterSchemesChanged` `271`（`_checkSaveResult`）、`_beginTemporary` `331`（`_checkSaveResult`）；schemeDialog `ui/schemeDialog.py:241` 用 `_plugin._checkSaveResult(...)` |
| `_announceSchemeRecovery` 定时器 | 未改（可接受 Low） | 仍为 `wx.CallLater(1500, ...)`（`__init__.py:116`），有 `_terminated` 守卫（`122-123`）；无害 |

## 4. 测试覆盖观察（静态）

- 新增覆盖：`detectorShapeChanged` 三例（`tests/test_module_load.py:1337-1346`）、`availableProviders` 抛 `VendorError` 时的运行方式降级（`1350-1365`）、迁移保留调参、损坏方案恢复、打赏篡改、foreign numpy、tracker 生命周期等。
- **关键缺口（与本轮 gate 直接相关）**：离线测试未覆盖 editor 的 `previewAlive` 屏障、picker `_pickerBusy` 保持、`_abandonSession`/`_resumeRecognition` 重试；`grep` 全测试文件无 `previewAlive`/`_pickerBusy`/`_abandonSession`/`_scheduleEditorResume`。这正是 §2.1 的“属性先清空”缺陷未被发现的原因。建议至少加一个用“慢 FakeEngine（prepare 阻塞 >2 s）”驱动 `finish()`→回调→断言 resume 被延迟的单元测试，以及 `_startEditor` 在 `_pickerBusy=True` 时被拒绝的测试。
- 运行时自测（lead 正在跑）覆盖 editor/picker 的正常路径，但难以覆盖“GPU 冷启动超过 2 s”的时序；静态屏障必须自己正确。

## 5. 最终 GATE 判定

**GATE FAIL**（仅因 N-1）。

- 必须修复后方可 0.9.5 gate 通过：
  1. editor 侧真正暴露存活线程（保留引用或 alive 标志），使 `_onEditorFinished` 的等待/重试生效；
  2. `_startEditor` 在 `_pickerBusy` 时拒绝/延后；
  3. `_startPreviewEngine` 在旧 worker 仍存活时延后（`refreshFromScheme` 路径）；
  4. 建议同时给 `_checkEditorResume` 加“新 editor 已 active 则不 resume”。
- N-2..N-5 及 Low 项已按本轮要求静态验证通过（仅剩 `onnx_ppocr.py:341-342` 旧注释、N-3/N-4/N-5 的三个 Low 残余、以及测试缺口，均不构成 gate）。
- 修复后只需重读 editor.py/`__init__.py` 的上述四段与新增测试；无需再做全量复审。

## 附录：本轮引用文件快照（2026-12-05 14:21–14:25）

| 文件 | 大小 | 修改时间 | SHA-256 前 12 位 |
| --- | --- | --- | --- |
| `addon/globalPlugins/subtitleOCR/tracker.py` | 23,186 | 14:18:49 | `152FD326F56C` |
| `addon/globalPlugins/subtitleOCR/__init__.py` | 35,692 | 14:20:43 | `663404E3B0BE` |
| `addon/globalPlugins/subtitleOCR/editor.py` | 26,181 | 14:15:32 | `846C29AE446B` |
| `addon/globalPlugins/subtitleOCR/schemes.py` | 23,857 | 14:15:20 | `D47A01154501` |
| `addon/globalPlugins/subtitleOCR/config.py` | 10,121 | 14:18:48 | `E5FA8E8004A1` |
| `addon/globalPlugins/subtitleOCR/engines/vendor.py` | 5,480 | 14:16:28 | `16B20BE3A9DC` |
| `addon/globalPlugins/subtitleOCR/engines/onnx_ppocr.py` | 33,207 | 14:19:17 | `45D1F0FC175C` |
| `addon/globalPlugins/subtitleOCR/engines/__init__.py` | 3,611 | 14:16:28 | `86F51107B305` |
| `addon/globalPlugins/subtitleOCR/ui/settingsPanel.py` | 20,975 | 14:16:59 | `2DBFFB08B42C` |
| `addon/globalPlugins/subtitleOCR/ui/schemeDialog.py` | 23,709 | 14:20:43 | `8018D0F0A3DA` |
| `tests/test_module_load.py` | 66,559 | 14:19:17 | `B4B5AFBA875B` |
| `addon/locale/en/LC_MESSAGES/nvda-addon.po` | 30,595 | 14:17:37 | `E7986A8FD171` |
| `addon/locale/en/LC_MESSAGES/nvda-addon.mo` | 28,695 | 14:21:12 | `F32F6B1A536B` |
| `addon/doc/zh_CN/readme.html` | 19,755 | 14:19:34 | `ED850D5F6BC4` |
| `addon/doc/en/readme.html` | 21,764 | 14:19:34 | `882D8FF7BC9B` |
| `docs/review-fixes.md`（第二轮报告，未修改） | 29,984 | 14:11:52 | `5AD922CF6062` |

验证方式说明：以上 hash/mtime 为第三次复审读取时的快照；若之后 tree 再变化，以新快照为准。未运行测试、selftest 或 NVDA 实例；仅做 45 个第一方 `.py` 的 `py_compile`（14:25:52，0 错误）。

---

# 第四轮复核（N-1 补充修复）

- 复核时间：2026-12-05 14:32 +08:00（Asia/Shanghai）
- 范围：仅 N-1 的补充修复与新增测试；N-2..N-5 已于第三轮 CLOSED，未重审。
- 快照：`editor.py` 27,052 B / 14:28:32 / `C68F29440051`；`__init__.py` 36,118 B / 14:28:41 / `956E341A1034`；`tests/test_module_load.py` 68,153 B / 14:30:18 / `7F1B36C6968F`；`tracker.py`、`engines/onnx_ppocr.py` 与第三轮快照一致（`152FD326F56C` / `45D1F0FC175C`）。
- 方式：只读走查（未运行测试；lead 报告的离线 `PASS 297` 未独立复跑；未修改源码）。

## 4.1 逐项验收：四个补充修复都按描述实现了

| 修复项 | 结论 | 证据 |
| --- | --- | --- |
| (1) `_previewZombies` 保留超时存活线程，`previewAlive` 同时看当前线程与 zombie 并清理死线程 | **CLOSED（editor 层）** | `editor.py:151`（初始化）、`169-184`（`previewAlive` 先 prune 再检查 `_previewThread/_previewRunThread/_previewZombies`）、`655-686`（`_stopPreviewEngine` 有界 join 后把 survivors 追加到 `_previewZombies`） |
| (2) `_startPreviewEngine` 在 `previewAlive` 时提前返回（`refreshFromScheme` 不再叠第二个预览引擎） | **CLOSED** | `editor.py:609-614`：`if self._previewThread is not None or self.previewAlive or not livePreview: return`；调用点 `refreshFromScheme` 见 `editor.py:395-404` |
| (3) `_startEditor` 在 `_pickerBusy` 时拒绝并播报 | **CLOSED** | `__init__.py:734-739`（先查 `_pickerBusy`，播报“正在识别整个窗口，请稍候”后 return） |
| (4) `_checkEditorResume` 在用户重新打开编辑器时不 resume | **CLOSED** | `__init__.py:480-486`（`if self.editor is not None and self.editor.active: return`） |
| (5) 新增 `testEditorPreviewBarrier` | **CLOSED（单测覆盖 editor 层）** | `tests/test_module_load.py:1235-1276`：`object.__new__` + 缩短 `PREVIEW_JOIN_TIMEOUT_S=0.05`，worker 超出 join 存活，断言 `previewAlive` True、worker 进入 `_previewZombies`，release 后 `previewAlive` False |

之前第三轮指出的具体缺陷已消除：直接关闭 editor 后 `previewAlive` 不再恒假；`_startEditor` 不再无视 picker；`refreshFromScheme` 不再在旧预览线程存活时新建预览引擎；重新打开 editor 后旧 resume 定时器不会误启 tracker。

## 4.2 N-1 仍为 PARTIAL：插件层“启动引擎”的门没有统一（High，2 个可达窗口）

editor 自身修好了，但僵尸线程只存在于 **RegionEditor 实例**上，而插件层多个入口并不查询 `_lastEditor.previewAlive`，且 stop 路径根本不会建 resume 定时器。当前 `_lastEditor` 只出现在 `__init__.py:108`（init）、`424`（onFinished 赋值）、`474/487/491`（resume 调度）——**所有启动路径都没有引用它**。

### R1. 停止识别关闭 editor 后，zombie 不被任何插件门看见；立即重启/取词会双引擎

- `_stopSession`（`__init__.py:530-566`）设 `_suppressAutoResume=True`（547）并 `_closeEditor(False)`（549）；`_onEditorFinished`（422-438）先 `self._lastEditor = editor`（424），但因 suppress 走 else 分支 `overlay.hide()`（437-438），**既不检查 `editor.previewAlive`、也不调度等待，之后也不清 `_lastEditor`**。若预览线程超过 2 s join（`editor.py:663-679`），它进入 zombie 并继续 `prepare()`。
- `script_toggleRecognition`（`__init__.py:596-619`）与 `script_pickRegion`（`868-874`）只检查 `_pickerBusy`，不看 `self._lastEditor` 是否仍有存活预览线程；`_startEditor`（734-739）同理。
- 可达时序：GPU 首次编译/校准使 editor 预览 prepare >2 s → 用户在 editor 打开时按“停止识别”（关闭 editor，zombie 形成）→ 立即再按“开始识别”或“整窗识别”→ tracker/picker 新引擎 `prepare()` 与旧预览引擎并行。无需异常操作，仍是第二轮 N-1 场景 A 的同一崩溃条件（`tracker.py:106-109` 作者注记）。

### R2. 延迟 resume 不检查 `_pickerBusy`，会与 picker 引擎竞争

- `script_pickRegion` 关闭活动 editor 时未设 `_suppressAutoResume`（`__init__.py:875-877`），因此 `_onEditorFinished` 在 `previewAlive` 为真时调度 `_scheduleEditorResume(0)`（422-435）。
- 随后 picker 置 `_pickerBusy=True`（`__init__.py:910`）并启动自己的引擎（`905-939`）。但 `_checkEditorResume`（480-492）只检查 `_terminated/_sessionActive/_suppressAutoResume/self.editor.active`，**没有检查 `_pickerBusy`**；旧预览 zombie 一旦在 picker 运行期间结束，`_resumeRecognition()`（492）就会 `tracker.start`，与 picker 引擎并行。
- 另一条同样的门缺口：`_startEditor` 允许在旧 `_lastEditor` 的 zombie 仍存活时创建新的 RegionEditor（新实例的 `previewAlive` 看不到旧实例的 `_previewZombies`），新预览引擎会与旧 zombie 并存（`__init__.py:734+`；`editor.py:169-184` 只查本实例）。

### 最小修复建议

1. 增加统一辅助 `_asyncEngineBusy()`：`return self._pickerBusy or (self._lastEditor is not None and self._lastEditor.previewAlive)`；在 `script_toggleRecognition`、`script_pickRegion`、`_startEditor` 的引擎启动前统一检查（忙则播报并等待/调度重试）。
2. `_checkEditorResume` 增加 `if self._pickerBusy: return`（可改为检查 `_asyncEngineBusy()`）；`script_pickRegion` 开始 picker 前清掉 `_lastEditor` 或取消 pending resume（例如置 `_lastEditor=None`，让 picker 自己完成后 resume）。
3. stop/suppress 路径也要收尾 `_lastEditor`：即使不自动 resume，也应在 `_stopSession` 后调度一个“等 previewAlive 变 false 就清引用”的轻量看门狗，或在开始/取词入口每帧检查并自然清除；否则 stop 后的 zombie 永远不会被插件看见。
4. 建议给 `tests/test_module_load.py` 增加插件层测试：慢 Fake preview + stop→启动 被拒绝/延后；以及 picker 运行期间 delayed resume 被延后。当前 `testEditorPreviewBarrier` 只覆盖 editor 属性，覆盖不到 R1/R2。

## 4.3 第四轮结论

**GATE FAIL（N-1 PARTIAL）**。

- 四个补充修复本身实现正确、与描述一致，editor 层的“zombie 不可见”缺陷确实已修好；若把 N-1 验收范围严格限定为“editor 属性不再丢失 + refresh + startEditor + checkEditorResume”这四点，则四项全过。
- 但 N-1 的安全不变量是“任意时刻不得让两个 ONNX 会话同时 prepare/recognize”，插件层的 stop→start、picker 与 delayed resume、reopen editor 三条路径仍不查询 `_lastEditor.previewAlive`，因此仍存在与第二轮同级的崩溃窗口（R1 尤其只需“停止→立即开始”，不需要 >7 s 超时）。
- 修好 R1/R2（+第 3 条清理）后，只需再只读复核 `__init__.py` 的 4 个启动入口与 `_checkEditorResume`；editor 层无需再改。N-2..N-5 不受影响，仍 CLOSED。

本轮快照与第三轮相同验证方式：未运行测试/selftest；仅静态走查。lead 报告的离线 `PASS 297` 与运行时 selftest 结果在本轮结论中未被独立验证。

---

# 第五轮复核（插件层引擎门）

- 复核时间：2026-12-05 14:41 +08:00（Asia/Shanghai）
- 范围：仅 R1（stop→start with stuck editor preview）、R2（delayed editor resume vs picker）与“是否有遗漏的启动路径”这三项；N-2..N-5 不再重审。
- 快照：`__init__.py` 38,464 B / 14:37:09 / `261B913CB03E`；`editor.py` 27,052 B / 14:28:32 / `C68F29440051`；`tests/test_module_load.py` 68,153 B / 14:30:18 / `7F1B36C6968F`；`tracker.py`/`engines/onnx_ppocr.py` 与第三、四轮一致。
- 方式：只读走查；未运行测试（lead 报告 `PASS 297` 未独立复跑）；未修改源码。

## 5.1 统一引擎门已正确落地

`_asyncEngineBusy()`（`__init__.py:399-413`）：返回 `_pickerBusy` 或 `_lastEditor` 的存活 `previewAlive`；当退休 editor 已安静时清空 `_lastEditor` 并返回 False。这是正确的单一判定点。

所有“会创建 ONNX 会话”的插件入口都已接上该门：

| 入口 | 证据 |
| --- | --- |
| `_resumeRecognition` | `__init__.py:532-546`：先查 `tracker.isRunning`（536）与 `_asyncEngineBusy()`（538）；忙则 300 ms 轮询最多 60 次，之后 abandon + 播报；workerAlive 另有 350 ms×3 重试（555-563） |
| `script_toggleRecognition`（启动） | `632-642`：`_asyncEngineBusy()` 拒绝（637）后才允许 `tracker.start`（658） |
| `script_pickRegion` | `912-928`：入口 `_asyncEngineBusy()`（916）；关掉活动 editor 后**再查一次**（922），忙则 `_scheduleEditorResume(0)` 并拒绝；之后 `tracker.stop`/`workerAlive` 屏障（950-960）才启动 picker 线程 |
| `_startEditor` | `773-790`：入口 `_asyncEngineBusy()`（774）；关掉旧 editor 后再查（786），忙则调度 resume 并拒绝；之后 `tracker.stop`/`workerAlive` 屏障（806-812）才创建 RegionEditor |
| `_checkEditorResume` | `496-517`：`tracker.isRunning` 直接返回（499）；用户重开 editor 返回（502）；`_pickerBusy or pickWindow` 时**以同一 attempt 重排 300 ms**、不消耗卡死预算（506-510）；仅 `previewAlive` 才消耗 attempt（512-515） |
| `_onEditorFinished`（普通 save/cancel） | `438-454`：previewAlive 时调度 resume；否则走 `_resumeRecognition`（本身已门禁） |
| 全部 `tracker.start`/`createEngine` 站点 | `grep` 仅 3 处：`553`（`_resumeRecognition`，已门禁）、`658`（toggle，已门禁）、`938`（picker，已门禁）；editor 预览引擎由 editor.py:609-614 自己在 `previewAlive` 时拒绝。`engines.modelAvailability` 的探测引擎只做文件/`isAvailable` 检查，不 `prepare()`、不建 ONNX 会话，不构成并发引擎 |

## 5.2 R1 / R2：CLOSED

- **R1（stop→start，卡住的 editor 预览）**：`_stopSession` 的 suppress 路径（`__init__.py:583-587`）关闭 editor 后，`_onEditorFinished` 仍先写 `_lastEditor`（440）再走 suppress 的 `overlay.hide()`（453-454）；后续 `script_toggleRecognition`/`script_pickRegion`/`_startEditor` 一律被 `_asyncEngineBusy()` 挡住，直到 `_previewZombies` 中线程真正结束、`_asyncEngineBusy` 在 408-412 清空引用。**不再会启动第二个会话。**
- **R2（delayed resume vs picker）**：picker 存在时 `_checkEditorResume` 以同一 attempt 重排（506-511），不消耗卡死预算；picker 结束、`_onPickerReady` 先清 `_pickerBusy`（997）并等 worker 关闭引擎后才 `_resumeRecognition`（1003/1007/1023...），而 `_resumeRecognition` 自己再查 `_asyncEngineBusy()`、`tracker.isRunning`；`_onPickChoice` 的 edit 路径走 `_startEditor` 门禁（1043）。**延迟 resume 不会与 picker 并行。**

## 5.3 仍存在的一个 Medium 残余：超时 abandon 主动丢弃 `_lastEditor`

- `_scheduleEditorResume` 在 12 次（3.6 s）后执行（`__init__.py:487-494`）：
  ```python
  if attempt >= 12:
      self._lastEditor = None      # 490
      self._abandonSession()
      self.speaker.announce(_("预览引擎停止超时，字幕识别已停止，请重新开始"))
  ```
- 此时 `previewAlive` 在最后一次检查时仍为 True；清空 `_lastEditor` 后 `_asyncEngineBusy()` 只看 `_pickerBusy`，返回 False。用户按提示“重新开始”时，`script_toggleRecognition`（637）/`script_pickRegion`（916）/`_startEditor`（774）全部放行，而旧预览线程仍可能在 `engine.prepare()`/`recognize()` 的原生调用里——又回到 N-1 的“两个 ONNX 会话同时准备”崩溃条件。
- 可达条件：`finish()` 的有界 join 2 s 用尽后仍存活，再加 12×300 ms≈3.6 s，总计 >5.6 s 的卡死原生调用；低端 GPU 首次 DirectML 编译/校准或驱动卡顿可达到。虽然概率低于前几轮场景，但发生时仍是同级崩溃风险，且代码明确邀请立刻重启。
- 对比：`_resumeRecognition` 的 60×300 ms 超时分支（`544-545`）**没有**清 `_lastEditor`，说明这里清引用是遗漏而非统一策略。

**修复建议（一行级）**：超时分支不要清 `_lastEditor`（或另设 `_retiredEngineBusy` 标志），让 `_asyncEngineBusy()` 继续拒绝启动，直到 zombie 真正结束；播报改为“预览引擎仍未停止，请稍候再试；若持续无响应请重启 NVDA”。若产品上选择“超时后强制允许重启”，则应把这条路径记为显式 accepted risk，而不是依赖 `_asyncEngineBusy` 的保证。

## 5.4 其他 Low（不影响本轮 gate）

- `script_toggleRecognition` 的门顺序（`637` 先于 `640`）使 `_pickerBusy` 为真时播报“正在停止上一次识别，请稍候再试”，而不是“正在识别整个窗口，请稍候”；语义略偏，功能安全。
- `_resumeRecognition` 的轮询回调未检查 `_terminated`（532-546）；`_checkEditorResume` 已检查。NVDA 退出时 `wx.CallLater` 通常不会执行，风险低。

## 5.5 第五轮结论

**GATE FAIL（N-1 PARTIAL）**：R1、R2 以及所有正常启动路径的插件层门禁均已 CLOSED，本轮统一门的方向和实现对；唯一 blocker 是 `_scheduleEditorResume` 超时分支主动丢弃 `_lastEditor`，在 >5.6 s 卡死的预览引擎仍存活时允许用户立即重启并可能双引擎。该点修复后（保留引用/独立 retired 标志，或明确接受风险并记录），N-1 即可 CLOSED，插件层无需再改。

本轮未运行测试；lead 的 `PASS 297` 与 selftest 结果未独立复验。

---

# 第五轮补充复核（超时分支）

- 复核时间：2026-12-05 14:44 +08:00（Asia/Shanghai）
- 范围：仅超时分支的 `_lastEditor` 保留、目录条目、`_terminated` 检查、toggle 门顺序与“超时后是否还有启动路径绕过”这五项；不重审其他发现。
- 快照：`__init__.py` 38,791 B / 14:43:04 / `C379EA1EC8C3`；`nvda-addon.po` 30,641 B / 14:43:14 / `02803008CE7A`；`nvda-addon.mo` 28,739 B / 14:43:34 / `D68B0EF7ADE3`；`editor.py`、`tests/test_module_load.py` 与第五轮快照一致。
- 方式：只读走查；未运行测试或 `catalog_check` 工具（lead 报告的 `catalog_check 0 problems` 未独立执行，仅做静态/编译产物读取）。

## 5.6 超时分支修复：CLOSED

`_scheduleEditorResume`（`__init__.py:487-500`）现在：

```python
if self._terminated:
    return
if attempt >= 12:
    # Keep ``_lastEditor``: _asyncEngineBusy() must keep refusing new
    # engines until the stuck preview thread really exits. ...
    self._abandonSession()
    self.speaker.announce(_("预览引擎仍在停止，请稍候再试；如果长时间无响应，请重启 NVDA"))
    return
wx.CallLater(300, self._checkEditorResume, attempt)
```

关键点：超时分支**不再写 `_lastEditor = None`**（全文只有 init 108、`_asyncEngineBusy` prune 411、`_onEditorFinished` 440、正常 resume 523 四处写入，均不覆盖“超时 + 仍存活”状态）。

具体重启时序（逐步核对）：

1. finish 的 2 s 有界 join 用尽 → 预览线程进入 `_previewZombies`，`previewAlive=True`。
2. 12×300 ms 后 `_scheduleEditorResume` 进入超时分支：`_abandonSession()` 只清会话/幕帘（526-537），`_lastEditor` 仍指旧 editor；播报“预览引擎仍在停止…请重启 NVDA”。
3. 用户按“开始识别”：`_sessionActive` 已为 False → 不走 stop；`_pickerBusy` 为 False；`_asyncEngineBusy()`（399-413）取 `_lastEditor` → `previewAlive` 仍 True → 返回 True → 播报“正在停止上一次识别，请稍候再试”并 return；**不创建 tracker 引擎**。
4. 僵尸线程真正退出后：下一次 `_asyncEngineBusy()` 在 408-412 发现 `previewAlive` 为 False，清空 `_lastEditor` 并返回 False → 同一 toggle 才允许 `tracker.start`（665）。
5. 若僵尸永久卡死：`_lastEditor` 一直保留、`_asyncEngineBusy` 恒 True，所有启动持续被拒，播报明确要求重启 NVDA。这是有意的安全权衡（宁可拒绝也不与卡死引擎并行），与修复说明一致。

## 5.7 超时后无绕过路径

当前所有会创建 ONNX 会话的入口（`grep`）与门禁：

| 入口 | 行 | 超时后行为 |
| --- | --- | --- |
| `_resumeRecognition`（`tracker.start`） | 560 | 先查 `_sessionActive`（541，超时 abandon 后 False）直接返回；即使 session 仍活也过 `_asyncEngineBusy`（545） |
| `script_toggleRecognition`（`tracker.start`） | 665 | `_pickerBusy`（644）→ `_asyncEngineBusy`（647），超时后恒拒 |
| `script_pickRegion`（`createEngine`） | 945 | 入口 `_asyncEngineBusy`（923）+ 关 editor 后复查（929）；且超时后 session 已 abandon，`_requireSession` 直接返回 |
| `_startEditor` | 780-793 | 入口/关旧 editor 后两次 `_asyncEngineBusy`；超时后 session 已 abandon，`script_editRegion` 的 `_requireSession` 先拦截 |
| `_checkEditorResume` | 503-524 | `_sessionActive` 540 已 False（超时 abandon）→ 直接返回，不会反向 resume |
| editor 预览引擎 | `editor.py:609-614` | 自身 `previewAlive` 早退 |

`_onPickerReady`/`_onPickChoice` 中的 `_resumeRecognition` 也因超时后 session inactive 而立即返回。结论：**超时后没有 start 路径绕过 `_asyncEngineBusy`**。

## 5.8 目录与 Low 项

- 新串已入 `nvda-addon.po:921-922`：`msgid "预览引擎仍在停止，请稍候再试；如果长时间无响应，请重启 NVDA"` + 英文 `msgstr`；旧串 `预览引擎停止超时，字幕识别已停止，请重新开始` 在 `.py`/`.po` 中均已不存在。用 `gettext` 直接读取 `.mo` 验证：新串可解析出英文译文，旧串无译文（未收录）。`.po` 共 304 个 `msgid`（含 header）。未运行 `tools/catalog_check.py`，其 0 problems 报告未独立复跑。
- `_resumeRecognition` 轮询分支现在检查 `_terminated`（`__init__.py:548`），卸载时不再重排；**Low**：`_terminated` 为真时走的是 else 分支（`_abandonSession` + 播报），而非静默 return，NVDA 退出瞬间理论上仍会播报一句“正在停止上一次识别”；无实际风险，未阻塞 gate。
- **Low**：离线测试未新增“超时分支保留 `_lastEditor`”用例；当前 `testEditorPreviewBarrier` 只覆盖 editor 属性，静态可保证但建议后续补一个插件层断言（慢 Fake editor + `_scheduleEditorResume(12)` 后 `_asyncEngineBusy()` 仍 True）。

## 5.9 最终 gate 结论

**GATE PASS（N-1 CLOSED）**。

- 第五轮的唯一 blocker（超时分支丢弃 `_lastEditor`）已按要求修复：超时后 `_asyncEngineBusy()` 持续为 True，重启被拒直到僵尸线程退出；无法通过 toggle/picker/editor/resume 绕过。
- R1/R2 在第五轮已 CLOSED；N-2..N-5 此前 CLOSED；本轮未发现新的 High/Medium。
- 本轮为只读静态复核（未运行测试/selftest；lead 的 `PASS 297`、`catalog_check 0`、运行时 selftest 均未独立复跑）。按任务定义，**0.9.5 静态 gate 通过**；最终发布仍以 lead 的运行时 selftest 为准。



