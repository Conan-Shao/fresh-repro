# CFF2 TTFont imported from TTX does not render glyph variations via getGlyphSet()

```python
import io
from fontTools.ttLib import TTFont
from fontTools.pens.boundsPen import BoundsPen


fontFromOTF = TTFont("cff2-ttx-test.otf")

f = io.BytesIO()
fontFromOTF.saveXML(f)
f.seek(0)

fontFromTTX = TTFont()
fontFromTTX.importXML(f)

for ttx in [False, True]:
    font = fontFromTTX if ttx else fontFromOTF
    print("from TTX:" if ttx else "from OTF:")
    for location in [{}, {"wght": 1000}]:
        gs = font.getGlyphSet(location=location)
        pen = BoundsPen(None)
        gs["period"].draw(pen)
        print(pen.bounds, location)
```

Output:
```
from OTF:
(60, 0, 110, 120) {}
(30.0, 0, 220.0, 300.0) {'wght': 1000}
from TTX:
(60, 0, 110, 120) {}
(60, 0, 110, 120) {'wght': 1000}
```

The last box is wrong, and should also be `(30.0, 0, 220.0, 300.0)`.

I did notice that `CharStrings.varStore` is None when imported from XML, so that may be a clue.

[cff2-ttx-test.zip](https://github.com/user-attachments/files/34284421/cff2-ttx-test.zip)
