Docker on a machine
===================

One Ubuntu machine runs the app, PostgreSQL, Redis and `Caddy <https://caddyserver.com>`_, which gets the
certificate for your domain and renews it. The same files work on every cloud, on a rented server and on your computer.

.. literalinclude:: code/compose.yaml
   :language: yaml
   :caption: compose.yaml

On your computer
----------------

Write a file ``.env`` next to ``compose.yaml``, and never commit it:

.. code-block:: console

   $ echo "POSTGRES_PASSWORD=$(openssl rand -hex 24)" > .env
   $ echo "RATIONAL_SECRET_KEY=$(openssl rand -hex 32)" >> .env
   $ docker compose up --detach --build --wait

Open https://localhost. The browser warns once, because Caddy signed the certificate for ``localhost`` itself.

The machine
-----------

You need a domain, and an SSH key (``ssh-keygen -t ed25519`` makes one). This script runs on the new machine:

.. literalinclude:: code/machine.sh
   :language: sh
   :caption: machine.sh

**AWS**: ``bash aws/machine.sh``

.. literalinclude:: code/aws/machine.sh
   :language: bash
   :caption: aws/machine.sh

**Azure**: ``bash azure/machine.sh``

.. literalinclude:: code/azure/machine.sh
   :language: bash
   :caption: azure/machine.sh

**Google Cloud**: ``bash gcp/machine.sh``

.. literalinclude:: code/gcp/machine.sh
   :language: bash
   :caption: gcp/machine.sh

Each prints an address. Make a DNS record of type A for your domain with it, and wait until ``ping example.com`` shows
it: Caddy can get a certificate only then.

Release
-------

For the first version and every later one:

.. code-block:: console

   $ export DOCKER_HOST=ssh://ubuntu@example.com DOMAIN=example.com
   $ docker compose up --detach --build --wait

``DOCKER_HOST`` makes the Docker on your computer work on the machine: it sends the files, builds the image there,
migrates the database and replaces the app. The machine needs no copy of the code. ``ssh ubuntu@example.com`` must have
worked once before, so that your computer knows the machine.

* The app is away for some seconds during a release. Browsers try again, and sessions and open pages are in Redis.
* If the migration fails, the command fails. The log says why: ``docker compose logs migrate``.
* The two secrets come from the ``.env`` on your computer. Keep them: the database keeps its first password.

Look after it
-------------

.. code-block:: console

   $ docker compose logs --follow app
   $ docker compose exec -T postgres pg_dump --username guestbook guestbook | gzip > backup.sql.gz
   $ gunzip --stdout backup.sql.gz | docker compose exec -T postgres psql --username guestbook guestbook
   $ docker compose pull --ignore-buildable && docker compose up --detach --build --wait     # newer Caddy, PostgreSQL 17 and Redis 7

* The third command puts a backup into an **empty** database.
* Copy the backups to another place: the machine's disk is the only copy of the data.
* Port 22 is open to everyone, with keys only. If you deploy from one address, allow only that one.
* Ubuntu installs security updates by itself. Restart the machine now and then for a new kernel; the containers start
  again on their own.
