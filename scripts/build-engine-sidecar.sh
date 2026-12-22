#!/usr/bin/env bash
# Builds the engine into the file the desktop shell starts as its sidecar:
#   apps/desktop/src-tauri/binaries/burrow-engine-<target triple>[.exe]
#
#   scripts/build-engine-sidecar.sh          one-file binary with PyInstaller (for bundles)
#   scripts/build-engine-sidecar.sh --dev    small wrapper that runs the engine from engine/
#                                            with your Python, so code changes need no rebuild
#
# Python: the script never installs into a system Python (Homebrew's and many Linux
# distributions' refuse anyway). Unless PYTHON names one, it uses a virtual
# environment in the repo, and makes it when it is missing:
#   --dev     .venv, with the engine installed in editable mode
#   binary    .venv-build, so building doesn't replace the editable install in .venv
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT_DIR="$ROOT/apps/desktop/src-tauri/binaries"

# BURROW_TARGET_TRIPLE builds for another target, such as x86_64-apple-darwin on an
# Apple silicon Mac (run the script under `arch -x86_64` with an Intel Python).
TRIPLE="${BURROW_TARGET_TRIPLE:-$(rustc --print host-tuple 2>/dev/null || rustc -vV | sed -n 's/^host: //p')}"
if [ -z "$TRIPLE" ]; then
  echo "Could not read the Rust target triple. Is rustc installed?" >&2
  exit 1
fi
EXT=""
case "$TRIPLE" in *windows*) EXT=".exe" ;; esac
TARGET="$OUT_DIR/burrow-engine-$TRIPLE$EXT"
mkdir -p "$OUT_DIR"

# The Python inside a virtual environment, on any OS.
venv_python() {
  if [ -f "$1/Scripts/python.exe" ]; then echo "$1/Scripts/python.exe"; else echo "$1/bin/python"; fi
}

# The engine's libraries publish builds for Python 3.12 to 3.14 only (onnxruntime has
# none for 3.15 yet). Keep in step with requires-python in engine/pyproject.toml.
SUPPORTED_PY='import sys; sys.exit(0 if (3, 12) <= sys.version_info[:2] <= (3, 14) else 1)'

# A supported Python to make a virtual environment with, the exact versions first.
base_python() {
  local cmd
  for cmd in python3.12 python3.13 python3.14 python3 python; do
    if command -v "$cmd" >/dev/null 2>&1 && "$cmd" -c "$SUPPORTED_PY" >/dev/null 2>&1; then
      echo "$cmd"
      return
    fi
  done
  echo "Burrow needs Python 3.12 to 3.14, and none was found." >&2
  echo "On a Mac: brew install python@3.12. On Windows: Python 3.12 from python.org. Or set PYTHON." >&2
  exit 1
}

# Makes the virtual environment $1 with a supported Python, again if it was made with
# another version, and prints its Python.
ensure_venv() {
  local venv="$ROOT/$1" py base
  py="$(venv_python "$venv")"
  if [ -x "$py" ] && "$py" -c "$SUPPORTED_PY" >/dev/null 2>&1; then
    echo "$py"
    return
  fi
  base="$(base_python)" || exit 1
  if [ -d "$venv" ]; then
    echo "Removing $1: it was made with an unsupported Python" >&2
    rm -rf -- "${venv:?}"
  fi
  echo "Creating the Python environment $1" >&2
  "$base" -m venv "$venv"
  py="$(venv_python "$venv")"
  "$py" -m pip install --quiet --upgrade pip >&2
  echo "$py"
}

if [ -z "${PYTHON:-}" ]; then
  if [ "${1:-}" = "--dev" ]; then
    PYTHON="$(ensure_venv .venv)" || exit 1
    if ! "$PYTHON" -c 'import burrow_engine' >/dev/null 2>&1; then
      EXTRAS="dev"
      [ "$TRIPLE" = "aarch64-apple-darwin" ] && EXTRAS="dev,mlx"
      echo "Installing the engine into .venv ($EXTRAS)" >&2
      "$PYTHON" -m pip install -e "$ROOT/engine[$EXTRAS]"
    fi
  else
    PYTHON="$(ensure_venv .venv-build)" || exit 1
  fi
fi

if [ "${1:-}" = "--dev" ]; then
  if [ -n "$EXT" ]; then
    echo "--dev writes a shell script, so it is for macOS and Linux. On Windows, build the binary." >&2
    exit 1
  fi
  PY_PATH="$(cd "$(dirname "$(command -v "$PYTHON")")" && pwd)/$(basename "$PYTHON")"
  cat > "$TARGET" <<WRAPPER
#!/usr/bin/env bash
# Dev sidecar written by scripts/build-engine-sidecar.sh --dev
export PYTHONPATH="$ROOT/engine/src\${PYTHONPATH:+:\$PYTHONPATH}"
exec "$PY_PATH" -m burrow_engine.main "\$@"
WRAPPER
  chmod +x "$TARGET"
  echo "Wrote dev sidecar $TARGET"
  exit 0
fi

WORK="$(mktemp -d)"
trap 'rm -rf -- "${WORK:?}"' EXIT

EXTRA=()
case "$TRIPLE" in
  aarch64-apple-darwin)
    # Chat runs on MLX on Apple silicon, inside the engine binary.
    "$PYTHON" -m pip install --quiet "$ROOT/engine[mlx]"
    EXTRA=(--collect-all mlx --collect-all mlx_lm)
    ;;
esac

"$PYTHON" -m pip install --quiet "$ROOT/engine" "pyinstaller>=6"
printf 'from burrow_engine.main import main\n\nmain()\n' > "$WORK/launcher.py"

"$PYTHON" -m PyInstaller \
  --onefile --noconfirm --clean \
  --name burrow-engine \
  --distpath "$WORK/dist" --workpath "$WORK/build" --specpath "$WORK" \
  --collect-data burrow_engine \
  --collect-data rapidocr \
  --collect-all docling \
  --collect-all docling_parse \
  --collect-all lancedb \
  --collect-submodules uvicorn \
  ${EXTRA[@]+"${EXTRA[@]}"} \
  "$WORK/launcher.py"

cp "$WORK/dist/burrow-engine$EXT" "$TARGET"
echo "Built $TARGET"
