"""Find the takeover button and compare the temporary desktop screenshots."""
import json
import sys
import gi
gi.require_version('GdkPixbuf', '2.0')
from gi.repository import GdkPixbuf

before = GdkPixbuf.Pixbuf.new_from_file(sys.argv[1])
after = GdkPixbuf.Pixbuf.new_from_file(sys.argv[2])
buffers = {id(image): image.get_pixels() for image in (before, after)}


def pixel(image, x, y):
    raw = buffers[id(image)]
    offset = y * image.get_rowstride() + x * image.get_n_channels()
    return tuple(raw[offset:offset + 3])


distance = max(sum(abs(a-b) for a, b in zip(pixel(before, x, y), pixel(after, x, y)))
               for x, y in ((15, 140), (25, 180), (25, 220)))
if distance < 10:
    raise RuntimeError('Desktop sidebar did not visibly change after takeover')
best = []
for y in range(200, 620):
    row = []
    for x in range(350, 930):
        r, g, b = pixel(after, x, y)
        if 110 <= r <= 190 and 150 <= g <= 230 and 100 <= b <= 190 and g > r + 10:
            row.append(x)
    if len(row) > len(best):
        best, best_y = row, y
if len(best) < 70:
    raise RuntimeError('Desktop takeover button was not found')
print(json.dumps({'x': (min(best) + max(best)) // 2, 'y': best_y, 'sidebarDifference': distance}))
