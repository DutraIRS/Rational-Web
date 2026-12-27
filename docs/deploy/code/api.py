"""The guestbook's API without pages, for the static pages of front.py. Locally: python api.py --dev"""

from rational import App

from guestbook import Guestbook, database

app = App(title="Guestbook API", api_only=True, database=database)
app.service(Guestbook)

if __name__ == "__main__":
    app.run(timeout_keep_alive=75)
