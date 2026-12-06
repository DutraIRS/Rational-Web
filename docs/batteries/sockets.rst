Live connections
================

For chat, notifications or collaborative views, a :class:`~rational.Socket` class answers WebSocket
connections. Messages are JSON, validated against ``receive``'s annotation::

    class Say(BaseModel):
        text: str

    @app.socket("/ws/chat")
    class Chat(Socket):
        auth = "required"

        async def connect(self) -> None:
            await self.join("lobby")

        async def receive(self, message: Say) -> None:
            await self.publish("lobby", {"from": self.user.name, "text": message.text})

Each connection must come from this site (or a listed ``origins``), carries the visitor's session,
and is size- and rate-limited (``max_message_bytes``, ``burst``, ``rate``). ``publish()`` reaches the
room on every worker when the app has a bus (``App(bus=RedisBus(...))``). Raising a ``FieldError`` or
``RemoteError`` in ``receive`` sends ``{"error": ...}`` back to that connection.

``auth = "required"`` keeps checking after the connection opens: with every message, whenever the
session changes on this worker and every ``recheck_seconds`` (30), so signing out closes the
connection (code 1008), even when it happened on another worker. Messages to a client wait in a
queue of ``queue_size`` (256): one that stops reading is disconnected (code 1013) instead of holding
up the others. Changes a socket makes to the session stay on this worker, for this connection: to
change what the session stores, use a page event or a service.

Pages do not need sockets to stay live: server push for pages is built in (see :doc:`/concurrency`).
