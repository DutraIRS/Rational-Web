"""The uploads guide: a profile photo and a list of documents, kept in a folder on this server."""

from rational import App, Column, Component, FieldError, FileInput, Image, Link, Page, State, Text
from rational.storage import LocalStorage, UploadedFile

storage = LocalStorage("uploads")  # a folder; S3Storage("bucket", ...) for S3, MinIO or R2
app = App(storage=storage)  # links to files are signed: set RATIONAL_SECRET_KEY


class Photo(Component):
    key = State("")  # in a real app, a column of the user's row in your database

    def keep(self, file: UploadedFile):
        self.key = file.key

    def render(self):
        return Column(
            FileInput("Profile photo", accept=["image/png", "image/jpeg"], max_size=2_000_000, on_upload=self.keep),
            Image(storage.url(self.key), alt="Your photo", width=96) if self.key else Text("No photo yet"),
        )


class Documents(Component):
    files = State(())  # (name, key) pairs

    def add(self, file: UploadedFile):
        if file.size < 100:
            raise FieldError("documents", "This file looks empty")  # the file is deleted again
        self.files = (*self.files, (file.name, file.key))

    def render(self):
        return Column(
            FileInput("Documents", accept=[".pdf", ".docx", ".csv"], multiple=True, on_upload=self.add),
            *(Link(name, href=storage.url(key), key=key) for name, key in self.files),
        )


@app.page("/")
class Profile(Page):
    def render(self):
        return Column(Photo(), Documents())
