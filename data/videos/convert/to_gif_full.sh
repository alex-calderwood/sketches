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
START=1             # start point in seconds
CLIP_END=45 #absolute end point in seconds (not a duration)


# --- gif quality settings ---
FPS=10              # frames per second (lower = smaller file)
WIDTH=550           # output width in px; set to "iw" to keep the source's native scale untouched

# --- filter chain: resize (or keep native size), then build a custom palette for quality ---
FILTERS="fps=${FPS},scale=${WIDTH}:-1:flags=lanczos,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse"

# --- run ---
ffmpeg -ss "$START" -to "$CLIP_END" -i "$SRC" -vf "$FILTERS" -loop 0 "$OUT"
