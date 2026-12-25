What is stable
==============

This page says which parts of Rational Web you can build on, and what happens when one of them has to change.

**The API has been frozen since version 0.7.0b2**, and 1.0 will have the same one. Until 1.0, new versions fix bugs
and may add things, and a name that must go is deprecated first, as below. The difference with 1.0: if the beta shows
that something cannot stay, its old form goes in 1.0 and does not wait for six months. :doc:`upgrading` will list
each one.

What is covered
---------------

* Every name that ``rational`` exports, and every name in the :doc:`api`.
* The arguments they take: their names, their order where they can be passed by position, and their defaults.
* The commands and options of :doc:`cli`, and the environment variables that the docs name.
* What the docs say these things do.

What is not
-----------

These can change in any release. Do not build on them:

* **How the browser and the server talk**: the event protocol, the paths under ``/_rational/``, handler ids and the
  ``data-rw-*`` attributes, except the four for themes in :doc:`styling`.
* **The HTML of the built-in components**: their elements, class names and generated ids. Find things in a test by
  their text, label or role, as :class:`~rational.testing.PageView` does.
* **What is kept in a store**: sessions, page snapshots, jobs and bus messages. Upgrade all workers together. Tables
  that you migrate yourself are different: a change to one is listed in :doc:`upgrading`.
* **Names that are not in the reference**, those that start with an underscore, and modules you have to look for in the
  source. Some classes in the reference have methods that it leaves out, because the framework calls them itself.
* **The wording** of error messages, log lines and the built-in texts. The ``code`` of an error and the keys of the
  texts in :doc:`i18n` are covered.
* **Type annotations** may become more exact. Your code runs as before; a type checker may find more.

If you need one of these, `open an issue <https://github.com/DutraIRS/Rational-Web/issues>`_: it may be worth making
public.

When something has to change
----------------------------

From 1.0 on, versions follow `Semantic Versioning <https://semver.org/>`_:

* A **patch** version (1.2.0 to 1.2.1) fixes bugs.
* A **minor** version (1.2 to 1.3) adds things and may deprecate some. Your code keeps working.
* A **major** version (1 to 2) may remove what was deprecated.

A deprecated name works as before until the next major version, and for at least six months. Using it raises a
``DeprecationWarning`` that names the replacement. It is also listed in the changelog, under "Deprecated", and in
:doc:`upgrading`.

There is one exception. If something can only be made safe by breaking it, a security fix may do so in any version. The
changelog then says so first, under "Security".

To find deprecated names in your app before they go, turn the warnings into errors in your tests:

.. code-block:: toml

   # pyproject.toml
   [tool.pytest.ini_options]
   filterwarnings = ["error::DeprecationWarning"]
