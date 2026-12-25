Marketplace
===========

A shop: a searchable catalog, a cart that follows you across pages and tabs, a checkout that
can't oversell, payments with Stripe, and order history.

.. code-block:: text

   marketplace/
   ├── app.py            # composition root
   ├── settings.py       # DATABASE_URL, shop name, Stripe's keys
   ├── models/           # database.py, product.py, order.py, account.py, money.py
   ├── services/         # shop.py (ShopService), payments.py (Stripe), orders.py, seed.py
   └── views/
       ├── components/   # cart.py (CartAware), header, shell, product_card
       ├── pages/        # catalog.py, checkout.py, account.py
       └── styles/

1. Money and history
--------------------

.. literalinclude:: ../../examples/marketplace/models/money.py
   :caption: models/money.py

Prices are integer cents. Order lines copy the product's name and price, so an order never
changes when the catalog does. ``lazy="raise"`` turns an accidental lazy load (the N+1 query
problem) into an immediate error.

2. A cart in the session
------------------------

.. literalinclude:: ../../examples/marketplace/views/components/cart.py
   :pyobject: CartAware

``State(scope="session")`` lives in the browser session on the server, shared by every
component that inherits ``CartAware``: the header, the product cards, the cart page. When a card
adds a product, the header's count updates in the same response. Other tabs catch up on their
next interaction.

.. literalinclude:: ../../examples/marketplace/views/components/header.py
   :pyobject: ShopHeader

3. Search as you type
---------------------

.. literalinclude:: ../../examples/marketplace/views/pages/catalog.py
   :pyobject: Catalog

4. A checkout that can't oversell
---------------------------------

.. literalinclude:: ../../examples/marketplace/services/shop.py
   :pyobject: ShopService.checkout

Stock is checked and decremented inside one transaction. If any line fails, *nothing* is
written. ``with_for_update()`` locks the products until the end, so two customers cannot both read "1 left" (SQLite
lets one transaction write at a time and ignores it). The cart page turns that ``RemoteError`` into a friendly message:

.. literalinclude:: ../../examples/marketplace/views/pages/checkout.py
   :pyobject: CartPage.place_order

5. Taking the money
-------------------

Without keys the shop takes no payment, and an order is confirmed as it is placed. With Stripe's test keys the
customer pays on Stripe's page:

.. code-block:: console

   $ export STRIPE_SECRET_KEY=sk_test_...
   $ stripe listen --all-snapshot --forward-to localhost:8000/stripe/webhook     # prints the webhook secret
   $ export STRIPE_WEBHOOK_SECRET=whsec_...
   $ python app.py --dev

Pay with the card ``4242 4242 4242 4242``, any later date and any code.

.. literalinclude:: ../../examples/marketplace/services/payments.py
   :pyobject: Payments

The order is placed first, and its stock set aside, so nobody pays for something that has just been sold. Three
things keep the money and the orders in step:

* **Only the webhook confirms an order.** Coming back to ``/orders?placed=7`` proves nothing, because anybody can type
  that address. Stripe signs its webhooks, and ``rational.stripe`` refuses a forged one before the handler runs.
* **An order has one payment page.** The idempotency key makes Stripe answer "Pay now" with the page it already
  opened for the order, so it cannot be paid twice.
* **An order nobody pays gives its stock back.** The page closes after an hour, and Stripe says so with
  ``checkout.session.expired``. If the server stops between placing an order and making its page, Stripe has nothing to
  report. A job cancels those orders after the same hour. It leaves an order with a page alone, since it may be paid
  and the webhook late.

Stripe may send an event twice, or late. Each change looks at the order's status in its ``WHERE``, so it happens once,
and a paid order is never cancelled:

.. literalinclude:: ../../examples/marketplace/services/orders.py
   :pyobject: cancel_order

The customer is often back before the webhook. The orders page says that the payment is being confirmed, and looks
again in a background task; the ``State`` it assigns updates the open page:

.. literalinclude:: ../../examples/marketplace/views/pages/account.py
   :pyobject: Orders.wait_for_payment
