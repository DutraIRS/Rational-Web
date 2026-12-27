Use MongoDB
===========

Rational Web's ``Database`` is for SQL. A MongoDB client needs no adapter: make one for the app, call it in your
services, and close it when the app stops.

.. code-block:: console

   $ pip install pymongo
   $ docker run --detach --publish 27017:27017 mongo:8

.. literalinclude:: code/mongo.py
   :caption: mongo.py

* **One client for the app.** It keeps its own connections and works for all requests.
* **Wait for the driver.** ``AsyncMongoClient`` does not hold up the other visitors while the server answers. The
  synchronous ``MongoClient`` would.
* **Say the types.** A visitor can send JSON where you expect text. In MongoDB ``{"$ne": ""}`` means "anything but
  empty", so an unchecked value can turn a search for one name into a search for all. ``name: str`` and a Pydantic model
  let only text through.
* **Readiness.** ``@app.health.check`` makes ``/_rational/ready`` answer 503 while MongoDB is away
  (:doc:`/health-and-metrics`). At the start the app needs it, because it makes an index: without MongoDB it stops after
  five seconds.
* **Sessions** can stay in memory, or go to Redis (:doc:`workers`). There is no driver for MongoDB.
* **No migrations.** ``rational db`` is for SQL. When a document changes shape, give the new field a default in the
  model, or change the old documents with ``update_many``.

This page's code is tested against MongoDB 8. For a server in the cloud, see :doc:`/deploy/data`.
