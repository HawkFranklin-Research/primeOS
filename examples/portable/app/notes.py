"""Small offline smoke test for portable, persistent storage."""

import os
import sys
from pathlib import Path

notes = Path(os.environ["PRIME_DATA"]) / "notes.txt"
print("primeOS | Portable notebook")
if notes.exists():
    print(notes.read_text(encoding="utf-8"))
line = " ".join(sys.argv[1:]) or input("Add a note, or press Enter to close > ")
if line:
    with notes.open("a", encoding="utf-8") as out:
        print(line, file=out)
    print("Saved on this drive.")
