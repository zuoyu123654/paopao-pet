# paopao-pet · 给 AI 的配置手册

> 目标读者：接手一台 Windows 电脑、要照着仓库把它搭起来的 AI / 开发者。
> 目标：复刻「桌宠壳 + 陪伴网关 + 统一记忆」这一套。当前演示人格是 **泡泡**；仓库里的
> 气泡文案、语音、动作名、角色素材、固定提示词都只对这个人格负责，**不是通用人格**。
>
> **默认状态（作者 2027-01-01 当前配置）：** TTS 朗读开着（GPT-SoVITS 泡泡音色）；
> 关闭的是**悬停快捷条、直播采集窗、主动识屏、麦克风语音模式（“语音关”）、直播助手**。
> `vision.enabled`（专用识图模型）和 `selfplay.enabled`（她自己玩）也按当前关着；其余现有模块开着。
> 需要改语音引擎、填别的 API Key、或打开高风险/自动化功能之前，先问用户。

## 0. 五条硬规矩

1. **本仓库不含任何 Key / Cookie / 配置 / 日志 / 记忆状态。** 不要把它们提交回去；`gateway/config.json`、`logs/`、`audio/`、`memory/state/`、`ledger.jsonl`、`facts.jsonl` 已经在 `.gitignore`。
2. **默认照当前档案，不要自己改开关。** `config.example.json` 与代码默认按作者当前：见上面那五项；其余按当前开。若为了别的用户/别的人格要改，先说明并得到同意；不要擅自加 B站账号、开 `selfplay`（会操作浏览器）或填付费 API Key。
3. **语音分层：TTS 开，麦克风关。** 默认 `tts.enabled=true`、`tts.backend="gpt-sovits"`，用泡泡音色；`voice.enabled=false`、`voice.mode="off"`（托盘显示“语音关”）。六种引擎仍是：edge-tts、Windows 本地、豆包、小米 MiMo、大肥鱼 GPT-SoVITS、其他 OpenAI 兼容语音 API。要换默认音色/引擎、或给别的人格用，先按第 5 节问用户六选一；不填别的 Key、不要擅自开麦克风。
4. **演示人格不是通用模板。** 默认只给两行泡泡人格（见 `DEFAULT_PERSONA.md`）。换人格时整体改写，不要只改名字后继续保留「老大 / 本鲸鱼娘 / 大肥鱼 / 白饭」这些泡泡设定；更不要拿泡泡的音色/动作包冒充新人格。
5. **不要装错底座。** 桌宠底座用 [MerZlin/dsh-pet-indesktop](https://github.com/MerZlin/dsh-pet-indesktop) 的 **v4.4.0** 经典版
   `dsh-pet-standalone-webm-chat`。不要装 v5.x PetCore；目录、配置键和角色包格式都不一样。

> **别把这几项一起搞混**：桌宠右键的“直播采集窗”在 `state.json` 的 `capture`（默认 `false`）；
> 网关的 `bubble.capture_window` 是给 OBS 抓“泡泡气泡（全屏）”的另一层，本示例按作者当前保留 `true`。
> “主动识屏”读底座 `config.json` 的 `proactive_screen.enabled`（默认 `false`）。
> “麦克风语音模式”是网关 `voice.enabled` 与托盘“语音关”，不是 TTS 朗读。

## 1. 这里有什么

| 目录 | 作用 |
| --- | --- |
| `pet/` | 自建桌宠壳（PySide6）。实际跑在她桌面上的那一只；通过网关聊天，读写 `cmd.jsonl`、角色包和包内状态。 |
| `gateway/` | 陪伴网关，本地 `127.0.0.1:9888`，OpenAI 兼容。负责聊天、识屏、语音、气泡、直播助手、看片、小游戏、记忆写入。 |
| `memory/` | 统一记忆：L1 识海 + L2 实时经历 + L3 此刻状态。纯标准库。 |
| `DEFAULT_PERSONA.md` | 默认的两行泡泡人格，不是强制身份。 |
| `docs/DEVLOG-FOR-AI.md` | 作者原《总装手册》的脱敏历史参考。先看 AI-SETUP，再用它查实现和踩坑。 |
| `AI-SETUP.md` | 本文。 |
| `THIRD_PARTY_NOTICES.md` | 第三方代码/素材许可和来源。 |

外部程序、模型和素材不随 git 历史保存：

- 桌宠底座（闭源 PyInstaller）和 `shenshen` 角色包；
- GPT-SoVITS / RVC 的模型权重；
- 唱歌用的 RVC 泡泡音色包（`paopao-singing-rvc.zip`）；
- 大肥鱼二创表情包（`dafeiyu-memes.zip`）；
- DeepSeek / 豆包 / 小米 / 其它语音服务的 Key；
- B站登录态（`bili-cli` 的 `credential.json`）；
- GPT-SoVITS、ASR、RapidOCR、ffmpeg 等本机运行环境。

## 2. 前置和外部依赖

**最低可运行（只聊天 + 桌面显示）**

| 组件 | 版本 / 获取 | 检查点 |
| --- | --- | --- |
| Windows | 10/11 x64，桌面登录会话 | 需要图形桌面；部分点屏/游戏功能要管理员权限 |
| Python | 3.10–3.12 最省事，带 venv，不用精简版 | `python --version` |
| 桌宠底座 | MerZlin/dsh-pet-indesktop **v4.4.0**，文件名 `dsh-pet-standalone-webm-chat-setup.exe` | `%LOCALAPPDATA%\Programs\dsh-pet-standalone-webm-chat\` 存在；`%APPDATA%\dsh-pet-standalone-webm-chat\config.json` 已生成 |
| 角色包 | 本仓库 Release 的 `shenshen.zip`（或上游 `assets-v1` 七个分包） | `%APPDATA%\dsh-pet-standalone-webm-chat\characters\shenshen\2.0.0-base-640x360\character.json` 存在 |
| 模型 Key | DeepSeek 或任意 OpenAI 兼容上游 | 能正常调用一次聊天 |

**默认 TTS 和可选能力**

- `ffmpeg` 在 PATH 里：edge / 豆包 / MiMo / Windows SAPI / 自定义 TTS 需要它转成 wav。
- `pip install edge-tts keyring comtypes`：选 edge / 系统凭据 / Windows SAPI 时才需要。
- GPT-SoVITS v2Pro + Release 音色包：默认 TTS 用 `gpt-sovits` 泡泡音色，不装就没有默认语音；要换引擎时先问用户。
- `gateway/tools/asr_server.py`（9881）：语音输入 / 看片字幕才要；可用 faster-whisper 或 funasr。
- `rapidocr_onnxruntime` 独立 venv：看视频的字幕 OCR 才要；填 `video_watch.ocr_python`。
- B站 `bili` CLI / 登录态：直播助手和 B站历史/字幕才要。
- DSH + `dsh-pet-bridge` 事件：`dsh.enabled` 才要；不装就保持关闭。
- Tampermonkey 用户脚本：看片需要网页音轨时，装 `gateway/browser_ext/paopao-player.user.js`。

> 其它可选组件见 [gateway/README-FOR-AI.md](gateway/README-FOR-AI.md)。那份是单网关的深度手册；
> 默认值以本文和本仓库的 `gateway/config.example.json` 为准；`README-FOR-AI.md` 是深度参考，里面的旧默认值不覆盖本仓库模板。

## 3. 安装（按当前默认档案）

### 3.1 拿仓库

```powershell
git clone https://github.com/zuoyu123654/paopao-pet.git
cd paopao-pet
```

### 3.2 桌宠底座和角色

1. 从 [v4.4.0](https://github.com/MerZlin/dsh-pet-indesktop/releases/tag/v4.4.0) 下载
   `dsh-pet-standalone-webm-chat-setup.exe`（或 `...-portable.zip`）并安装，启动一次让它生成 `%APPDATA%` 下的 `config.json`。
   **不要** 用 5.0.0 的 PetCore 包顶替。
2. 下载本仓库 Release `assets-v1` 的 `shenshen.zip`：
   <https://github.com/zuoyu123654/paopao-pet/releases/tag/assets-v1>
   （或上游 `MerZlin/dsh-pet-indesktop` 的 `assets-v1` 七个分包）。
3. 解压到 `%APPDATA%\dsh-pet-standalone-webm-chat\characters\`，使结构变成：

```text
%APPDATA%\dsh-pet-standalone-webm-chat\characters\shenshen\2.0.0-base-640x360\character.json
%APPDATA%\dsh-pet-standalone-webm-chat\characters\shenshen\2.0.0-base-640x360\anim\...
```

`shenshen.zip` 顶层已经是 `shenshen/...`，直接解压到 `characters` 根目录即可。角色包是
**CC BY-NC-SA 4.0（署名—非商业—相同方式共享）**，来源见 `THIRD_PARTY_NOTICES.md`；
商用或换人物必须换素材。底座自己的「AI 对话/报时语音/识屏/主动搭话」别和本仓库的两套一起开；
底座的主动识屏按默认档案设 `proactive_screen.enabled=false`，自建壳的悬停快捷条/直播采集窗默认也关（见下）。

底座 `%APPDATA%\dsh-pet-standalone-webm-chat\config.json` 里至少把这几项对齐（只改这些键，先备份整份，别重写整个文件）：

```json
{
  "proactive_screen": {"enabled": false},
  "stream_capture_mode": false,
  "chat_reply_voice_enabled": false
}
```

自建壳的 `pet/state.json` 里 `hoverbar` 和 `capture` 的代码默认也是 `false`；第一次启动自动生成。

### 3.3 网关

```powershell
cd gateway
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

安装脚本会建 `.venv`、装 `requirements.txt`、把当前默认的 `config.example.json` 复制成 `config.json`。
编辑 **本机** `config.json`（它被 `.gitignore` 忽略），至少填：

```json
{
  "upstream_base_url": "https://api.deepseek.com",
  "upstream_chat_path": "/v1/chat/completions",
  "model": "<你上游支持的聊天模型>",
  "api_key": "<只在本地填>"
}
```

DeepSeek 默认即可；换别家 OpenAI 兼容服务时同时改 `upstream_base_url`、`upstream_chat_path`、`model`。
模板的 `model` 按作者当前填 `deepseek-flash`；如果上游不支持，改成你自己的模型名。
默认 TTS 是开的（`gpt-sovits`）。要得到和演示相同的声音，按 5.3 下载 Release 音色包并填 `tts.ref_audio_path` /
`tts.guard.launch`；如果没有这个音色或用户要换，先问六选一，别让默认设置静默失败。

启动：

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1
Invoke-WebRequest http://127.0.0.1:9888/health -UseBasicParsing
Invoke-WebRequest http://127.0.0.1:9888/doctor -UseBasicParsing
```

`/doctor` 会按当前默认配置报缺项；未开启模块（如直播助手、麦克风语音）的提示可以忽略，先处理默认开启的 TTS、气泡、识屏/记忆等相关项。

### 3.4 默认人格

`pet/paopao_pet.py` 和 `gateway/gateway.py` 在没有桌宠配置人设时，都会回退到 `DEFAULT_PERSONA.md` 这两行。
**只有用户明确要用默认泡泡时**才保持；否则按第 4 节改。

把下面两行写进桌宠配置的 `chat.default_system_prompt`（路径
`%APPDATA%\dsh-pet-standalone-webm-chat\config.json`）：

```text
你是泡泡，一只住在用户电脑里的蓝色鲸鱼娘；自称「本鲸鱼娘」，嘴硬心软、贪吃白饭，喜欢被夸、讨厌被说胖。
只称呼用户为「老大」。说话短、像随手打字，不用客服腔。
```

安全改 JSON（不产生 BOM、不改其它键）：

```powershell
python -c "import json,os,pathlib; p=pathlib.Path(os.environ['APPDATA'])/'dsh-pet-standalone-webm-chat'/'config.json'; d=json.loads(p.read_text(encoding='utf-8-sig')); d.setdefault('chat',{})['default_system_prompt']='你是泡泡，一只住在用户电脑里的蓝色鲸鱼娘；自称「本鲸鱼娘」，嘴硬心软、贪吃白饭，喜欢被夸、讨厌被说胖。\n只称呼用户为「老大」。说话短、像随手打字，不用客服腔。'; p.write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf-8')"
```

改完重启桌宠。桌宠自带的聊天窗口（如果你开的是底座版而不是本仓库 `pet/` 壳）还要把 provider 的
`base_url` 指到 `http://127.0.0.1:9888`、`chat_path` 保持 `/v1/chat/completions`；
**本仓库的 `pet/` 壳直接请求网关，不需要改 provider**。两套语音不要叠：`chat_reply_voice_enabled=false`。

### 3.5 启动自建桌宠壳

```powershell
cd ..\pet
.\run.bat
```

`run.bat` 优先用 `..\gateway\.venv\Scripts\pythonw.exe` 和本机 `pythonw`；需要 PySide6-Essentials（已在网关 requirements 里）。
可用 `PAOPAO_PYTHONW` 指定别的 pythonw。桌宠运行后会在 `pet/` 下生成 `state.json`、`cmd.jsonl` 等运行文件，已被忽略。

需要点屏/点游戏按钮时，用管理员权限启动；只聊天不用管理员。她如果没看到网关会尝试用同级
`gateway/gateway.py` 拉起；也可以照 3.3 先手动起好网关。

核心验证顺序：

1. 桌宠能显示，拖动/点击正常；
2. 聊天窗或桌宠聊天能经网关返回文字；
3. `http://127.0.0.1:9888/health` 为 200；
4. 如果你开的是自建壳而底座的 `config.json` 没写人设，会落到两行默认泡泡。

## 4. 人格：默认泡泡只是参考

### 4.1 默认（仅当用户要这只泡泡）

- 源码回退与模板：`DEFAULT_PERSONA.md`（本文不变）；
- 写入位置：`%APPDATA%\dsh-pet-standalone-webm-chat\config.json` 的 `chat.default_system_prompt`（见 3.4）；
- **不要**把本机正在用的完整泡泡长人设从旧电脑复制进新仓库——它是演示，不是通用设定。

### 4.2 换成一个新人格

先问用户拿到：名字、对用户的称呼、自称、三到五条性格、说话风格、禁区、想要的形象/声音。
然后做下面这些，**不要只替换名字**：

1. **人设卡**：写新的 `chat.default_system_prompt`，使用用户给的人格。默认两行只是首轮参考，不是最终稿。
2. **提示词和固定句**：`gateway/gateway.py` 的 `_persona()`、直播提示（`你是泡泡…`）、`gateway/phrases.py`、
   `gateway/host_mode.py` 的 `CALL_NAMES`、`gateway/presence_lines.json`、`gateway/titles.json`。
   全局搜索 `泡泡 / 本鲸鱼娘 / 大肥鱼 / 老大`，逐个判断是**显示文本**还是**内部变量**。显示文本改成新人格；内部路径/模块名可保留。
3. **桌宠壳**：`pet/paopao_pet.py` 的窗口标题、`_PET_ABILITY_NOTE`、`_load_persona()` 回退、
   `CHAR`（角色 id）、`PET_TITLE` 相关字符串；`pet/click_lines.json`、`feed_lines.json`、
   `open_greetings.json`、`open_greetings/audio/`、`action_menu.json`、`aboutme_anims.json`。
4. **角色/动作**：换 `shenshen` 素材包或改 `PAOPAO_CHARACTER`；动作名来自角色包的 `character.json`，
   代码里引用的「点击回应-… / 待机… / 唱…」等名字要按新角色包改。不要拿泡泡的人物说成新人格。
5. **语音**：泡泡的大肥鱼权重只属于泡泡。新人格要另录/另训 GPT-SoVITS 参考音色，或选云 TTS；
   不要用 `paopao-ref.wav` 给别的人格配音。
6. **记忆**：默认记忆里若已有泡泡人设内容，换人格前先决定是否清空 `memory/state/`；
   不要把旧人格的事实和称呼带给新人格。`PAOPAO_MEMORY_STATE_DIR` 可指定独立状态目录。
7. **表情包/附加素材**：`pet/meme_bubble.py` 读 `%PAOPAO_ROOM%\表情包`；当前演示的 174 张泡泡二创在
   Release `dafeiyu-memes.zip`（解压后得到 `表情包/`）。没有这个目录就没有表情包气泡，不会报错。
   换人格时不要直接沿用泡泡二创图。
8. 游戏/角色联动人设：`pet/sv_naluo_persona.md`、`pet/train_*_persona.md` 是别的角色设定，不是默认人格；
   除非用户也要那些联动，否则不要改入主聊天人格。

改完做一轮冒烟：问名字、称呼、自我介绍、被冒犯时反应；再检查直播/语音文本里有没有残留「老大/泡泡」。

## 5. 语音：TTS 默认开，麦克风默认关

### 5.1 默认和何时需要问

作者当前的状态：**TTS 朗读开着**（`tts.enabled=true`、`tts.backend="gpt-sovits"`，
`speak_chat=true`、`speak_vision=true`）；**麦克风语音模式关**（`voice.enabled=false`、`voice.mode="off"`）。
`voice` 是麦克风输入，`tts` 是她开口说话，不是同一件事。

默认音色是 **泡泡的 GPT-SoVITS**，它需要 Release 里的音色包；没有这个音色包的话，默认 TTS 不会出声。
如果用户没有这个音色、想换别的引擎，或者要配一个新人格，**先问用户六选一**：

> 默认是 GPT-SoVITS 的泡泡音色；要换的话，选一个：
> ① edge-tts（免费，需联网）；② Windows 本地语音（离线，音色取决于系统）；
> ③ 豆包语音 2.0（要 API Key，需联网）；④ 小米 MiMo（要 API Key，需联网）；
> ⑤ 泡泡的本地 GPT-SoVITS 音色（当前默认，要音色包和运行环境）；
> ⑥ 其他兼容 OpenAI `/audio/speech` 的语音 API（要 Key）。也可以关掉 TTS 只留文字。

用户没选之前，**不要改默认后端、不要填别家的 Key、不要打开麦克风**；默认环境缺音色的话，
先告诉用户缺什么，再问是否换引擎。不要把 TTS 默认开误当成“可以替用户选云厂商”。

> `tts.backend` 的有效值是 `edge` / `sapi` / `doubao` / `mimo` / `gpt-sovits` / `custom`，默认 `gpt-sovits`。
> 桌宠应用里自带的“语音报时”是另一套四引擎，不属于这六项；若不用它，在底座设置或配置里关掉
> `voice_chime_enabled=false`、`chat_reply_voice_enabled=false`，免得两套声音一起响。

### 5.2 六种引擎

| 选项 | `tts.backend` | 怎么接 | 需要 |
| --- | --- | --- | --- |
| edge-tts | `edge` | 设置 `tts.enabled=true`；桌宠配置 `voice_chime_voice`（如 `zh-CN-XiaoxiaoNeural`）、`voice_chime_rate` | `pip install edge-tts`；联网；ffmpeg |
| Windows 本地 | `sapi` | `voice_chime_sapi_voice`（空=自动）、`voice_chime_sapi_rate` | `pip install comtypes`；Windows 已装语音；ffmpeg |
| 豆包语音 2.0 | `doubao` | 桌宠配置 `voice_chime_doubao_speaker`；Key 存系统凭据 `dsh-pet-standalone` / `tts/doubao_api_key` | 火山引擎 API Key；联网；ffmpeg |
| 小米 MiMo | `mimo` | `voice_chime_mimo_model`、`voice_chime_mimo_voice`、`voice_chime_mimo_style`；Key 存同一凭据服务 / `tts/mimo` | 小米 MiMo Key；联网；ffmpeg |
| 大肥鱼 GPT-SoVITS | `gpt-sovits` | 本机 9882 起 GPT-SoVITS v2Pro；`tts.ref_audio_path` / `tts.prompt_text` / `tts.guard.launch`；见 5.3 | 权重、参考音频、GPT-SoVITS、补丁；显卡建议 |
| 其他语音 API | `custom` | `tts.custom` 填 endpoint/base_url、model、voice；Key 放环境变量或凭据 | 兼容 OpenAI `/audio/speech` 的服务；ffmpeg |

公共设置：

```json
{
  "tts": {
    "enabled": true,
    "backend": "gpt-sovits"
  },
  "speak_chat": true,
  "speak_vision": true
}
```

这是作者当前的默认。`speak_chat` 控制聊天朗读，`speak_vision` 控制识屏朗读。
`tts.guard.enabled` 是守护 GPT-SoVITS 的，默认 `true`，但仓库模板的 `tts.guard.launch` 留空；
使用 GPT-SoVITS 前按 5.3 填好，否则它只会探端口/报错。改选 edge / 豆包 / MiMo / SAPI / custom 时可把 guard 关掉。

### 5.3 选「大肥鱼」时

这是**泡泡自己的声音**，不是通用音色。用户要别的角色，请换别人的参考音频/权重，不要拿它。

本仓库 Release `assets-v1` 有五个文件：

| 下载文件 | 放到哪里 / 填哪里 |
| --- | --- |
| `paopao-dafeiyu-e15.ckpt` | `<GPT-SoVITS>\GPT_weights_v2Pro\dafeiyu-e15.ckpt` |
| `paopao-dafeiyu_e8_s176.pth` | `<GPT-SoVITS>\SoVITS_weights_v2Pro\dafeiyu_e8_s176.pth` |
| `paopao-ref.wav` | 任意可读路径，填 `tts.ref_audio_path` |
| `tts_infer_dafeiyu.yaml` | `<GPT-SoVITS>\GPT_SoVITS\configs\tts_infer_dafeiyu.yaml` |
| `VOICE-README-FOR-AI.md` | 对照安装 |

`tts.prompt_text` 必须是参考音频里逐字对应的：

```text
今天2月11日，路过了一整条街的黑屏幕
```

按 `gateway/gsv_patches/README-FOR-AI.md` 给 GPT-SoVITS 打两个补丁；启动时 **必须带**
`-c ...\tts_infer_dafeiyu.yaml`，否则会加载默认音色。`tts.guard.launch` 也把 `-c` 写进去：

```json
{
  "tts": {
    "enabled": true,
    "backend": "gpt-sovits",
    "api": "http://127.0.0.1:9882",
    "api_stream": "http://127.0.0.1:9882",
    "ref_audio_path": "<GPT-SoVITS>\\ref\\paopao-ref.wav",
    "prompt_text": "今天2月11日，路过了一整条街的黑屏幕",
    "prompt_lang": "zh",
    "text_lang": "zh",
    "speed": 1.2,
    "speed_first": 1.0,
    "guard": {
      "enabled": true,
      "launch": {
        "python": "<GPT-SoVITS>\\runtime\\python.exe",
        "script": "<GPT-SoVITS>\\api_v2.py",
        "args": ["-a", "127.0.0.1", "-p", "9882", "-c",
                 "<GPT-SoVITS>\\GPT_SoVITS\\configs\\tts_infer_dafeiyu.yaml"],
        "workdir": "<GPT-SoVITS>"
      }
    }
  }
}
```

### 5.4 选「其他语音 API」时

当前只内置 **OpenAI 兼容的 `/audio/speech`** 协议。服务必须接受
`model`、`input`、`voice`、`response_format`、`speed`；不同厂商用 `endpoint` 或 `base_url`+`path`、
`headers`、`model`、`voice` 适配。如果服务不是这个协议，需要另写网关 TTS provider，并补测试，
不要假装 `custom` 能用。

```json
{
  "tts": {
    "enabled": true,
    "backend": "custom",
    "custom": {
      "endpoint": "https://api.example.com/v1/audio/speech",
      "base_url": "https://api.example.com/v1",
      "path": "/audio/speech",
      "model": "tts-1",
      "voice": "alloy",
      "response_format": "mp3",
      "speed": 1.0,
      "instructions": "",
      "api_key_env": "PAOPAO_TTS_API_KEY",
      "auth_header": "Authorization",
      "auth_scheme": "Bearer",
      "headers": {},
      "timeout": 120
    }
  }
}
```

- `endpoint` 非空时优先用它；否则用 `base_url + path`。
- Key 读取顺序：`api_key_env` 指定的环境变量 → `tts.custom.api_key`（不建议）→ 系统凭据服务
  `dsh-pet-standalone` 的 `tts/custom_api_key`。也可以放 Windows 用户环境变量 `PAOPAO_TTS_API_KEY`。
- 需要其他鉴权头时用 `auth_header` / `auth_scheme`；额外请求头放 `headers`，其中 `{api_key}` 会被替换成 Key。
- `custom` 不是流式，所以会整句合成再播放；`ffmpeg` 必须可用。失败时网关会退到 GPT-SoVITS，注意看日志，不要把失败说成成功。

云/系统 TTS 的 Key 用系统凭据保存（不要写进 `config.json` 或 `.env` 进 Git）。示例：

```powershell
python -c "import getpass,keyring; keyring.set_password('dsh-pet-standalone','tts/mimo',getpass.getpass('MiMo API Key: '))"
```

豆包把第二个参数换成 `tts/doubao_api_key`。装了自建桌宠后，也可以先在桌宠设置里填 Key，写的是同一份钥匙串。

### 5.5 验证

1. 启动网关，看日志 `语音后端：...` 是否是你选的；
2. 确认默认配置（或用户选好引擎）后，再 `POST /say` 或说一句短话，确认声音和延迟；
3. 选 edge / sapi / doubao / mimo / custom 时，缺 Key、缺依赖都应在日志里说清；
4. 选 gpt-sovits 时等首次加载 60–90 秒，不要以为挂了。

### 5.6 唱歌的音色（RVC）

唱歌和说话是两套模型：TTS 用 GPT-SoVITS，唱歌用 RVC。当前选中的唱歌音色是
`voice-mxs1w42c`（泡泡），在 Release 的 `paopao-singing-rvc.zip` 里，含 `model.pth`、`model.index`、
`voice.json`。这是本机 `dsh-singinglab` 插件当前用的音色，不是完整唱歌引擎。

- 解压到 `%USERPROFILE%\.dsh\dsh-singinglab\`，得到 `voices\voice-mxs1w42c\model.pth` 等文件；
- 在 `dsh-singinglab` 的设置里选 `voice-mxs1w42c`（或在它的 `settings.json` 里设 `"voice": "voice-mxs1w42c"`）；
- 唱歌还需要 `dsh-singinglab` 插件本体、Applio/RVC 运行环境、基础模型（`rvc-base`、`whisper-large-v3`、
  `sep-polarformer`、`kara-*` 等，本仓库和 Release 不含这些环境）；
- 该音色只属于演示人格；换人格/商用前同样要确认参考素材和使用权。用户不要时不要强行安装或切歌。

## 6. 功能开关与当前默认

先用 `/status` 或 `config.json` 看状态。默认档案不是“全部关闭”：桌宠侧悬停快捷条、直播采集窗、主动识屏关；
网关侧 `voice.enabled`（麦克风）、`host.enabled`（直播助手）、`vision.enabled`（专用识图）和
`selfplay.enabled`（她自己玩）关；其余按当前开。下表是各开关打开后的作用；改默认前先确认依赖、账号和费用。
桌宠右键菜单里的「**网关设置**」（以及桌宠自己的托盘）也能切换观看模式、手动锁、语音、直播助手和直播设置，和网关托盘的入口等价。

| 开关 | 打开后 | 还需要什么 / 提醒 |
| --- | --- | --- |
| `vision.enabled`（当前关） | 让识屏用单独的多模态模型 | 填 `vision.active` 与对应 profile 的 `api_key`；`fallback_to_chat=true` 时也可用聊天模型；`frame_buffer.enabled`、`chat_screen_look`、`look_guard.enabled` 默认开 |
| `voice.enabled`（默认关） | 麦克风语音输入（热键模式） | 9881 ASR、麦克风、`sounddevice`；和 TTS 输出是两件事；要开先问用户 |
| `bubble.enabled`（默认开） | 网关生成的气泡 | PySide6；`capture_window` 是网关给 OBS 抓“泡泡气泡（全屏）”的另一层（当前开），不是桌宠右键的直播采集窗 |
| `video_watch.enabled`（默认开） | 通用视频/番剧/直播听声与字幕 | `soundcard`、ASR；OCR 可选 |
| `player_watch.enabled`（默认开） | B站播放进度/CC 字幕 | 浏览器用户脚本；`bili` CLI |
| `game_watch.enabled`（默认开） | 前台游戏自动进游戏模式 | `game_apps` / `titles.json`；默认开 |
| `host.enabled`（默认关，直播助手） | B站直播间弹幕/礼物/欢迎/感谢（`host.speak` 默认 true） | `room_id`、`bili` 登录态；礼物合并、门槛、感谢子开关当前也开 |
| `dsh.enabled`（默认开） | DSH 开工/收工等事件播报 | DSH + `dsh-pet-bridge`；`dsh.speak_tools` 默认关 |
| `lore.enabled`（默认开） | 自动查百科/B站做作品手册 | 联网、后台生成；`lore.moegirl/bili/progress` 默认也开 |
| `facts.enabled`（默认开） | 记用户亲口纠正的事实 | 会跨识屏/聊天使用 |
| `ledger_digest.enabled`（默认开） | 把旧识屏记录压成摘要 | 配合识屏/账本使用 |
| `title_learner.enabled` / `game_versions.enabled` / `bili_previews.enabled`（默认开） | 识作品/查版本/立绘预热 | 联网，后台任务 |
| `presence.enabled`（默认开） | 主动碎碎念、身体小动作 | `presence.mutter` / `actions` 默认也开；可能自动说话/动作 |
| `care.enabled`（默认开） | 喝水/起身/护眼提醒 | 会主动提醒 |
| `diary.enabled`（默认开） | 每天写陪伴日记 | 写记忆/状态 |
| `game_result.enabled`（默认开） | 看游戏结算并回应 | 依赖截图/识屏；可能误判 |
| `selfplay.enabled`（当前关） | 她自己开浏览器/看页面/操作 | **高风险，必须逐项授权**；`allow_input` 默认 false |
| `room.enabled`（默认开） | 她的房间/每日房间时间 | 房间目录 `PAOPAO_ROOM`；默认 `%USERPROFILE%\paopao_home` |
| `asr_guard.enabled` / `tts.guard.enabled`（默认开） | 自动拉起 9881 ASR / 9882 TTS | 先在 `launch` 填真实路径，否则只会探端口/报错 |

改成别的默认档案（尤其打开 `selfplay`、`host`、麦克风或 `vision.enabled`）之前先问用户；
B站账号、付费语音、自动化控制尤其要单独确认。先让文字聊天和默认 TTS 稳定，再按用户需要加识别、看片、直播。

## 7. 统一记忆

- `memory/hub.py` 只依赖标准库；默认状态在 `memory/state/`（可用 `PAOPAO_MEMORY_STATE_DIR` 改）。
- 网关和桌宠通过 `PAOPAO_MEMORY_DIR` 找 `hub.py`；本仓库里不设的话默认就是同级 `memory/`。
- `PAOPAO_ROOM` 改她的房间目录，默认 `%USERPROFILE%\paopao_home`；
  `PAOPAO_PET_ACTIVITY_FILE` 默认 `gateway/room_state/pet_activity.json`，桌宠和 hub 默认一致。
- 不要把 `memory/state/`、`room_state/`、`ledger.jsonl`、`facts.jsonl` 提交到 Git。
- 自检：

```powershell
python .\memory\hub.py stats
python .\memory\feature_audit.py
```

## 8. 路径覆盖（装在别的目录时）

源码已经对主要路径加了环境变量，同仓库布局默认即可用；分离安装时统一设：

| 环境变量 | 默认 | 用途 |
| --- | --- | --- |
| `PAOPAO_PET_ROOT` | `%LOCALAPPDATA%\Programs\dsh-pet-standalone-webm-chat` | 底座安装目录（声音/Qt 资源） |
| `PAOPAO_CHAR_ROOT` | `%APPDATA%\dsh-pet-standalone-webm-chat\characters` | 角色包根 |
| `PAOPAO_CHARACTER` | `shenshen` | 角色 id（换角色包时） |
| `PAOPAO_GATEWAY_DIR` | `<repo>\gateway` | 桌宠找/拉起网关 |
| `PAOPAO_PET_DIR` | `<repo>\pet` | 网关找桌宠脚本/指令通道的目录 |
| `PAOPAO_PET_CMD_FILE` | `<repo>\pet\cmd.jsonl` | 网关和桌宠共用的指令通道，**两边必须一致** |
| `PAOPAO_PET_STATE_FILE` | `<repo>\pet\state.json` | 气泡/托盘读桌宠状态 |
| `PAOPAO_PET_ACTIVITY_FILE` | `<repo>\gateway\room_state\pet_activity.json` | 记忆里的“此刻”心跳 |
| `PAOPAO_MEMORY_DIR` | `<repo>\memory` | 统一记忆模块路径 |
| `PAOPAO_MEMORY_STATE_DIR` | `<repo>\memory\state` | 记忆数据目录 |
| `PAOPAO_ROOM` | `%USERPROFILE%\paopao_home` | 她的房间/表情包目录 |
| `PAOPAO_PYTHON` / `PAOPAO_PYTHONW` | 网关 `.venv` 或 `python` / `pythonw` | 批处理运行 Python |

如果单独装网关和桌宠，不要只对一边设 `PAOPAO_PET_CMD_FILE`；两边必须指向同一个文件，否则气泡和指令不会通。
租不到的角色动作/游戏截图路径、B站账号、Edge 调试端口等仍按对应模块文档配置。

## 9. 自检和常见坑

```powershell
cd gateway
python .\tests\test_default_profile.py  # 当前默认档案 + 六种语音名
python .\tests\test_tts_custom.py       # 自定义语音 API 的离线契约
python .\tests\test_gateway_settings_menu.py  # 桌宠右键「网关设置」的离线契约（Qt 离屏）
Invoke-WebRequest http://127.0.0.1:9888/health -UseBasicParsing
Invoke-WebRequest http://127.0.0.1:9888/doctor -UseBasicParsing
```

离线测试不需要 API Key，也不会联网/发声。想听默认 GPT-SoVITS 声音，需要按 5.3 下载并启动音色包。

常见坑：

- **9888 端口占用**：先 `Get-NetTCPConnection -LocalPort 9888`，不要开第二个网关。
- **AI 回复超时**：有些模型把 token 用在思考上没正文；看 `gateway/README-FOR-AI.md` 的 `chat_thinking`。默认 `low` 比 `high` 稳。
- **没有声音**：默认是 GPT-SoVITS；先看音色包、`tts.ref_audio_path`、`tts.guard.launch`、9882 端口和 `语音后端` 日志；换过引擎再看 Key、ffmpeg/网络。
- **混用两套语音**：底座自带的报时/回复朗读和网关 TTS 不要同时开。
- **新人格仍说“老大/本鲸鱼娘”**：说明只改了人设卡，没清提示词/固定句/CALL_NAMES/语音。
- **没有角色包**：只有底座没有 `shenshen` 动画时，桌宠不会正常显示；先解压角色包。
- **v5.0 底座**：路径/配置不兼容；换回 4.4.0 经典版。
- **`config.json` 带 BOM 或 API Key 被提交**：本仓库的 config 被忽略；不要把 Key 写进 `.py`、`.bat` 或 README。
- **只开文字时没有记忆数据**：统一记忆要相关功能实际发生才写入；`memory/state` 是运行时目录，初始为空正常。

## 10. 许可和素材

- 本仓库自写代码：MIT（`LICENSE`）。
- `shenshen` 角色立绘/动作（Release `shenshen.zip` 或上游包）：来自
  [PC2005-cloud/dsh-pet](https://github.com/PC2005-cloud/dsh-pet)，由
  [MerZlin/dsh-pet-indesktop](https://github.com/MerZlin/dsh-pet-indesktop) 打包/提供；
  **CC BY-NC-SA 4.0**，署名、非商业、相同方式共享。与 MIT 不兼容，商用需换素材。
- GPT-SoVITS、RVC、豆包、小米 MiMo、edge-tts、websocket-client、brotli、little-whale-memory 等按各自许可；
  详见 `THIRD_PARTY_NOTICES.md`。
- Release 的泡泡音色包只服务本仓库演示；参考音频/训练素材的权利与商用限制由使用者自行确认，不要拿它给其他人格配音或商用。
- Release 的 `paopao-singing-rvc.zip`（唱歌 RVC 音色）同样只服务演示；它不包含 `dsh-singinglab`/Applio 运行环境。
- Release 的 `dafeiyu-memes.zip` 是泡泡二创表情包，随演示人格使用；转作别的人格或商用前要确认各图来源和许可。
- 本仓库不包含 API Key、B站 Cookie、日志、记忆数据、游戏存档和浏览器 profile。
