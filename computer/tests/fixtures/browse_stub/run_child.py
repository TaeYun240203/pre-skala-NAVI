import runpy
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))
runpy.run_path(str(here.parents[2] / "executor" / "browse_child.py"), run_name="__main__")
