# Changelog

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
