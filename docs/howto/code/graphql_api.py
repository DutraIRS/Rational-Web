"""A GraphQL API next to the pages. Install the library with: pip install strawberry-graphql"""

from typing import Any

import strawberry
from pydantic import BaseModel, ValidationError
from starlette.responses import JSONResponse, Response
from strawberry.extensions import QueryDepthLimiter
from strawberry.types import Info

from rational import App, Context, Page, Text
from rational.backend import Service

app = App(title="Library")
BOOKS = [("Ada", "Notes on the Analytical Engine"), ("Grace", "The Education of a Computer")]


@app.service
class Library(Service):
    """The rules live here once: the pages and GraphQL both call it."""

    def books(self, author: str | None = None) -> list[tuple[str, str]]:
        return [book for book in BOOKS if author in (None, book[0])]

    def add(self, author: str, title: str) -> None:
        BOOKS.append((author, title))


@strawberry.type
class Book:
    author: str
    title: str


@strawberry.type
class Query:
    @strawberry.field
    def books(self, info: Info, author: str | None = None) -> list[Book]:
        return [Book(author=name, title=title) for name, title in Library(info.context).books(author)]


@strawberry.type
class Mutation:
    @strawberry.mutation
    def add_book(self, info: Info, author: str, title: str) -> Book:
        Library(info.context).add(author, title)
        return Book(author=author, title=title)


schema = strawberry.Schema(Query, Mutation, extensions=[lambda: QueryDepthLimiter(max_depth=8)])


class Call(BaseModel):
    query: str
    variables: dict[str, Any] | None = None


@app.endpoint("/graphql", methods=["POST"])  # with the CSRF check: another site cannot use a visitor's session
async def graphql(context: Context) -> Response:
    try:
        call = Call.model_validate_json(await context.request.body())
    except ValidationError:
        return JSONResponse({"errors": [{"message": "Send JSON with a query"}]}, status_code=400)
    result = await schema.execute(call.query, variable_values=call.variables, context_value=context)
    errors = [error.formatted for error in result.errors or ()]
    return JSONResponse({"data": result.data} | ({"errors": errors} if errors else {}))


@app.page("/")
class Home(Page):
    def render(self):
        return [Text(f"{author}: {title}") for author, title in self.use(Library).books()]


if __name__ == "__main__":
    app.run()
