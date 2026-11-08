# format_timedelta loses fractional seconds and rounds negative durations asymmetrically

## Reproduction

On unchanged master `e2a17919f0eb988bfea2883b00793ca4d5d37c4f`:

```python
from datetime import timedelta
from babel.dates import format_timedelta

format_timedelta(timedelta(seconds=0.5), locale="en", add_direction=True)
# 'in 0 seconds'
format_timedelta(timedelta(seconds=-0.5), locale="en", add_direction=True)
# '1 second ago'
format_timedelta(timedelta(seconds=1.9), locale="en")
# '1 second'
format_timedelta(timedelta(seconds=-1.9), locale="en")
# '2 seconds'
```

`timedelta.days * 86400 + timedelta.seconds` omits microseconds and floors negative durations. This makes magnitude rounding asymmetric and can even choose a different unit: plus 50.999999 seconds becomes “50 seconds”, while minus the same magnitude becomes “1 minute”.

Using `delta.total_seconds()` preserves the fractional value and sign for the existing rounding, threshold and minimum-granularity logic. Tests cover both signs, direction on/off, rounding boundaries, the minute threshold and integer/zero/large-duration controls. Against unchanged master, sixteen cases fail and twenty-eight controls pass. Investigated with AI assistance; a focused tested PR will follow.
