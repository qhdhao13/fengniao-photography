#!/bin/bash
# 把风鸟摄影全功能菜单打成 macOS .app（免编译，双击即用）。
# 用法：scripts/make_app.sh [目标目录]   # 默认 ~/Desktop
set -euo pipefail

HERE="$(cd "$(dirname "$0")/.." && pwd)"
DEST="${1:-$HOME/Desktop}"
APP="$DEST/风鸟摄影.app"
PY="${PY:-/usr/bin/python3}"

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

# 1) 菜单脚本装进 bundle（脱离桌面的 .command 也能用）
install -m 755 "$HERE/scripts/fengniao_menu.sh" "$APP/Contents/Resources/menu.sh"

# 2) 启动器：拉一个终端窗口跑菜单（菜单是交互式的，必须有终端）
cat > "$APP/Contents/MacOS/launcher" <<'LAUNCH'
#!/bin/bash
# 风鸟摄影.app 启动器：在终端窗口里跑 menus.sh 全功能菜单
DIR="$(cd "$(dirname "$0")/../Resources" && pwd)"
MENU="$DIR/menu.sh"
if [ "${1:-}" = "--print-menu" ]; then echo "$MENU"; exit 0; fi
if [ ! -x "$MENU" ]; then
  /usr/bin/osascript -e 'display alert "风鸟摄影" message "app 里缺 menu.sh，重跑 scripts/make_app.sh"' >/dev/null 2>&1
  exit 1
fi
exec /usr/bin/osascript - "$MENU" <<'OSA'
on run argv
    set p to item 1 of argv
    tell application "Terminal"
        activate
        do script quoted form of p
    end tell
end run
OSA
LAUNCH
chmod +x "$APP/Contents/MacOS/launcher"

# 3) Info.plist（LSUIElement：启动器自己不进 Dock，只留终端窗口）
cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>风鸟摄影</string>
  <key>CFBundleDisplayName</key><string>风鸟摄影</string>
  <key>CFBundleIdentifier</key><string>local.fengniao.photography</string>
  <key>CFBundleVersion</key><string>0.2.0</string>
  <key>CFBundleShortVersionString</key><string>0.2.0</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleExecutable</key><string>launcher</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>LSUIElement</key><true/>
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
