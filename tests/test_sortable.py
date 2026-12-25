"""SortableList: drag a row onto another or press its Move buttons, and on_reorder hears the new order."""

import pytest

from rational import App, I18n, Page, SortableList, State, Text
from rational.testing import TestClient

FRUIT = {"a": "Apple", "b": "Banana", "c": "Cherry"}


def open_page(**props):
    app = App(**props.pop("app", {}))
    heard = []

    @app.page("/")
    class Home(Page):
        order = State(factory=lambda: ["a", "b", "c"])

        def reordered(self, keys):
            heard.append(keys)
            self.order = keys

        def render(self):
            return SortableList(
                items=self.order,
                item_key=str,
                render_item=lambda key: Text(FRUIT[key]),
                on_reorder=self.reordered,
                label="Fruit",
                **props,
            )

    return TestClient(app).open("/"), heard


def shown(view):
    return [li.find_all("p")[0].text for li in view.dom.find_all("li")]


def drop(view, item, on):
    row = next(li for li in view.dom.find_all("li") if li.get("data-rw-drag") == on)
    return view.fire(row.get("data-rw-on-drop"), {"data": {"x": 1, "y": 1, "item": item}})


def press(view, name):
    button = next(b for b in view.dom.find_all("button") if b.get("aria-label") == name)
    return view.fire(button.get("data-rw-on-click"), {})


def test_each_row_can_be_dragged_and_dropped_on():
    view, _ = open_page()
    assert shown(view) == ["Apple", "Banana", "Cherry"]
    rows = view.dom.find_all("li")
    assert [li.get("data-rw-drag") for li in rows] == ["a", "b", "c"]
    assert all(li.get("data-rw-on-drop") for li in rows)
    (ul,) = view.dom.find_all("ul")
    assert ul.get("aria-label") == "Fruit" and ul.get("role") == "list"


def test_a_row_dropped_on_another_takes_its_place():
    view, heard = open_page()
    drop(view, "a", on="c")  # down: after Cherry
    assert heard == [["b", "c", "a"]] and shown(view) == ["Banana", "Cherry", "Apple"]
    drop(view, "a", on="b")  # up: before Banana
    assert heard[-1] == ["a", "b", "c"]


def test_a_drop_of_something_else_changes_nothing():
    view, heard = open_page()
    drop(view, "z", on="a")  # a forged item, or a card of another list on the page
    drop(view, "b", on="b")  # on itself
    assert heard == [] and shown(view) == ["Apple", "Banana", "Cherry"]


def test_the_move_buttons_move_a_row_one_place():
    view, heard = open_page()
    buttons = view.dom.find_all("button")
    names = [b.get("aria-label") for b in buttons]
    assert names == [
        "Move item 1 up",
        "Move item 1 down",
        "Move item 2 up",
        "Move item 2 down",
        "Move item 3 up",
        "Move item 3 down",
    ]
    # Unavailable, but they keep the focus: with "disabled", who moved a row to the top would lose their place.
    assert buttons[0].get("aria-disabled") == "true" and buttons[-1].get("aria-disabled") == "true"
    press(view, "Move item 1 up")
    press(view, "Move item 3 down")
    assert heard == []
    press(view, "Move item 1 down")
    assert heard == [["b", "a", "c"]]
    press(view, "Move item 3 up")
    assert heard[-1] == ["b", "c", "a"]


def test_without_item_label_a_row_is_named_by_what_it_shows():
    view, _ = open_page()
    named = [(li.get("aria-label"), li.get("aria-labelledby")) for li in view.dom.find_all("li")]
    contents = [li.find_all("div")[0] for li in view.dom.find_all("li")]
    assert named == [(None, div.get("id")) for div in contents]
    assert [div.text for div in contents] == ["Apple", "Banana", "Cherry"]
    # "Move item 2 up" alone does not say what moves.
    described = [button.get("aria-describedby") for button in view.dom.find_all("button")]
    assert described == [div.get("id") for div in contents for _ in range(2)]


def test_item_label_names_the_rows_for_screen_readers():
    view, _ = open_page(item_label=lambda key: FRUIT[key])
    assert [li.get("aria-label") for li in view.dom.find_all("li")] == ["Apple", "Banana", "Cherry"]
    press(view, "Move Banana up")
    assert shown(view)[0] == "Banana"


def test_the_buttons_speak_the_visitors_language():
    i18n = I18n(
        {
            "pt": {
                "rw.sortable.item": "item {position}",
                "rw.sortable.move_up": "Subir {item}",
                "rw.sortable.move_down": "Descer {item}",
            }
        },
        default="pt",
    )
    view, _ = open_page(app={"i18n": i18n})
    assert view.dom.find_all("button")[1].get("aria-label") == "Descer item 1"


def test_two_items_with_one_key_are_refused():
    with pytest.raises(ValueError, match="item_key"):
        SortableList(items=["a", "a"], item_key=str, render_item=Text, on_reorder=print, label="x")
