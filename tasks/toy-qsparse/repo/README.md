# qsparse

Query strings to dicts and back.

```python
from qsparse import build_query, parse_query

parse_query("?q=hello+world&page=2")  # {"q": "hello world", "page": "2"}
```
