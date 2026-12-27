Send and read events with Kafka
===============================

Use Kafka when other programs must learn what happened in your app, each at its own pace. For work that only your app
does later, such as sending an email, :doc:`/batteries/jobs` is simpler.

.. code-block:: console

   $ pip install aiokafka
   $ docker run --detach --publish 9092:9092 apache/kafka:4.3.2
   $ python kafka_orders.py --dev      # the app
   $ python kafka_orders.py read       # the program that reads, in another terminal

.. literalinclude:: code/kafka_orders.py
   :caption: kafka_orders.py

* **One producer for the app**, made when the app starts and stopped with it. Stopping sends what still waits.
* **``send_and_wait``** returns when Kafka has the message, so the visitor sees "Ordered" only when that is true. If
  Kafka is away, the handler fails and the visitor sees an error.
* **The key** decides the partition. Messages with the same key are read in the order they were sent.
* **The reader is a program of its own**, not a background task of a page: it must run when nobody visits.
* **At least once.** The reader confirms a message after the work. If it stops in between, the message comes again, so
  the work must allow that: remember the number of the order, for example.
* **A message nobody can read.** ``Order.model_validate_json`` raises an error for one, and the reader stops there. In a
  real program, log it, put it aside, and go on.

If you save to a database *and* send to Kafka, one can fail after the other worked. Save the event in a table in the
same transaction, and let a job send it.

This page's code is tested against Kafka 4. For a server in the cloud, see :doc:`/deploy/data`.
