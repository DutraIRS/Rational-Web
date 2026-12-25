# Marketplace

A small shop: a searchable catalog, a cart that follows you across pages and tabs, a checkout that
can't oversell, payments with Stripe, and order history.

```
marketplace/
├── app.py                    # composition root: App, pages, service, startup hooks
├── settings.py               # settings from the environment (DATABASE_URL, Stripe's keys)
├── models/
│   ├── database.py           # engine + declarative base
│   ├── product.py            # the Product table, ProductOut, sort options
│   ├── order.py              # Order, OrderLine (prices copied), OrderOut, CheckoutForm
│   ├── money.py              # integer cents -> "$12.90"
│   └── account.py            # the sign-in form
├── services/
│   ├── shop.py               # ShopService: search, checkout transaction, orders (+ JSON API)
│   ├── payments.py           # Stripe Checkout and its webhook
│   ├── orders.py             # confirming and cancelling an order, once
│   └── seed.py               # the demo catalog
└── views/
    ├── styles/
    │   ├── theme.py          # the brand: the modern preset with the shop's orange
    │   ├── layout.py         # header and page frame
    │   ├── catalog.py        # product tiles
    │   └── cart.py           # cart lines and summary
    ├── components/
    │   ├── cart.py           # CartAware: the session-scoped cart, as a mixin
    │   ├── header.py         # brand, navigation, live cart count
    │   ├── shell.py          # page layout
    │   └── product_card.py   # product tile with stock badge and "Add to cart"
    └── pages/
        ├── catalog.py        # / (search, category, sort) and /products/{product_id}
        ├── checkout.py       # /cart
        └── account.py        # /login and /orders
```

## What it shows

- **A brand theme:** `views/styles/theme.py` customizes a preset with `with_colors(...)`, for light and dark.
- **Session-scoped state:** the cart is `State(scope="session")` on a mixin. Every component that
  inherits `CartAware` shares it, and the header's count updates the moment a card adds a product.
  Other tabs catch up on their next interaction.
- **Search as you type:** a debounced `on_input` runs a real query with bound parameters.
- **A checkout that can't oversell:** stock is checked and decremented in one transaction; if someone
  else bought the last item, the order is rolled back and the cart explains why.
- **Payments with Stripe Checkout:** only Stripe's signed webhook confirms an order; an order has one payment page,
  so it cannot be paid twice; one that is not paid in an hour gives its stock back.
- **Money as integer cents** and order lines that copy name and price, so history never changes.
- **No N+1 queries:** relationships use `lazy="raise"`, and orders load their lines with `selectinload`.
- **The cart survives sign-in:** `session.login()` rotates the session id (against session fixation)
  but keeps the session's data.

## Run it

```console
$ pip install "rational[db]"
$ cd examples/marketplace
$ python app.py --dev
```

Try opening the shop in two tabs, add items in one, then interact with the other.

The shop takes no payment until you give it Stripe's **test** keys. Stripe cannot reach your machine, so its
[command-line tool](https://docs.stripe.com/stripe-cli) passes the webhooks on:

```console
$ stripe listen --all-snapshot --forward-to localhost:8000/stripe/webhook     # prints the webhook secret, whsec_...
$ export STRIPE_SECRET_KEY=sk_test_... STRIPE_WEBHOOK_SECRET=whsec_...
$ python app.py --dev
```

An older copy of the shop left a `market.db` without the new column: delete the file, and it is made again.

Pay with the card `4242 4242 4242 4242`, any later date and any code. On a real site, also set `SITE_URL` to its
https address, and add `https://your-site/stripe/webhook` as a webhook endpoint at Stripe, with the four
`checkout.session.*` events that `services/payments.py` handles.
