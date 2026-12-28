"""What Kodi runs: puts the bundled packages on the path and hands over."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "resources" / "lib"))

from animesubinfo2_kodi.addon import run

run(sys.argv)
