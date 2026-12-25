#!/bin/bash
# Canon EOS 5D Mark II 联机拍摄（gphoto2 / PTP over USB）
# 用法:
#   风鸟摄影 fengniao — 让老单反接入 AI 智能体（Canon 5D2 起）
#   fengniao.sh detect                       检测相机是否在线
#   fengniao.sh shoot [张数]                  拍摄并下载到 ~/Pictures/风鸟摄影/YYYY-MM-DD/
#   fengniao.sh preset bird|moon|stars|snow|portrait   场景参数预设
#   fengniao.sh preview [文件]                实时取景预览小图
#   fengniao.sh props | get <k> | set <k> <v> | raw
#   fengniao.sh liveview on|off               实时取景开关
#   fengniao.sh timelapse <间隔秒> <张数> [目录] [--card]   延时拍摄
#   fengniao.sh video <目录> [帧率=25] [out.mp4]           合成mp4

set -u
GP=${GP:-/opt/homebrew/bin/gphoto2}
OUTROOT="$HOME/Pictures/风鸟摄影"

die() { echo "ERR: $*"; exit 1; }

detect() {
  local d
  d=$("$GP" --auto-detect 2>&1 | grep -iE "model|Canon|usb:" | grep -v "^模型" | grep -v "^----")
  if "$GP" --auto-detect 2>/dev/null | grep -qi "Canon"; then
    echo "在线: $d"
    return 0
  else
    echo "未检测到 Canon 相机。检查: 1) USB 数据线接机身 and 电脑  2) 相机开机  3) 机身菜单扳手页 Communication Settings = PTP  (不是 EOS Utility)  4) 退出系统自带的“图像捕捉/照片”应用"
    return 1
  fi
}

cmd_shoot() {
  local n="${1:-1}"
  local dir="$OUTROOT/$(date +%Y-%m-%d)"
  mkdir -p "$dir"
  for ((i=1;i<=n;i++)); do
    local name="IMG_$(date +%Y%m%d_%H%M%S)_$i"
    echo "-> 拍摄第 $i/$n 张..."
    local r
    r=$("$GP" --capture-image-and-download --filename "$dir/${name}.%C" 2>&1)
    echo "$r"
    if echo "$r" | grep -qiE "Saving file as|success"; then
      ls -t "$dir"/"$name".* 2>/dev/null | head -2
    fi
  done
}

cmd_preview() {
  local f="${1:-$OUTROOT/preview_$(date +%H%M%S).jpg}"
  mkdir -p "$(dirname "$f")"
  "$GP" --capture-preview --filename "$f" 2>&1
  ls -lh "$f" 2>/dev/null || true
}

cmd_props() {
  echo "== /main/status 下的参数（用 get/set） =="
  "$GP" --list-config 2>/dev/null | grep -E "shutterspeed|aperture|iso|zoom|imageformat|whitebalance|focus|exposurecompensation" | sed 's#^/main/##'
}

cmd_get() {
  local k="${1:-}"
  [ -z "$k" ] && die "用法: canon5d.sh get <参数名>"
  "$GP" --get-config "$k" 2>&1 | grep -E "^Label|^Type|^Current|^Choice" | head -40
}

cmd_set() {
  local k="${1:-}" v="${2:-}"
  [ -z "$k" ] || [ -z "$v" ] && die "用法: canon5d.sh set <参数名> <值>"
  "$GP" --set-config "$k=$v" 2>&1
}

cmd_liveview() {
  case "${1:-}" in
    on)  "$GP" --set-config /main/actions/eosremoterelease="Press Half Button","Release Full" --set-config /main/actions/viewfinder=0 2>&1 ;;
    off) "$GP" --set-config /main/actions/viewfinder=0 2>&1 ;;
    *) die "用法: canon5d.sh liveview on|off" ;;
  esac
}

cmd_raw() {
  "$GP" --list-config 2>/dev/null
}

pick() { # pick <参数> <候选1> <候选2>...  按顺序试，返回第一个相机接受的
  local k="$1"; shift
  local c out rc
  for c in "$@"; do
    out=$("$GP" --set-config "$k=$c" 2>&1); rc=$?
    if [ $rc -eq 0 ]; then
      echo "  $k = $c"
      return 0
    fi
  done
  echo "  !! $k 设不上（候选: $*）最后一条: $(echo "$out" | grep -v '^$' | head -1)"
  return 1
}

cmd_preset() {
  local p="${1:-}"
  if ! detect >/dev/null 2>&1; then echo "相机不在线/未检测到，先跑 detect 排查"; return 1; fi
  case "$p" in
    bird)   # 海鸥 / 飞鸟（晴天基准，AI Servo 需在机身 EF 菜单设）
      pick /main/capturesettings/autoexposuremode Manual 3 M
      pick /main/capturesettings/shutterspeed "1/1000"
      pick /main/capturesettings/aperture 5.6
      pick /main/capturesettings/iso 400
      echo "提示: 机身上把对焦模式设 AI SERVO、驱动模式设连拍高速；联机触发有 1-2s 延迟，飞版建议预判位置手动连拍。" ;;
    moon)   # 月亮（Looney 11：f/8~f/11, 1/125, ISO100~200）
      pick /main/capturesettings/autoexposuremode Manual 3 M
      pick /main/capturesettings/shutterspeed "1/125"
      pick /main/capturesettings/aperture 8
      pick /main/capturesettings/iso 200
      echo "提示: 机身上改点测光对准月面；别用评估测光——大片夜空会把月亮曝爆。" ;;
    stars)  # 星空（初值，靠 auto 闭环微调）
      pick /main/capturesettings/autoexposuremode Manual 3 M
      pick /main/capturesettings/shutterspeed "20"
      pick /main/capturesettings/aperture 2.8
      pick /main/capturesettings/iso 3200
      pick /main/capturesettings/whitebalance "Color Temperature" 9
      echo "提示: 镜头手动对焦 ∞ 再回收一点；机身关『长曝光降噪』否则每张黑场等 20s；5D2 ISO 别超 3200。"
      echo "     曝光时间: 500/焦距（24mm→20s，50mm→10s），再长星星拖线。" ;;
    snow)   # 下雪（曝雪加补偿，负片式提亮）
      pick /main/capturesettings/autoexposuremode AV 2
      pick /main/capturesettings/aperture 8
      pick /main/capturesettings/iso 400
      pick /main/capturesettings/exposurecompensation "+1 1/3" "+1.3" "1.3"
      pick /main/capturesettings/whitebalance "Color Temperature" 9
      pick /main/capturesettings/colortemperature 6500
      echo "提示: 雪天相机自动测光会欠曝 1~1.3 档、偏蓝；补偿后用 auto 闭环复核亮度。" ;;
    portrait) # 人像
      pick /main/capturesettings/autoexposuremode AV 2
      pick /main/capturesettings/aperture 2.8
      pick /main/capturesettings/iso 400
      pick /main/capturesettings/whitebalance Auto 0
      echo "提示: 远程只能粗对焦——先在机身上 AF 合焦再切 MF；否则预览对焦不准。" ;;
    *) echo "可用预设: bird(海鸥/飞鸟) moon(月亮) stars(星空) snow(下雪) portrait(人像)"; return 1 ;;
  esac
}

cmd_timelapse() {
  local interval="${1:-}" frames="${2:-}" dir="" card=""
  [ -z "$interval" ] || [ -z "$frames" ] && die "用法: fengniao.sh timelapse <间隔秒> <张数> [输出目录] [--card]"
  shift 2 2>/dev/null || true
  for a in "$@"; do
    case "$a" in
      --card|--toncard) card="--card" ;;
      *) [ -z "$dir" ] && dir="$a" ;;
    esac
  done
  dir="${dir:-$OUTROOT/timelapse/$(date +%Y%m%d_%H%M%S)}"
  mkdir -p "$dir"
  local ok=0 fail=0 t_start; t_start=$(date +%s)
  local log="$dir/timelapse.log"
  echo "开始: 间隔 ${interval}s 张数 ${frames} -> $dir ${card:+（只拍不下载）}"
  for ((i=1;i<=frames;i++)); do
    local t0 name r rc el sleep_s
    t0=$(date +%s)
    name=$(printf "frame_%05d" "$i")
    if [ "$card" = "--card" ]; then
      r=$("$GP" --capture-image 2>&1); rc=$?
    else
      r=$("$GP" --capture-image-and-download --filename "$dir/${name}.%C" --force-overwrite 2>&1); rc=$?
    fi
    if [ $rc -eq 0 ]; then ok=$((ok+1)); else fail=$((fail+1)); echo "✗ 第 $i 张失败: $(echo "$r" | tail -1)"; fi
    el=$(( $(date +%s) - t0 ))
    echo "$(date +%H:%M:%S) #$i ${el}s ok=$rc $(echo "$r" | tr '\n' ' ')" >> "$log"
    sleep_s=$(( interval - el ))
    if [ $sleep_s -lt 0 ]; then
      echo "⚠ 第 $i 张耗时 ${el}s > 间隔 ${interval}s（联机下载拖慢，实际间隔被拉长）"; sleep_s=0
    fi
    [ $i -lt $frames ] && sleep "$sleep_s"
  done
  local total=$(( $(date +%s) - t_start ))
  local cnt=$((ok+fail)); [ $cnt -eq 0 ] && cnt=1
  echo "完成: 成功 $ok 失败 $fail 总耗时 ${total}s 平均 $(( total / cnt ))s/张"
  echo "成片目录: $dir"
  echo "合成视频: $0 video $dir 25"
}

cmd_video() {
  local dir="${1:-}" fps="${2:-25}" out="${3:-}"
  [ -z "$dir" ] && die "用法: canon5d.sh video <成片目录> [帧率=25] [输出.mp4]"
  local n; n=$(ls "$dir"/frame_*.jpg "$dir"/frame_*.JPG 2>/dev/null | wc -l | tr -d ' ')
  [ "$n" -lt 2 ] && die "目录里没有 frame_*.jpg/.JPG（RAW 不自动转换，先设 JPEG 再拍，或用外面工具转）"
  [ -z "$out" ] && out="$dir/$(basename "$dir")_${fps}fps.mp4"
  local vf="scale=-2:'trunc(min(1080,ih)/2)*2'"
  /opt/homebrew/bin/ffmpeg -y -framerate "$fps" -pattern_type glob -i "$dir/frame_*.jpg" \
    -vf "$vf" -c:v libx264 -pix_fmt yuv420p -crf 18 -movflags +faststart "$out" 2>&1 | tail -2
  echo "帧数 $n / ${fps}fps ≈ $(( n / fps )) 秒  ->  $out"
  ls -lh "$out" 2>/dev/null
}

case "${1:-}" in
  detect)   detect ;;
  shoot)    shift; cmd_shoot "${1:-1}" ;;
  preview)  shift; cmd_preview "${1:-}" ;;
  props)    cmd_props ;;
  get)      shift; cmd_get "${1:-}" ;;
  set)      shift; cmd_set "${1:-}" "${2:-}" ;;
  liveview) shift; cmd_liveview "${1:-}" ;;
  raw)      cmd_raw ;;
  preset)   shift; cmd_preset "${1:-}" ;;
  timelapse) shift; cmd_timelapse "${1:-}" "${2:-}" "${3:-}" "${4:-}" ;;
  video)    shift; cmd_video "${1:-}" "${2:-}" "${3:-}" ;;
  *) sed -n '2,12p' "$0" ;;
esac
