"""Legacy prototype build entry. Shares the Alpha offline packaging checks."""
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from scripts.linux.build import main
    main(m0=True)
