"""The guestbook as an Azure Function. This file and host.json go next to app.py."""

import azure.functions as func
from app import app as guestbook

app = func.AsgiFunctionApp(app=guestbook, http_auth_level=func.AuthLevel.ANONYMOUS)  # the default asks for a key
