# parse_query crashes on values that contain "="

Some clients do not percent-encode `=` inside values, for example base64 tokens with
padding:

```python
>>> from qsparse import parse_query
>>> parse_query("token=dG9rZW4=&page=2")
Traceback (most recent call last):
  ...
ValueError: too many values to unpack (expected 2)
```

Browsers and `urllib.parse.parse_qs` split each pair at the first `=` only, which gives
`{"token": "dG9rZW4=", "page": "2"}`. I would expect the same here.
