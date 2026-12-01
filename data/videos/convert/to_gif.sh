ffmpeg -ss 0 -t 20 -i "https://repository.library.brown.edu/storage/bdr:766943/MP4/" \
  -vf "fps=15,scale=480:-1:flags=lanczos,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse" \
  -loop 0 clip.gif
