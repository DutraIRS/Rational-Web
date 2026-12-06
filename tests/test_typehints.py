"""Input is validated by its annotation, which is resolved on its own (``rational.typehints``).

An annotation that exists only for type checkers (imported under ``if TYPE_CHECKING:``) must not leave
other input unvalidated, and input whose own type cannot be resolved is refused where it is declared.
"""

from typing import Annotated, get_args, get_origin

import pytest
from pydantic import BaseModel, Field
from starlette.testclient import TestClient as StarletteClient

from rational import App, Socket
from rational.backend import Service, remote
from rational.binding import EventValidationError, bind_payload, check_signature
from rational.typehints import annotations_of

ORIGIN = {"origin": "http://testserver"}


class Signup(BaseModel):
    age: Annotated[int, Field(ge=18)]


class Note(BaseModel):
    text: Annotated[str, Field(max_length=5)]


def test_a_handler_still_validates_its_input_when_its_return_type_exists_only_for_type_checkers():
    def save(form: Signup) -> "Receipt":  # noqa: F821 - imported under `if TYPE_CHECKING:`, say
        return form

    check_signature(save)
    assert bind_payload(save, "submit", {"form": {"age": "30"}}) == [Signup(age=30)]
    with pytest.raises(EventValidationError):
        bind_payload(save, "submit", {"form": {"age": "12"}})


def test_a_handler_whose_input_type_cannot_be_resolved_is_refused_where_it_is_declared():
    def save(form: "NoSuchModel") -> None:  # noqa: F821
        pass

    with pytest.raises(TypeError, match=r"save\.form: the type of this parameter cannot be resolved"):
        check_signature(save)
    with pytest.raises(TypeError, match="cannot be resolved"):
        bind_payload(save, "submit", {"form": {"age": 30}})


def test_a_remote_method_whose_return_type_cannot_be_resolved_is_refused_when_registered():
    class Orders(Service):
        @remote
        async def total(self, n: int) -> "Money":  # noqa: F821 - its fields would filter the response
            return n

    with pytest.raises(TypeError, match=r"Orders\.total: its return type cannot be resolved"):
        App().service(Orders)


def test_a_socket_still_validates_its_messages_when_its_return_type_exists_only_for_type_checkers():
    class Notes(Socket):
        async def receive(self, message: Note) -> "Ack":  # noqa: F821
            await self.send({"got": message.text})

    app = App()
    app.socket("/ws/notes")(Notes)
    with StarletteClient(app).websocket_connect("/ws/notes", headers=ORIGIN) as ws:
        ws.send_json({"text": "hello"})
        assert ws.receive_json() == {"got": "hello"}
        ws.send_json({"text": "too long"})
        assert ws.receive_json()["error"]["code"] == "bad_message"


def test_a_socket_whose_message_type_cannot_be_resolved_is_refused_when_registered():
    class Notes(Socket):
        async def receive(self, message: "NoSuchMessage") -> None:  # noqa: F821
            pass

    with pytest.raises(TypeError, match=r"Notes\.receive\.message: the type of this message parameter"):
        App().socket("/ws/notes")(Notes)


def test_each_annotation_is_resolved_on_its_own_with_its_metadata():
    class Item:
        size: Annotated[int, Field(ge=1)]
        price: "Decimal"  # noqa: F821

    def handler(size: Annotated[int, Field(le=9)], other: "Missing") -> None:  # noqa: F821
        pass

    for hints in (annotations_of(Item, ["size"], owner="Item"), annotations_of(handler, ["size"], owner="handler")):
        assert get_origin(hints["size"]) is Annotated and get_args(hints["size"])[0] is int
    assert annotations_of(handler, ["unannotated"], owner="handler", default=str) == {"unannotated": str}
    with pytest.raises(TypeError, match=r"Item\.price: the type of this field cannot be resolved"):
        annotations_of(Item, ["price"], owner="Item", kind="field")
