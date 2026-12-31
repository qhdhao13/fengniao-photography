#!/bin/bash
# 把风鸟摄影智能体打成 macOS .app（Tkinter 图形界面）（免编译，双击即用）。
# 用法：scripts/make_app.sh [目标目录]   # 默认 ~/Desktop
set -euo pipefail

HERE="$(cd "$(dirname "$0")/.." && pwd)"
DEST="${1:-$HOME/Desktop}"
APP="$DEST/风鸟摄影智能体.app"
PY="${PY:-/usr/bin/python3}"

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

# 1) 菜单脚本（终端菜单兜底）+ 自带的 python 副本（脱离仓库也能跑）
install -m 755 "$HERE/scripts/fengniao_menu.sh" "$APP/Contents/Resources/menu.sh"
mkdir -p "$APP/Contents/Resources/py"
cp -R "$HERE/fengniao" "$APP/Contents/Resources/py/fengniao"
cp -R "$HERE/bin" "$APP/Contents/Resources/py/bin"
mkdir -p "$APP/Contents/Resources/py/scripts" "$APP/Contents/Resources/py/tests"
cp "$HERE/scripts/fengniao_menu.sh" "$APP/Contents/Resources/py/scripts/"
cp "$HERE/tests/live_smoke.py" "$APP/Contents/Resources/py/tests/"
find "$APP/Contents/Resources/py" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

# 2) 启动器：拉一个终端窗口跑菜单（菜单是交互式的，必须有终端）
cat > "$APP/Contents/MacOS/launcher" <<'LAUNCH'
#!/bin/bash
# 风鸟摄影智能体.app 启动器：开 Tkinter 图形界面（优先用仓库里最新代码，没有就用 app 内置副本）
DIR="$(cd "$(dirname "$0")/../Resources" && pwd)"
# macOS 26 上 Apple 自带 Tk 8.5（/usr/bin/python3）画出来是一整块白板 → 优先用装了 Tk 9 的 venv
PY=/usr/bin/python3
VENV_PY="$HOME/.hermes/venvs/fengniao-gui/bin/python"
if [ -x "$VENV_PY" ] && "$VENV_PY" -c 'import tkinter, PIL, numpy, gphoto2' >/dev/null 2>&1; then PY="$VENV_PY"; fi
LOG="$HOME/Library/Logs/fengniao-app.log"
mkdir -p "$(dirname "$LOG")"
exec >>"$LOG" 2>&1
echo "--- $(date '+%F %T') 启动 launcher ($(uname -m)) ---"
# 别让 LaunchServices 用 Rosetta 起 x86_64（arm64 的 numpy/PIL 轮子会 dlopen 失败）
if [ "$(uname -m)" != "arm64" ] && [ -z "${FENGNIAO_ARCH_REEXEC:-}" ]; then
  export FENGNIAO_ARCH_REEXEC=1
  exec /usr/bin/arch -arm64 /bin/bash "$0" "$@"
fi
# LaunchServices 起的进程读不了 ~/Library/Python（那边软链到外置卷，被 TCC 拦）→
# 把 GUI 进程内直接 import 的三个包（numpy/PIL/gphoto2）拷进 app 自带 pydeps
PYDEPS="$DIR/py/pydeps"
if [ "$PY" = "/usr/bin/python3" ] && [ -d "$PYDEPS" ]; then export PYTHONPATH="$PYDEPS${PYTHONPATH:+:$PYTHONPATH}"; fi
if [ -f "$HOME/projects/fengniao-photography/fengniao/gui.py" ]; then
  export FENGNIAO_HOME="$HOME/projects/fengniao-photography"
  exec "$PY" "$FENGNIAO_HOME/fengniao/gui.py"
fi
if [ -f "$DIR/py/fengniao/gui.py" ]; then
  export FENGNIAO_HOME="$DIR/py"
  exec "$PY" "$DIR/py/fengniao/gui.py"
fi
/usr/bin/osascript -e 'display alert "风鸟摄影智能体" message "找不到 gui.py：仓库和 app 副本都缺，重跑 scripts/make_app.sh"' >/dev/null 2>&1
exit 1
LAUNCH
chmod +x "$APP/Contents/MacOS/launcher"

# 2.5) GUI 进程内用的依赖（numpy/PIL/gphoto2）拷进 bundle
SITE="$(/usr/bin/python3 -c 'import site; print(site.getusersitepackages())' 2>/dev/null || true)"
PYDEPS="$APP/Contents/Resources/py/pydeps"
if [ -n "$SITE" ] && [ -d "$SITE" ]; then
  mkdir -p "$PYDEPS"
  for pat in numpy numpy-1.26.4.dist-info gphoto2 gphoto2-*.dist-info PIL; do
    for f in "$SITE"/$pat; do
      [ -e "$f" ] && cp -R "$f" "$PYDEPS/" 2>/dev/null || true
    done
  done
fi

# 3) Info.plist（LSUIElement：启动器自己不进 Dock，只留终端窗口）
cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>风鸟摄影智能体</string>
  <key>CFBundleDisplayName</key><string>风鸟摄影智能体</string>
  <key>CFBundleIdentifier</key><string>local.fengniao.photography</string>
  <key>CFBundleVersion</key><string>0.2.0</string>
  <key>CFBundleShortVersionString</key><string>0.2.0</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleExecutable</key><string>launcher</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>LSArchitecturePriority</key><array><string>arm64</string></array>
  <key>LSUIElement</key><false/>
  <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
PLIST

# 4) 图标：PIL 画 1024 主图 → sips 缩放 → iconutil 打 icns
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
"$PY" - "$TMP/master.png" <<'PYICON'
import sys
from PIL import Image, ImageDraw
S = 1024
im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(im)
d.rounded_rectangle([100, 100, S - 100, S - 100], radius=185, fill=(15, 23, 42, 255))
# 相机身
d.rounded_rectangle([190, 380, 834, 780], radius=64, fill=(244, 246, 250, 255))
d.polygon([(430, 380), (472, 300), (552, 300), (594, 380)], fill=(244, 246, 250, 255))
# 快门键（橙）
d.rounded_rectangle([640, 318, 724, 378], radius=20, fill=(251, 146, 60, 255))
# 镜头
cx, cy = 512, 582
d.ellipse([cx - 196, cy - 196, cx + 196, cy + 196], fill=(30, 41, 59, 255))
d.ellipse([cx - 156, cy - 156, cx + 156, cy + 156], fill=(13, 148, 136, 255))
d.ellipse([cx - 108, cy - 108, cx + 108, cy + 108], fill=(15, 23, 42, 255))
d.ellipse([cx - 60, cy - 60, cx + 60, cy + 60], fill=(45, 212, 191, 255))
d.ellipse([cx - 124, cy - 136, cx - 74, cy - 86], fill=(255, 255, 255, 150))
# 左上小红灯/风鸟意象（橙色小弧）
d.arc([236, 420, 396, 540], 200, 340, fill=(251, 146, 60, 255), width=26)
im.save(sys.argv[1])
PYICON

ICONSET="$TMP/AppIcon.iconset"
mkdir -p "$ICONSET"
for sz in 16 32 128 256 512; do
  sips -z $sz $sz "$TMP/master.png" --out "$ICONSET/icon_${sz}x${sz}.png" >/dev/null
  dbl=$((sz * 2))
  sips -z $dbl $dbl "$TMP/master.png" --out "$ICONSET/icon_${sz}x${sz}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/AppIcon.icns"

# 5) 刷新 Finder 图标/LaunchServices 缓存（不一定成功，忽略）
touch "$APP"
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$APP" >/dev/null 2>&1 || true

echo "已生成: $APP"
