#!/bin/bash
set -euo pipefail
umask 077
BASE="$HOME/.auraluna"
mkdir -p "$BASE"
if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
  echo "This installer targets Apple Silicon macOS."; exit 1
fi
if ! command -v brew >/dev/null && [[ -x /opt/homebrew/bin/brew ]]; then
  eval "$(/opt/homebrew/bin/brew shellenv)"
fi
if ! command -v brew >/dev/null; then
  echo "Install Homebrew from https://brew.sh first, then rerun this installer."; exit 1
fi
brew install python@3.11 ffmpeg fluid-synth git
export PATH="/opt/homebrew/bin:$PATH"
export DYLD_FALLBACK_LIBRARY_PATH="/opt/homebrew/lib:/usr/local/lib:/usr/lib"
PY="$(brew --prefix python@3.11)/bin/python3.11"
if [[ ! -d "$BASE/studio/.git" ]]; then
  git clone --depth 1 https://github.com/danydrag00-lang/auraluna-music-studio.git "$BASE/studio"
else
  git -C "$BASE/studio" pull --ff-only
fi
if [[ ! -d "$BASE/skytnt-source/.git" ]]; then
  git clone https://github.com/SkyTNT/midi-model.git "$BASE/skytnt-source"
fi
git -C "$BASE/skytnt-source" checkout --detach f504d5cb58f769ab0f2909c679238f6621034573
"$PY" -m venv "$BASE/venv"
P="$BASE/venv/bin/python"
"$P" -m pip install --upgrade pip
"$P" -m pip install torch transformers==4.46.3 peft==0.13.2 gradio==5.9.1 huggingface_hub==0.36.2 pyfluidsynth pretty_midi soundfile scipy safetensors tqdm kaggle
mkdir -p "$BASE/assets/model" "$BASE/assets/acoustic"
if [[ ! -f "$BASE/config.json" ]]; then
  echo "Authenticate to your Kaggle account once. Your private datasets will be downloaded locally."
  echo "If the Kaggle CLI reports an authentication error, configure your token using https://www.kaggle.com/settings and rerun."
  "$BASE/venv/bin/kaggle" datasets download -d dhanushdrag/auraluna-trained-model-v1 -p "$BASE/assets/model" --unzip
  "$BASE/venv/bin/kaggle" datasets download -d dhanushdrag/auraluna-premium-acoustic-assets-v2 -p "$BASE/assets/acoustic" --unzip
  "$P" - "$BASE" <<'PY'
import json,sys
from pathlib import Path
base=Path(sys.argv[1])
w=list((base/"assets/model").rglob("model.safetensors"))
a=list((base/"assets/acoustic").rglob("expansion-index.json"))
if len(w)!=1 or len(a)!=1: raise SystemExit("Expected unique model and acoustic dataset roots")
(base/"config.json").write_text(json.dumps(dict(weights=str(w[0]),assets=str(a[0].parent))))
PY
fi
"$P" -c 'import sys; sys.path.insert(0,sys.argv[1]); import app,pretty_midi,fluidsynth,torch; print("Neural dependencies imported. MPS available:",torch.backends.mps.is_available())' "$BASE/skytnt-source"
mkdir -p "$HOME/Library/LaunchAgents"
"$P" - "$BASE" <<'PY'
import plistlib,sys
from pathlib import Path
base=Path(sys.argv[1])
p=Path.home()/"Library/LaunchAgents/com.auraluna.local.plist"
p.write_bytes(plistlib.dumps({"Label":"com.auraluna.local","ProgramArguments":[str(base/"venv/bin/python"),str(base/"studio/backend/v9/local_studio.py"),"--no-browser"],"RunAtLoad":True,"KeepAlive":False,"EnvironmentVariables":{"PATH":"/opt/homebrew/bin:/usr/bin:/bin","DYLD_FALLBACK_LIBRARY_PATH":"/opt/homebrew/lib:/usr/local/lib:/usr/lib"},"StandardOutPath":str(base/"service.log"),"StandardErrorPath":str(base/"service-error.log")}))
PY
launchctl bootout "gui/$(id -u)/com.auraluna.local" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/com.auraluna.local.plist"
open http://127.0.0.1:8765/
echo "Local studio configured. If unavailable, inspect $BASE/service-error.log"
