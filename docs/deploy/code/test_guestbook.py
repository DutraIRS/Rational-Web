"""What must work before a new version goes online. Run it with: python -m pytest"""

from app import app

from rational.testing import TestClient


def test_a_visitor_signs_the_guestbook():
    with TestClient(app) as client:
        page = client.open("/")
        page.submit({"name": "Ada", "message": "Hello"})
        assert "Ada: Hello" in page.text


def test_an_empty_message_is_refused():
    with TestClient(app) as client:
        page = client.open("/")
        answer = page.submit({"name": "Ada", "message": ""}, check=False)
        assert answer["error"]["details"][0]["field"] == "message"
