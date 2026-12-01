#!/usr/bin/env python
"""pbdump: dump every item and flavor on the macOS clipboard."""
from AppKit import NSPasteboard

pb = NSPasteboard.generalPasteboard()
print(f"changeCount: {pb.changeCount()}")
for i, item in enumerate(pb.pasteboardItems() or []):
    print(f"\n--- item {i} ---")
    for t in item.types():
        data = bytes(item.dataForType_(t))
        print(f"\n=== {t} ({len(data)} bytes) ===")
        try:
            print(data.decode("utf-8"))
        except UnicodeDecodeError:
            print(data.hex(" ") if len(data) <= 512 else data[:512].hex(" ") + " …")