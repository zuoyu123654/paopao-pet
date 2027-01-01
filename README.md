# 泡泡桌宠（paopao-pet）

自建桌宠项目的完整私有备份：**桌宠壳 + 陪伴网关 + 统一记忆**。

> 这是开发/备份仓库，不是开箱即用的一键安装包。部分功能依赖本机 Windows、桌面程序、DeepSeek API、本地 TTS/ASR 和 B站账号；所有运行配置、模型权重、素材和账号数据都不在本仓库里。

## 目录

- [`pet/`](pet/)：桌面桌宠壳。PySide6 透明窗、动作/表情、点击/拖拽、桌宠/小游戏聊天、娜洛和列车角色聊天、房间/待办/唱歌/学歌等；入口 `pet/paopao_pet.py`，说明见 [`pet/README.md`](pet/README.md)。
- [`gateway/`](gateway/)：陪伴网关，本地 `127.0.0.1:9888`，OpenAI 兼容。负责聊天、识屏、语音 ASR/TTS、看片字幕、直播助手、小游戏（`webgames/`）、气泡和记忆写入；说明见 [`gateway/README.md`](gateway/README.md)。
- [`memory/`](memory/)：统一记忆模块（`hub.py`）和小鲸鱼识海 `vendor/little_whale_memory.py`；说明见 [`memory/README.md`](memory/README.md)。
- [`LICENSE`](LICENSE)：项目代码的 MIT 许可。第三方组件与素材的许可见各目录内文件及 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。

## 不在仓库里的东西（很重要）

本仓库是**源码快照**，以下内容有意排除：

- `config.json`、`credential.json`、`owner.json`、API Key、Token、Cookie、B站账号凭据；
- `logs/`、`audio/`、`room_state/`、`ledger.jsonl`、`facts.jsonl`、游戏存档、聊天记录、统一记忆的 `state/`；
- `_diag/` 本机诊断脚本、`__pycache__/`、`.bak-*` 备份；
- GPT-SoVITS/RVC 声音权重（单文件超过 100MB，按 `gateway/README.md` 放 Release/本地）；
- 角色立绘和动作帧（本机 `%APPDATA%` 下有 1.7GB 以上，来自上游素材包，按 `pet/README.md` 的署名和许可自行准备）；
- 小游戏 Edge 的 `_edge_profile/`。

代码里仍有相当多面向这台机器的绝对路径（例如 `D:\app1\...`、`%APPDATA%\bili-cli\...`、本机 TTS/B站路径）。换机器跑之前按自己的目录改，或补一个配置层；公开仓库前也请再检查一遍这些路径、人格文件和素材许可。

## 快速看代码

```powershell
# 看桌宠本体
Get-Content .\pet\paopao_pet.py -TotalCount 80

# 看网关入口和配置样例
Get-Content .\gateway\gateway.py -TotalCount 80
Get-Content .\gateway\config.example.json -TotalCount 80

# 看统一记忆
Get-Content .\memory\hub.py -TotalCount 80
```

## 启动思路（按需补配置）

1. 桌宠壳：准备 Python + PySide6 和角色素材，在 `pet/` 里运行 `python paopao_pet.py`（或看 `run.bat`）。
2. 网关：在 `gateway/` 里准备虚拟环境，装 `requirements.txt`；复制 `config.example.json` 为 `config.json`，填自己的 API Key、TTS/ASR、B站账号和路径；再运行 `gateway.py`（或 `start.ps1`）。
3. 统一记忆：`memory/` 是纯标准库模块；首次运行会在 `memory/state/` 下建识海和经历流，不要把真实 `state/` 提交进 Git。

## 直播助手说明

直播弹幕/礼物走 B站 WebSocket；`gateway/vendor/` 里带了 `websocket-client 1.9.2` 和 `brotli 1.2.1`，运行时由 `host_mode.py` 优先加载。它支持旧 `SEND_GIFT`、新版 `SEND_GIFT_V2`（人气票/粉丝灯牌等 protobuf 礼物）、礼物合并去重、老大本人 UID 识别、气泡停留等逻辑。**B站房间号、账号 UID、Cookie 不在仓库里，需要自己配置。**

## 许可与来源

- 本项目自写代码：MIT（见 `LICENSE`）。
- 小鲸鱼识海：little-whale-memory V2.0.2，MIT，见 `memory/vendor/`。
- 气泡组件：来自 dsh-pet-indesktop，MIT，见 `gateway/bubble/`。
- websocket-client（Apache-2.0）、brotli（MIT）等：许可见各自 dist-info。
- 角色立绘/动作素材：不随本仓库分发；上游为 aboutme-pets / PC2005-cloud/dsh-pet / crosspet 等，公共发布/二创必须遵守上游署名和非商用要求，详见 `pet/README.md` 与 `THIRD_PARTY_NOTICES.md`。
