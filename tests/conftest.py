import sys
from pathlib import Path

# app/main.py 를 "import main" 으로 불러올 수 있게 한다
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
