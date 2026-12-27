File uploads
============

``FileInput`` lets a visitor choose files. Each file is uploaded as soon as it is chosen, checked by the
server, stored, and handed to your handler as an :class:`~rational.storage.UploadedFile`. Your handler keeps
the file's ``key``. Whenever the page shows the file, it asks the storage for a link.

.. literalinclude:: howto/code/uploads.py
   :language: python

``App(storage=...)`` says where files go. Without it, a page with a ``FileInput`` fails to render and says
so. Links to files in a ``LocalStorage`` folder are signed with the app's secret key, so set
``RATIONAL_SECRET_KEY`` (or ``App(secret_key=...)``).

What the visitor sees
---------------------

Under the input, each file gets a line with its name and a progress bar. The line ends with a check mark,
or with the reason the file was refused: too large, a type the input does not take, content that does
not match its type, or the message of a ``FieldError`` your handler raised. The reasons are in the
visitor's language when your app translates them (``rw.upload.*`` in :doc:`i18n`).

Files go one at a time, in the order they were chosen, in the same queue as the page's other events. A
click during an upload waits for it, so every handler runs on the page as the browser shows it.

The same steps arrive as ``rw:upload`` events on the input, for a display of your own:

.. code-block:: javascript

   document.addEventListener("rw:upload", (e) => {
     const { name, size, type, status, loaded, error } = e.detail;
     // status: "queued", "uploading", "done" or "error"; error: {code, message} or null
   });

The file stays in the input after the upload, as in a plain HTML form, and the page can render again
around it.

The handler
-----------

``on_upload`` receives one :class:`~rational.storage.UploadedFile` per file (``multiple=True`` needs nothing
more):

``name``
   The visitor's file name, cleaned of directories and control characters. It is text to show, never a
   path.
``content_type``
   The type the server checked against the file's first bytes.
``size``
   In bytes.
``key``
   The file's name in the storage: 32 random hexadecimal characters that the server made up. Keep this
   one, in your database say.
``url``
   A link that downloads the file for an hour. To show the file later, ask for a fresh link with
   ``storage.url(key)`` (``expires=`` in seconds), as the example does when it renders.

If the handler raises, the file is deleted again and the browser shows why. A ``FieldError`` names the
field, so its message also appears under the input. The input's name is its label in lower case, with
underscores for spaces and punctuation (``"Profile photo"`` is ``profile_photo``), unless you pass ``name=``.
To delete a file later, call ``await storage.delete(key)``.

Types and sizes
---------------

``accept`` takes what HTML's ``accept`` attribute takes: a type (``"application/pdf"``), a family
(``"image/*"``) or an extension (``".csv"``), alone or in a list. ``max_size`` is the most bytes one file
may have. The browser checks both before sending a file, to spare the visitor an upload that would fail.
The server checks them again, because a browser can be made to say anything:

* A file declared as a type with a known signature (PNG, JPEG, GIF, WebP, PDF, ZIP, MP3, MP4 and others)
  must start the way that type does.
* A text type must hold text: no NUL bytes in its first 2 KiB.
* A file that starts like HTML or SVG counts as HTML or SVG, whatever it claims to be. A family such as
  ``image/*`` never includes SVG or HTML: an input takes them only if it names them.
* A file that the browser could not name (``application/octet-stream``) takes the type its bytes show, if
  they show one.

An extension means the same type on every server. Python's ``mimetypes`` reads the Windows registry, where
Excel claims ``.csv`` and ``.zip`` has another name, so Rational keeps its own table for common extensions.
A Windows browser may also call a CSV file an Excel file: an input that takes ``.csv`` takes that file as a
CSV, as long as its bytes are text.

Files are served safely: with ``X-Content-Type-Options: nosniff``, and as downloads
(``Content-Disposition: attachment``) except for a short list of image, audio and video types and plain
text. A ``LocalStorage`` link also gets a ``Content-Security-Policy`` that runs nothing.

Limits
------

Three :class:`~rational.Limits` fields bound what uploads can cost you:

``max_upload_bytes``
   The largest file one upload may send (10 MiB). A ``FileInput`` may ask for less with ``max_size``,
   never for more. The body is counted as it arrives and reading stops at the limit, whatever its
   ``Content-Length`` said.
``upload_rate``
   Files one IP address may upload (``"30/minute"``).
``upload_quota``
   Bytes one IP address may upload in an hour (500 MiB).

``None`` turns off the rate or the quota. Both are counted before the body is read. An upload is also an
event, so it uses the session's event budget, and a ``@limit`` on the handler applies too.

Where files are kept
--------------------

``LocalStorage(directory)``
   A folder on this server, served by the app at ``/_rational/files/``. Each file is stored under its key,
   next to a small ``.meta`` file with its name and type. When the app starts, it removes half-written
   files that a crash left behind (those older than an hour). With several workers or servers, point them
   all at the same folder (a shared volume), or use S3.
``S3Storage(bucket, ...)``
   AWS S3 or any service that speaks its protocol: MinIO, Cloudflare R2, Backblaze B2. It needs
   ``pip install "rational[s3]"`` (for ``httpx``) and no AWS SDK. Large files go up in parts, so memory
   use stays at one part per upload. Links are presigned, so files download straight from the service.

.. code-block:: python

   from rational import App, S3Storage

   app = App(storage=S3Storage("my-bucket", region="eu-west-1"))   # keys from the AWS_* variables

   app = App(storage=S3Storage(
       "uploads",
       endpoint_url="http://minio:9000",          # where the server reaches MinIO
       public_url="https://files.example.com",    # where browsers reach it, if that differs
       access_key="...", secret_key="...",
   ))

``endpoint_url`` is for services other than AWS (``"https://<account>.r2.cloudflarestorage.com"`` for R2).
``prefix=`` puts every object under a path in the bucket. A failed upload is aborted, so that its parts do not stay
behind. Any class with the methods of :class:`~rational.storage.Storage` works too.

Uploads in a form
-----------------

An upload does not wait for the form's submit: by the time the visitor clicks *Save*, the file is stored.
Keep its key in state, and save it with the rest of the form in ``on_submit``. A file the visitor uploaded
but never saved stays in the storage. Delete it in the handler that replaces it, or with a job that
removes keys your database does not know.

Testing
-------

``PageView.upload`` sends a file the way the browser does, through the input with that label:

.. code-block:: python

   def test_a_photo_is_kept():
       view = TestClient(app).open("/")
       view.upload("Profile photo", "me.png", PNG_BYTES, "image/png")
       assert view.dom.find_all("img")

   def test_an_empty_document_is_refused():
       view = TestClient(app).open("/")
       reply = view.upload("Documents", "empty.pdf", b"%PDF-1.7\n", "application/pdf", check=False)
       assert reply["error"]["details"][0]["message"] == "This file looks empty"

Without ``check=False``, an upload that the server refuses (too large, the wrong type) raises
``EventFailedError``; a ``FieldError`` comes back in the reply, as for any event. Point the storage at a
temporary folder in tests (``LocalStorage(tmp_path)``).
