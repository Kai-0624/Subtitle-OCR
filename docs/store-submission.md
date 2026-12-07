# 发布到 NVDA 附加组件商店

本文件是 0.9.8 的发布清单，记录建仓库、推送、创建 Release 和提交商店的步骤。0.9.8 已提交商店：Issue [#13583](https://github.com/nvaccess/addon-datastore/issues/13583)，PR [#13585](https://github.com/nvaccess/addon-datastore/pull/13585)。仓库已设为 Public。

- 插件 ID：`subtitleOCR`
- 版本：`0.9.8`，通道：`stable`
- 仓库：<https://github.com/Kai-0624/Subtitle-OCR>
- 下载地址（Release 发布后生效）：
  `https://github.com/Kai-0624/Subtitle-OCR/releases/download/v0.9.8/subtitleOCR-0.9.8.nvda-addon`
- 发布者署名：`kai-k@foxmail.com`
- 许可证：GPL v2 / <https://www.gnu.org/licenses/gpl-2.0.html>

## 1. 建仓库

1. 打开 <https://github.com/new>。
2. **Repository name** 直接填 `Subtitle-OCR`（带连字符，不要填带空格的写法）。仓库名必须与 `manifest.ini` 里 `url`、以及下面所有下载地址一致，否则商店条目的主页链接会 404；如果你非要用别的名字，改完仓库名后必须同步改 `manifest.ini` 的 `url` 并重新构建。
3. 选 **Public**（商店要求匿名下载；可以先建 Private 做准备工作，但在提交商店前必须改为 Public）。
4. **不要**勾选 “Add a README file”、“Add .gitignore”、“Choose a license”——仓库必须是空的，否则第一次推送会被拒绝。
5. 点 **Create repository**。

## 2. 推送源码

在项目根目录执行（先加 `-DryRun` 可以只做检查、不推送）：

```powershell
powershell -ExecutionPolicy Bypass -File tools\publish.ps1 -DryRun
powershell -ExecutionPolicy Bypass -File tools\publish.ps1
```

脚本会先核对 `dist` 里的产物与本文件 `.sha256` 是否一致、仓库是否已创建，然后用 SSH 推送。默认远程是 `git@github.com:Kai-0624/Subtitle-OCR.git`，因此 `~/.ssh/config` 里要有可用的 GitHub 密钥。

被 `.gitignore` 排除、**不会**进入仓库的内容：`dist/`、`addon/globalPlugins/subtitleOCR/_vendor/`、`addon/globalPlugins/subtitleOCR/models/`、`tools/.venv*/`、`tools/.pydeps_*/`。仓库只有约 1.3 MB 源码；模型和运行库由 `python tools/fetch_vendor.py` 重新下载，这是为了避免把 90 MB 二进制塞进 git（GitHub 单文件上限 100 MB）。

## 3. 建 Release（商店从这里下载）

1. 打开 <https://github.com/Kai-0624/Subtitle-OCR/releases/new?tag=v0.9.8>。
2. **Tag** 填 `v0.9.8`（必须完全一致，下载地址由它决定）。
3. **Release title** 填 `subtitleOCR 0.9.8`。
4. 说明可粘贴 `CHANGELOG.md` 中 0.9.8 一节的内容。
5. 在附件区拖入**两个**文件：
   - `dist/subtitleOCR-0.9.8.nvda-addon`
   - `dist/subtitleOCR-0.9.8.nvda-addon.sha256`
6. 点 **Publish release**（不要存成 draft，也不要勾 pre-release）。

> Release 发布之后，**不要**替换或删除这个 `.nvda-addon` 文件。商店用 SHA-256 保证版本不可变，替换文件会导致校验失败；发布新版本应当新建 tag 和 Release。

## 4. 验证下载地址

商店会真的去下载这个 URL 并核对哈希。先自己验一遍：

```powershell
$url = 'https://github.com/Kai-0624/Subtitle-OCR/releases/download/v0.9.8/subtitleOCR-0.9.8.nvda-addon'
$tmp = Join-Path $env:TEMP 'subtitleOCR-check.nvda-addon'
Invoke-WebRequest -Uri $url -OutFile $tmp -UseBasicParsing
"{0} bytes" -f (Get-Item $tmp).Length
(Get-FileHash $tmp -Algorithm SHA256).Hash
Remove-Item $tmp
```

期望值：

```
94,608,867 bytes
C8674C15FF855143C1B89DFF12EA619CDAF94B72F053887B53356634127B50E9
```

## 5. 提交商店工单

打开 <https://github.com/nvaccess/addon-datastore/issues/new?template=registerAddon.yml>，按下面填写（表单只有这 6 项，标题会自动加 `[Submit add-on]: ` 前缀）：

| 字段 | 填写内容 |
| --- | --- |
| Download URL | `https://github.com/Kai-0624/Subtitle-OCR/releases/download/v0.9.8/subtitleOCR-0.9.8.nvda-addon` |
| Source URL | `https://github.com/Kai-0624/Subtitle-OCR` |
| Publisher | `kai-k@foxmail.com` |
| Channel | `stable` |
| License Name | `GPL v2` |
| License URL | `https://www.gnu.org/licenses/gpl-2.0.html` |

提交后不用管，等结果即可。`manifest.ini` 里的 `summary`、`description`、`changelog`、`url` 会被自动读取生成商店元数据，所以**不要**再改动已经发布的那个 `.nvda-addon`。

## 6. 之后会发生什么

1. 机器人起一个分支并提 PR，自动校验下载地址、SHA-256、manifest 和版本。
2. 同时用 VirusTotal 扫描。这个包 90 MB、内含 numpy / onnxruntime / DirectML 的 DLL，扫描较慢；若被误报，按工单里的提示说明或联系 <addon-reviews@nvaccess.org>。
3. **首次**提交这个插件需要 NV Access 人工批准（官方说明最长 2 周）；你自己是作者，不需要额外动作。
4. 校验和审批都通过后 PR 自动合并，插件出现在 NVDA 的“附加组件商店”里。
5. 以后发新版：改 `manifest.ini` 的 `version` 与 `changelog` → `python tools/build.py` → 新 tag 的 Release → 再提交一次同样的表单，不再需要审批。

## 7. 本次为上线做的改动

相对最初的 0.9.8 产物，为了让商店条目正确、可校验，做了这些调整：

- **`manifest.ini` 的 `changelog` 只保留 0.9.8**，并去掉了 “(development release)”。NVDA 规定该字段是“上一版到本版的变化”，商店会把整段原样当作 0.9.8 的更新日志；原来 17 KB 的全量历史会显示成 0.5.0 以来所有版本的变更。仓库里的更新记录已改为从 0.9.8 开始，只写当前版本的功能概览，见 `CHANGELOG.md`；更早版本的更新记录已放弃。
- **新增 `addon/locale/en/manifest.ini` 与 `addon/locale/zh_CN/manifest.ini`**。商店会从 `locale/*/manifest.ini` 读取译名，这样英文用户看到 “Video Subtitle OCR”。注意两份都必须有：NVDA 在界面语言为 `zh_CN` 时会依次回退 `zh_CN → zh → en`，只放 `en` 会让中文用户反而看到英文名称。
- **`manifest.ini` 新增 `url`**，作为商店条目的主页链接（`https://github.com/Kai-0624/Subtitle-OCR`）。
- 重新构建后的产物：283 个文件，94,608,867 字节，SHA-256 见上。

## 8. 校验记录

用 NV Access 官方的 `addon-datastore` 校验代码（`validation/_validate`）离线跑过全部不依赖下载的检查，全部通过：

- `createJson.py` 能从产物里读出 manifest 并生成商店元数据（含 `en`、`zh_CN` 两条翻译）；
- 元数据符合 `addonVersion_schema.json`；
- `sha256` 与产物一致；`displayName` / `description` / `changelog` / `homepage` 与 manifest 逐字段一致；
- `addonId`、目录名、文件名、版本号互相对应；
- `minimumNVDAVersion=2026.1`、`lastTestedNVDAVersion=2026.3` 都在 `nvdaAPIVersions.json` 中，且都不是 beta/alpha，因此 `stable` 通道可用；
- 下载 URL 为 https 且以 `.nvda-addon` 结尾。

唯一没有离线验证的是“公网能否真的下载到这个文件并匹配哈希”，这要等第 3 步的 Release 建好之后才能确认。

## 9. 0.9.8 提交状态（2026-12-07）

- 仓库已转为 **Public**，匿名下载 Release 资产返回 HTTP 200。
- 商店 Issue：[#13583](https://github.com/nvaccess/addon-datastore/issues/13583)，已自动加上 `autoSubmissionFromIssue` 标签。
- 自动生成的 PR：[#13585](https://github.com/nvaccess/addon-datastore/pull/13585)，新增 `addons/subtitleOCR/0.9.8.json`；自动校验和 pre-commit 检查全部通过。
- VirusTotal：0 malicious / 0 suspicious，6 type-unsupported，67 undetected。
- 社区讨论帖：[#13584](https://github.com/nvaccess/addon-datastore/discussions/13584)。
- 因为这是该插件 ID 的首次提交，还需要 NV Access 人工批准 submitter（官方说明最长约 2 周）。批准后若校验仍通过，PR 会自动合并，插件随后出现在附加组件商店。
