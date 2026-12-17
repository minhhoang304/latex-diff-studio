#!/bin/sh
# Build a lightweight, self-contained native macOS application bundle (LaTeXCompare.app).
# Bundles server.py, latex_diff_engine.py, static/, and examples/ inside Contents/Resources/app/
# so macOS Downloads-folder TCC privacy restrictions never block Python from reading the app.

set -e

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
APP_PATH="$PROJECT_DIR/LaTeXCompare.app"
PORT=8765

rm -rf "$APP_PATH"
mkdir -p "$APP_PATH/Contents/MacOS" "$APP_PATH/Contents/Resources/app"

# 1. Bundle runtime files inside Contents/Resources/app/
cp "$PROJECT_DIR/server.py" "$APP_PATH/Contents/Resources/app/"
cp "$PROJECT_DIR/latex_diff_engine.py" "$APP_PATH/Contents/Resources/app/"
cp -R "$PROJECT_DIR/static" "$APP_PATH/Contents/Resources/app/"
cp -R "$PROJECT_DIR/examples" "$APP_PATH/Contents/Resources/app/"

# 2. Write self-contained executable launcher (runs silently with no Terminal window)
cat <<EOF > "$APP_PATH/Contents/MacOS/launch"
#!/bin/sh
PREFERRED_PORT=$PORT
PORT_FILE="/tmp/latex_compare.port"
SCRIPT_DIR="\$(cd "\$(dirname "\$0")" && pwd)"
APP_DIR="\$(cd "\$SCRIPT_DIR/../Resources/app" && pwd)"

if [ ! -f "\$APP_DIR/server.py" ]; then
  /usr/bin/osascript -e "display alert \"LaTeX CompaReTool Error\" message \"Bundled server.py is missing inside LaTeXCompare.app. Re-run build_mac_app.sh.\" as critical" >/dev/null 2>&1 || true
  exit 1
fi

# Reuse an already-running instance if it is actively listening
ACTIVE_PORT=""
if [ -f "\$PORT_FILE" ]; then
  SAVED_PORT="\$(cat "\$PORT_FILE" 2>/dev/null | tr -dc '0-9')"
  if [ -n "\$SAVED_PORT" ] && /usr/sbin/lsof -iTCP:\$SAVED_PORT -sTCP:LISTEN -t >/dev/null 2>&1; then
    ACTIVE_PORT="\$SAVED_PORT"
  fi
fi
if [ -z "\$ACTIVE_PORT" ] && /usr/sbin/lsof -iTCP:\$PREFERRED_PORT -sTCP:LISTEN -t >/dev/null 2>&1; then
  ACTIVE_PORT="\$PREFERRED_PORT"
fi

if [ -z "\$ACTIVE_PORT" ]; then
  rm -f "\$PORT_FILE"
  cd "\$APP_DIR" || exit 1
  nohup /usr/bin/python3 "\$APP_DIR/server.py" --port \$PREFERRED_PORT --port-file "\$PORT_FILE" --no-open >/tmp/latex_compare.log 2>&1 </dev/null &
  for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
    if [ -f "\$PORT_FILE" ]; then
      CAND_PORT="\$(cat "\$PORT_FILE" 2>/dev/null | tr -dc '0-9')"
      if [ -n "\$CAND_PORT" ] && /usr/sbin/lsof -iTCP:\$CAND_PORT -sTCP:LISTEN -t >/dev/null 2>&1; then
        ACTIVE_PORT="\$CAND_PORT"
        break
      fi
    fi
    sleep 0.15
  done
  if [ -z "\$ACTIVE_PORT" ]; then
    ERR_MSG="\$(tail -n 5 /tmp/latex_compare.log 2>/dev/null || echo 'Unknown startup error')"
    /usr/bin/osascript -e "display alert \"LaTeX CompaReTool Failed to Start\" message \"\$ERR_MSG\" as critical" >/dev/null 2>&1 || true
    exit 1
  fi
fi

/usr/bin/open "http://127.0.0.1:\$ACTIVE_PORT"
EOF
chmod +x "$APP_PATH/Contents/MacOS/launch"

# 3. Write standard macOS bundle Info.plist
cat <<'EOF' > "$APP_PATH/Contents/Info.plist"
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key>
  <string>LaTeXCompare</string>
  <key>CFBundleDisplayName</key>
  <string>LaTeX CompaReTool</string>
  <key>CFBundleIdentifier</key>
  <string>com.local.latexcomparetool</string>
  <key>CFBundleVersion</key>
  <string>1.0</string>
  <key>CFBundleShortVersionString</key>
  <string>1.0</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleExecutable</key>
  <string>launch</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>LSUIElement</key>
  <true/>
  <key>NSHighResolutionCapable</key>
  <true/>
</dict>
</plist>
EOF

# 4. Generate a clean blue/white split-diff AppIcon.icns (stdlib Python, zero deps)
/usr/bin/python3 - "$APP_PATH/Contents/Resources/AppIcon.icns" <<'PYEOF'
import struct
import sys
import zlib
from pathlib import Path

def make_png(size: int) -> bytes:
    w = h = size
    rows = []
    margin = int(size * 0.08)
    radius = int(size * 0.20)
    cx_min, cx_max = margin + radius, w - margin - radius
    cy_min, cy_max = margin + radius, h - margin - radius

    def in_rounded_rect(x: int, y: int) -> bool:
        if x < margin or x >= w - margin or y < margin or y >= h - margin:
            return False
        dx = 0
        if x < cx_min:
            dx = cx_min - x
        elif x > cx_max:
            dx = x - cx_max
        dy = 0
        if y < cy_min:
            dy = cy_min - y
        elif y > cy_max:
            dy = y - cy_max
        return dx * dx + dy * dy <= radius * radius

    mid = w // 2
    pad_x = int(size * 0.20)
    bar_h = max(4, int(size * 0.048))
    left_bars = [
        (int(size * 0.30), (255, 195, 195, 255), 0.72),
        (int(size * 0.43), (255, 255, 255, 230), 0.85),
        (int(size * 0.56), (255, 165, 165, 255), 0.65),
        (int(size * 0.69), (255, 255, 255, 210), 0.80),
    ]
    right_bars = [
        (int(size * 0.30), (175, 245, 195, 255), 0.78),
        (int(size * 0.43), (255, 255, 255, 230), 0.85),
        (int(size * 0.56), (150, 238, 178, 255), 0.72),
        (int(size * 0.69), (255, 255, 255, 210), 0.80),
    ]

    for y in range(h):
        row = bytearray([0])
        t = y / float(h)
        bg_r = int(59 * (1 - t) + 39 * t)
        bg_g = int(91 * (1 - t) + 65 * t)
        bg_b = int(219 * (1 - t) + 185 * t)
        for x in range(w):
            if not in_rounded_rect(x, y):
                row.extend((0, 0, 0, 0))
                continue
            px = (bg_r, bg_g, bg_b, 255)
            if abs(x - mid) <= max(1, size // 128) and int(size * 0.20) <= y <= int(size * 0.80):
                px = (255, 255, 255, 140)
            for by, col, frac in left_bars:
                x0 = pad_x
                x1 = int(pad_x + (mid - pad_x - size * 0.05) * frac)
                if by <= y < by + bar_h and x0 <= x <= x1:
                    px = col
            for by, col, frac in right_bars:
                x0 = mid + int(size * 0.05)
                x1 = int(x0 + (w - pad_x - x0) * frac)
                if by <= y < by + bar_h and x0 <= x <= x1:
                    px = col
            row.extend(px)
        rows.append(bytes(row))

    raw = b"".join(rows)

    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )

png_256 = make_png(256)
png_512 = make_png(512)
ic08 = b"ic08" + struct.pack(">I", 8 + len(png_256)) + png_256
ic09 = b"ic09" + struct.pack(">I", 8 + len(png_512)) + png_512
payload = ic08 + ic09
icns = b"icns" + struct.pack(">I", 8 + len(payload)) + payload
Path(sys.argv[1]).write_bytes(icns)
PYEOF

echo "Built self-contained $APP_PATH successfully."
du -sh "$APP_PATH"
