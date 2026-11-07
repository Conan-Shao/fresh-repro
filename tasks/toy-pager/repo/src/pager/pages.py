"""Split a list into fixed-size pages."""


def page_count(total: int, per_page: int) -> int:
    """Number of pages needed to show `total` items, `per_page` at a time."""
    if per_page <= 0:
        raise ValueError("per_page must be positive")
    if total <= 0:
        return 0
    return total // per_page


def page(items: list, number: int, per_page: int) -> list:
    """The items on page `number` (1-based). Pages past the last one are empty."""
    if number < 1:
        raise ValueError("page numbers start at 1")
    if number > page_count(len(items), per_page):
        return []
    start = (number - 1) * per_page
    return items[start:start + per_page]
