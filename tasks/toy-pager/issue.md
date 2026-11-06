# Last page is lost when the item count is not a multiple of the page size

`page_count(10, 3)` returns `3`, but 10 items at 3 per page need 4 pages. Because `page()`
treats every page past `page_count()` as empty, `page(items, 4, 3)` returns `[]` and the
10th item can never be shown.

```python
>>> from pager import page, page_count
>>> page_count(10, 3)
3
>>> page(list(range(1, 11)), 4, 3)
[]
```

Expected `4` and `[10]`. Item counts that are an exact multiple of the page size
(9 items, 3 per page) work fine.

pager 1.2.0, Python 3.12.
