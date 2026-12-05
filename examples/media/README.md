# Media

Images, favicons, links, embedded documents and videos: a compact reference for loading local and
remote resources.

```
media/
├── app.py                  # composition root: favicon + a local static-files mount
├── settings.py             # the remote asset URLs in one place
├── static/
│   └── logo.svg            # a downloaded local asset
└── views/
    ├── styles/
    └── pages/
        └── media.py        # images, links, video and document embeds
```

This app has no data or business rules, so it has no `models/` or `services/` code.

## What it shows

- A favicon set from a URL with `App(favicon=...)`; the page shows a few other candidates.
- Local files served from `app.static("/static", ...)`, next to remote images.
- Internal and external links, video with several sources, and an embedded PDF.

## Where the assets come from

Everything except `static/logo.svg` is loaded from a public URL, so the example needs internet access:

- favicons: the Python logo on Wikimedia Commons, the Python wordmark on python.org and the GNU head
  on gnu.org
- SVG logo: python.org
- photo: picsum.photos
- video (CC0): MDN's interactive-examples CDN
- PDF: PDFObject's embedding sample

## Run it

```console
$ cd examples/media
$ python app.py --dev
```

Open http://127.0.0.1:8000.
