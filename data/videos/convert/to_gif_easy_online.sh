# --- source & trim ---
START=25             # start point in seconds
DURATION=30         # how many seconds to grab
SRC="https://repository.library.brown.edu/storage/bdr:766943/MP4/"

# --- gif quality settings ---
FPS=15              # frames per second (lower = smaller file)
WIDTH=480           # output width in px, height auto-scales

# --- filter chain: resize, then build a custom color palette for quality ---
FILTERS="fps=${FPS},scale=${WIDTH}:-1:flags=lanczos,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse"

# --- output location ---
OUT="$HOME/Downloads/windsound.gif"

# --- run ---
ffmpeg -ss "$START" -t "$DURATION" -i "$SRC" -vf "$FILTERS" -loop 0 "$OUT"
