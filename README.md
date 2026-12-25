# 风鸟摄影 · Fengniao

老单反的第二春 —— 把 2008 年的 Canon EOS 5D Mark II 连上电脑，交给 AI 智能体来拍。

一句话：**你说「拍 40 分钟流云延时」，它设参数、试拍、测光、连拍、合成视频。**

基于 [`gphoto2` / `libgphoto2`](https://github.com/gphoto/libgphoto2)（PTP over USB），macOS / Linux 可用。

> 状态：逻辑与离线链路已验证（假相机跑通延时循环 + ffmpeg 合成）；**真机 5D2 联机验证进行中**，
> 实测结果会更新到本段。遇到问题请开 issue 带机型 + `gphoto2 --auto-detect` 输出。

---

## 为什么不是又一个 gphoto2 壳

| | gphoto2 CLI | digiCamControl | Magic Lantern | **风鸟** |
|---|---|---|---|---|
| 免装固件 | ✅ | ✅（Windows only） | ❌ 需刷机 | ✅ |
| macOS / Linux | ✅ | ❌ | ✅ | ✅ |
| 场景预设（月亮/星空/雪/飞鸟/人像） | ❌ | 部分 | 部分 | ✅ |
| 闭环自动测光（试拍→直方图→调参数） | ❌ | ❌ | ❌ | ✅ |
| 延时 + 自动合成 mp4 | ❌ | ✅ | ✅ | ✅ |
| **自然语言交给 AI 智能体**（Hermes 等） | ❌ | ❌ | ❌ | ✅ |

闭环测光的做法：试拍 → 算中位亮度与高光溢出 → 按快门档位修正 → 再拍，3-5 轮收敛到 1/3 档。
月亮 / 星空这类大面积死黑的构图不走闭环，走固定参数（Looney 11、500/焦距）。

## 安装

```bash
# macOS
brew install gphoto2 ffmpeg
# Debian/Ubuntu
sudo apt install gphoto2 ffmpeg python3-pil
```

接机三步（联不上 99% 是这三件事）：

1. **USB 数据线**（不是充电线）接机身与电脑，相机开机。
2. 机身菜单 → 通信设置 → **PTP**（不要选 EOS Utility）。
3. macOS 退出「图像捕捉」「照片」、EOS Utility，它们会抢占 PTP 设备。

```bash
./fengniao.sh detect          # 打印出 Canon EOS 5D Mark II  usb: 才算在线
```

## 用法

```bash
./fengniao.sh preset stars                 # 场景预设: bird | moon | stars | snow | portrait
./fengniao.sh shoot 1                      # 拍摄并下载到 ~/Pictures/风鸟摄影/YYYY-MM-DD/
./fengniao.sh preview                      # 实时取景小图
./fengniao.sh get shutterspeed             # 读当前参数（可带 choices）
./fengniao.sh set aperture 5.6
./fengniao.sh props                        # 列出可调参数
./fengniao.sh timelapse 3 1000 ~/Pictures/风鸟摄影/cloud    # 每 3s 一张，共 1000 张
./fengniao.sh timelapse 2 800 --card                        # 只存卡不下载（间隔可压到 2s）
./fengniao.sh video ~/Pictures/风鸟摄影/cloud 25             # ffmpeg 合成 mp4

# 闭环自动测光（需 Pillow）
python3 fengniao_auto.py analyze photo.jpg      # 看中位亮度/溢出比例
python3 fengniao_auto.py auto --target 0.45 --iters 5
```

### 场景预设

| 预设 | 参数 | 要点 |
|---|---|---|
| `bird` 海鸥/飞鸟 | M · 1/1000 · f/5.6 · ISO 400 | 机身设 AI Servo + 高速连拍；远程触发有 1-2s 延迟，飞版靠预判 |
| `moon` 月亮 | M · 1/125 · f/8 · ISO 200 | Looney 11；机身改点测，评估测光会把月面曝爆 |
| `stars` 星空 | M · 20s · f/2.8 · ISO 3200 | 对焦手动 ∞；关长曝降噪；500/焦距 定最长曝光 |
| `snow` 下雪 | Av · f/8 · ISO 400 · +1.3EV · 6500K | 雪天欠曝偏蓝；配 `auto` 闭环复核 |
| `portrait` 人像 | Av · f/2.8 · ISO 400 | 别走闭环；先在机身 AF 合焦再切 MF |

### 延时换算

时长 = 张数 ÷ 帧率。

| 题材 | 间隔 | 张数 | 时长 | 成片（25fps） |
|---|---|---|---|---|
| 流云 | 3s | 1000 | ~50 min | 40 s |
| 车流/光轨 | 快门 1-4s + ~1s | 400 | ~25 min | 16 s |
| 星空 | 20s 曝光 + 2s 间隙 | 300 | ~110 min | 12 s |

## 限制（都是实测口径，不粉饰）

- 联机每张 = 拍摄 0.5-1s + USB2 回传：JPEG 5-7MB ≈ 2-3s，RAW 25MB ≈ 6-8s。
  **实际间隔下限 JPEG≈3-4s / RAW≈8s**，要 1-2s 必须 `--card`。
- 读不到测光表读数、也改不了测光模式（佳能 PTP 没暴露），测光模式只能机身上设。
- 远程对焦只有粗步进，追不了焦；移动主体靠机身 AI Servo。
- 5D2 长曝光 (>30s) 要 BULB 档 + 远程按下/松开；长曝降噪不关，每张后多等一个黑场。
- 小时级延时请用 AC 适配器（ACK-E6），LP-E6 约 850 张一电。

## 让 AI 智能体接管

`docs/hermes-skill.md` 是给 [Hermes Agent](https://hermes-agent.nousresearch.com/docs) 用的 skill，
装上后可以直接说：

> 「用风鸟拍云，拍 40 分钟，拍完合成视频」
> 「现在雪山太亮，帮我压一下曝光，拍 5 张挑最好的」
> 「晚上 21 点开始拍星空延时，300 张」

智能体负责：读相机状态 → 选预设 → 闭环测光 → 延时 → 合成 → 汇报成片路径。

## Roadmap

- [ ] 5D2 真机全流程验证（preset / auto / timelapse / video）
- [ ] BULB 长曝光（>30s）远程控制
- [ ] 星空延时自动堆栈（去噪 + 星轨）
- [ ] 通用机型适配脚本（Nikon / Sony / 佳能其它 EOS）
- [ ] Web 取景器（实时预览 + 参数面板）

## License

MIT
