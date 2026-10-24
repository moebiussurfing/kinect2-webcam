#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
exec /usr/bin/python3 "$ROOT/scripts/install.py" kinect-cam "$@"
