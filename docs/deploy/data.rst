Databases, Redis, Kafka and uploads
===================================

An app reaches every server through an address in an environment variable. The address holds the password, so it is a
secret: each cloud keeps it in its own store and gives it to the app when the app starts. On your computer nothing is
set, and the guestbook uses a SQLite file.

.. list-table::
   :header-rows: 1
   :widths: 22 38 40

   * - Variable
     - Read by
     - Without it
   * - ``DATABASE_URL``
     - ``Database(...)`` in ``guestbook.py``
     - a SQLite file
   * - ``REDIS_URL``
     - ``RedisSessionDriver(...)`` in ``app.py``
     - sessions in memory: a deploy signs everyone out
   * - ``RATIONAL_SECRET_KEY``
     - Rational Web itself
     - an error, once something must be signed or encrypted, such as a link to reset a password

PostgreSQL, Redis and the secrets
---------------------------------

One script per cloud makes all three. They are the smallest sizes, without a standby copy: choose larger ones for a
site that must not stop.

.. literalinclude:: code/aws/data.sh
   :language: bash
   :caption: aws/data.sh

An account on AWS's Free plan refuses seven days of backups: write ``--backup-retention-period 1``.

.. literalinclude:: code/azure/data.sh
   :language: bash
   :caption: azure/data.sh

.. literalinclude:: code/gcp/data.sh
   :language: bash
   :caption: gcp/data.sh

.. list-table::
   :header-rows: 1
   :widths: 14 86

   * -
     - The addresses
   * - AWS
     - | ``postgresql+asyncpg://USER:PASSWORD@NAME.ID.REGION.rds.amazonaws.com:5432/DATABASE?ssl=require``
       | ``rediss://NAME.ID.REGION.cache.amazonaws.com:6379/0``
   * - Azure
     - | ``postgresql+asyncpg://USER:PASSWORD@NAME.postgres.database.azure.com:5432/DATABASE?ssl=require``
       | ``rediss://:KEY@NAME.REGION.redis.azure.net:10000/0``
   * - Google Cloud
     - | ``postgresql+asyncpg://USER:PASSWORD@/DATABASE?host=/cloudsql/PROJECT:REGION:NAME``
       | ``redis://ADDRESS:6379/0``

* ``ssl=require`` encrypts the connection. The word is ``ssl``: asyncpg does not know ``sslmode``.
* Cloud SQL is reached through a socket that Cloud Run puts under ``/cloudsql``, and Google encrypts what goes through
  it. Memorystore's traffic stays in your network, without encryption.
* A password with ``@``, ``/``, ``:`` or ``%`` must be written percent-encoded (``urllib.parse.quote``). The scripts
  make passwords of digits and letters, and encode the ``/`` in the key that Azure makes.
* **Who can reach them.** On AWS: your network. On Google Cloud: Redis from your network, and the database for an
  account with the role *Cloud SQL Client*. On Azure: PostgreSQL from every service inside Azure, also
  of other customers, and Redis from the whole internet, so the password and the key are what protects them. Close that with a virtual network and private endpoints before you keep
  personal data there.
* **Serverless choices of AWS and Azure that do not work here**: ElastiCache Serverless and the *OSS cluster* policy of
  Azure Managed Redis spread the keys over several servers, which ``RedisSessionDriver`` does not support.

**Connections.** One instance opens up to 15 connections (SQLAlchemy keeps 5 and adds 10 when busy). Multiply by the
number of instances and compare with what the database allows; ``Database(url, pool_size=3, max_overflow=2)`` opens
fewer.

**Backups.** The scripts keep daily backups on for all three databases. Restore one to a new database once, before you
need it.

**Change a secret.** Save the new value, then deploy again: an app reads its secrets only when it starts.

.. code-block:: console

   $ source azure/settings.sh     # on Azure, for $NAME
   $ aws secretsmanager put-secret-value --secret-id guestbook/database-url --secret-string "$NEW"
   $ az keyvault secret set --vault-name $NAME --name database-url --value "$NEW"
   $ printf %s "$NEW" | gcloud secrets versions add guestbook-database-url --data-file -

On Google Cloud, also write the new version's number in ``gcp/release.sh``. To change ``RATIONAL_SECRET_KEY`` without
making the old signatures invalid, see :doc:`/batteries/secrets-and-cookies`.

Migrations
----------

``python -m rational db revision app.py -m "add likes" --autogenerate`` writes a migration, and you commit it
(:ref:`migrations`). Each release script runs it in the cloud, next to the database, before the new version starts:
a task of Amazon ECS, a job of Container Apps, or a job of Cloud Run.

MongoDB
-------

:doc:`/howto/mongodb` has the code. It reads ``MONGODB_URL``, a secret like the others.

* **MongoDB Atlas** runs on all three clouds: ``mongodb+srv://USER:PASSWORD@HOST.mongodb.net/?retryWrites=true&w=majority``.
  It accepts only addresses on its access list, and a container's address changes: give the app a fixed one through
  the cloud's NAT gateway, or connect the networks.
* **Amazon DocumentDB** answers inside your network only. Put `AWS's certificates
  <https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem>`_ in the image:
  ``mongodb://USER:PASSWORD@HOST:27017/?tls=true&tlsCAFile=global-bundle.pem&replicaSet=rs0&retryWrites=false``.
* **Azure DocumentDB**: copy the address that ``az documentdb mongocluster list-connection-strings`` prints, with
  ``retrywrites=false``.
* **Firestore with MongoDB compatibility**: copy the address that the console shows, with ``retryWrites=false`` and
  ``loadBalanced=true``.

The last three are not MongoDB. They answer the same calls, but not all of them: run your tests against the one
you choose.

Kafka
-----

:doc:`/howto/kafka` has the code. Only its ``SETTINGS`` change. For **Amazon MSK** with a user name and a password::

    from aiokafka.helpers import create_ssl_context

    SETTINGS = {
        "bootstrap_servers": os.environ["KAFKA_BOOTSTRAP"],  # port 9096
        "security_protocol": "SASL_SSL",
        "ssl_context": create_ssl_context(),
        "sasl_mechanism": "SCRAM-SHA-512",
        "sasl_plain_username": os.environ["KAFKA_USER"],
        "sasl_plain_password": os.environ["KAFKA_PASSWORD"],
    }

For **Azure Event Hubs**, which speaks Kafka from the plan *Standard* upwards::

    SETTINGS = {
        "bootstrap_servers": "NAME.servicebus.windows.net:9093",
        "security_protocol": "SASL_SSL",
        "ssl_context": create_ssl_context(),
        "sasl_mechanism": "PLAIN",
        "sasl_plain_username": "$ConnectionString",  # this very word
        "sasl_plain_password": os.environ["EVENT_HUBS_CONNECTION"],
        "connections_max_idle_ms": 180_000,  # Azure closes a connection after 240 quiet seconds
    }

**MSK Serverless** and **Google's Managed Service for Apache Kafka** take no password but a token that lasts for a
short time. Give aiokafka an object that fetches one (``"sasl_mechanism": "OAUTHBEARER"`` and
``"sasl_oauth_token_provider"``), with AWS's package ``aws-msk-iam-sasl-signer-python`` or Google's own example.

A program that reads from Kafka runs all the time and answers no visitors. Run it as a second container of the same
image, with another command and at least one instance. Before you rent a Kafka cluster, which always runs: for work that
only your own app does later, :doc:`/batteries/jobs` needs no more than the Redis you have.

GraphQL
-------

A GraphQL API is one more address of the app (:doc:`/howto/graphql`), so there is nothing to set up. For the static
pages, choose an address below ``/api``, which is what their hosts pass on.

Uploads
-------

A container loses its files when it stops. Keep uploads in the cloud's file store (:doc:`/uploads`):

* **AWS**: ``S3Storage("my-bucket", region="us-east-1")``. It reads its key from ``AWS_ACCESS_KEY_ID`` and
  ``AWS_SECRET_ACCESS_KEY`` only and does not use the role of an ECS task, so make an IAM user that may use this one
  bucket, and keep its key with the other secrets.
* **Google Cloud**: Cloud Storage answers the same calls. ``gcloud storage hmac create`` makes the key::

      S3Storage(
          "my-bucket",
          region="auto",
          endpoint_url="https://storage.googleapis.com",
          access_key=os.environ["STORAGE_KEY"],
          secret_key=os.environ["STORAGE_SECRET"],
      )

* **Azure**: Blob Storage does not answer S3 calls. Put a file share of Azure Files in the container app and use
  ``LocalStorage`` with its folder.
* **A machine**: a volume in ``compose.yaml``, and ``LocalStorage`` with its folder.
