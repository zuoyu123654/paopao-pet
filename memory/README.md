# 泡泡的统一记忆

> 本目录是 `paopao-pet` 仓库的统一记忆组件：<https://github.com/zuoyu123654/paopao-pet>

2026-12-27 接入。目标不是把聊天全文一股脑塞给模型，而是让同一个人在桌宠、聊天窗、小游戏、识屏、和娜洛聊天时，都知道**自己此刻在做什么、最近经历过什么、哪些旧事与此有关**。

## 四层对应

| 层 | 本目录对应 | 内容 |
| --- | --- | --- |
| L0 人设 | 现有 `AGENT.md` / 角色提示词（未复制、未覆盖） | 她是谁、怎么说话 |
| L1 识海 | `state/core/mind_graph.json`（`vendor/little_whale_memory.py`） | 长期事实、偏好、约定；以及已聊完的旧聊天场次自动提炼的长期摘要（`memory_type=chat_digest`）；权重、衰减、稀疏标签图、单跳召回 |
| L2 实时经历 | `state/activity.jsonl` | 真的发生过的动作、点击、任务、小游戏、识屏、房间、对话 |
| L3 此刻/会话 | `state/live/*.json` + 宿主对话历史 | 当前动作/手头任务、正在玩的小游戏、正在和娜洛聊，用完即弃 |

`little_whale_memory.py` 是上游 little-whale-memory **V2.0.2** `full-setup/scripts/memory.py` 的原样拷贝（MIT，见 `vendor/LICENSE-*`、`vendor/README.md`）。上游的 L2 日记/周结没有照搬：它的写入频率太低，满足不了“刚做了什么”的实时要求，所以实时层用只追加的 activity log，长期事实仍走 L1 识海。

## 聊天时给什么

`hub.build_chat_context()` 每轮只拼一小块：

- **此刻**：`pet_activity.json` 的当前动作/手头任务/唱歌/学歌/锻炼/说话 + `live/game.json` 的小游戏 + `live/social.json` 的娜洛聊天；
- **最近经历**：`activity.jsonl` 最近 4 小时、最多 8 条（按重要度过滤，排除纯聊天）；
- **最近聊过**：别的入口最近 3 条对话（聊天窗会连同本入口最近几条一起带，弥补它原先不保留上下文）；
- **旧事检索**：不靠人名/固定问法。拿当前这句话的词面 + 字面相关度，去超过最近窗口的旧聊天场次和非聊天经历里找相关原文；旧的娜洛聊天、和老大的旧聊、别的聊天对象、玩过的游戏都走同一条路。命中足够强才注入，无关问题不塞；5 分钟级节流自动把闭场旧聊天提炼进 L1（`longterm_memory.json` 记录已提炼场次，幂等）；
- **你想到的旧事**：把用户当前这一句拿去 L1 召回，最多 5 条/400 字（沿用 V2.0.2 的稀疏图、阈值和自适应注入）；
- **记忆使用规则**：照实接、没记的别编、旧印象不盖过眼前事实。

已接入的入口：

- 网关普通聊天/语音：`gateway.py memory_hint()` → `prepend_fact()`，每轮都带；不再只在问“刚才在干什么”时才给。
- 网页对话窗口：`webgame_host.py _chat_flush()`；回复后写回一条 `chat` 经历。
- 和娜洛聊天：`sv_chat.py _ask_generate()`；带此刻/最近经历/和老大最近聊过，并明确要求私下内容不要向娜洛或公共房间复述；娜洛和泡泡的关键对话会写入 `naluo` 频道。
- 小游戏内的 `_tg_ask` 仍按原规则只给游戏上下文（避免小游戏选项/JSON 被记忆打断），但开始/离开/一局回忆会写入经历，供之后聊天记得。

## 写入来源

- 桌宠动作：`paopao_pet.py` 的 `{"action": ...}` 分支（动作名如“看屏幕”“跳舞”）。
- 点她/摸她：`_click_say()` 记“老大点了点她，她回：…”；摸不同部位（头顶/脸/手/尾巴等，`petting.py` 的 Zone）记“老大摸了摸她的头顶：…”；都是低重要度日常互动，不会每句进 L1。
- 帮她点按钮：`_on_click_text()` 的找到/没找到/Esc 取消/快捷键兜底；开程序：`_on_open_done()`。
- 任务卡/收东西/看桌面：`experiences.py` 原来的事实日志继续写，同时镜像进 `activity.jsonl`；点击类不重复镜像。
- 小游戏：`webgame_host.py` 的 `new()` 记开始/离开，`_record_end_ach()` 记一局回忆；`/game/active` 心跳维护当前游戏（退回大厅/聊天会自动清掉，不能沿用上一局）。
- 聊天里的小游戏：`minigames.py MiniGames.handle()` 是最底层包装，猜拳/猜数字/掷骰子/抛硬币/井字棋/五子棋以后加的新玩法都自动记 `minigame`。
- 识屏：`gateway.finish_turn()` 在 scenario=`vision` 时记下前台应用/标题和她的观察（来自模型回复），并写进经历。
- 自己玩/房间：`selfplay.py` 的 `room_session()` 每次有总结时记 `room`；`act_once()` 的非 rest 动作记 `selfplay`（如看视频、画画、写东西）。**整理房间（tidy）** 由 `_do_tidy()` 自己记一条更细的 `selfplay`：moved/files/关联的待办 #id；`act_once()` 对 tidy 不重复记。`_do_tidy()` 生成的 `索引.md` 也带“我的待办”和最近 24 小时统一记忆摘要；房间根的《待办清单.md》《索引.md》《我的房间说明.md》等不会被卷进 `笔记/`。这些只是进内部经历，不会恢复她已经关掉的房间完成播报，也不会主动向老大提示。
- 待办：`todo_book.py` 的 `TodoBook.add/finish/remove` 写 `kind=todo, channel=todo`（`记了一条待办 #N：…` / `把待办 #N 做完了：…` / 拿掉），聊天/房间/她自己玩共用；`selfplay` 把当前待办划完成时也走这一条，不重复写。
- 唱歌/学歌/锻炼：`paopao_pet.py` 记开唱/唱完/跟唱/停止、开始学/学会/没学会、陪跑开始/结束（含距离、用时）。
- 小游戏唱歌播放器：在网页里点歌时通过 `pet_now.json` 让桌宠进入跟唱；唱歌/停止/换歌的记录仍由桌宠这条统一出口写，播放器不重复记。小游戏里发起学歌后，开始学/学会/失败也由桌宠学歌引擎记录；`sing_music.py` 只做歌库、状态文件和 `pet_now.json` 的中转，因此登记为 indirect 模块。
- 星念/寄念柜：去寄念柜回应、完成；帮老大写了一封星念回应（只填不寄）。
- 娜洛：开始/停止聊天，娜洛与泡泡的关键对话；`_record_panel_groups(..., mirror=False)` 导入的旧面板历史不重复写。
- 提醒/主动关照/陪伴日记：`reminders.py` 记新建/取消/到点；`presence.py _care()` 记喝水、起身、护眼、饭点、催睡；`companion.py` 成功写日记后记一篇。
- 直播助手：`gateway.host_reply/host_welcome/host_thanks` 记回的弹幕、欢迎观众、感谢关注/粉丝团/上舰/礼物/醒目留言（`host_mode.py` 调它们时自动覆盖）。
- 占卜/照镜子/房间直写/结果回灌：`gateway.py` 的 `/divination`、`/lookself`、`/room/op` 写动作、`/game_result`。
- 键盘/坐标点击：`paopao_pet.py _apply_cmd()` 里 `act=click/type/key` 记“在屏幕上点了一下/输入文字/按了快捷键”，不记录文字内容本身。
- 普通聊天：网关 `finish_turn()` 记 `chat/voice`；明确以“记住：/你要记得：/别忘了：…”开头的交代会同步写进 L1（`source=owner, level=important`）。凭证类内容（密码/验证码/银行卡/token 等）不写进识海，聊天经历会抹掉原文。
- **旧聊天场次自动进 L1**：`build_chat_context()` 取记忆前自动调用 `maybe_consolidate_longterm()`（5 分钟节流）。同频道相邻两句空档超过 1 小时算一场，最后一句隔了 30 分钟才算闭场；每场生成一条 L1 摘要（时间、对象、句数、话题标签、开头/中间/结尾节选），完整记录仍留在 L2。同一场次幂等更新，不会每轮重复写。老大的私聊摘要带 `老大私聊` 标签，在娜洛等非主人频道检索/召回时会被滤掉。

## 命令

用会话的 venv Python（`C:\Users\zuo'yu\.dsh\dsh-singinglab\engine\venv\Scripts\python.exe` 或 DSH runtime 的 Python，只需标准库）：

```powershell
python D:\app1\paopao_memory\hub.py current
python D:\app1\paopao_memory\hub.py recent --limit 12
python D:\app1\paopao_memory\hub.py remember "老大喜欢白米饭配鱼片" --level important --tags 偏好,吃饭 --source owner
python D:\app1\paopao_memory\hub.py recall "白米饭" --top 5
python D:\app1\paopao_memory\hub.py consolidate
python D:\app1\paopao_memory\hub.py consolidate-longterm
python D:\app1\paopao_memory\hub.py search "和娜洛聊过什么"
python D:\app1\paopao_memory\hub.py stats
```

## 边界

- L1 是词面 + 稀疏图召回，不是向量语义搜索；字面不搭可能漏召，上游也没有解决。为弥补这点，旧事检索额外用「实词 token + 字面字符」两层打分，仍然不是向量语义。
- 自动进 L1 的有：明确的“记住…”（手动/聊天）、以及已经闭场的聊天场次摘要。不会把每句话都当事实写进识海；细节原文仍在 L2，L1 只留摘要和索引。日常动作（点击/抚摸/喂饭等）不逐条进 L1。
- 未迁移 AstrBot 的旧 memory_companion 数据库；旧的 memory_inbox（9889）服务没起时，原有日记/记忆投递会失败，但不影响本框架。
- 活动文件目前不自动裁剪（量很小）；重要状态是 `last_at` 时间戳，过期 live 状态按 `max_age` 忽略。真实使用久了再加按天归档/备份。

## 覆盖与以后新增功能（怎么保证不漏）

三道闸：

1. **统一出口**：所有功能记录只走 `hub.record_activity()` / `record_chat()`，不各写一套文件。宿主/聊天/小游戏/任务这类高频公共路径在调度层统一包住（网关 `finish_turn`、网页小游戏 `new/achievement/chat`、`MiniGames.handle`、桌宠 `_apply_cmd`、`experiences.log` 等），新加同类玩法会自动覆盖。
2. **未登记自动兜底**：`feature_registry.py` 登记了当前所有桌宠顶层 cmd key、网关闭环 POST 路由、功能模块。以后如果忘了登记：桌宠收到新的 cmd key 会自动记 `feature：试了新功能：<key>`；网关收到未登记的 POST 路由会自动记 `feature：调用了新功能接口：<path>`（同一路由 60 秒去重）；`webgame_host` 里任何不是 `home/ach/random/chat` 的新 kind 都会自动当小游戏记开始/离开。这样不是“完全没记录”，而是有一份可追踪的粗事件，提醒后续补专门记录。
3. **覆盖审计**：`python D:\app1\paopao_memory\feature_audit.py`
   - AST 扫 `paopao_pet._apply_cmd` 的全部 cmd key；
   - 扫 `gateway.do_POST` 的全部路由字面量；
   - 扫网关/桌宠目录的全部 `.py` 模块；
   - 检查 10 个直接记录模块里真的存在 `record_activity/record_chat/LIFE_MEMORY/MEMORY.` 出口；
   - 有未登记的新 key、新 POST 路由、新模块，或直接模块没有记录出口 → 退出码 1 并列出名字。加完新功能跑一遍，过 0 才算收工。

**以后加功能的动作清单**：

- 新小游戏（走 `webgame_host`）：`new()`/成就自动记；把 kind 加到页面路由和白名单能打开后，当前游戏/离开会自动记，不用另写记录代码。
- 新桌宠指令：在 `paopao_pet._apply_cmd` 加专门记录（推荐），并把 key 加进 `PET_CMD_DEDICATED_KEYS`；如果只是设置/调试/界面噪声，加进 `PET_CMD_TECHNICAL_KEYS`；带的新参数放进 `PET_CMD_ARG_KEYS`。忘记登记也会被兜底记一条，audit 报错提醒。
- 新网关 POST 接口：在 handler 里记录真实结果；如果只是配置/心跳/调试，放进 `GATEWAY_TECHNICAL_ROUTES`；会触发别的已记录功能且不想重复记就放进 `GATEWAY_DEDICATED_ROUTES`。新路径运行时有兜底，audit 会强制登记。
- 新功能模块：在 `feature_registry.py` 的 `*_DIRECT_MODULES`（必须自己接 hub）或 `*_INDIRECT_MODULES`（由调用方记录）登记；不要让新模块成为漏网之鱼。
- 改完跑 `python feature_audit.py`，并把新事件出口记到本 README/主 SETUP 文档。
