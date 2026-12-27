from rational import App, Card, Container, Heading, Input, Page, State, Text

app = App(title="Hello")


@app.page("/")
class Home(Page):
    name = State("")

    def set_name(self, value: str):
        self.name = value

    def render(self):
        return Container(
            Card(
                Heading("Hello", level=1),
                Input("Your name", on_input=self.set_name),
                Text(f"Nice to meet you, {self.name or 'stranger'}."),
            ),
            max_width=560,
        )


if __name__ == "__main__":
    app.run()
