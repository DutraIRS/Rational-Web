Deploying from GitHub Actions
=============================

After every push to ``main``, GitHub tests the app and deploys it with the scripts of this guide. Pull requests
are only tested. If a test, the build or the migration fails, the version that is online stays online.

Copy ``workflows/test.yml`` and **one** of the others to ``.github/workflows/`` of your repository:

.. list-table::
   :header-rows: 1
   :widths: 34 22 22 22

   * -
     - AWS
     - Azure
     - Google Cloud
   * - One server, or serverless
     - ``aws.yml``
     - ``azure.yml``
     - ``gcp.yml``
   * - Static pages and an API
     - ``aws-front.yml``
     - ``azure-front.yml``
     - ``gcp-front.yml``
   * - Docker on a machine
     - ``machine.yml``
     - ``machine.yml``
     - ``machine.yml``

An installable app needs nothing more. For serverless on AWS, let ``aws.yml`` run ``aws/release-lambda.sh``; on Google
Cloud, write ``INSTANCES: 0`` under ``env`` in ``gcp.yml``. Azure keeps the choice of the first release.

Run the scripts that are needed *once* (``data.sh``, ``server.sh``, ``front.sh``, ``machine.sh``) from your computer, and
make the first release from there too. The workflow then needs fewer rights: on AWS those in
``aws/deploy-policy.json``, on Azure *Contributor* for this one resource group, on Google Cloud three roles in the
project and the right to run programs as the app.

.. literalinclude:: code/workflows/test.yml
   :language: yaml
   :caption: test.yml

Let GitHub into the cloud
-------------------------

No password is stored at GitHub. For each run, GitHub signs a statement that says which repository and branch it comes
from, and the cloud answers with access that lasts for an hour or so. One script per cloud says which repository it
believes. What it prints goes into *Settings → Secrets and variables → Actions → Variables* of the repository.

On AWS and Azure the script needs the exact name that GitHub gives your branch, and there are two forms. For a
repository made, renamed or moved **after 15 July 2026** it holds two numbers, which this command fills in:

.. code-block:: console

   $ gh api repos/you/guestbook --jq '"repo:\(.owner.login)@\(.owner.id)/\(.name)@\(.id):ref:refs/heads/main"'

For an older one it is ``repo:you/guestbook:ref:refs/heads/main``. A job with an ``environment:`` has another name
again, which ends in ``:environment:NAME``.

AWS
~~~

.. code-block:: console

   $ bash aws/github.sh repo:you/guestbook:ref:refs/heads/main

Save the role that it prints as the variable ``AWS_ROLE``.

.. literalinclude:: code/aws/github.sh
   :language: bash
   :caption: aws/github.sh

.. literalinclude:: code/workflows/aws.yml
   :language: yaml
   :caption: aws.yml

``aws/deploy-policy.json`` lists what the role may do. Before you use it in an account with other apps, put the names of
your own resources in place of each ``"*"``.

Azure
~~~~~

.. code-block:: console

   $ bash azure/github.sh repo:you/guestbook:ref:refs/heads/main

Save the three lines that it prints as variables.

.. literalinclude:: code/azure/github.sh
   :language: bash
   :caption: azure/github.sh

.. literalinclude:: code/workflows/azure.yml
   :language: yaml
   :caption: azure.yml

Google Cloud
~~~~~~~~~~~~

.. code-block:: console

   $ bash gcp/github.sh "$(gh api repos/you/guestbook --jq .id)"

Save the three lines that it prints as variables.

.. literalinclude:: code/gcp/github.sh
   :language: bash
   :caption: gcp/github.sh

.. literalinclude:: code/workflows/gcp.yml
   :language: yaml
   :caption: gcp.yml

Static pages and an API
-----------------------

The same sign-in, and two releases: first the API, then the pages that call it.

.. literalinclude:: code/workflows/aws-front.yml
   :language: yaml
   :caption: aws-front.yml. The files for Azure and Google Cloud differ in the sign-in and the folder's name.

A machine
---------

A machine knows SSH keys, not GitHub's statement. Make a key for this one purpose, and let it in:

.. code-block:: console

   $ ssh-keygen -t ed25519 -N "" -f deploy-key
   $ ssh-copy-id -f -i deploy-key.pub ubuntu@example.com
   $ gh secret set SSH_KEY < deploy-key
   $ gh secret set POSTGRES_PASSWORD
   $ gh secret set RATIONAL_SECRET_KEY
   $ gh variable set DOMAIN --body example.com
   $ gh variable set SSH_KNOWN_HOSTS --body "$(ssh-keyscan example.com)"
   $ rm deploy-key

The two passwords are those of your ``.env``. Whoever has this key controls the machine, because Docker does.

.. literalinclude:: code/workflows/machine.yml
   :language: yaml
   :caption: machine.yml

Go back
-------

Undo the commit with ``git revert`` and push: the old code is deployed like any other version. **Keep the migration**
that the commit brought. The database remembers its name, and ``rational db upgrade`` fails if the file is gone. To undo
its change too, write a new migration.
