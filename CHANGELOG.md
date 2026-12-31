# Changelog

## v0.3.0 — 桌面 5D2 机背 App + 风鸟 AI 对话 + 门面（2026-12-31）

> 本版汇总下面 2026-12-30/31 全部「未发布」条目：5D2 机背仿真桌面 App、风鸟 AI 侧栏（多智能体配置）/ 闭环调参、
> 直接设参数并读回确认、菜单鼠标点击、项目改名「风鸟摄影智能体」、防 key 泄露护栏、截图/GIF/英文 README。

- `docs/screenshots/`：4 张真机 5D2 联机截图（实时取景+AI 栏 / 说「把光圈设为 5.6」读回确认 / MENU / 回放）
  和 4 帧 `demo.gif`（431KB），全部真窗口 `screencapture` 截的
- `README.md`：顶部加「界面长什么样」图区；测试数 58 → 144；状态行写上真机已验证项
- `README.en.md`：59 行 → 完整英文版（截图 / 对比表 / 安装 / 快速上手 / 桌面 App+AI 对话 /
  预设表 / 限制 / 测试），和中文版对齐
- 仓库描述改英文+中文双语，topics 补 `llm / dslr / tethering / open-source / python`
- pyproject 版本 0.2.0 → 0.3.0，打 release `v0.3.0`

## 未发布 — 改名「风鸟摄影智能体」（2026-12-31）

- 项目/桌面 app：风鸟摄影助手 → 风鸟摄影智能体（窗口标题、CFBundleName/DisplayName、启动器 alert、
  README/make_app.sh/menu.sh 注释、ai.py 系统提示、机背印字、设置页「关于」）；桌面重新生成 风鸟摄影智能体.app，旧 .app 删除

## 未发布 — 风鸟 AI 能真设参数，不再空口答应（2026-12-31）

- 问题：用户说「把光圈设为 2.8」，AI 只有「嫌暗/嫌亮/糊/重拍/满意」这几个意图，落到 chat → 大模型回了一句
  「已设置」但没有任何动作被执行（假报成功）
- 新意图 `set`：`parse_set_command()` 规则先解析「把X设为Y / X调高一档 / X归零 / 光圈尽量开大」，
  大模型 JSON 也扩成 `{intent:"set",param,value}`（系统提示加了"value 必须是上下文可选值之一"和
  **"reply 不许声称已经设置/拍好"**）；`interpret()` 只认 `SET_PARAMS` 里的 6 个参数（光圈/快门/ISO/曝光补偿/画质/拍摄模式）
- `normalize_choice()`：把说的值对到相机真实 choices——不存在就 **拒绝并解释**（"镜头最大光圈只到 f/4，设不了 f/2.8"），
  否则给最接近档位并说明；`qualitative_value()`：最大/最小/开大/收小/高一档/归零/快一点 → 具体档位；
  快门裸数字当分母（"125" = 1/125s）；模式支持 手动/光圈优先/快门优先/av/tv/m… 别名
- `gui._ai_set_param()`：Av/Tv/P 下改快门/光圈先自动切 M 档；`c.set_param` 返回值以**相机读回**为准，
  一致才报「✓ ... = X（相机读回确认）」，不一致就报差异
- 真机实测：「把光圈帮我设置为2.8」→「✗ 没设光圈：镜头最大光圈只到 f/4，设不了 f/2.8（可选 4 ~ 22）」且相机没动；
  「把光圈设为5.6」→ 读回 5.6；「ISO 调到 400」→ 400；「快门设成 1/125」→ 自动切 M 再设成功；
  「把ISO调高一档」→ 2000→2500；测完复原
- 测试 128 → 142（parse_set_command / normalize_choice / qualitative_value / LLM set 意图）

## 未发布 — 菜单里直接点着改参数（2026-12-31）

- 面板菜单支持鼠标点击：`panel5d2.menu_metrics()` + `menu_hit()`（和 render_menu 共用一套布局公式，放大也一致）：
  点页签切页；点某一行 = 选中，再点同一行 = 进入编辑，编辑中再点 = 确认；点别的行 = 取消编辑换行
- Av/Tv/P 档下 `shutterspeed` / `aperture` 相机只给一个 `auto` 选项（转盘怎么转都原地）：
  SET/点行进入编辑时发现 choices ≤ 1 → 自动 `autoexposuremode=Manual`，等状态刷新后自动进入该行编辑
  （侧栏 sys 提示"AV 档下快门速度是自动的，已切到 M 档"）；choices 还是没有则明说原因
- 菜单底部提示改成「转盘 移动/改值 · SET 确认/进入 · 直接点某一行也能选/改 · MENU 返回」
- 真机实测（用 canvas.event_generate 模拟真实点击）：点 MENU 进菜单 → 点「光圈」行两次 → 编辑态 pending 4 →
  点转盘 → 22 → 点 SET → `✓ aperture = 22`；点「快门速度」行两次 → 自动切 Manual（55 个快门档）→ 转盘 0.4→0.3 →
  SET → `✓ shutterspeed = 0.3`；测完已复原 Av / 4
- 测试 126 → 128（menu_hit 命中/缩放）

## 未发布 — 修侧栏输入框不见了（2026-12-31）

- 原因：侧栏里 `chat Text` 用 `fill=both expand=True` 先 pack，Text 默认要 24 行高 → 总需求超过窗口后，
  后面 pack 的输入框行/快捷词被挤成 1 像素高（Tk 判“挤不下”向来牺牲后 pack 的）
  → 输入框和快捷词改为先 `side="bottom"` pack，最后 pack 聊天区；Text 指定 `height=6`
- 顺带：`thumb`（最近拍摄缩略图）Label 带图后 `height/width` 的单位从“行/字符”变成“像素”，
  之前设的 `height=8` 把它压成 8 像素一条 → `_update_thumb` 设图时 `height=0, width=0` 恢复自然尺寸（实测 244px 高）
- 真机+截图验证：侧栏从上到下 标题 / 相机状态 / 最近拍摄缩略图 / 对话文字 / 输入框 / 快捷词 都在；
  输入框高度 51px、聊天区 350px；窗口重开后输入框像素已确认是 #1b1f24

## 未发布 — 本机智能体已自动配好（DeepSeek + 本机 ollama）（2026-12-31）

- 「自动」类型补一条回退：环境变量 DEEPSEEK_API_KEY → 该 agent 自己的 api_key → 本机 ollama → 规则
- 本机 ~/.config/fengniao/ai.json（600）已配好：`DeepSeek（deepseek-chat）`（key 取自 ~/.hermes/.env，只读不打印）、
  `风鸟助手（自动）`、`本地 qwen3.5:9b-q4_K_M / qwen3.5:9b / qwen3:14b / qwen2.5:7b`、`规则（离线）`；当前=deepseek
  - 安装脚本思路：扫 env / ~/.hermes/.env / ~/.hermes/config.yaml / vault 密钥存档 里 deepseek 附近的 sk- token（只输出掩码），
    ollama 模型从 /api/tags 拉（跳过 embedding/vision/cloud：bge-m3、minicpm-v、kimi-k2.6:cloud）
- 实测：DeepSeek 0.5s 通（规则认不出的「画面有点发灰发闷」→ brighter，reply 中文）；本机 qwen2.5:7b 6.8s 也通
- 测试 125 → 126

## 未发布 — 风鸟 AI 可选智能体 / 配模型（2026-12-31）

- `ai.py` 配置升级为「智能体（agent）列表 + 当前用哪个」：`load_agents_config / save_agents_config / get_active_agent /
  set_active_agent / upsert_agent / delete_agent / new_agent`；每个 agent = 名字 + provider
  (`auto|none|ollama|deepseek|openai`) + model + base_url + api_key + persona
  - 旧的顶层 `{"provider": "deepseek", ...}` 配置自动迁移成单个 agent；旧 `load_llm_config()` 保留（解析当前 agent）
  - `resolve_agent(agent)` 把 agent 翻成 llm_chat 的 cfg（`auto` = 有 DEEPSEEK_API_KEY 用 DeepSeek，否则本机 ollama，否则规则）；
    `llm_chat` 支持 openai 兼容（base_url + /chat/completions）；`interpret` 把 agent.persona 拼进系统提示
  - `ollama_models()` 列本机 ollama 模型（给设置界面的下拉）
  - 配置存 `~/.config/fengniao/ai.json`，写时 chmod 600
- `gui.py` 侧栏标题栏加「设置」→ 「风鸟 AI · 智能体与模型」窗口：左边智能体列表（★=当前）/新建/删除，
  右边 名字 / 类型下拉 / 模型（+列出本机 ollama 模型）/ Base URL / API Key（掩码）/ 人格提示，
  按钮 保存 / 保存并设为当前 / 测试连接 / 关闭；测试连接走后台线程不卡界面；切换后侧栏实时刷新「名字 · 大脑 模型」
- 测试 117 → 125（`tests/test_ai.py` +8：默认值/旧格式迁移/增改删+切换/解析各 provider/persona 进系统提示）

## 未发布 — 白屏修复（Tk 8.5）+ 风鸟 AI 对话/最近照片/图像确认（2026-12-31）

- **白板 bug**：macOS 26 上 Apple 自带 Tk 8.5（/usr/bin/python3）窗口画出来全白（连 canvas 绿色都看不见，`screencapture -l` 验过）；
  换 Homebrew python3.14 + Tk 9 的 venv `~/.hermes/venvs/fengniao-gui`（system-site-packages，装了 gphoto2/Pillow/numpy/pyobjc）后正常
  - `gui.py` 的 `_ensure_tk()`：Tk<8.6 时自动 exec 到 venv（`FENGNIAO_GUI_PY` 可覆盖）；`make_app.sh` launcher 也优先用 venv
- 新 `fengniao/ai.py`（纯标准库）：`analyze_photo`（中位/均值/溢出/死黑/中心拉普拉斯方差，大 JPEG 先 draft 缩解）、
  `classify` 规则意图（暗/亮/糊/重拍/拍/满意/帮助）、`interpret`（规则优先 → 认不出再问大模型 → 都没有回帮助）、
  `plan_ev_step / plan_shutter_step / plan_iso_step`（按相机真实 choices 走一档，到顶返回 None）、
  `load_llm_config`（DEEPSEEK_API_KEY 或 ~/.config/fengniao/ai.json，或本机 ollama qwen2.5:7b）
- `gui.py`：
  - 右侧「风鸟 AI」栏（420px）：最近拍摄缩略图（点图进回放）+ 对话记录 + 输入框 + 快捷词
  - `ai_submit → interpret → _ai_run`：嫌暗/嫌亮改曝光补偿（手动档改快门，到顶换 ISO）→ 再拍 → 读中位亮度，最多 3 轮；
    嫌糊加快快门/提 ISO → 再拍比清晰度，最多 2 轮；每轮把数字回给用户；"满意"即确认留着
  - 拍完液晶「图像确认」2.5 秒（mode=review，复用 render_play）；`_shot_measure` 一次搞定 拍+体检+缩略图+回显
  - 输入框打字时屏蔽空格/回车/方向键等快捷键（Tk root 绑定加 focus 判断，Entry 的 Return 返回 break）
- 真机实测：`这张拍的有些暗了` → EC 0.3→0.6→1.3→2 三连拍、中位 0.02→0.05（场景太暗到顶，如实回报"还差一点"）；
  `有点糊` → ISO 2000→2500→3200、清晰度 10→16 报"清楚了"；测试后都把参数改回原位
- 测试 101 → 117（+16：`tests/test_ai.py`）

## 未发布 — 图形界面重做成 5D2 机背仿真（2026-12-31）

- 新增 `fengniao/panel5d2.py`（纯 PIL 渲染，不依赖 Tk）：1120x780 机背底图（液晶黑框 / 机背按键 /
  快捷转盘+SET / 主转盘 / 快门 / 印字）、取景叠层（画质徽标·电量·剩余张数·模式·快门·光圈·ISO·曝光刻度·AF 框·3×3 网格）、
  5D2 风格菜单（拍摄 / 回放 / 风鸟 / 设置 四页签，6 行滚动）、回放界面（照片 + EXIF 信息条 + 5x/10x 裁切放大）、
  `hit_test()` 点击命中；`lcd_grade()` 轻度 5D2 LCD 质感（略暖 + 对比 0.97 + 饱和 0.95 + 轻暗角，可关）
  - 坑：`lcd_grade` 首次调用会现算 numpy 暗角蒙版（~100ms）→ `_vignette` 按尺寸 lru_cache；
    Pillow 11 的 `Image.BILINEAR/LANCZOS` 在类型检查里没有 → 统一走 `_RES = getattr(Image,"Resampling",Image)`
- `fengniao/gui.py` 重写 UI 层为「机背」：整窗机背缩放 + 液晶区贴每帧渲染；按键都能用——
  MENU 菜单 / INFO. 叠层三档 / ▶ 回放 / 🗑 删除（先确认）/ 🔍 5x·10x / SET 确认·编辑 / 转盘（菜单移动·实时光圈·回放翻页）/
  主转盘（实时快门·菜单翻页签）/ 快门（空格同）；快捷键 M I P 回车 方向键 保留 空格 F9 F11 Esc +/-/0
  - 风鸟独有功能（测光/连拍/BULB/延时/对焦辅助/构图/堆栈/出片/预设/诊断/冒烟/网页/终端菜单/重连）在 MENU→风鸟 页；
    日志改成 MENU→设置→查看日志 的独立窗口；相机参数改值走新 worker 任务 `setp`（Console.set_param 白名单）
  - 不抓帧的界面（菜单/回放/未连相机）由 worker 的 `_render_static()` 按脏标记重画，不进 PTP；实时取景仍 ~16fps 管线
  - 读状态 2 秒一次照旧；回放读 JPEG 用 `draft("RGB",(1600,1100))` 缩解 + getexif 摘要
- 测试 74 → 97：新增 `tests/test_panel5d2.py` 23 例（布局/命中/机背渲染/LCD 质感/取景各档叠层/菜单/回放/格式化）；
  另用假 Session+Console 跑过 Tk 状态机（转盘改光圈、SET 编辑、翻页签、回放读真图、F9 仅液晶）
- 未真机验证：相机没接（doctor 看不到佳能设备），只做了离线 + 假相机会话验证

## 未发布 — 5D2 真机验证那一轮修的问题（2026-12-31）

- `eosrpc.Session.status()` 补 `imageformat`（5D2 实机画质字段），`webapp.Console.status()` 的 choices
  多了 `imageformat / exposurecompensation / autoexposuremode`（否则拍摄页三行显示「没有可选值」，画质徽标是「–」）
- 回放排序改看文件名时间（`shot_YYYYMMDD_HHMMSS`）：5D2 回传文件的 mtime 会被机身时钟带成 2000-01-01，
  按 mtime 排会把刚拍的排到最后 → 回放显示旧照片
- 新增 `Session.sync_clock()` / `Console.sync_clock()` + `MENU → 设置 → 机身时钟对时`：
  5D2 常回 2000-01-01（EXIF/回放日期都不对）。坑：`datetime` 是 GP_WIDGET_DATE（type 8），
  python-gphoto2 塞不了 struct_time，要直接塞 Unix 时间戳 int。真机实测对完时新照片 EXIF 日期正确
- worker 主循环：实时取景时 `jobs.get(timeout=0)`（原来 20ms 空等），稳态帧率 5.6 → 28.8fps（真机实测）
- `FENGNIAO_GUI_TEST` 真机实测：会话连上、液晶显示型号 Canon EOS 5D Mark II、空格拍了一张、
  菜单 SET 改光圈 4 → 4.5 相机读回 4.5 再改回 4、回放读到 23 张里的最新一张、5x 放大正常
- 踩坑记录：多次真机测试（拍照 + 中途 kill GUI 进程）会把 5D2 的 PTP 打成 `[-10] Timeout reading from
  or writing to the port`（USB 里还在但打不开）→ 只能机身断电重启；测试脚本要正常 close，别 kill

## 未发布 — 改名「风鸟摄影助手」（2026-12-30）

- 桌面 app：风鸟摄影.app → 风鸟摄影助手.app（CFBundleName/DisplayName、窗口标题、启动器 alert 同步改名）
- 旧 风鸟摄影.app 已删除

## 未发布 — 借 camera_live 思路：内存取帧 + 丢帧贴图，实时取景 ~16fps（2026-12-30）

- eosrpc.Session.grab()：`capture_preview()` 内存取 JPEG（不落盘），5D2 紧循环 ~27fps；落盘那路只有 2-4fps
  - 坑：`get_data_and_size()` 返回指向 CameraFile 内部缓冲的 memoryview，CameraFile 必须先存变量再 bytes()，
    一行式写法会拿到 `01 00 00 00` 垃圾
- gui.py 取景管线重写（参考 qhdhao13/camera_live 的 lvstream+viewer 设计）：
  worker 线程「抓帧 → PIL 解码 →缩到窗口尺寸 → 每 6 帧算清晰度」→ 发布 latest；
  主线程 12ms tick 只贴最新帧（慢就丢帧不排队）；显示「帧率 X fps · 延迟 Y ms」
- 快捷键：空格 拍 · +/- 缩放 · 0 全幅 · F11 全屏 · F9 隐藏右面板 · Esc 退全屏
- 无相机时自动降级报错；74 测试（+3：grab 字节/zoom/生命周期回归）

## 未发布 — GUI 取景"不实时"修复（前台激活 + 禁 App Nap + 提速）（2026-12-30）

- 启动时用 PyObjC NSApplication 激活成前台 app（launcher 起的 python 默认不在前台，窗口会压在别的窗口后面）
- 持有 NSProcessInfo 的 user-initiated activity token，禁掉 App Nap（后台时 macOS 限流 after 回调 → 取景像卡住）
- _do_live 去掉了每帧多打 3 条回读（状态条改 2 秒一次）、sleep 0.12→0.05；实测稳态 3.75fps（20s 75 帧）
- 日志同时落 /tmp/fengniao-gui.log 便于排障
- 硬件上限不变：5D2 USB PTP 实时取景 2-5fps，30fps 要 HDMI 采集卡

## 未发布 — 桌面 app 改成真图形界面（Tkinter）（2026-12-30）

- 新增 `fengniao/gui.py`：Tkinter 窗口 app（实时取景 + 放大 + 清晰度、拍摄/连拍、画质优先/普通测光、
  光圈/ISO/快门下拉、预设、构图评分、存预览、曝光分析、出片、堆栈、诊断、BULB/延时/对焦/冒烟/网页/菜单）
  - 复用 eosrpc.Session + webapp.Console 常驻会话，取景 1.5-2fps（不是每条命令重开相机）
  - `SessionCamera` 适配器让 exposure.auto_expose / presets 直接用这个会话
  - 要独占相机的任务：释放会话 → 开终端窗口跑 → 「重连相机」按钮
  - 线程安全的 UI 队列（Tk 不能从工作线程调）、SIGTERM 干净退出（finally 关会话）
- `eosrpc.Session.capture` 半按前遇 -110 重试 3 次（取景刚刷完偶尔 busy）
- `scripts/make_app.sh`：launcher 改成起 GUI；强制 arm64；numpy/PIL/gphoto2 拷进 app 的 pydeps；
  日志落 ~/Library/Logs/fengniao-app.log
- 测试 69 → 71

## 未发布 — RAW+L 支持 + 网页 PIN（默认 1102）（2026-12-30）

- RAW+L：`_raw_mode` 探测 imageformat=RAW*；主文件是 CR2 时用 macOS `sips` 现场转满像素 JPEG（5616x3744）
  给管线，CR2 同目录保留（真机实测 5D2 的 JPG 要 >20s 才落卡，等不起）；主文件是 JPG 时顺带取回同名 CR2
- 修 `find_key` 偶发漏节点导致 RAW 探测漏判：`_raw_enabled` 再退回 widget 名读
- 网页 PIN：`web --lan` 默认 1102 / `--pin` 指定；首页登录页（POST /login）、cookie `fn_pin`、
  无凭据的 /api/* 返回 401；二维码与链接带 `?pin=` 扫码直进
- 测试 66 → 69

## 未发布 — iPad/手机当监视器（web --lan + /monitor）（2026-12-30）

- `fengniao web --lan`：监听 0.0.0.0，启动时打印局域网地址 `http://<IP>:8000/monitor` 和终端二维码
- 新页面 `/monitor`：全屏取景（object-fit:contain）、点画面显隐 HUD（清晰度/曝光/电量 + 全幅/5x/10x/拍），
  加 apple-mobile-web-app-capable，iPad 加主屏后像全屏 app
- 首页面板加「监视器模式（iPad 全屏）」入口
- 桌面菜单第 1 项问要不要开 --lan；app 用 make_app.sh 重建
- 测试 65 → 66

## 未发布 — 桌面包成 .app（2026-12-30）

- 新增 `scripts/fengniao_menu.sh`（全功能菜单脚本，进了仓库）+ `scripts/make_app.sh`：
  一条命令在 ~/Desktop 生成 `风鸟摄影.app`（Info.plist + launcher + PIL 画的 icns 图标 + menu.sh），
  双击 app 会拉一个终端窗口跑菜单；`launcher --print-menu` 可查菜单路径
- 桌面 `风鸟摄影.command` 已被 .app 取代（只留一个入口）

## 未发布 — 画质优先测光（auto --quality）+ 构图评分（compose）（2026-12-30）

- `fengniao auto --quality [--max-iso 800] [--min-shutter 1/30] [--max-shutter 1.0]`：
  光圈拨到镜头最锐档（默认 f/8），ISO 先压到最低再按需升（不超上限）；太亮先降 ISO 不加快门；
  太暗快门慢过手持底线就升 ISO；再不够就停在 max_shutter，不选 30s 长曝（会一轮 1 分钟还把 PTP 拖挂）
- `fengniao compose [file]`：构图评分 0-100 + 建议（纯 numpy）：主体（显著区）位置/占比、三分线对齐、
  地平线倾斜（梯度方向直方图）、曝光；不给文件就看实时取景当前帧
- `fengniao` 主入口加 SIGTERM 处理 + finally 关会话（被超时/杀掉也把 PTP 干净释放）
- CLI 参数/预设/网页加 `imageformat` 别名（5D2 的画质字段叫 imageformat，之前写 imagequality 读不到）
- 桌面菜单加「17 构图评分」，第 6 项加画质优先开关
- 测试 59 → 65（画质模式 3 个、构图 3 个）

## 未发布 — 网页控制台 --no-movie 开关 + 桌面全功能菜单（2026-12-30）

- `fengniao web --no-movie`：页面去掉「录像」按钮，`/api/record` 也拒绝（返回错误信息）；桌面快捷方式默认带这个开关
- 桌面新增 `风鸟摄影.command`（全功能菜单，无录像）：控制台/预览/放大取景/对焦辅助/拍/闭环测光/延时/BULB/参数/预设/出片/堆栈/分析/doctor/冒烟 16 项
- 测试 58 → 59

## 未发布 — P1：启动器自动换解释器 / 真机冒烟脚本 / 打包 extras（2026-12-30）

- `bin/fengniao`：当前 python3 里 import 不到 python-gphoto2 时，自动找装了的解释器（`/usr/bin/python3`、
  Homebrew 等）重新 exec 一次；`analyze/video/gif/stack/doctor/--help/--version` 不换（不碰相机）。
  实测：Homebrew Python 3.15（无 gphoto2）跑 `fengniao info` 能切到 /usr/bin/python3 出结果
- `tests/live_smoke.py`：真机冒烟，detect/info/preview/shoot/analyze/zoom(+清晰度)/可选 bulb 一步一耗时；
  转盘在 Green/Bulb 时自动跳过拍摄（防长曝/全自动档误拍），`--force` 才硬拍。5D2 实测 7/7 通过（7.6s）
- `pyproject.toml`：`pip install -e ".[eos]"` 装 python-gphoto2（extras）；README 安装说明同步
- 新增 `tempfile` 产物目录逻辑（`--out` 可指定保留截图）

## 未发布 — P0 优化：统一 python-gphoto2 后端 / 网页取景改 MJPEG 流（2026-12-30）

- 新增 `fengniao/pgcam.py`（PgCamera）：与 gphoto.Camera 同接口的 python-gphoto2 后端，
  一个进程一个持久 PTP 会话。`open_camera()` 自动选后端：默认 python-gphoto2，
  没装/看不到相机时退回 gphoto2 CLI（`FENGNIAO_BACKEND=cli` 或 `FENGNIAO_GPHOTO2` 强制 CLI）
  - 5D2 真机：`shoot 1` 6.6s → 4.3s（带取景时 2.0s），`info` 0.9s；auto 闭环真机跑通（1/320 → 两档来回取优）
  - 真机坑：`get_single_config` 只认 widget 名不认 `/main/...` 路径；`capture_preview()` 不能传 ctx；
    `Camera.list_config()` 不带路径，得自己遍历配置树
  - 真机坑：eosremoterelease 必须用 **`Release`**（全松）收尾；只设 `Release Full` 会留着半按，
    之后 `set_single_config` 一直 `-110 I/O in progress`
- 网页控制台：取景从 1.4fps 轮询改成 `/api/stream` MJPEG 连续流（帧率仍受 5D2 PTP 取景限制 ≈1.5fps）；
  拍摄/录像与取景共用一把锁，拍照时流自动暂停、拍完续上（实测拍照 2.0s，流停 2.3s 后恢复）
- `fengniao doctor`：打印相机后端与 python-gphoto2 状态；不再把系统常驻的 `icdd` 误报为抢占进程
- `auto` 读不到快门档时提示「把转盘拧到 M」而不是笼统报错
- 测试 48 → 58：新增 `tests/mock_gphoto_py.py`（假 python-gphoto2 模块）与 PgCamera 用例 8 个、
  MJPEG 流用例 2 个

## 未发布 — 实时取景放大 / 对焦辅助 / 录像 / 网页控制台（2026-12-30）

- 新增 python-gphoto2 直连会话 `fengniao/eosrpc.py`：gphoto2 CLI 每条命令一个进程一个新会话，
  5D2 上「先取过一帧实时取景再设 eoszoom」要在同一会话里才生效；python-gphoto2 还能收事件、直接取文件
  （可选依赖：`python3 -m pip install --user gphoto2`）
- `fengniao zoom [0|5|10]`：实时取景放大取一帧 + 拉普拉斯方差清晰度（5D2 实测 5/10 有效，别的值不报错也不放大）
- `fengniao focus [--level 5] [--seconds 20]`：放大对焦辅助，每 0.4s 一帧打印清晰度，拧对焦环看数字升
- `fengniao movie <秒>`：录像 + 取回 MOV；5D2 的 eosmoviemode 只能手拨转盘到摄像机图标档，PTP 设 -110
- `fengniao web [--port 8000]`：本地网页控制台（纯标准库 http.server），实时取景/5x/10x/清晰度/电量/模式，
  可改快门光圈 ISO、拍一张、录像
- 测试 42 → 48（清晰度排序、Console 放大与参数白名单、拍摄/录像、HTTP 端点、zoom --help）

## 未发布 — 真机 5D2 实测修复（2026-12-30）

第一次接真机 Canon EOS 5D Mark II 跑通，修了 7 处 mock 测不出来的坑：

- 预览：佳能 EOS 要先开 `eventmode=1`（PTP 取景）；取景产物名带 `thumb_` 前缀（`thumb_preview.jpg`），
  不能按传入路径判断成败
- 拍摄：`--capture-image-and-download` 在 5D2 上稳定报 `0x2019 PTP Device Busy` →
  回退 `eosremoterelease` 半按→全按 + `--wait-event-and-download`；成功一次后记住本机走这条
- 事件错过：相机先写完卡时 `--wait-event-and-download` 抓不到事件 → 按快门前记下最大文件号，
  没等到就 `--get-file <最大号>` 取回
- 闭环测光：Av/Tv/P 档下 5D2 的 `shutterspeed` 只有 `auto` 一个选项 → 开始前自动切 Manual 档；
  没有更近的快门档时沿目标方向挪一档；两档来回（高光溢出压不下去）时取更接近目标的一张收工
- BULB：`eosremoterelease` 标签因机型而异（5D2 是 `Press Full MF` / `Release Full`），标签优先、编号兜底；
  下载改走 wait-event/get-file（5D2 不支持 `--get-last-image`）
- video/gif：真机回传是 `frame_00001.JPG`（大写），ffmpeg 的 glob 区分大小写且不认 `[]` 字符类
  → 按帧的真实扩展名拼 pattern
- 测试 37 → 42（PTP busy 回退、事件错过取卡、Av→Manual、bulb、大写 .JPG 视频）

## v0.2.0 — 2026-12-25

从「几个 shell 脚本」升级为可维护的 Python 包，功能面向实用：

新增
- `fengniao doctor`：环境 + USB + 抢占进程诊断（macOS 查 ioreg / PTPCamera / 图像捕捉）
- `fengniao info`：型号 / 序列号 / 电量 / 当前参数一览
- 跨品牌预设解析：预设写语义值（1/125、f/8、ISO 400、+1.3EV、M），运行时按相机实际 choices 匹配；
  匹配不上如实跳过
- 闭环测光升级：高光溢出时按溢出程度大步长（3 档）修正，全黑 +3 档；快门到限自动改 ISO
- 延时引擎：断点续拍（`--no-resume` 关闭）、失败重试 + 离线等待、`--duration` / `--until`、CSV 日志、
  `--adapt N` 每 N 帧重跑测光（日落渐变光）
- `fengniao bulb <秒>`：佳能 EOS BULB 长曝光（eosremoterelease 按/松）
- 后期：`video --target-seconds` 自动算帧率、`--deflicker`；`gif`；`stack trails|stars|deflicker`
- `tests/`：mock 相机（状态机 + 合成曝光反馈），37 个离线用例，GitHub Actions 双系统 × 双 Python
- `pyproject.toml`：`pip install .` 得到 `fengniao` 命令

变更
- 旧脚本 `fengniao.sh` / `fengniao_auto.py` 由 `fengniao/` 包取代（保留在 git 历史）
- 判 gphoto2 成败一律看退出码（中文报错里没有 "error" 字样）

## v0.1.0 — 2026-12-24

- 首个公开发布：5D2 联机拍摄、场景预设、闭环测光、延时 + ffmpeg 合成
- 离线验证通过；真机验证待周一
