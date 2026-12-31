# 风鸟摄影 · Fengniao

老单反的第二春 —— 把 2008 年的 Canon EOS 5D Mark II 连上电脑，交给 AI 智能体来拍。

一句话：**你说「拍 40 分钟流云延时」，它设参数、试拍、测光、连拍、合成视频。**

基于 [`gphoto2` / `libgphoto2`](https://github.com/gphoto/libgphoto2)（PTP over USB），macOS / Linux。
English README → [README.en.md](README.en.md)

> 状态：v0.2.0，**离线测试 144 项全过（mock 5D2 + 假 python-gphoto2，macOS/Linux CI）**；
> 真机 Canon EOS 5D Mark II 已实测：detect / info / preview / shoot / auto（闭环测光）/ bulb / timelapse /
> video / gif / zoom / focus / web / 桌面机背 App / 风鸟 AI 对话（说「这张暗」自动调参再拍、
> 说「把光圈设为 5.6」直接设并读回确认）。

## 界面长什么样

![界面轮播：实时取景 → 说「把光圈设为 5.6」→ MENU 菜单 → 回放](docs/screenshots/demo.gif)

| 实时取景 + 风鸟 AI 栏 | 说「把光圈设为 5.6」→ 相机读回确认 |
|---|---|
| ![实时取景](docs/screenshots/01-live.png) | ![AI 设光圈](docs/screenshots/02-ai-set-aperture.png) |
| **MENU 菜单（4 个页签，鼠标能直接点）** | **回放：最近拍摄 + 信息条** |
| ![MENU](docs/screenshots/03-menu.png) | ![回放](docs/screenshots/04-play.png) |

以上都是真机 Canon EOS 5D Mark II 联机时截的，不是效果图。

---

## 为什么不是又一个 gphoto2 壳

| | gphoto2 CLI | digiCamControl | Magic Lantern | **风鸟** |
|---|---|---|---|---|
| 免刷固件 | ✅ | ✅ | ❌ 需刷机 | ✅ |
| macOS / Linux | ✅ | ❌ Windows only | ✅ | ✅ |
| 场景预设（月亮/星空/雪/飞鸟/人像/车流） | ❌ | 部分 | 部分 | ✅ 跨品牌自动匹配 |
| 闭环自动测光（试拍→直方图→调参数） | ❌ | ❌ | ❌ | ✅ |
| 延时：断点续拍 / 失败重试 / 渐变光自适应 | ❌ | 部分 | ✅ | ✅ |
| 延时出片 + 去闪烁 + GIF + 堆栈（星轨/星空降噪） | ❌ | ✅ | ✅ | ✅ |
| BULB 长曝光远程控制 | ✅（要写脚本） | ✅ | ✅ | ✅ |
| 环境/相机一键诊断 `doctor` | ❌ | ✅ GUI | — | ✅ |
| **自然语言交给 AI 智能体**（Hermes 等） | ❌ | ❌ | ❌ | ✅ |

闭环测光的做法：试拍 → 算中位亮度与高光溢出 → 按快门档位修正（溢出按程度走大步长）→ 再拍，
3-5 轮收敛到 1/3 档；快门到限自动改 ISO。月亮/星空这类大面积死黑的构图不走闭环，走固定参数。

## 安装

```bash
git clone https://github.com/qhdhao13/fengniao-photography.git
cd fengniao-photography

# 依赖：gphoto2 + ffmpeg + Pillow（numpy 可选，堆栈快很多）
brew install gphoto2 ffmpeg && pip install -e ".[eos]"  # macOS（eos = python-gphoto2）
# sudo apt install gphoto2 ffmpeg && pip install -e .  # Debian/Ubuntu

fengniao --version
```

不装也行：`./bin/fengniao ...` 直接跑。

后端：默认走 python-gphoto2（`python3 -m pip install --user gphoto2`，一个进程一个持久 PTP 会话，快）；
没装时自动退回 gphoto2 命令行。想强制走命令行：`FENGNIAO_BACKEND=cli fengniao ...`。

### 接机三步（连不上 99% 是这三件事）

1. **USB 数据线**（不是充电线）接机身与电脑，相机开机。
2. 机身菜单 → 通信设置 → **PTP**（不要选 EOS Utility）。
3. 退出「图像捕捉」「照片」「EOS Utility」（macOS 会抢占 PTP 设备）。

```bash
fengniao doctor      # 一键诊断：依赖 / USB 层 / 抢占进程 / 相机是否在线
fengniao detect      # 打印出 Canon EOS 5D Mark II  usb: 才算在线
```

## 用法

```bash
fengniao info                          # 型号 / 电量 / 当前参数
fengniao preset --list                 # 看场景预设
fengniao preset stars                  # 应用场景预设
fengniao shoot 3 --out ~/Pictures/风鸟摄影/测试   # 拍 3 张并下载
fengniao preview                       # 实时取景小图
fengniao list aperture                 # 找参数
fengniao get shutterspeed --choices    # 读参数 + 全部选项
fengniao set aperture 5.6 --kind aperture
fengniao auto --target 0.45 --iters 5  # 闭环自动测光，成片存 ~/Pictures/风鸟摄影/auto/
fengniao auto --quality --max-iso 800  # 画质优先：光圈拨最锐档、ISO 先压最低，太亮先降 ISO，太暗先升 ISO
fengniao analyze photo.jpg             # 看单张亮度/溢出并给曝光建议
fengniao compose                       # 构图评分（实时取景帧）：主体位置/占比、地平线倾斜、曝光 + 建议
fengniao compose photo.jpg             # 同上，评一张已有照片

# 延时
fengniao preset snow
fengniao timelapse 3 1000 --out ~/Pictures/风鸟摄影/cloud
fengniao timelapse 5 --duration 1800 --adapt 10      # 拍 30 分钟，每 10 帧重测光（日落渐变）
fengniao timelapse 2 --until 18:30 --card            # 只拍不下载，拍到 18:30
fengniao timelapse 20 300 --out .../stars           # 星空：20s 曝光 × 300 张
fengniao video ~/Pictures/风鸟摄影/cloud --fps 25 --deflicker
fengniao video ~/Pictures/风鸟摄影/cloud --target-seconds 15   # 自动算帧率凑 15 秒
fengniao gif ~/Pictures/风鸟摄影/cloud --fps 12 --width 640

# 长曝光 / 后期
fengniao bulb 45 --out ~/Pictures/风鸟摄影/bulb      # 佳能 EOS BULB 45 秒
fengniao stack trails ~/Pictures/风鸟摄影/stars      # 星轨（逐像素取亮）
fengniao stack stars  ~/Pictures/风鸟摄影/stars      # 星空堆栈降噪（求平均）
fengniao stack deflicker ~/Pictures/风鸟摄影/cloud   # 亮度归一（压闪烁），输出到 deflickered/

# 实时取景放大对焦 / 录像 / 网页控制台（需 pip install --user gphoto2）
fengniao zoom 5                        # 实时取景放大 5x（10 也有效），打印清晰度
fengniao focus --level 5 --seconds 20  # 对焦辅助：每秒 2-3 帧清晰度读数，拧对焦环看数字
fengniao movie 5 --out ~/Pictures/风鸟摄影/movie   # 录 5 秒 MOV（机身转盘要拨到摄像机图标档）
fengniao web --port 8000               # 浏览器打开 http://127.0.0.1:8000 看取景/放大/拍摄/录像
fengniao web --no-movie                # 同上但不显示/不允许录像
fengniao web --lan --no-movie          # 监听 0.0.0.0：打印局域网地址+二维码，iPad/手机开 /monitor 当监视器
fengniao set imageformat "RAW + L"     # 拍 CR2 + JPG：管线用 JPG（sips 现场从 CR2 解满像素），CR2 同目录另存
```

### 场景预设

| 预设 | 参数 | 要点 |
|---|---|---|
| `bird` 海鸥/飞鸟 | M · 1/1000 · f/5.6 · ISO 400 | 机身设 AI Servo + 高速连拍；远程触发有秒级延迟，飞版靠预判 |
| `moon` 月亮 | M · 1/125 · f/8 · ISO 200 | Looney 11；机身改点测，评估测光会把月面曝爆 |
| `stars` 星空 | M · 20s · f/2.8 · ISO 3200 · 3800K | 对焦手动 ∞；关长曝降噪；500/焦距 定最长曝光 |
| `snow` 下雪 | Av · f/8 · ISO 400 · +1.3EV · 6500K | 雪天欠曝偏蓝；配 `auto` 闭环复核 |
| `portrait` 人像 | Av · f/2.8 · ISO 400 | 别走闭环；先在机身 AF 合焦再切 MF |
| `traffic` 车流/光轨 | M · 2s · f/8 · ISO 100 | 延时用 interval = 快门 + ~1s |

预设写的是语义值（`5.6`、`1/125`、`+1.3`、`Manual`），运行时按相机实际 `choices` 标签匹配，
匹配不上会打印「跳过: xxx(原因)」而不是假装设上了。

### 延时换算与选项

时长 = 张数 ÷ 帧率。

| 题材 | 间隔 | 张数 | 时长 | 成片（25fps） |
|---|---|---|---|---|
| 流云 | 3s | 1000 | ~50 min | 40 s |
| 车流/光轨 | 快门 1-4s + ~1s | 400 | ~25 min | 16 s |
| 星空 | 20s 曝光 + 2s 间隙 | 300 | ~110 min | 12 s |

- `--card` 只存卡不下载：间隔下限从 JPEG 3-4s / RAW 8s 压到 ~2s；事后 `gphoto2 --get-all-files` 或读卡器取。
- 断点续拍：中断后重跑同目录同参数，自动从最后一帧接着拍（`--no-resume` 关闭）。
- 失败重试：单张失败自动重置相机重试 3 次，掉线会等相机回来；每帧记一行 `timelapse.csv`。
- `--adapt N`：每 N 帧重跑一次闭环测光，适合日落/天亮这类亮度持续变化的场景。
- 实际间隔被拉长（单张耗时 > 间隔）会警告，不会谎报。

### RAW + L（存档 RAW，流程照样跑）

`fengniao set imageformat "RAW + L"` 后，每次拍摄会存两个文件：`xxx.cr2`（25MB，留档）和 `xxx.jpg`（满像素 JPEG，给 analyze/测光/堆栈/网页用）。JPEG 是拍完用 macOS 自带 `sips` 从 CR2 现解的——5D2 自己那张 JPG 要 20 秒以上才写进卡，等不起。Linux 上没有 sips，就只存 CR2，需要自己转（dcraw/darktable）。拍完想回 JPEG 档：`fengniao set imageformat L`。

### 网页 PIN（--lan 时）

`fengniao web --lan` 默认 PIN 是 `1102`（终端打印，二维码和链接里带 `?pin=`，扫码免输）；想换用 `--pin 5678`。没带 PIN 的 API 一律 401，首页要先输 PIN。**不加 `--lan` 时默认只听 127.0.0.1，无 PIN 也没人能连。**

## 桌面 App（macOS 图形界面）

```bash
scripts/make_app.sh        # 在 ~/Desktop 生成 风鸟摄影智能体.app（Tkinter 图形界面）
```

窗口就是一台 **EOS 5D Mark II 的机背**（按记忆+网上资料做的近似版，不是照真机照片描的）：
左边 4:3 液晶屏（3:2 取景帧上下带黑边），右边机背按键和转盘，全能点：

| 机背按键 | 干什么 |
|---|---|
| MENU | 菜单：拍摄 / 回放 / 风鸟 / 设置 四个页签（转盘移动，SET 进入/确认，主转盘翻页签；**也能直接用鼠标点：点页签切页，点某一行选中、再点一次进入编辑，编辑中再点=确认**）。Av/Tv/P 档下改快门/光圈会自动切到 M 档（相机在那两档只给 auto 一个选项） |
| INFO. | 取景叠层：全显 → 精简 → 关（回放里是信息条开关） |
| ▶ | 回放最近的照片（转盘翻页、放大键 5x/10x、垃圾桶删当前、再按回实时取景） |
| 🗑 | 删除（会先问一句） |
| 🔍 | 放大：全幅 → 5x → 10x |
| SET | 确认 / 进入编辑 / 执行动作项 |
| 转盘 | 菜单移动、编辑改值；实时取景改光圈；回放翻页 |
| 主转盘 | 实时取景改快门；菜单翻页签 |
| 快门 | 拍一张（空格键同） |

- 屏幕叠层（5D2 味）：左上 画质徽标 + 电量 + 剩余张数，底部 模式/快门/光圈/ISO + 曝光刻度 + 清晰度/帧率小字，
  中间 AF 对焦框，可选 3×3 网格；`设置 → LCD 质感` 给取景帧加一层很轻的 5D2 LCD 质感（略暖+略降对比+轻暗角），可关
- `MENU → 设置` 里还有：取景信息 / 网格线 / LCD 质感 / 面板（机背↔仅液晶）/ 全屏 / **机身时钟对时** / 查看日志 / 关于
  （5D2 机身时钟常回 2000-01-01，不对时的话照片 EXIF 和回放日期都是 2000 年）
- 风鸟自己的功能都在 `MENU → 风鸟` 页：画质优先/普通测光、连拍、BULB、延时、对焦辅助、构图评分、存预览、
  曝光分析、出片、堆栈、预设、诊断、真机冒烟、网页控制台、终端菜单、重连相机（要独占相机的会先释放 GUI 会话再开终端窗口）
- 快捷键：空格 拍 · +/- 缩放 · 0 全幅 · F11 全屏 · F9 机背/仅液晶 · M 菜单 · I 显示 · P 回放 · 回车 SET · 方向键 转盘 · Esc 退全屏
- 拍完液晶上会做 2.5 秒**图像确认**（把刚拍的成片回显，像 5D2 拍完自动回看）；按 ▶ 可翻最近 300 张
- 右侧「风鸟 AI」栏：最近拍摄的缩略图（点一下进回放）+ 对话区 + 输入框 + 快捷词（亮一点 / 太亮了 / 有点糊 / 重拍 / 满意）
  - 用自然语言说「这张有点暗」「有点糊」「调整参数再拍」「满意了」即可：
    嫌暗/嫌亮 → 按当前档位改曝光补偿（手动档改快门，到顶再改 ISO）→ 再拍 → 读中位亮度，最多 3 轮并把数字回给你；
    嫌糊 → 手动档加快快门并提 ISO / 半自动档提 ISO 让相机自动加快快门 → 再拍比清晰度（中心拉普拉斯方差），最多 2 轮；
    判断糊不糊靠的是数字，不猜；仍不行会提示改用 🔍 5x/10x 放大手动对焦
  - 也能直接改参数：「把光圈设为 5.6」「ISO 调到 400」「快门设成 1/125」「曝光补偿归零」「ISO 调高一档」「画质改成 RAW+L」「切到 M 档」；
    值会先对相机的真实可选值（镜头最大只有 f/4 就说"设不了 f/2.8"，绝不假报成功），设完以相机读回为准才回 ✓；
    Av/Tv/P 档下说改快门/光圈会自动切 M 档再设
  - 意图识别先走内置规则（不联网、离线可用）；规则认不出的话再问大模型（可选）
  - 侧栏右上「设置」→ 智能体（agent）与模型：可以建多个 agent，每个选
    类型（自动 / 规则·离线 / 本机 Ollama / DeepSeek API / OpenAI 兼容接口）、模型名、
    Base URL、API Key、人格提示（额外系统提示词），有「列出本机 ollama 模型」「保存」「保存并设为当前」
    「测试连接」「删除」；`★` 是当前正在用的，侧栏标题栏显示「名字 · 大脑 模型」
    配置存 `~/.config/fengniao/ai.json`（文件权限 600，旧的单条 `{"provider":...}` 格式会自动迁移成智能体）
    环境变量 `DEEPSEEK_API_KEY` 也能被「自动」类型用上（有 key 用 DeepSeek，否则本机 Ollama，都没有就只用规则）
- **GUI 要 Tk ≥ 8.6**：macOS 26 上 Apple 自带的 Tk 8.5（/usr/bin/python3）画出来是一整块白板；
  本机建了 `~/.hermes/venvs/fengniao-gui`（Homebrew python3.14 + Tk 9，装了 gphoto2/Pillow/numpy/pyobjc），
  `gui.py` 启动时发现自己 Tk < 8.6 会自动 `exec` 到那个 venv（可用 `FENGNIAO_GUI_PY` 改路径）
- 也可以直接 `python3 fengniao/gui.py` 启动；`FENGNIAO_GUI_TEST=8 python3 fengniao/gui.py` 是自检模式（跑 8 秒退出并打印帧数/模式）
- 代码分工：`fengniao/panel5d2.py` 纯 PIL 渲染（机背底图 / 取景叠层 / 菜单 / 回放 / 点击命中），`fengniao/gui.py` 管事件、状态机、相机会话；有离线测试 `tests/test_panel5d2.py`

实现要点（踩过的坑）：app 里的 launcher 强制 arm64（LaunchServices 默认用 Rosetta 起，arm64 的 numpy 轮子 dlopen 会挂）；numpy/PIL/gphoto2 三个包拷进 app 的 `Contents/Resources/py/pydeps`（LaunchServices 进程读不了 `~/Library/Python`，那边软链外置卷被 TCC 拦）；启动日志在 `~/Library/Logs/fengniao-app.log`。终端菜单 `scripts/fengniao_menu.sh` 也打进 `Resources/menu.sh` 当兜底。

## 让 AI 智能体接管

`docs/hermes-skill.md` 是给 [Hermes Agent](https://hermes-agent.nousresearch.com/docs) 的 skill，
装上（拷到 `~/.hermes/skills/`）后可以直接说：

> 「用风鸟拍云，拍 40 分钟，拍完合成视频」
> 「雪山太亮，压一下曝光，拍 5 张挑最好的」
> 「晚上 9 点开始拍星空延时，300 张，拍完堆栈降噪」

智能体负责：`doctor` 体检 → 选预设 → 闭环测光 → 延时 → 合成/堆栈 → 汇报成片路径。

## 故障排查（`fengniao doctor` 会指出具体哪一层）

| 现象 | 处理 |
|---|---|
| `doctor` 说系统层没看到佳能设备 | 换 USB 数据线 / 换口；确认相机开机 |
| 系统看到了但 gphoto2 没看到 | 机身通信设置改 PTP；退出图像捕捉/照片/EOS Utility；`killall PTPCamera` |
| `Could not claim the USB device` | 有程序占用：关掉 EOS Utility、照片、digiCamControl |
| 中文报错里没有 "error" 字样 | 判断成败一律看退出码（本项目已这么做） |
| RAW 帧没法出片 | `video` 只吃 JPEG；先设 JPEG 画质，或外部工具批量转 |

## 兼容性

- 首选 Canon EOS 5D Mark II（目标机型，libgphoto2 2.5.34 列表内）。
- 其它 gphoto2 支持 PTP 的机型（佳能 EOS / 尼康 / 索尼等）理论可用：`presets` 会按相机实际
  `--list-config` 与 `choices` 匹配；`bulb` 需要 `eosremoterelease`（佳能），其它品牌会如实报不支持。
- 查机型支持：`gphoto2 --list-cameras | grep -i "<型号>"`。

## 限制（实测口径，不粉饰）

- 联机每张 = 拍摄 0.5-1s + USB2 回传：JPEG 5-7MB ≈ 2-3s，RAW 25MB ≈ 6-8s。
- 读不到测光表读数、改不了测光模式（佳能 PTP 没暴露），测光模式只能机身上设。
- 远程对焦只有粗步进，追不了焦；移动主体靠机身 AI Servo。
- 5D2 超过 30s 曝光要 BULB 档（`fengniao bulb`）；长曝降噪不关，每张后多等一个黑场。
- 小时级延时请用 AC 适配器（ACK-E6），LP-E6 约 850 张一电。

## 开发与测试

```bash
python -m unittest discover -s tests -v     # 144 项离线用例（假相机 + 假 python-gphoto2 + 机背渲染 + AI 意图）
python tests/live_smoke.py                  # 真机冒烟：detect/info/preview/shoot/analyze/zoom，带耗时
python tests/live_smoke.py --bulb 2         # 再测 2 秒 BULB
```

`tests/mock_gphoto2.py` 模拟一台 Canon 5D2 的 PTP 行为（config/choices、按当前参数合成 JPEG 亮度），
所以闭环测光、延时续拍、重试、合成、堆栈都能在没有相机的情况下跑通；
CI 在 ubuntu/macos × py3.10/3.12 上跑。

## Roadmap

- [ ] 5D2 真机全流程验证（preset / movie）+ 样片
- [x] Web 取景器（`fengniao web`：MJPEG 取景 + 5x/10x 放大 + 参数面板 + 拍/录）
- [ ] 星空延时自动堆栈成片（堆栈 → 去闪烁 → mp4 一条龙）
- [ ] 机型适配表与社区预设库（各机型实测后收录）
- [ ] 小时级延时的掉线恢复压测记录

## 致谢

- [libgphoto2 / gphoto2](https://github.com/gphoto/libgphoto2) —— 没有它一切免谈
- Magic Lantern 社区把老佳能玩出花

## License

MIT
