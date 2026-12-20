"""Render the Graphviz diagrams in docs/diagrams to PNG (needs the dot program)."""
import shutil
import subprocess
from pathlib import Path

d = Path(__file__).resolve().parent / "docs" / "diagrams"
if not shutil.which("dot"):
    raise SystemExit("Graphviz 'dot' not found. Install Graphviz, or use the PNGs already in docs/diagrams.")
for src in sorted(d.glob("*.dot")):
    subprocess.run(["dot", "-Tpng", "-Gdpi=170", str(src), "-o", str(src.with_suffix(".png"))], check=True)
    print("rendered", src.with_suffix(".png").name)
