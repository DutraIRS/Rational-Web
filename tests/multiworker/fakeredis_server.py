"""``python fakeredis_server.py PORT``: a Redis on 127.0.0.1 for machines that have none (``fakeredis`` over TCP).

Sessions, rate limits and jobs work. Pub/sub works where fakeredis can poll its sockets with ``fcntl`` (Linux and
macOS); on Windows a subscriber hears nothing until it sends a command, so ``RedisBus`` cannot be tried there.
"""

import sys

from fakeredis import TcpFakeServer

if __name__ == "__main__":
    TcpFakeServer(("127.0.0.1", int(sys.argv[1]))).serve_forever()
