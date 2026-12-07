# subtitleOCR 0.9.6 — DirectML 会话生命周期崩溃：定位、修复与验证

适用版本：0.9.6（0.9.5 的崩溃修复版，仍为 1.0.0 之前的测试版）；0.9.7 的两个后续修复见 `docs/release-0.9.7.md`。

## 1. 用户报告

- 现象：把识别模型切换到“百度OCR 4.0”后开始识别，会报错、弹窗，甚至 NVDA 直接重启。
- 弹窗原文：

  ```
  nvda.exe - 应用程序错误
  0x00007FFD3F00BC80 指令引用了 0x0000000000000090 内存。该内存不能为 read。
  ```

- 特征：没有 Python 异常、没有插件自己的错误播报，属于原生访问违例（`0xC0000005`）；所以 0.9.5 的异常处理、失败计数、日志都不会留下记录。

## 2. 复现

用与插件完全相同的 ONNX Runtime 1.24.4 + DirectML 1.15.4 写了探针（`tools/probe_v4_crash.py`、`tools/probe_dml_cross.py`、`tools/probe_dml_guard.py`）。

- `tools/probe_v4_crash.py v4-switch`：强制标定选择 CPU 识别器（模拟“识别器在显卡上比 CPU 慢”的机器），
  修复前稳定退出码 `-1073741819`（即 `0xC0000005`），与用户弹窗一致。
- 同一台机器上 `v4-auto`（识别器留在显卡）不崩溃；`v5` 的 `v5-switch`（同样强制 CPU）也崩溃。
  **说明崩溃与模型无关，只与“销毁 DirectML 会话”的时机有关。**

最小复现矩阵（`tools/probe_dml_cross.py`，全部在单进程内顺序执行）：

| 场景 | 结果 |
| --- | --- |
| 建 det(DML) → 建 rec(DML) → 销毁 rec（最新）→ 再跑 det | **崩溃** |
| 建 det(DML) → 建 rec(DML) → 销毁 det（非最新）→ 再跑 rec | 正常 |
| 建 det、rec、rec 三个会话，销毁中间一个 → 跑另外两个 | 正常 |
| 建 det、rec、rec 三个会话，销毁最新一个 → 跑另外两个 | **崩溃** |
| 只销毁最新会话、再新建一个 DML 会话 → 跑旧会话 | 正常（共享设备被重建，属巧合，不可依赖） |
| DML det + CPU rec，销毁 CPU rec → 跑 det | 正常 |

结论：**ONNX Runtime 的 DirectML EP 在进程内共享一个设备；销毁“最新创建”的 DirectML 会话会拆掉这个设备，
仍然存活的旧会话下一次 `run` 就会访问违例。** 销毁非最新会话是安全的；创建新会话是安全的。

## 3. 插件里可达的路径

0.9.5 的引擎按“检测器先、识别器后”创建，于是识别器是最新会话：

1. **标定回退（用户命中的路径）**：识别器在显卡上比 CPU 慢 → `_switchRecogniserToCpu` 销毁 DirectML 识别器
   （最新会话）→ 随后 `_warmDetectorFromHint` 在 DML 检测器上跑一帧 → 崩溃。
   百度 OCR 4.0 的识别器在这台机器上恰好慢于 CPU，所以“切到 4.0”稳定触发；5.0 的识别器留在显卡，因此不触发。
2. **多引擎**：识别会话运行期间，编辑器预览引擎创建后又被关闭 → 销毁预览引擎的最新会话 →
   识别引擎的会话被破坏 → 下一帧崩溃。
3. **检测器重建**：窗口尺寸/宽高比变化时 `_rebuildDetector` 销毁检测器（在新顺序下它会是最新会话）→ 同样会破坏识别器。

## 4. 修复

新增 `addon/globalPlugins/subtitleOCR/engines/dml_guard.py`（进程级 DirectML 守卫）：

- 一把可重入锁串行化 **会话创建 / 推理 / 销毁**（DirectML 本身也不允许这些操作重叠）；
- `own()` 登记新会话；
- `retireAll()` 交还会话：**只有进程内没有其它 DML 会话时才真正销毁**，否则挂起（保持存活、不再使用），
  等到最后一个引擎关闭时统一销毁。这样“销毁最新会话”永远发生在没有任何会话会被继续使用的时刻。

`engines/onnx_ppocr.py` 相应调整：

- 创建顺序固定为**识别器先、检测器后**，检测器永远是最新会话；
- 标定阶段只有识别器一个 DML 会话：CPU 胜出时，在“唯一 DML 会话”状态下销毁它，再建 CPU 识别器，最后建 DML 检测器；
  标定结果按（模型目录、GPU 模式、线程数、内存模式、固定宽度）缓存，之后启动不再创建 DML 识别器；
- `_rebuildDetector` 把旧检测器 `retire`（保持存活）而不是销毁，等引擎关闭时统一释放；
- `_disposeSessions` 把会话交给守卫；
- 所有 DML `run` 都经过守卫锁；`prepare` 持有 `_runLock`，避免与 `close` 并发创建/销毁；
- 行为与界面不变，GPU 模式仍按标定结果如实报告“显卡（检测与识别）/ 显卡检测 + CPU 识别 / CPU”。

## 5. 验证

- 修复后复现探针：`v4-switch`、`v5-switch`、`v4-auto`、`v5-auto`、`switch`、`cross`、`cross-cpu`、`resize` 全部退出码 0；
  强制 CPU 识别时运行方式正确报告“显卡检测 + CPU 识别”，且识别结果正常。
- 离线测试：`tests/test_module_load.py` **312 checks PASS**（新增 dml 守卫 9 项、会话创建顺序 5 项）。
- 英文本地化：**303 entries / 302 source strings / 0 problems**。
- 构建：`vendor manifest: verified`、`reward asset: verified`；产物 `dist/subtitleOCR-0.9.6.nvda-addon`，
  278 个文件，94,598,778 字节，版本 0.9.6，SHA-256 `a58339123ec05901096c3c6da6b4386f304459af48da976790f453864000bddb`；
  包内包含 `dml_guard.py`，不含 `ppocr_v3`、不含独立的 `reward.png`。
- NVDA 运行时自测（`tests/run_selftest.ps1`）：新增“DirectML 回退（强制 CPU 识别器）”与“两个引擎同时存在”两步回归检查。
  结果：**TS-TEST: RESULT: PASS (failures=0)**。关键日志：

  ```
  TS-TEST: DirectML fallback: runtime '显卡检测 + CPU 识别' text 'lest subttle 12345 第二行67890' detDml=True recDml=False
  TS-TEST: PASS: DirectML fallback: the detector stays on the graphics card
  TS-TEST: PASS: DirectML fallback: the recogniser uses the CPU
  TS-TEST: PASS: DirectML fallback: the mixed runtime is reported ['显卡检测 + CPU 识别']
  TS-TEST: PASS: DirectML fallback: the next frame still works
  TS-TEST: PASS: two engines: the first engine survives the second closing
  ```

  这正是用户崩溃的路径：PP-OCRv4 + 显卡检测 + 识别器回退 CPU，修复前必崩，修复后连续两帧正常。

## 6. 残余风险

- 多引擎重叠期间，被 retire 的会话会保留到最后一个引擎关闭，显存占用会暂时增加（常见情况约 2 个会话，
  例如编辑器预览与识别会话短暂重叠），最后一个引擎关闭后全部释放。同一引擎在长会话里反复因窗口尺寸变化
  重建检测器时，每次重建也会保留一个旧检测器，直到停止识别才释放；正常情况下次数很少，反复缩放窗口才会累积。
- 0.9.7 补上了两个后续缺陷：检测器重建编译失败时，失败的新 DirectML 会话没有交还守卫，导致它永久留在
  owned 集合里，并连带阻止之后所有 retire 会话被释放；GPU 自动回退到 CPU 时，`_disposeSessions()` 清空了
  字典后没有重新载入，识别结果全为空。两处都已修复并有离线回归测试。
- 修复依赖 ONNX Runtime 1.24.4 的 DirectML 行为（1.24.4 是最后一个提供 DML 的版本）。守卫的假设已写在模块文档里，
  将来若更换运行时必须重新验证。
- 崩溃只发生在 GPU 模式；CPU 模式不经过守卫的销毁延迟（CPU 会话直接释放），不受影响。
