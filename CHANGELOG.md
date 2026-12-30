# Changelog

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
