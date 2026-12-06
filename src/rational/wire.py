"""What the browser runtime and the server agree on: the protocol version and the framework's URLs.

A leaf module, so that any other module can import it.
"""

PROTOCOL_VERSION = 1
EVENT_PATH = "/_rational/event"
CSRF_PATH = "/_rational/csrf"
STREAM_PATH = "/_rational/stream"
UPLOAD_PATH = "/_rational/upload"
WS_PATH = "/_rational/ws"
STREAM_KEEPALIVE_SECONDS = 15

# WebSocket close codes (RFC 6455).
POLICY_VIOLATION = 1008
SERVER_ERROR = 1011
SERVICE_RESTART = 1012
TRY_AGAIN_LATER = 1013
