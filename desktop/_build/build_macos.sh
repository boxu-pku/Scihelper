#!/usr/bin/env bash
# build_macos.sh — 科研通桌面版 macOS 一键构建（.app + DMG）
# 必须在 macOS 上运行（PyInstaller 不支持交叉编译）。
#
# 用法：
#   bash _build/build_macos.sh                 # 构建 .app + DMG（ad-hoc 签名）
#   SIGN_IDENTITY="Developer ID Application: ..." bash _build/build_macos.sh
#   SKIP_SIGN=1 bash _build/build_macos.sh     # 跳过签名（CI artifact 用）
set -euo pipefail

cd "$(dirname "$0")/.."
DESKTOP="$(pwd)"
DIST="$DESKTOP/dist"
APP="$DIST/科研通.app"
DMG="$DIST/科研通_macOS.dmg"
PYTHON="${PYTHON:-$DESKTOP/.venv-build/bin/python}"

echo "[1/6] 准备 Python 3.12 构建环境"
if [ ! -x "$PYTHON" ]; then
  uv venv --python 3.12 "$DESKTOP/.venv-build"
fi
uv pip install --python "$PYTHON" -r "$DESKTOP/requirements.txt"

echo "[2/6] 隔离配置测试"
PYTHONPATH="$DESKTOP" "$PYTHON" "$DESKTOP/_build/test_install_config.py"

echo "[3/6] 构建前端（如源码较新）"
INDEX="$DESKTOP/frontend_dist/index.html"
NEWEST=$(find "$DESKTOP/frontend/src" "$DESKTOP/../static/csl" "$DESKTOP/../static/vendor/citeproc.js" \
  -type f -newer "$INDEX" 2>/dev/null | head -1 || true)
if [ -n "$NEWEST" ] || [ ! -f "$INDEX" ]; then
  (cd "$DESKTOP/frontend" && { [ -d node_modules ] || npm ci; } && npm run build)
else
  echo "  前端产物已是最新"
fi

echo "[4/6] PyInstaller 打包 .app"
mkdir -p "$DIST"
cd "$DESKTOP"
"$PYTHON" -m PyInstaller --noconfirm --clean \
  --distpath "$DIST" \
  --workpath "$DESKTOP/_build/work-macos" \
  "$DESKTOP/_build/litlib-macos.spec"

echo "[5/6] 签名（ad-hoc 或 Developer ID）"
if [ "${SKIP_SIGN:-0}" != "1" ]; then
  if [ -n "${SIGN_IDENTITY:-}" ]; then
    codesign --force --deep --options runtime --sign "$SIGN_IDENTITY" "$APP"
    echo "  已用 Developer ID 签名: $SIGN_IDENTITY"
  else
    codesign --force --deep --sign - "$APP"
    echo "  已做 ad-hoc 签名（本地可用；分发需 notarization）"
  fi
else
  echo "  跳过签名"
fi

echo "[6/6] 生成 DMG"
rm -f "$DMG"
if command -v create-dmg >/dev/null 2>&1 && \
   create-dmg --volname "科研通" --window-size 500 320 \
     --icon-size 80 --app-drop-link 380 150 "$DMG" "$APP"; then
  echo "  使用 create-dmg"
else
  echo "  回退到 hdiutil"
  rm -f "$DMG"
  hdiutil create -volname "科研通" -srcfolder "$APP" -ov -format UDZO "$DMG"
fi

echo "完成："
echo "  APP: $APP"
echo "  DMG: $DMG"
shasum -a 256 "$DMG" > "$DMG.sha256.txt"
cat "$DMG.sha256.txt"
