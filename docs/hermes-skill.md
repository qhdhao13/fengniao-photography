---
name: camera-tether-control
description: Use when 用电脑连相机遥控拍摄（联机/参数/自动曝光/取景）。
version: 2.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [camera, gphoto2, ptp, canon, photography]
    related_skills: [macos-computer-use]
---

# 相机联机控制（风鸟摄影 fengniao，gphoto2 / PTP over USB）

## When to Use

用户要用电脑连相机（单反/微单）遥控拍摄、调参数、实时取景、闭环测光、延时摄影、
后期堆栈；或问「gphoto2/libgphoto2 某机型能不能干某件事」。

## 0. 代码在哪 / 怎么调用

- 项目仓库：`~/projects/fengniao-photography`（GitHub `qhdhao13/fengniao-photography`），
  `bin/fengniao` 已软链到 `/opt/homebrew/bin/fengniao`，任意目录直接 `fengniao <cmd>`。
- 架构：`fengniao/gphoto.py`(相机交互) `presets.py`(跨品牌预设) `exposure.py`(闭环) 
  `timelapse.py` `video.py` `stack.py` `cli.py`；`tests/mock_gphoto2.py` 是假相机。
- 测试：`cd ~/projects/fengniao-photography && python3 -m unittest discover -s tests`（36 例，无需真相机，
  可验证闭环/续拍/重试/合成/堆栈是否被改坏）。改名/改参数后**先跑测试再交**。

## 1. 接机（出错最多，先让用户做完再测）

1. USB **数据线**（不是充电线），相机开机。
2. 机身菜单 → 通信设置 → **PTP**（佳能选 EOS Utility 就联不上）。
3. macOS 退出「图像捕捉」「照片」「EOS Utility」；`killall PTPCamera` 可救急。
4. 先跑 `fengniao doctor`：会分环境 / gphoto2 看到没 / macOS USB 层（ioreg 0x04a9）/ 抢占进程四层报。
   再 `fengniao detect`，出 `Canon EOS 5D Mark II  usb:...` 才算在线。

相机不在线时**别写「已实现/已跑通」**：脚本写完 ≠ 能拍。未接机就说「离线 mock 验证过，真机未测」。

## 2. 判断成败只看退出码

gphoto2 的中文报错（`*** 错误 *** 无法检测到任何相机`）里没有 "error" 字样，grep 文字会把失败当成功；
一律用退出码（本仓库 `Camera.run(check=...)` 已这么做）。

## 3. 命令（fengniao）

`doctor` `info` `detect` `list [过滤]` `get <参数> --choices` `set <参数> <值> --kind shutter|aperture|iso|ec|mode|wb`
`preset [--list|--dry-run] <bird|moon|stars|snow|portrait|traffic>` `shoot [张数] [--out] [--no-download]`
`preview` `auto [--target 0.45 --iters 5]` `timelapse <间隔秒> [张数] [--duration|--until|--card|--adapt N|--no-resume]`
`bulb <秒>` `video <目录> [--fps|--target-seconds|--deflicker]` `gif <目录>` `stack trails|stars|deflicker <目录>`

- 预设写语义值，按相机实际 choices 匹配；匹配不上会打印「跳过: xxx(原因)」——要转告用户，别当成功。
- 佳能 EOS 画质参数叫 `imagequality`（不是 imageformat）；`bulb` 依赖 `eosremoterelease`。

## 4. 自动测光的正确说法

- 相机自己测光：曝光模式 Av/Tv/P，机身上定测光模式；gphoto2 **读不到测光表、改不了测光模式**。
- 闭环测光（`fengniao auto`~`--adapt`）：试拍→中位亮度/溢出→调快门，停在 |中位−目标|≤1/3 档且溢出<5%。
  溢出>80% 时按 3 档大步长（测到的亮度被削平，不能只按读数走）；全黑 +3 档；快门到限改 ISO。
- 不适用闭环：大面积死黑（月亮/夜景）会把主体曝爆 → 用固定参数（Looney 11 / 500÷焦距）。
- 老机身实时取景预览不随曝光变化（除非机身开曝光模拟）→ 闭环只用真拍成片判断。

## 5. 延时硬约束（5D2 口径）

- 每张 = 拍摄 0.5-1s + USB2 回传（JPEG≈2-3s, RAW≈6-8s）→ 间隔下限 JPEG 3-4s / RAW 8s；
  `--card`（只存卡）可压到 ~2s，事后读卡器取。耗时超间隔会警告。
- 星空必关机身长曝降噪（否则每张多一个黑场）；手动 ∞；ISO≤3200；500/焦距；>30s 用 `bulb`。
- 渐变光（日落/天亮）用 `--adapt N`；续拍默认开，断线重跑同目录同参数即可接着拍。
- 小时级延时需 AC 适配器（ACK-E6）；LP-E6 约 850 张/电。

## 6. 诚实边界（用户红线）

- 没连过真相机、没真下载回文件：一律说「未真机验证」。
- 参数建议给依据（Looney 11、500/焦距、雪天 +1EV 偏蓝），不凭感觉。
- 公开仓库/笔记绝不写密钥与个人路径；发布前 grep `sk-|ghp_|/Users/`。

## 7. 踩过的坑

1. `canon5d.sh` / `fengniao.sh` 那代 shell 脚本已被 Python 包取代（在 git 历史里）；旧脚本归档在 `~/.hermes/scripts/_legacy/`。
2. ffmpeg/libx264 遇奇数高宽直接失败（`height not divisible by 2`）→ 统一 `scale=-2:'trunc(min(1080,ih)/2)*2'`。
3. 文件名里 `%C` 是扩展名占位，双格式会出两个文件 → 用目录前后差集判断实际产物。
4. `set aperture 8` 不能把 "8" 当 choice 编号（8 号是 7.1）→ 标签优先，编号兜底。
5. GitHub 仓库名 `fengniao` 与 onevcat/FengNiao（3.5k star 的 Xcode 工具）冲突 → 用 `fengniao-photography`。
