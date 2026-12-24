"""The public names of ``rational.backend``, including the ones SQLAlchemy provides."""

import rational.backend


def test_paged_is_public():
    assert {"Database", "Model", "Paged", "Repository", "Service", "remote"} == set(rational.backend.__all__)
    page = rational.backend.Paged(items=["a", "b"], total=5, page=1, size=2)
    assert page.items == ["a", "b"] and page.total == 5 and page.pages == 3
