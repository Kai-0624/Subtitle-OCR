# 参与开发

## 环境

- Windows 10/11（64 位）。
- NVDA 2026.1 或更高版本，用于运行时自检。
- Python 3.12 可以跑纯逻辑测试；ONNX 引擎测试需要 CPython 3.13。

## 获取依赖与构建

首次构建需要联网下载固定版本的 numpy、onnxruntime 和三套 PP-OCR 模型：

```powershell
python tools/fetch_vendor.py
python tools/build.py
```

产物位于 `dist/subtitleOCR-<版本>.nvda-addon`。`_vendor/`、`models/` 和 `dist/` 都被 `.gitignore` 排除，不要提交进仓库。

## 测试

```powershell
python tests/test_module_load.py
python tests/test_module_load.py --engine
powershell -ExecutionPolicy Bypass -File tests/run_selftest.ps1
```

`--engine` 在运行库无法导入时会记为失败，因此绿色结果代表 ONNX 流水线真的运行过。运行时自检需要先退出当前 NVDA，它使用独立配置目录，不会影响日常配置。

## 提交改动

- 保持完全离线：不要引入联网请求、云 OCR 或运行时下载。
- 界面和提示必须可用读屏操作，不要用 `ShowModal` 阻塞 NVDA 主线程。
- 默认快捷键不得覆盖 NVDA 内置命令；新增命令应可在“输入手势”中修改。
- 修改用户可见行为时，在 `CHANGELOG.md` 当前版本下补充说明。
- 提交前至少跑一遍纯逻辑测试；涉及识别引擎时再跑 `--engine`。
- 不要提交 `__pycache__`、虚拟环境、模型、依赖树或构建产物。

## 许可证

贡献的代码按 GNU General Public License v2 或更高版本授权。第三方组件与模型许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
