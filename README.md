# 泡泡桌宠（paopao-pet）

自建桌宠项目的公开源码与素材仓库：**桌宠壳 + 陪伴网关 + 统一记忆**。

> **别的 AI 要从零复刻：先读 [`AI-SETUP.md`](AI-SETUP.md)。**
> 这里不是一键安装包；Windows 底座、Python、API Key、角色素材和可选语音环境按手册准备。
>
> **默认状态**：核心文字聊天和桌面宠可用；所有可选模块和语音默认关。
> 语音启用前必须让用户在六种引擎里选一种；当前人格只是泡泡的简化示例，不是通用人格。

## 目录

- [`pet/`](pet/)：自建桌宠壳（PySide6）。透明窗、点击/拖拽、动作、聊天窗、小游戏联动、娜洛/列车角色聊天、房间/待办/唱歌/学歌等；入口 [`pet/paopao_pet.py`](pet/paopao_pet.py)。
- [`gateway/`](gateway/)：陪伴网关（`127.0.0.1:9888`，OpenAI 兼容）。聊天、识屏、语音 ASR/TTS、直播助手、看片、小游戏、气泡、记忆写入；入口 [`gateway/gateway.py`](gateway/gateway.py)。
- [`memory/`](memory/)：统一记忆。L1 识海 + L2 实时经历 + L3 此刻状态；说明见 [`memory/README.md`](memory/README.md)。
- [`DEFAULT_PERSONA.md`](DEFAULT_PERSONA.md)：默认两行泡泡人格（仅作演示/起点）。
- [`AI-SETUP.md`](AI-SETUP.md)：给别的 AI 的安装、人格、语音六选一和可选模块配置手册。
- [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)：第三方代码、素材来源和许可。
- [`LICENSE`](LICENSE)：本仓库自写代码的 MIT 许可。

## 快速开始

```powershell
git clone https://github.com/zuoyu123654/paopao-pet.git
cd paopao-pet
```

1. 按 [`AI-SETUP.md`](AI-SETUP.md) 第 2–3 节装桌宠底座（v4.4.0 经典版）、角色包和网关；网关配置模板 [`gateway/config.example.json`](gateway/config.example.json) 所有可选开关默认关。
2. 网关：
   ```powershell
   cd gateway
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   # 在本地 config.json 填 api_key / 上游模型；不要提交它
   powershell -ExecutionPolicy Bypass -File .\start.ps1
   ```
3. 桌宠壳：`cd ..\pet` 后跑 `.\run.bat`；或 `python paopao_pet.py`。
4. 验证：`Invoke-WebRequest http://127.0.0.1:9888/health -UseBasicParsing`。

## 默认设置和人格

- `gateway/config.example.json` 与代码里的 `DEFAULTS` 都按「**可选模块全关**」发：识屏、语音、直播、看片、DSH、气泡、记忆摘要、主动存在感、自己玩、房间等都不主动开。核心聊天可用。
- 默认人设是 [`DEFAULT_PERSONA.md`](DEFAULT_PERSONA.md) 的两行泡泡；`pet/paopao_pet.py` 和 `gateway/gateway.py` 的代码回退也用这两行。
- 这套人设、提示词、动作名称、语音和表情素材只对**泡泡**负责。换人格时按 [`AI-SETUP.md`](AI-SETUP.md) 第 4 节整体改；不要只替换名字后保留泡泡的口头禅和音色。
- 建议让用户自己决定要不要使用默认泡泡；否则从新人格卡开始。

## 语音（默认关，六选一）

网关的语音**默认关闭**。在用户选定引擎之前不要开 `tts.enabled`、不要填 Key、不要试听。可选：

1. `edge`：edge-tts（需联网）
2. `sapi`：Windows 本地语音
3. `doubao`：豆包语音 2.0
4. `mimo`：小米 MiMo
5. `gpt-sovits`：大肥鱼 / 泡泡的本地 GPT-SoVITS 音色（要权重和环境；别的角色别用）
6. `custom`：其他兼容 OpenAI `/audio/speech` 的语音 API Key

每种引擎的配置、Key 存放、依赖和验证见 [`AI-SETUP.md`](AI-SETUP.md) 第 5 节。桌宠底座自带的报时语音是另一套，默认也别叠开。

## 附件 / 大文件

仓库的 [Release `assets-v1`](https://github.com/zuoyu123654/paopao-pet/releases/tag/assets-v1) 放可选大文件：

- `shenshen.zip`：角色动作包（解压到 `%APPDATA%\dsh-pet-standalone-webm-chat\characters\`）；
- 泡泡 GPT-SoVITS v2Pro 音色包：两个权重、参考音频、推理 YAML 和安装说明。

上游程序/素材：

- 桌宠底座：[MerZlin/dsh-pet-indesktop](https://github.com/MerZlin/dsh-pet-indesktop)（经典版 v4.4.0；**不要用 v5.x**，架构不兼容）；
- 动画素材来源：[PC2005-cloud/dsh-pet](https://github.com/PC2005-cloud/dsh-pet)；
- GPT-SoVITS：[RVC-Boss/GPT-SoVITS](https://github.com/RVC-Boss/GPT-SoVITS)。

## 不在 git 历史里的东西

- API Key、Token、B站 Cookie、`credential.json`、`owner.json`、`config.json` 等本地配置；
- `logs/`、`audio/`、`room_state/`、`memory/state/`、`ledger.jsonl`、`facts.jsonl`、游戏/聊天存档；
- 角色包、声音权重、GPT-SoVITS/ASR 模型、Edge `_edge_profile/`、1.7GB 以上的动作素材；大文件按 Release/本地准备；
- `_diag/` 本机诊断脚本、`__pycache__/`、`.bak-*` 备份。

> 角色包按上游的 CC BY-NC-SA 4.0 公开（署名 · 非商业 · 相同方式共享），不是任意再分发/商用。旧说明若与本 README、[`AI-SETUP.md`](AI-SETUP.md) 或 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) 冲突，以这三份为准。

## 许可

- 自写代码：MIT，见 [`LICENSE`](LICENSE)。
- 小鲸鱼识海 little-whale-memory V2.0.2（MIT）、气泡组件（MIT）、websocket-client（Apache-2.0）、brotli（MIT）等见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。
- 角色立绘/动作素材：**CC BY-NC-SA 4.0**（署名 · 非商业 · 相同方式共享），与 MIT 不兼容；商用或换角色请换素材。
- 泡泡音色包只服务本仓库演示；参考音频/训练素材的权利与商用限制由使用者确认，不要拿它给别的人格配音或商用。
