# subtitleOCR 0.9.5 修复复审（第二轮）

- 复审时间：2026-12-05 14:07 +08:00（Asia/Shanghai）
- 复审对象：未提交工作树（项目没有 VCS），`addon/manifest.ini` 版本 **0.9.5 (development release)**
- 基线：`docs/review-baseline.md`（0.9.4 发行包复现，编号 H-1..H-5 / M-1..M-10 / L-1..L-6）
- 复审方式：只读走查 + 证据定位；**未运行任何测试或运行时自测**（可能正在运行），未修改源码。仅对 45 个第一方 `.py` 做语法编译，0 错误。
- 行号说明：全部为**当前工作树**行号，不是基线发行包的行号；审查期间作者仍在小幅修改（见 §1.2），本文已按 13:57–14:00 的最后修改复核。

## 1. 结论摘要

### 1.1 计数

| 类别 | 已修复 | 部分修复 | 未处理 | 接受（说明理由） |
| --- | --- | --- | --- | --- |
| High（5） | H-1, H-2, H-3 | H-4, H-5 | 0 | 0 |
| Medium（10） | M-1, M-3, M-4, M-5, M-8, M-9, M-10 | M-6, M-7 | M-2 | 0 |
| Low（6） | L-1, L-2, L-4, L-5 | 0 | 0 | L-3, L-6 |

**新发现：1 个 High（N-1）、4 个 Medium（N-2..N-5）**，另有若干 Low/测试缺口（§4、§5）。**N-1 是发布前必须闭环的一项**：修复把 H-1/H-3 的“共享事件/共享引擎”问题解决得不错，但“异步识别引擎”仍没有统一的资源槽，editor 预览与整窗取词两条路径仍可在另一种引擎还活着时启动新引擎。

### 1.2 审查期间工作树仍在变化（重要）

13:56–14:00 之间以下文件被作者继续修改，本文按修改后的版本复核：

| 文件 | 大小/时间 | SHA-256 前 12 位 |
| --- | --- | --- |
| `addon/globalPlugins/subtitleOCR/tracker.py` | 23,003 / 13:57:53 | `45F988BF6002` |
| `addon/globalPlugins/subtitleOCR/config.py` | 10,405 / 13:57:01 | `4D109885373D` |
| `addon/globalPlugins/subtitleOCR/modelPacks.py` | 7,566 / 13:56:26 | `6EE4ABFFE398` |
| `addon/globalPlugins/subtitleOCR/engines/onnx_ppocr.py` | 29,922 / 13:56:26 | `62E5B703083D` |
| `tests/test_module_load.py` | 65,393 / 13:58:06 | `3A3C0C9478AA` |
| `addon/locale/en/LC_MESSAGES/nvda-addon.po` | 30,195 / 13:59:33 | `47609B2AC570` |
| `addon/locale/en/LC_MESSAGES/nvda-addon.mo` | 28,310 / 14:00:37 | `1FFB1312E7A6` |

其余被引用的文件（`__init__.py` 12:44、`editor.py` 12:43、`schemes.py` 12:43、`engines/vendor.py` 12:44、`ui/*` 12:23–12:35、`tools/*` 12:21–12:42、`tests/nvda_selftest/...` 12:35、`addon/doc/*` 与 `README.md` 12:30）在本轮审查期间未再变化。若之后还有改动，以新快照为准。

### 1.3 与任务清单说法的核对（按“读代码而不是信列表”要求）

1. **“picker 点击方案失败后不再启动识别器/结果窗后立即启动识别并关闭旧引擎”**：barrier 确实存在（`__init__.py:822-833`），但 picker 引擎仍**不可取消**，`_stopSession()` 还会提前把 `_pickerBusy` 置 False（`__init__.py:474`），所以“停止会话后立刻重启识别/再次取词”仍可能与旧 picker 引擎重叠 → 见 N-1。
2. **“editor 预览引擎所有引用都在 `_previewLock` 下更新”**：成立（`editor.py:591-633`、`635-663`），但 `finish()` 只做有界 join、不等待预热线程真正结束就回调复位 tracker → 见 N-1。
3. **“stop 最多等 3.0 s”**：常量确实改为 3.0（`tracker.py:45`、`239`），但仍在 GUI 线程；editor/picker 的 barrier 先 `stop()` 一次，拒绝启动后的 `_stopSession()` 会再 `stop()` 一次，最坏叠加约 6 s → H-5 仍为部分修复。
4. **“debugLog 记录识别文本、上限 200 字符”**：成立（`tracker.py:492-501`，注释明确隐私风险）；但 readme 只写“记录识别耗时与结果”，没有提示日志可能包含私人字幕内容 → §4 低优先级项。
5. **“vendor 用作用域 sys.path、拒绝 foreign numpy/onnxruntime”**：成立（`engines/vendor.py:81-110`、`89-98`）；但 `availableProviders()` 仍吞掉 `VendorError`（`vendor.py:154-159`），GPU 模式下的可用性提示会错报成“运行库不支持显卡加速”（N-5）；`sys.modules` 的全局注入反向影响仍不可消除（M-7 只能算部分）。
6. **“损坏 scheme 恢复后本次启动播报”**：成立（`__init__.py:109-128`）；但恢复路径调用 `save()` 会把**损坏文件**复制成 `.json.bak`，覆盖上一份可用备份（N-4）。
7. **“构建校验 models 与打赏图片”**：成立（`tools/build.py:180-189`、`192-248`）；`_vendor` 内容与任意多余打包文件仍不校验、也无 allowlist（M-9/M-10 的低风险残留）。
8. **“GPU 检测器固定首帧形状”**：成立（`engines/onnx_ppocr.py:744-758`）；没有处理区域宽高比变化，窗口缩放后会失真（N-3）。
9. **“离线测试 285 项”**：未运行，无法独立确认数量；静态看覆盖明显增加（§5），但仍有缺口（M-2、导入上限、插件层 refused-start、真实 wx 投递）。
10. **L-1/L-2/L-4 是 13:56–13:57 刚补的**：已复核成立（`modelPacks.py:200-238`、`tracker.py:599-628`、`config.py:93-108`），但 L-2/L-4 的新代码没有对应离线测试。

## 2. 基线发现逐项状态

状态定义：**已修复** = 原风险路径已消除且有测试/结构性证据；**部分修复** = 主路径改善但仍有可达残余；**未处理** = 代码与基线相同或等价；**接受** = 保留现状且理由成立。

| ID | 基线严重度 | 状态 | 当前证据（当前工作树） | 验证说明 |
| --- | --- | --- | --- | --- |
| H-1 | High | 已修复 | `tracker.py:198-219`（每次 start 新 generation + 独立 stopEvent）；`222-257`（超时不关闭引擎；旧 worker 只能关闭自己的引擎并由 generation 守卫隔离）；`358-421`（worker 只关自己的引擎，代际不匹配不写共享状态）；`319-332`（applyScheme 走 stop→start） | 共享事件清除、跨代关闭、重复循环三条路径均已消除；`tests/test_module_load.py:1334-1488` 覆盖“worker 线程关自己的引擎 / 拒绝重叠启动” |
| H-2 | High | 已修复 | `tracker.py:550-571`（replace 模式只用 `wx.CallAfter` + 主线程 flush）；全包仅在主线程路径保留 `wx.CallLater`（`editor.py:677`、`__init__.py:114/242/364`） | 工作线程不再创建/Stop `wx.CallLater`；新增结构测试 `tests/test_module_load.py:1430-1442` |
| H-3 | High | 已修复 | `tracker.py:222-257`（stop 只 cancel，不 close）；`358-421` + `656-663`（worker 关闭自己的引擎）；`engines/onnx_ppocr.py:636-652`（close 用 `_runLock` 2 s）与 `674-675`（recognize 持锁）；`engines/windows_ocr.py:153-163` | 不再有主线程销毁运行中引擎的路径；`engines/__init__.py:71-75` 的 close 只针对未 prepare 的探测引擎 |
| H-4 | High | **部分修复** | 已有 barrier：`__init__.py:685-691`（editor 前确认 tracker.workerAlive）、`822-833`（picker 前同样确认并关探测引擎）；但异步引擎仍不可取消/不可 join → N-1 | tracker worker 方向已解决；editor 预览、picker 引擎方向仍有双引擎窗口 |
| H-5 | High | **部分修复** | 有界 join：`tracker.py:45/238-251`、`editor.py:42/640-649`；但仍是 GUI 线程阻塞，拒绝启动路径存在二次 `stop()`（见 N-2），叠加可达约 6 s；terminate 顺序里 editor 2 s×2 + tracker 3 s | 已不是 5 s+5 s 无界阻塞，但“主线程不阻塞”的目标未达成；建议把 join 移出 GUI 线程或改为异步收尾 |
| M-1 | Medium | 已修复 | `schemes.py:38`（`MAX_FILE_BYTES=512 KiB`）、`230-246`（读取前按大小/数量裁剪）、`626-629`（导入先 stat 大小）、`642-645`（导入数量上限） | 超大文件/超量方案不会再造成加载或内存 DoS；但离线测试未覆盖大小/数量上限（见 §5） |
| M-2 | Medium | **未处理** | `schemes.py:146`（`ignoreRegex` 只截 500 字符）；`tracker.py:287-293`（只 try/except `re.compile`，非法模式静默禁用）；`tracker.py:502`（搜索前 `text[:1000]` 只是缓解）；`ui/schemeDialog.py:517/566/594` 仍无校验 | 灾难性回溯正则仍可在 OCR worker 中挂死；非法模式仍只写 debug 日志 |
| M-3 | Medium | 已修复 | `schemes.py:302-318`（时间戳隔离副本、`corruptBackup`、`migrated`、best-effort 持久化）；`__init__.py:109-128`（启动后 1.5 s 播报，`_terminated` 守卫） | 重复隔离/重复提示已消除；测试 `tests/test_module_load.py:1041-1065` 验证“备份 + 持久化 + 只恢复一次”；残余数据风险见 N-4 |
| M-4 | Medium | 已修复 | `config.py:174-191`（只迁移仍等于旧默认的 15/1 与 400/900）；`config.py:155-172` 文档说明“显式调整保留” | `tests/test_module_load.py:975-1040` 覆盖“迁移保留用户调参”；不再无条件覆盖 |
| M-5 | Medium | 已修复 | `config.py:145-147`（`debugLogEnabled`）；`tracker.py:492-501`（opt-in、限长 200、含隐私注释）；`ui/settingsPanel.py:329-332/544`；`addon/doc/*/readme.html:172-173` 与英文目录均已更新 | 设置不再无效果；文档与实现一致；建议补一句“日志可能含字幕文本”（低） |
| M-6 | Medium | **部分修复** | 已受检：`__init__.py:225-260`（`_checkSaveResult`，失败播报一次）、`133-146`（terminate 先 flush）；仍无检查：`269`（afterSchemesChanged）、`324`（_beginTemporary）、`87`（仅 debug 日志）；`schemes.py:315-318` 恢复保存失败仍忽略 | 主保存路径和退出路径已保护；“方案编辑/临时方案”两处仍可能静默丢失 |
| M-7 | Medium | **部分修复** | `engines/vendor.py:48-68`（仅 `add_dll_directory`，不再改 PATH）、`81-110`（作用域 sys.path + finally remove）、`89-98`（拒绝 foreign numpy/onnxruntime） | 进程全局 PATH 污染已消除；`sys.modules` 注入的跨插件影响（反向顺序）与 DLL 句柄仍不可撤销，属于可接受残余；诊断吞异常见 N-5 |
| M-8 | Medium | 已修复 | `engines/windows_ocr.py:103-151`（50 ms 切片等待、超时/取消检查，取消抛 `EngineError`）；`153-163`（关闭只由 worker 调用）；`tracker.py:230-235`（stop 只 cancel） | 12 s 等待与 5 s join 的矛盾、`None` recognizer 解引用、主线程关闭回调中识别器均消除 |
| M-9 | Medium | 已修复 | `tools/fetch_vendor.py:50-69`（numpy 2.1.3 / onnxruntime-directml 1.24.4 的 wheel SHA-256 固定）；`85-105`（rapidocr 1.4.4 wheel 固定）；`273-298`（缓存/pip 回退均校验 pin）；`194-217`（下载后校验） | `vendor_manifest.json:4-14` 记录的 wheel 摘要与 pin 一致（numpy `7476…`、onnxruntime `2f10…`）；构建仍不复验 `_vendor`（低） |
| M-10 | Medium | 已修复 | `tools/build.py:192-248`（逐 pack 校验文件大小+SHA-256、pack 内多余文件、models 下无 manifest 的目录）；`180-189`（打赏资产）；`258-263`（构建主流程调用） | 基线“v3 包无 manifest/notice”类问题会被构建拒绝；仍无文件 allowlist、不校验 `_vendor`（低） |
| L-1 | Low | 已修复（13:56 改动） | `modelPacks.py:200-216`（`missingFiles`）、`219-238`（`directory` 明确不再回退到其他 pack）；`engines/onnx_ppocr.py:381-398`（缺文件/自定义目录给出具体文件名） | UI 名字与实际模型不一致的静默回退已消除；测试 `tests/test_module_load.py:396-411` 覆盖“无回退” |
| L-2 | Low | 已修复（13:57 改动） | `tracker.py:599-615`（`psutil`/进程查询失败只警告一次，不静默）；`617-628`（`_registerFailure` 保存真实原因，达上限播报） | 内存看护失败与失败原因不再丢失；无直接离线测试（§5） |
| L-3 | Low | 接受 | `ui/settingsPanel.py:436-443`（reset 后重新探测）；`engines/vendor.py:183-189`（reset 清缓存/错误） | 作用域导入后可重试、错误不再永久缓存；“重新检测”仍不能卸载已进 `sys.modules` 的外来模块，属于可接受限制（提示信息问题见 N-5） |
| L-4 | Low | 已修复（13:57 改动） | `config.py:93-108`（`_section()` 失败时只警告一次并说明“设置不会持久化”，不再静默） | 写入丢失仍不可避免（NVDA 配置节缺失），但不再静默；无直接测试（§5） |
| L-5 | Low | 已修复 | `editor.py:145-152`（锁/代际）；`591-633`（捕获尺寸提示、接受判定与赋值同锁）；`635-663`（join、busy 时不抢关）；`679-714`（过期 run 线程关自己的引擎） | 预览引擎泄漏竞态已消除；与 tracker 复位的衔接问题另见 N-1 |
| L-6 | Low | 接受 | `capture.py:417-446` 仍使用 `recogUi._captureImage/_captureWithWgc`，有回退；运行时自测（`tsSelftest.py` 抓图步骤）覆盖当前 NVDA | 私有 API 风险只能监控；不阻塞 0.9.5 |

## 3. 重点未闭环项（部分修复/未处理的细节）

### H-4 / N-1 — 异步引擎仍没有统一资源槽（High）

见 §4 N-1。结论：H-4 的 tracker 方向已闭合，editor-preview 与 picker 方向仍可让两个 ONNX 会话同时存在，正是作者注释（`tracker.py:106-109`、`__init__.py:825-826`：两个引擎同时 `prepare` 曾使 onnxruntime 崩溃）担心的场景。

### H-5 — 有界化完成，但仍在 GUI 线程（Medium 级残余）

`tracker.stop()` 在 GUI 线程 join 3 s（`tracker.py:222-251`）；`editor.finish()` 在 GUI 线程最多 2 s×2（`editor.py:185-202`、`640-649`）。拒绝启动的调用方（N-2）会再次 `stop()`，导致最坏 6 s。建议：把 `stop()` 的 join 改为“标记 + 后台收尾 + 完成后 CallAfter 通知”，或至少让调用方在 `workerAlive` 时跳过第二次 join。

### M-2 — 导入正则仍无校验（Medium，未处理）

`schemes.py:146` 仅截断；`tracker.py:287-293` 编译失败静默；`ui/schemeDialog.py` 无输入校验。建议：在 `schemes.normalizeScheme`/导入和方案编辑 OK 时用 `re.compile` 校验并给出可播报错误；对模式长度/嵌套量词做拒绝或超时保护（例如在 worker 侧使用受限正则或子进程）。

### M-6 — 仍有 2 处静默保存（Medium 残余）

`__init__.py:269`（`afterSchemesChanged`）与 `324`（`_beginTemporary`）仍直接 `self.store.save()` 丢弃返回值；`schemes.py:315-318` 损坏恢复保存失败也被吞。建议统一改走 `_checkSaveResult(...)`，恢复路径失败时保留“恢复未持久化”的播报。

### M-7 / L-3 — 进程全局残余（可接受）

`_vendor` 不再进 PATH、导入路径已作用域化（`vendor.py:48-68`、`81-110`）；但已导入的 numpy/onnxruntime 仍在 `sys.modules` 中，对后续导入的插件可见。这是进程内 Python 导入机制的固有限制，保持现状可接受；建议保留 `vendor.status()`（`167-180`）供诊断，并在 N-5 中把 `error` 暴露到 UI。

### 本轮未发现新的死锁/锁序错误

逐段检查后，未发现“持锁 join/持锁关闭引擎/跨线程 Stop wx 定时器”的新死锁形态：tracker 的 join 不持锁（`tracker.py:222-257`）；editor 的 `_previewLock` 在 join 前已释放（`editor.py:635-649`）；onnx `close()` 用 2 s 超时锁（`onnx_ppocr.py:636-652`）；Windows OCR 只由 worker 关闭（`windows_ocr.py:153-163`）；`editor.py:677`、`__init__.py:114/242/364` 的 `wx.CallLater` 均在主线程创建。仍存在的是 H-5 的“有界 GUI 阻塞”，以及 N-1 的双引擎资源竞争，不是锁序死锁。

## 4. 新发现（本轮新引入/仍然存在）

### N-1（High）异步识别引擎仍可在旧引擎存活时启动，造成双 ONNX 会话

**场景 A（editor 预览）**

1. 打开区域编辑器，`editor.start()` 启动预览引擎预热（`editor.py:168-182`、`591-633`）。
2. 在 GPU 首次编译/预热超过 2 s 时关闭编辑器：`editor.finish()` → `_stopPreviewEngine(wait=True)` 只 join 2 s（`editor.py:185-202`、`640-649`），随后回调 `_onEditorFinished` → `_resumeRecognition()` → `tracker.start(...)`（`__init__.py:407-415`、`448-459`）。
3. 预热线程仍持有自己的引擎（`_startPreviewEngine` 的 finally 才关闭，`editor.py:628-630`），tracker 新引擎已在 `prepare()` → 两个 ONNX 会话同时加载（DirectML 首次编译/VRAM 分配），正是 H-3/H-4 要避免的崩溃条件。

**场景 B（picker）**

1. 启动整窗取词后立刻停止识别：`_stopSession()` 把 `_pickerBusy` 置 False（`__init__.py:474`），但 picker 线程（`840-862`）没有取消令牌，引擎也没有 `cancel` 调用（`_cancelPick` 只关窗口，`__init__.py:392-396`）。
2. 用户此时按 `NVDA+Alt+End` 重启识别（`script_toggleRecognition`，只检查 `_pickerBusy`，`__init__.py:529`）或再次取词（`795`）→ 新引擎与旧 picker 引擎并行。
3. `_onPickerReady` 的 generation/会话守卫（`864-891`）只防止旧结果污染 UI，不能阻止两个引擎同时存在。

**影响**：与 H-4 相同级别的运行时崩溃风险（作者在 `tracker.py:106-109`、`__init__.py:825-826` 自己记录了该现象），以及 VRAM 峰值翻倍；发生概率取决于 GPU 预热/整窗 OCR 时长，属于正常用户操作可达。

**建议**：引入“异步识别任务”统一登记（token、engine、线程、事件），任何新引擎启动前必须证明旧任务已结束；editor 关闭后由预览线程结束时 `CallAfter` 再复位 tracker（而不是固定 2 s 超时立即复位）；picker 增加取消令牌（`engine.cancel()` + 代际检查）并在 `_stopSession` 时保持 `_pickerBusy=True` 直到线程退出。

### N-2（Medium）拒绝启动后的状态是“死胡同”：会静默结束会话且没有自动重试

`tracker.start()` 在旧 worker 仍存活时播报“正在停止上一次识别，请稍候再试”并返回 False（`tracker.py:166-174`）。所有调用方随后都直接收尾：

- `_applyToTracker`：`restarted and not isRunning` → `_stopSession(announce=False)`（`__init__.py:273-284`）
- `_resumeRecognition`：start 失败 → `_stopSession(announce=False)`（`448-459`）
- 编辑器/取词 barrier：`_stopSession(announce=False)`（`685-691`、`822-833`）
- `script_toggleRecognition`：失败后恢复幕帘、清理会话（`525-558`）

结果是：用户改模型/设置、关编辑器或关取词窗口时，如果后台 worker 恰好在 native 调用中超时，会话会**直接结束**，用户只听到“请稍候再试”，但没有任何重试，也不会自动回到识别状态（且 `_stopSession` 会再调一次 `tracker.stop()`，再阻塞最多 3 s，见 H-5）。建议：保留“期望会话”标志并排队一次重试（workerAlive 变 False 后自动 start），或明确播报“已停止，请重新开始识别”；同时 `_stopSession` 在 `workerAlive` 时跳过重复 join。

### N-3（Medium）GPU 下检测器冻结形状会让窗口缩放后的帧失真

`_detect()` 在 DirectML 下使用首帧/捕获提示确定的固定 `_detShape`（`engines/onnx_ppocr.py:744-758`；提示来自 `setCaptureSize`，`366-379`、`621-626`），而 `detectBoxes()` 对概率图分别按 x/y 独立缩放回原图（`152-157`）。如果会话期间窗口被缩放、区域宽高比变化，当前帧会被拉伸/压缩到旧的宽高比再检测，字幕框和识别质量下降；CPU 路径每帧重算形状，没有此问题。建议：比较当前帧与 `_detShape` 的宽高比，偏差超过约 3% 时重建/重编译检测器（或改为保持比例的 letterbox padding），并在会话尺寸变化时通知引擎。

### N-4（Medium）损坏方案的恢复路径会覆盖上一份好备份

`SchemeStore._load()` 损坏分支调用 `self.save()` 持久化预设（`schemes.py:302-318`）；而 `save()` 在替换前把**当前文件**复制到 `.json.bak`（`schemes.py:354-358`）。此时当前文件正是损坏的 `schemes.json`，于是上一份可用的 `.json.bak` 被损坏内容覆盖；时间戳副本只保留了损坏字节，用户失去“恢复上一版”的机会。建议：恢复时使用不轮转 `.bak` 的保存路径（先把损坏文件改名为时间戳副本并令 `self.path` 暂时不存在，再 save），并补一个测试验证 `.bak` 不被覆盖。

### N-5（Medium）运行库导入失败被 `availableProviders()` 吞掉，诊断信息失真

`vendor.availableProviders()` 捕获 `VendorError` 后返回 `[]`（`engines/vendor.py:154-159`）。后果：

- GPU=“开”且进程里已有别的插件的 numpy/onnxruntime 时，`isAvailable()` 会报“当前运行库不支持显卡加速，请把 GPU 改为自动或关闭”（`engines/onnx_ppocr.py:396-397`），而真正原因是 `另一个插件已加载不同版本的 …`（`vendor.py:89-98`）；用户会按错误提示去关 GPU，之后仍然启动失败。
- GPU=自动/关时，`isAvailable()` 只查文件存在（`onnx_ppocr.py:381-395`），不做导入冒烟测试；因此“重新检测”（`ui/settingsPanel.py:436-443`）可能报告“可用/CPU”，但真正 start 时在 worker 中导入失败（`tracker.py:407-409` 只播报“未能开始”）。

`vendor.status()` 已经返回 `error`（`vendor.py:167-180`），但面板没有使用。建议：`isAvailable()` 在 provider 为空时读 `_error` 并原样纳入提示；面板“重新检测”显示 `status()["error"]`；或对 ONNX 模型做一次轻量导入冒烟检查（后台/仅用户点击时）。

## 5. 其他观察（Low，建议但不阻塞）

1. **构建完整性（M-9/M-10 残留）**：`tools/build.py:143-153` 的 `collect_files` 仍是后缀/目录黑名单而非 allowlist；`verify_vendor_manifest` 只覆盖 models（`192-248`），不校验 `_vendor` 的 numpy/onnxruntime 文件与 `vendor_manifest.json` 的 wheel 摘要。建议构建时按 manifest 复核 `_vendor` 关键文件并改用 allowlist。
2. **打赏窗口焦点边缘**：`RewardWindow` 帧的 parent 为 None（`ui/reward.py:127`）；若打赏窗口开着时用户触发停止识别，`_stopSession` 会把焦点切回视频窗口，而全屏窗口仍在最上层，Esc 不再送达（只能再聚焦或等 terminate 关闭，`__init__.py:179-184`）。低概率，建议停止会话时若打赏窗口存在则先关闭它。
3. **debug 日志隐私**：readme（`addon/doc/zh_CN/readme.html:172`、`addon/doc/en/readme.html:173`）写“记录识别耗时与结果”，实现确实记录 `text[:200]`（`tracker.py:492-501`）；建议在文档中补一句“可能包含字幕原文，请仅在排查问题时开启”。
4. **校准语义与文档/测试名不一致**：`chooseRecognitionDevice` 允许 DML 最多慢 1 ms 仍选 DML（`onnx_ppocr.py:74-87`），但注释写“平局保留 CPU”、readme 写“不会比纯 CPU 更慢”，而 `tests/test_module_load.py:1295` 中“tie keeps the CPU”的用例（45.5 ms vs 45.0 ms）实际期望 DML。建议统一注释/测试名，或把 margin 设为 0。
5. **`_migrateEngineSettings` 的 v6 映射过期**：`config.py:219-221` 仍把 `ppocr_v6 → 默认`，而 `config.py:255-257` 与 catalogue 已说明 v6 在 0.9.4 恢复。仅影响从 <0.8 直接升级、且当年选择 v6 的极少数用户；建议删除该分支或按 settingsVersion 精确迁移。
6. **`terminate` 后仍可能播报一次开始**：`tracker._run` 在 `prepare()` 后先检查 stopEvent（`tracker.py:365-367`），随后才置 RUNNING 并播报（`368-386`）；若 stop 恰好落在 366–368 之间，用户会先听到“已停止”再听到“已开始”（随后循环立即退出）。概率极低，建议用 CAS 式状态写入或把 stopEvent 检查放到播报前一刻。
7. **`_announceSchemeRecovery` 的 `wx.CallLater` 未在 terminate 取消**（`__init__.py:113-116`），靠 `_terminated` 守卫（`119-128`）避免动作；无害，可选地保存句柄并 `Stop()`。
8. **测试缺口（见 §6）**：M-2 正则、方案大小/数量上限、L-2/L-4 新代码、插件层 refused-start、N-1 双引擎窗口均无回归测试。

## 6. 测试与目录评估（静态，未运行）

### 6.1 目录（catalog）

- `nvda-addon.po` 已更新到 13:59，`.mo` 已于 14:00 重新编译；离线测试会调用 `tools/catalog_check.py:check()`（`tests/test_module_load.py:441-460`）检查“每个 `_()` 字符串都有英文翻译、占位符一致、无多余条目”，并检查 `.mo` 存在。
- 抽查新增运行期字符串在 en 目录中存在：`模型文件不完整`、`内存占用过高`、`连续识别失败`、`正在停止上一次识别`、`显卡加速不可用，已改用 CPU`、`识别已取消` 均为 1–2 条命中；仅日志专用的 `_section()` 警告未翻译（合理）。
- 结论：目录层面看起来完整；由于未运行测试，`catalog_check.check()` 是否 0 问题未独立确认。

### 6.2 新增/变化的测试（静态）

- `tests/test_module_load.py`：新增/强化了模型解析无回退（396-411）、迁移保留用户调参（975-1040）、损坏方案恢复（1041-1065）、打赏资产校验与篡改拒绝（1183-1235）、foreign numpy 拒绝与 sys.path 不变（1235-1282）、校准/运行方式（1282-1332）、tracker 生命周期与“worker 线程关自己的引擎 / 拒绝重叠启动 / 主线程 wx.CallAfter”（1334-1488）、模型-dict 对齐（1490 起）。
- `tests/nvda_selftest/globalPlugins/tsSelftest.py`：GPU 检测/识别对比与“不慢于 CPU”上限（304-421）、设置面板运行方式与打赏按钮（438-611）、打赏窗口打开/可访问名/Esc 关闭/重复关闭（723-798）、tracker 启动与模型切换（802-876）。
- **测试遮蔽风险**：
  - 离线测试在 `tests/test_module_load.py:1568-1579` 用假 `wx`（`CallAfter` 为空操作），因此 H-2 只验证“调用了 CallAfter”，真实投递/主线程性只能在运行时自测覆盖；
  - 假 `wx` 同时意味着 `_notifyFinished`/插件清理、speech flush 的真实调用链未被端到端覆盖；
  - `tests/test_module_load.py` 对 tracker 的测试直接 monkeypatch `capture`/`STOP_JOIN_TIMEOUT_S`，不覆盖插件层 `_stopSession` 的行为，因此 N-2 不会被现有测试发现；
  - 未覆盖 M-2 的非法/灾难正则，也未覆盖 `MAX_FILE_BYTES`/`MAX_SCHEMES` 上限（M-1 回归无测试）。

## 7. 发布建议

**0.9.5 前必须处理（gate）**

1. **N-1**：统一异步引擎资源槽；至少保证 editor 关闭后等预览线程真正结束再复位 tracker，picker 可取消且停止后不再允许新引擎启动。
2. 复核作者正在运行的运行时自测结果（GPU 开/关、打赏、tracker、editor、picker 全链路）；本文未运行，不能代替该结果。

**强烈建议随 0.9.5 修复（可在 RC 前）**

3. N-2（拒绝启动的死胡同 + 二次 3 s join）、N-4（恢复覆盖好备份）、N-5（诊断失真）、N-3（GPU 缩放失真）。
4. M-2 正则校验（或至少把“非法模式/超时”改成可播报错误）。
5. M-6 剩余两处静默保存。

**可延后**

6. H-5 完全异步化、M-7 进程全局残余文档化、L-6 私有 API 监控、§5 的低优先级项与补充测试。

## 附录 A：复审方法

1. 只读检查工作树全部第一方源码、`tools/`、`tests/`、`tests/nvda_selftest/`、`addon/locale/en`、文档与 `manifest.ini`；对每个基线编号回读其当前实现与调用方，而不是依赖任务清单或基线报告的行号。
2. 对跨线程路径逐段核对事件/代际/锁/引擎所有权：`tracker.py`、`editor.py`、`__init__.py`、`engines/onnx_ppocr.py`、`engines/windows_ocr.py`。
3. 对 45 个第一方 `.py` 运行 `py_compile`（2026-12-05 14:06:53，0 错误）；未运行任何测试、selftest 或 NVDA 实例。
4. 行号以 14:07 工作树为准；若文件继续变化，按附录 B 的哈希核对。

## 附录 B：本轮引用文件快照

| 文件 | 大小 | 修改时间 | SHA-256 前 12 位 |
| --- | --- | --- | --- |
| `addon/globalPlugins/subtitleOCR/tracker.py` | 23,003 | 12-05 13:57:53 | `45F988BF6002` |
| `addon/globalPlugins/subtitleOCR/__init__.py` | 32,649 | 12-05 12:44:11 | `CB13AEA5FF27` |
| `addon/globalPlugins/subtitleOCR/editor.py` | 25,707 | 12-05 12:43:28 | `12E68A226766` |
| `addon/globalPlugins/subtitleOCR/schemes.py` | 23,424 | 12-05 12:43:54 | `424EC4397D3A` |
| `addon/globalPlugins/subtitleOCR/config.py` | 10,405 | 12-05 13:57:01 | `4D109885373D` |
| `addon/globalPlugins/subtitleOCR/modelPacks.py` | 7,566 | 12-05 13:56:26 | `6EE4ABFFE398` |
| `addon/globalPlugins/subtitleOCR/engines/vendor.py` | 5,181 | 12-05 12:44:37 | `70FA58DFF605` |
| `addon/globalPlugins/subtitleOCR/engines/onnx_ppocr.py` | 29,922 | 12-05 13:56:26 | `62E5B703083D` |
| `addon/globalPlugins/subtitleOCR/engines/windows_ocr.py` | 8,176 | 12-05 12:29:32 | `00D77A8AEBC1` |
| `addon/globalPlugins/subtitleOCR/ui/settingsPanel.py` | 20,791 | 12-05 12:23:26 | `C2266FECB13C` |
| `addon/globalPlugins/subtitleOCR/ui/reward.py` | 7,824 | 12-05 12:35:08 | `8010EAB8EA8A` |
| `addon/globalPlugins/subtitleOCR/ui/rewardData.py` | 3,296 | 12-05 12:22:31 | `3BDF4D00138F` |
| `addon/globalPlugins/subtitleOCR/vendor_manifest.json` | 3,036 | 12-05 12:14:25 | `974100E771C1` |
| `addon/manifest.ini`（version 0.9.5） | 16,510 | 12-05 12:31:11 | `59F5FF54A5BC` |
| `tests/test_module_load.py` | 65,393 | 12-05 13:58:06 | `3A3C0C9478AA` |
| `tests/nvda_selftest/globalPlugins/tsSelftest.py` | 44,595 | 12-05 12:35:32 | `3B5DEC613CC9` |
| `tools/build.py` | 8,138 | 12-05 12:42:20 | `DA73B1801FFF` |
| `tools/fetch_vendor.py` | 17,340 | 12-05 12:41:57 | `53C60672F183` |
| `addon/locale/en/LC_MESSAGES/nvda-addon.po` | 30,195 | 12-05 13:59:33 | `47609B2AC570` |
| `addon/locale/en/LC_MESSAGES/nvda-addon.mo` | 28,310 | 12-05 14:00:37 | `1FFB1312E7A6` |

（`docs/review-baseline.md` 为第一轮基线报告，未被修改：50,633 字节，SHA-256 `1F30263A7E051D95E2A810FC2EC6C0DE4B17082DC764F9D2B493485A5C6DD164`。）
