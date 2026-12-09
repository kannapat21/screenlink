#!/bin/sh
# Sends a test pattern to a running ScreenLink exactly like the AirPlay engine does
# (RTP H.264 to 127.0.0.1:57650). Start the app with:  python app/main.py --no-engine
# Usage: tools/fake_iphone.sh [h264|hevc] [seconds]
CODEC=${1:-h264}; SECS=${2:-20}
if [ "$CODEC" = hevc ]; then
  ENC="-c:v libx265 -preset ultrafast -tune zerolatency -x265-params repeat-headers=1:bframes=0:keyint=60"
else
  ENC="-c:v libx264 -preset ultrafast -tune zerolatency -g 60 -bf 0 -x264-params repeat-headers=1"
fi
exec ffmpeg -hide_banner -loglevel error -re -f lavfi -i testsrc2=size=1179x2556:rate=60 -t "$SECS" $ENC -f rtp rtp://127.0.0.1:57650
