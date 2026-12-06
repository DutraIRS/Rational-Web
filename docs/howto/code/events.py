"""Drag and drop, and scrolling: a task board, and a long note that knows how much of it was read."""

from rational import App, Column, Component, Drag, Page, Row, Scroll, State, Text, h, throttle

app = App()

TITLES = {"docs": "Write the docs", "bug": "Fix the sign-in bug", "review": "Review the pull request"}
COLUMNS = ("To do", "Doing", "Done")


class Board(Component):
    """Move a card to another column with the mouse, or with the keys: Space, the arrow keys, Space."""

    where = State(factory=lambda: {"docs": "To do", "bug": "To do", "review": "Doing"})

    def column(self, name: str):
        def dropped(drag: Drag):
            if drag.item in self.where:  # the browser says what was dropped: only a card of this board moves
                self.where = {**self.where, drag.item: name}

        cards = [h("li", TITLES[key], drag=key) for key, column in self.where.items() if column == name]
        return h("section", h("h2", name), h("ul", *cards), aria_label=name, on_drop=dropped)

    def render(self):
        return Row(*[self.column(name) for name in COLUMNS])


class Note(Component):
    """A long note in a box of its own, and a meter of how much of it has been read."""

    read = State(0)

    @throttle(0.25)
    def scrolled(self, scroll: Scroll):
        hidden = scroll.content_height - scroll.view_height
        self.read = 100 if hidden <= 0 else round(100 * scroll.top / hidden)

    def render(self):
        paragraphs = [h("p", f"Paragraph {n} of the note.") for n in range(1, 41)]
        return Column(
            Text(f"Read: {self.read}%"),
            h(
                "div",
                *paragraphs,
                on_scroll=self.scrolled,
                tabindex=0,
                aria_label="Note",
                style_="height:12em;overflow:auto",
            ),
        )


@app.page("/")
class Home(Page):
    def render(self):
        return Column(Board(), Note())


if __name__ == "__main__":
    app.run()
