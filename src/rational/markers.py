"""The names of the marks that decorators leave on functions, for the framework to read back.

They are private attribute names, not dunder names (PEP 8 keeps those for Python itself). Set them with
``setattr`` and read them with ``getattr``: ``getattr(fn, REMOTE, None)``.
"""

REMOTE = "_rational_remote"  # a RemoteSpec, from @remote
SERVICE = "_rational_service"  # the Service class whose @remote method this is
LIMIT = "_rational_limit"  # a Limit, from @limit
HUMAN = "_rational_human"  # True, from @human
TIMEOUT = "_rational_timeout"  # seconds, from @timeout
THROTTLE = "_rational_throttle"  # milliseconds, from @throttle
THREADED = "_rational_threaded"  # whether a plain function runs in a thread, from @threaded
CACHE = "_rational_cache"  # the cache of a function, from @cached
HANDLES = "_rational_handles"  # on a handler of a component: the developer's handler it stands for, and the field
REQUIRES = "_rational_requires"  # an Auth value, from @requires
