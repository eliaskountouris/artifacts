#!/usr/bin/env bash
# Build the demo artifact: an HTML page, two draw.io diagrams, an animated Python model and a waveform.
set -euo pipefail
cd "$(dirname "$0")"
A=../artifacts
id=$($A new "Demo: INT8 MAC engine" -d "one view of each kind" --project artifacts-demo | head -1)
dir=$($A path "$id")
cp lane-sizing.html "$dir/"
python3 soc_drawio.py "$dir/soc.drawio" >/dev/null
python3 ../scripts/pipeline2drawio.py mac-array.pipe.yaml -o "$dir/pipeline.drawio" >/dev/null
cp mac-array.pipe.yaml "$dir/src/"
cp handshake.wave.json "$dir/"
$A link-model "$id" models/mac_pipe.py MacPipe --as mac_pipe.sim.py
$A main "$id" lane-sizing.html
echo "$id"
