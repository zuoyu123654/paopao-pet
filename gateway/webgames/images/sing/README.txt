小游戏「唱歌」模式 · 夜航/晴日唱片馆素材说明

- mascot-sheet.webp
  80 帧透明 WebP 拼图（10 列 × 8 行，单格 250×292），用于播放时的鲸鱼娘听歌动画。
  来源：本机桌宠自己的「戴耳机听」动作帧：
  %APPDATA%\dsh-pet-standalone-webm-chat\characters\shenshen\2.0.0-base-640x360\anim\random\戴耳机听\f_*.webp
  只取“戴着耳机、闭眼听歌”的第 100–139 帧，裁出角色区域后正放 40 帧 + 倒放 40 帧（倒放到 99 帧，接回 100 帧），
  从头到尾都不包含放下耳机/摘耳机的段落，循环是原地听歌的轻微摆动。是桌宠自身素材，不是 dsh-singinglab 的美术。

- mascot-poster.webp
  同一动作的一帧放大版，用于歌词卡空状态。

- lyrics-bg-doubao.webp
  夜间歌词卡（右栏）背景，1536×2610。2026-12-28 用豆包 AI 创作生成，竖版 9:16；
  参考图就是上方的 mascot-poster.webp（蓝发鲸鱼娘戴耳机听歌）。豆包客户端自动生图工具的
  文件上传入口坏了，后来在客户端 AI 创作页手动传参考图、粘贴完整外貌描述生成。
  生成原图带“豆包AI生成”水印，本文件裁掉了最底部 120px 水印，其余构图未改。
  原图留在 `D:\app1\paopao_pet_gateway\_diag\doubao_bg\paopao-lyrics-bg-doubao-raw.png`。
  歌词卡用深色蒙版压暗背景，窄窗口时图缩到右侧当竖幅画，保证歌词可读。

- lyrics-bg-doubao-day.webp
  白天歌词卡背景，1536×2610，2026-12-28 03:01 用豆包 AI 创作生成，竖版 9:16。
  参考图同上（mascot-poster.webp 转 PNG），提示词是晴天窗边的蓝发鲸鱼娘：浅蓝天空、
  奶油云、阳光、海面、海鸥、冰饮、唱片机、绿植。原图同样带底部水印，裁掉最底部 120px；
  原图在 `_diag\doubao_bg\paopao-lyrics-bg-doubao-day-raw.png`。
  白天用浅色薄蒙版压住上方，叠深色歌词；窄窗口同样收成右侧竖幅。

整个「夜航/晴日唱片馆」的深紫 / 珊瑚 / 琥珀或奶油蓝 / 浅桃场景由页面 CSS 现画（月亮/太阳、唱片、光晕、唱片架），
没有使用 dsh-singinglab 插件的 window.webp、window-blur.jpg 或它的界面布局。
