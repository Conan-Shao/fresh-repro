from docperm import Document, can_edit, can_view


def test_owner_can_edit():
    assert can_edit("ann", Document(owner="ann"))


def test_editor_can_edit():
    assert can_edit("bob", Document(owner="ann", editors={"bob"}))


def test_viewer_cannot_edit():
    doc = Document(owner="ann", viewers={"cid"})
    assert can_view("cid", doc)
    assert not can_edit("cid", doc)


def test_editor_cannot_edit_locked_document():
    assert not can_edit("bob", Document(owner="ann", editors={"bob"}, locked=True))
