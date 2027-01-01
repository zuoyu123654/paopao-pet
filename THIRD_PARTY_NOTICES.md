# Third-party notices / 第三方组件与素材

本仓库的自写代码使用 MIT（见根目录 `LICENSE`）。下面这些组件/素材有自己的许可，不能被根目录 LICENSE 覆盖：

- **little-whale-memory V2.0.2**：`memory/vendor/little_whale_memory.py`；MIT；许可与来源说明见 `memory/vendor/LICENSE-little-whale-memory-MIT.txt`、`memory/vendor/README.md`。
- **bubble**：`gateway/bubble/` 来自 dsh-pet-indesktop 的气泡组件；MIT；见 `gateway/bubble/README.md` 和其中的许可证。
- **websocket-client 1.9.2**：安装在 `gateway/vendor/websocket/`；Apache-2.0；见 `gateway/vendor/websocket_client-1.9.2.dist-info/licenses/LICENSE`。
- **brotli 1.2.1**：安装在 `gateway/vendor/`（`brotli.py` + `_brotli.cp312-win_amd64.pyd`）；MIT；见 `gateway/vendor/brotli-1.2.1.dist-info/licenses/LICENSE`。
- **角色立绘/动作素材**：Release `assets-v1` 的 `shenshen.zip` 和 `pet/` 中的角色图标/动作条。
  动画素材出处是 [PC2005-cloud/dsh-pet](https://github.com/PC2005-cloud/dsh-pet)，由
  [MerZlin/dsh-pet-indesktop](https://github.com/MerZlin/dsh-pet-indesktop) v4.4.0 角色系统打包
  （`shenshen` 2.0.0）。形象授权为 **CC BY-NC-SA 4.0**（署名・非商业・相同方式共享，<https://creativecommons.org/licenses/by-nc-sa/4.0/>），与 MIT 不兼容：
  再分发须保留署名并沿用同一许可，商用需另行取得许可或换素材。详见 `pet/README.md`、`AI-SETUP.md` 第 10 节。
- **GPT-SoVITS / RVC 声音权重**：仓库 git 历史不保存权重。Release `assets-v1` 的说话音色包
  （`paopao-dafeiyu-*`、`paopao-ref.wav`、`tts_infer_dafeiyu.yaml`）和唱歌音色包
  `paopao-singing-rvc.zip` 只用于本仓库演示；
  参考音频/训练素材的权利与商用限制由使用者自行确认，不要给别的人格复用。GPT-SoVITS 本身是独立项目。
- **大肥鱼二创表情包**：Release `assets-v1` 的 `dafeiyu-memes.zip`（174 张 `ds_*` 图 + 元数据）。
  这是同一演示人格的社区二创合集，不是 MIT 代码；整套再分发/商用前需确认各图来源与授权，换人格时不要沿用。
- **预存开场问候音频**：`pet/open_greetings/audio/` 是泡泡音色的运行裁片，跟随该角色/音色的权利限制；
  换人格时不要沿用。
- 其他小图标/音效/网页游戏图片：来自本机项目资源或上游素材；本仓库按原样公开，不代表这些素材单独授予 MIT。
  再分发或商用前需逐个确认来源、署名和许可。
