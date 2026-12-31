#!/bin/bash
# 风鸟摄影 · 全功能菜单（除录像）。由 scripts/make_app.sh 打包进 风鸟摄影智能体.app。
cd "$HOME" || exit 1
PY=/usr/bin/python3
PROJ="$HOME/projects/fengniao-photography"
FN=("$PY" "$PROJ/bin/fengniao")
SMOKE=("$PY" "$PROJ/tests/live_smoke.py")
OUTBASE="$HOME/Pictures/风鸟摄影"
STAMP=$(date +%Y%m%d_%H%M%S)

pause() { echo; read -r -p "按回车返回菜单…" _; }
ask() { # ask 变量名 "提示" 默认值
  local __ans
  read -r -p "$2${3:+ [$3]}: " __ans
  printf -v "$1" '%s' "${__ans:-$3}"
}

while true; do
  clear 2>/dev/null
  cat <<'EOF'
════════ 风鸟摄影 · 功能菜单 ════════
  1  网页控制台      浏览器里实时取景 / 5x·10x 放大 / 清晰度 / 拍 / 改参数
  2  实时取景预览
  3  放大取景一张    (5x / 10x)
  4  放大对焦辅助    (清晰度数字，拧对焦环看数字涨)
  5  拍一张 / 连拍
  6  自动测光拍一张  (闭环 3-5 轮)
  7  延时摄影
  8  BULB 长曝光
  9  看当前参数
 10  改参数          (快门 / 光圈 / ISO / 曝光补偿 / 模式 / 白平衡)
 11  场景预设        (月亮 / 星空 / 雪 / 飞鸟 / 人像 / 车流)
 12  出片            帧目录 → 视频 / GIF
 13  堆栈            星轨 / 星空降噪 / 去闪烁
 14  曝光分析        (单张亮度 / 溢出)
 15  环境与相机诊断  (doctor)
 16  真机冒烟检查    (带耗时，转盘 Green/Bulb 自动跳过拍摄)
 17  构图评分        (主体位置/占比、地平线歪几度、曝光——只给建议)
  0  退出
════════════════════════════════════
EOF
  read -r -p "选功能 [0-17]: " n
  case "$n" in
    0) exit 0 ;;
    1)
      ask LAN "让 iPad/手机当监视器（同一 Wi-Fi，打印地址+二维码）？(y/n) " n
      LANARG=""
      [[ "$LAN" == "y" || "$LAN" == "Y" ]] && LANARG="--lan"
      echo "启动控制台 http://127.0.0.1:8001 （关掉本窗口即停止）"
      (sleep 2; open "http://127.0.0.1:8001") &
      if [[ -n "$LANARG" ]]; then
        "${FN[@]}" web --port 8001 --lan --no-movie --out "$OUTBASE/web"
      else
        "${FN[@]}" web --port 8001 --no-movie --out "$OUTBASE/web"
      fi
      pause ;;
    2)
      "${FN[@]}" preview "$OUTBASE/preview_$STAMP.jpg"
      pause ;;
    3)
      ask Z "放大倍数 5 或 10" 5
      "${FN[@]}" zoom "$Z" --out "$OUTBASE/zoom_${Z}x_$STAMP.jpg"
      pause ;;
    4)
      ask Z "放大倍数 5 或 10" 5
      ask T "持续秒数" 20
      "${FN[@]}" focus --level "$Z" --seconds "$T"
      pause ;;
    5)
      ask N "拍几张" 1
      ask I "两张间隔秒" 1
      "${FN[@]}" shoot "$N" --interval "$I" --out "$OUTBASE/shoot"
      pause ;;
    6)
      ask TG "目标中位亮度" 0.45
      ask IT "最多几轮" 5
      ask Q "画质优先？(y=光圈拨最锐档+ISO≤上限 / n=普通) " y
      if [[ "$Q" == "y" || "$Q" == "Y" ]]; then
        ask MI "ISO 上限" 800
        "${FN[@]}" auto --quality --max-iso "$MI" --target "$TG" --iters "$IT" --out "$OUTBASE/auto"
      else
        "${FN[@]}" auto --target "$TG" --iters "$IT" --out "$OUTBASE/auto"
      fi
      pause ;;
    7)
      ask IV "间隔秒" 10
      ask N "张数（留空 = 一直拍，Ctrl-C 停）" ""
      ask NM "目录名" "timelapse_$STAMP"
      if [[ -z "$N" ]]; then
        "${FN[@]}" timelapse "$IV" --out "$OUTBASE/$NM"
      else
        "${FN[@]}" timelapse "$IV" "$N" --out "$OUTBASE/$NM"
      fi
      pause ;;
    8)
      ask S "BULB 曝光秒数" ""
      if [[ -n "$S" ]]; then "${FN[@]}" bulb "$S" --out "$OUTBASE/bulb"; else echo "取消"; fi
      pause ;;
    9)
      "${FN[@]}" info
      pause ;;
    10)
      "${FN[@]}" list | head -40
      echo
      ask K "参数名（如 aperture / shutterspeed / iso / whitebalance）" ""
      if [[ -n "$K" ]]; then
        ask V "新值（留空 = 只看有哪些选项）" ""
        if [[ -z "$V" ]]; then "${FN[@]}" get "$K" --choices; else "${FN[@]}" set "$K" "$V"; fi
      fi
      pause ;;
    11)
      "${FN[@]}" preset --list
      ask SC "要应用的场景名（留空 = 不应用）" ""
      if [[ -n "$SC" ]]; then "${FN[@]}" preset "$SC"; fi
      pause ;;
    12)
      ask D "帧目录（绝对路径）" ""
      ask MK "出什么 视频=video / 动图=gif" "video"
      if [[ -n "$D" ]]; then
        if [[ "$MK" == "gif" ]]; then
          ask F "fps" 12
          "${FN[@]}" gif "$D" --fps "$F"
        else
          ask F "fps" 25
          "${FN[@]}" video "$D" --fps "$F"
        fi
      fi
      pause ;;
    13)
      ask D "照片目录（绝对路径）" ""
      ask M "类型 trails=星轨 / stars=星空降噪 / deflicker=去闪烁" "trails"
      if [[ -n "$D" ]]; then "${FN[@]}" stack "$M" "$D"; fi
      pause ;;
    14)
      ask P "图片路径" ""
      if [[ -n "$P" ]]; then "${FN[@]}" analyze "$P"; fi
      pause ;;
    15)
      "${FN[@]}" doctor
      pause ;;
    16)
      "${SMOKE[@]}" --out "$OUTBASE/smoke_$STAMP"
      pause ;;
    17)
      ask F "图片路径（留空 = 看实时取景当前这一帧）" ""
      if [[ -n "$F" ]]; then "${FN[@]}" compose "$F"; else "${FN[@]}" compose; fi
      pause ;;
    *)
      echo "没有这个选项：$n"
      pause ;;
  esac
done
