#!/bin/bash
# --- usage check ---
if [ -z "$1" ] || [ -z "$2" ]; then
  echo "Usage: $0 input.mov output.gif"
  exit 1
fi

# --- args: input and output paths ---
SRC="$1"            # arg 1: source video
OUT="$2"            # arg 2: output gif path

# --- trim settings ---
START=0             # start point in seconds
TRIM_END=0          # seconds to cut off the END, regardless of the clip's total length

# --- get total duration, then compute the actual end timestamp ---
TOTAL_DURATION=$(ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 "$SRC")
CLIP_END=$(awk "BEGIN {print $TOTAL_DURATION - $TRIM_END}")

# --- gif quality settings ---
FPS=10              # frames per second (lower = smaller file)
WIDTH=720           # output width in px — keep this reasonable (480-720).
                    # Full native res ("iw") on long clips is what caused the OOM kill above.

# --- filter chain ---
FILTERS="fps=${FPS},scale=${WIDTH}:-1:flags=lanczos,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse"

# --- run ---
ffmpeg -ss "$START" -to "$CLIP_END" -i "$SRC" -vf "$FILTERS" -loop 0 "$OUT"
