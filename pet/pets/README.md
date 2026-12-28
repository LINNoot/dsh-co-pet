# 宠物包目录

把宠物包文件夹放到这里（结构同 Codex）：

```text
pets/我的宠物/
  pet.json          # 可选：id / displayName / description / spriteVersionNumber
  spritesheet.webp  # 8 列；9 行（v1，192x208/格）或 11 行（v2）
```

桌宠只扫描本目录（`pet/pets/`）；当前随仓库分发 `dsh-co`（默认初始形象，由用户提供的
AI 生成动作图整理）与 `stickman`（测试菌，由 `scripts/make_stickman_pet.py` 纯代码绘制）。
其余素材授权不明，请放入自己的宠物包。
