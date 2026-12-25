---
name: camera-tether-control
description: Use when 用电脑连相机遥控拍摄（联机/参数/自动曝光/取景）。
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [camera, gphoto2, ptp, canon, photography]
    related_skills: [macos-computer-use]
---

# 相机联机控制（gphoto2 / PTP over USB）

## When to Use

用户要把相机（单反/微单）用 USB 连到电脑，由本 agent 控制拍摄、调参数、
实时取景、做包围曝光/定时/闭环测光；或者问「gphoto2/libgphoto2 能不能干某件事」。

## 0. 先用事实确认相机受不受支持

```bash
brew install gphoto2          # 同时装 libgphoto2（macOS，2026 当前 2.5.34）
gphoto2 --list-cameras | grep -i "<型号关键词>"    # 如 "5D Mark" / "EOS R"
```

不在列表里就别继续做承诺，直接如实说「这型号 libgphoto2 不支持」。

## 1. 接机（这一步出错最多，先让用户做完再测）

1. USB 数据线（不是充电线）接机身与电脑，**相机开机**。
2. 机身菜单把 USB/通信模式设为 **PTP**（佳能叫 "通信设置"：PTP / EOS Utility / Print；
   选成 EOS Utility 就联不上）。
3. macOS：退出系统自带的「图像捕捉」「照片」以及 EOS Utility，否则它们抢占 PTP 设备。
4. `gphoto2 --auto-detect` 要打印出型号 + `usb:` 端口才算在线。
   没出现就看 `ioreg -p IOUSB -l -w0 | grep -E 'USB Product Name|idVendor'`
   （佳能 VID 0x04a9=1193）确认系统层面有没有认到设备——分清「线/口/相机没进 PTP」
   和「软件没检测到」。

**没接上时不要猜行为**：先说清楚要用户做的三件事（线、开机、PTP），等接好再往下跑。

## 2. 参数通过 PTP 读写

```bash
gphoto2 --list-config | grep capturesettings      # 有哪些参数
gphoto2 --get-config <参数>                        # 看 Choice（标签 + 编号）
gphoto2 --set-config /main/capturesettings/aperture=5.6
```

- 设值优先用 `--get-config` 返回的 **Choice 标签原文**（相机/语言相关），失败再用数字编号。
- 佳能 EOS 的格式/画质旋钮叫 `imagequality`，**不是** `imageformat`（那是奥林巴斯/富士的）。
- 佳能 EOS 可写参数清单与枚举值（从 libgphoto2 源码核对）：见 `references/canon-eos-ptp-config.md`。
  注意标注：源码里**存在**不等于相机型号**支持**，该机型要拿 `--get-config` 实读一遍。

**PTP 拿不到的**（不要答应）：测光表读数、佳能的测光模式（评价/点测/中央重点）
——必须在机身上设；远程对焦是老机型只有粗步进，**先机身 AF 合焦再切 MF**，
别承诺远程自动追焦。

## 3. 拍摄

```bash
gphoto2 --capture-image-and-download --filename dir/IMG_%Y%m%d_%H%M%S.%C --force-overwrite
```

- `%C` 是扩展名占位（JPEG+RAW 双格式会生成两个文件）。
- 实时取景：`--set-config /main/actions/viewfinder=1` 后 `--capture-preview`（取景小图，当取景器用）。
- **联机触发有秒级延迟**（触发→快门→回传）。移动主体（飞鸟、运动）不要用远程触发，
  只能在机身设 AI Servo + 连拍，agent 负责设参数、切模式。

## 4. 「自动测光」的正确定义

两条路，给用户讲清楚区别：

| 方式 | 怎么做 | 代价 / 适用 |
|---|---|---|
| 相机自己测光 | 曝光模式设 Av/Tv/P | 依赖机身测光模式；拍人、雪景够用 |
| 闭环测光 | 试拍 → 算直方图 → 调快门 → 再拍（`scripts/canon_auto.py`） | 每轮一次真拍（秒级），静态场景 3-5 轮收敛到 1/3 档 |

- 闭环测光用 **真实成片** 的直方图，不要用实时取景预览——老机身预览不随曝光模拟变化
  （除非机身菜单里开了「曝光模拟」），预览亮度会一直不变，闭环判断全错。
- 闭环**不适用**的场景：大面积死黑的构图（月亮、夜景）——中位亮度会被暗背景拉到很低，
  环一直加曝光把主体曝爆。这类用固定参数（Looney 11 / 星空参数）。
- 判据：中位亮度 ≈ 0.45、高光溢出（≥250）<5%、剩差 ≤1/3 档 就停。

## 5. 场景预设（机身能力决定上限）

细节参数见 `references/canon-eos-ptp-config.md` 的场景表；每条预设都要在
**真实相机上跑一遍**确认 `set-config` 全部成功（佳能某些枚举标签与机型相关，可能写不上）。
- 月亮/星空 → 固定参数，不走闭环。
- 下雪 → 加曝光补偿 + 色温，最该配闭环复核。
- 人像 → Av，别闭环（亮暗差会把测光读平均）。
- 飞鸟 → 固定高快门，机身连拍。

## 6. 诚实边界（这个用户的红线）

- **判 gphoto2 成败必须看退出码，不能 grep 输出文字**：gphoto2 报错是中文（`*** 错误 *** 无法检测到任何相机`）
  且退出码非 0，按 "error/failed" 匹配会把失败当成成功（已踩：无相机时 preset 全部打印设成功）。
  设参数前先 `detect` 一下，不在线直接返回失败。

- 脚本写完**不等于**能拍。没连上相机、没有真的下载回文件，就说「未联机验证」，
  不许汇报「已实现拍摄」。把已做和未做的分开列。
- 相机不在线时，先给接线/设置步骤然后停下等用户，别反复轮询白烧时间。
- 参数建议讲依据（Looney 11、500/焦距、雪天 +1EV 偏蓝），不凭感觉给数字。

## 名字

本机这个应用叫 **风鸟摄影**（fengniao，取用户拍 5D2 海鸥之意）。`canon5d.sh` 是旧名，已软链到 `fengniao.sh`，
输出目录 `~/Pictures/风鸟摄影/`。名字不含机型，换机身不用改名。

## 脚本

- `~/.hermes/scripts/fengniao.sh`（副本在 `scripts/fengniao.sh`）：detect / shoot / preset / preview / get / set / liveview / timelapse / video。
  预览先 `viewfinder=1` 再 `--capture-preview`。
- 换机型号时：脚本里的 preset 只需改 `pick` 的候选值，不用重写流程。
- `~/.hermes/scripts/canon_auto.py`（副本在 `scripts/canon_auto.py`）：analyze / auto 闭环曝光；
  用 `~/.hermes/hermes-agent/venv/bin/python` 跑（需要 Pillow）。
- `canon5d.sh timelapse <间隔秒> <张数> [目录] [--card]`：循环拍摄，写 `frame_%05d.*` + `timelapse.log`，
  耗时长于间隔会打印警告并把实际间隔拉长（不补救、不谎报）。`--card` = 只拍不下载（长跑用，之后再批量下载）。
- `canon5d.sh video <目录> [帧率=25] [out.mp4]`：ffmpeg 合成，默认缩到高 ≤1080。
  **坑**：奇数高度（如 1600x1067 测试帧）libx264 直接失败报 `height not divisible by 2`，
  必须带 `-vf scale=-2:'trunc(min(1080,ih)/2)*2'`；5D2 真机 5616x3744 是偶数但缩放后仍要兜住。
  脚本已带；用假 gphoto2（`GP=<fake>` 环境变量覆盖）+ Pillow 生成帧可脱机验证整条循环+合成链路。

## 7. 延时摄影（timelapse）的硬约束

- 联机每张 = 拍摄(0.5-1s) + USB2 回传（5D2 JPEG 5-7MB≈2-3s，RAW 25MB≈6-8s）→
  **实际间隔下限 JPEG≈3-4s / RAW≈8s**；想要 1-2s 间隔必须 `--card` 只存卡，事后 `gphoto2 --get-all-files` 批量取。
- 帧率换算：时长 = 张数 / 帧率。云 3s×1000 张 ≈ 50min → 25fps 40s；星空 20s 曝光+2s 间隙 300 张 ≈ 110min → 12s。
- 星空必做：关「长曝光降噪」（否则每张后等一个 20s 黑场，间隔翻倍）、镜头手动 ∞、ISO 别超 3200、
  500/焦距 定最长曝光。
- 车队/夜景光轨：M 档快门 1-4s，间隔 = 快门 + ~1s，别走闭环测光。
- 电量：5D2 LP-E6 约 850 张/电，小时级必须 ACK-E6 交流适配器；卡满要提前算（16GB≈400 RAW）。
- 拍之前先 `canon5d.sh preset <场景>` 设好，再 `timelapse`；拍摄中途不要再改参数（会跳帧）。
