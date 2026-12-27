"""A list to put in order. It is a client component, so it runs in the browser, without a server."""

from rational import ClientComponent, SortableList, State, Text


class Tasks(ClientComponent):
    tasks = State(factory=lambda: ["Write", "Test", "Ship"])

    def reordered(self, keys: list):
        self.tasks = keys

    def render(self):
        return SortableList(
            items=self.tasks,
            item_key=lambda task: task,
            render_item=lambda task: Text(task, weight=600),
            on_reorder=self.reordered,
            label="Tasks",
        )


Tasks()
