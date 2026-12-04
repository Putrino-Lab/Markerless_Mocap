import json, sys
from pathlib import Path
folder = Path(sys.argv[1])
(folder / "regions.json").write_text(json.dumps({"cam1": [408, 6, 1298, 1073], "cam2": [212, 12, 1146, 1067]}))
print("  cam1: box 1298 x 1073 px at (408, 6)")
print("  cam2: box 1146 x 1067 px at (212, 12)")
print(f"Saved {folder / 'regions.json'}")
