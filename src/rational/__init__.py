"""Rational Web: a Python-first, object-oriented web framework.

Pages and components render on the server; a tiny browser runtime wires up
events and applies patches. Styles are typed Python values compiled to CSS.
"""

from importlib import metadata as _metadata

from .access import permission, requires, role
from .app import App
from .assets import Adapter, Asset, FontFace, bootstrap, cx, tailwind
from .bus import Bus, MemoryBus, RedisBus
from .cache import cached
from .client import ClientComponent
from .component import Component, Page
from .components import (
    Article,
    Aside,
    Avatar,
    Badge,
    Button,
    ButtonLink,
    Card,
    Checkbox,
    CheckboxGroup,
    Column,
    Combobox,
    Container,
    DataGrid,
    DatePicker,
    Disclosure,
    Divider,
    ErrorBoundary,
    FileInput,
    Footer,
    Form,
    Grid,
    GridColumn,
    GridView,
    Header,
    Heading,
    Image,
    Input,
    Link,
    Main,
    Menu,
    MenuItem,
    Modal,
    ModelForm,
    Nav,
    RadioGroup,
    Row,
    Section,
    Select,
    Skeleton,
    SortableList,
    Spacer,
    Stack,
    Suspense,
    Table,
    Tabs,
    Text,
    Textarea,
    Toast,
    Toasts,
    VirtualList,
    grid_view,
)
from .concurrency import HandlerTimeout, threaded, timeout
from .context import Context
from .errors import FieldError, Forbidden, NotFound, RemoteError, Unauthorized, redirect
from .eventdata import Drag, KeyPress, Pointer, Scroll, Touch, TouchPoint
from .events import Event, js, throttle
from .http import local_path
from .i18n import I18n
from .limits import Limits
from .logging import Logging
from .metrics import Metrics
from .postgresbus import PostgresBus
from .rendering import h, unsafe_html
from .router import Router
from .s3 import S3Storage
from .sockets import Socket
from .state import Binding, State, computed, watch
from .storage import LocalStorage, Storage, UploadedFile
from .stores import PersistentSessionStore, RedisSessionDriver, SQLSessionDriver
from .styling import Breakpoint, Style, Theme

try:
    __version__ = _metadata.version("rational")  # from the git tag, at install time
except _metadata.PackageNotFoundError:  # pragma: no cover - running from a source tree that was never installed
    __version__ = "0+unknown"

__all__ = [
    "Adapter",
    "App",
    "Article",
    "Aside",
    "Asset",
    "Avatar",
    "Badge",
    "Binding",
    "Breakpoint",
    "Bus",
    "Button",
    "ButtonLink",
    "Card",
    "Checkbox",
    "CheckboxGroup",
    "ClientComponent",
    "Column",
    "Combobox",
    "Component",
    "Container",
    "Context",
    "DataGrid",
    "DatePicker",
    "Disclosure",
    "Divider",
    "Drag",
    "ErrorBoundary",
    "Event",
    "FieldError",
    "FileInput",
    "FontFace",
    "Footer",
    "Forbidden",
    "Form",
    "Grid",
    "GridColumn",
    "GridView",
    "HandlerTimeout",
    "Header",
    "Heading",
    "I18n",
    "Image",
    "Input",
    "KeyPress",
    "Limits",
    "Link",
    "LocalStorage",
    "Logging",
    "Main",
    "MemoryBus",
    "Menu",
    "MenuItem",
    "Metrics",
    "Modal",
    "ModelForm",
    "Nav",
    "NotFound",
    "Page",
    "PersistentSessionStore",
    "Pointer",
    "PostgresBus",
    "RadioGroup",
    "RedisBus",
    "RedisSessionDriver",
    "RemoteError",
    "Router",
    "Row",
    "S3Storage",
    "SQLSessionDriver",
    "Scroll",
    "Section",
    "Select",
    "Skeleton",
    "Socket",
    "SortableList",
    "Spacer",
    "Stack",
    "State",
    "Storage",
    "Style",
    "Suspense",
    "Table",
    "Tabs",
    "Text",
    "Textarea",
    "Theme",
    "Toast",
    "Toasts",
    "Touch",
    "TouchPoint",
    "Unauthorized",
    "UploadedFile",
    "VirtualList",
    "bootstrap",
    "cached",
    "computed",
    "cx",
    "grid_view",
    "h",
    "js",
    "local_path",
    "permission",
    "redirect",
    "requires",
    "role",
    "tailwind",
    "threaded",
    "throttle",
    "timeout",
    "unsafe_html",
    "watch",
]
