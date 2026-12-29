Search engines and link previews
================================

:class:`~rational.seo.Seo` gives every page what search engines and link previews read, and
serves ``/sitemap.xml`` and ``/robots.txt``::

    from rational.seo import Seo, structured

    Seo(app, site_url="https://shop.example", site_name="Shop", image="/assets/preview.png",
        twitter="@shop", disallow=["/admin"])

    @app.page("/{lang}/products/{slug}.html", paths=PRODUCT_PATHS)
    class Product(Page):
        slug: str

        def mount(self):
            self.product = load_product(self.lang, self.slug)
            self.title = self.product.name
            self.description = self.product.summary
            self.image = self.product.photo_url
            self.alternates = {lang: f"/{lang}/products/{self.slug}.html" for lang in LANGUAGES}
            self.structured_data = structured("Product", name=self.product.name)

* Each page gets a canonical URL (``canonical`` overrides it), Open Graph and Twitter tags from its
  ``title``, ``description`` and ``image``, ``hreflang`` links from ``alternates`` and its
  ``structured_data`` as JSON-LD. ``noindex = True`` asks search engines to leave a page out.
* ``og_type`` says what the page is: ``"website"``, or ``"article"`` for a post or a news item. An article also takes
  ``published_time`` and ``modified_time``.
* ``/sitemap.xml`` lists every page anyone may see: not ``noindex`` pages or pages that need
  sign-in, and parameter routes through their ``paths=``. A static export writes both files.
* ``last_change=`` adds to the sitemap when a page last changed (``<lastmod>``), which search engines use to decide what to
  read again. It is a function, which may be ``async``, from a page's URL to a ``date``, a ``datetime`` or ``None``::

      async def last_change(url: str) -> datetime | None:
          return await posts.changed_at(url.removeprefix("/posts/")) if url.startswith("/posts/") else None

      Seo(app, site_url="https://shop.example", last_change=last_change)

  It runs once for each URL, at most once a minute. A ``datetime`` without a time zone is written as its day. Give the
  time of the last real change: Google uses the dates of a site only if they are always right.
* A ``{lang}`` path parameter sets the page's language (``<html lang>``), so translated sites need
  no extra prop.
