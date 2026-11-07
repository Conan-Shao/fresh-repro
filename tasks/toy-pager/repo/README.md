# pager

Split a list into fixed-size pages.

```python
from pager import page, page_count

page_count(25, 10)            # 3
page(list(range(25)), 3, 10)  # [20, 21, 22, 23, 24]
```
