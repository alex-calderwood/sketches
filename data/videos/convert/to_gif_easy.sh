# --- source & trim ---
START=2.3            # start point in seconds
DURATION=15.5         # how many seconds to grab
SRC="/Users/alex/Desktop/already_poem.mov"

# --- gif quality settings ---
FPS=15              # frames per second (lower = smaller file)
WIDTH=480           # output width in px, height auto-scales

# --- filter chain: resize, then build a custom color palette for quality ---
FILTERS="fps=${FPS},scale=${WIDTH}:-1:flags=lanczos,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse"

# --- output location ---
OUT="$HOME/Downloads/already_a_poem.gif"

# --- run ---
ffmpeg -ss "$START" -t "$DURATION" -i "$SRC" -vf "$FILTERS" -loop 0 "$OUT"
