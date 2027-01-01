OpenClonk - Lorry
=================

This repository contains the backend and web-frontend of the package management solution for OpenClonk.



Tests
-----
    nix develop -c pytest

The tests start their own temporary PostgreSQL server, so that no existing database is used and no configuration is
necessary.

Add `--cov=lorryserver --cov-report=term-missing` to see the test coverage.

Tests marked with `xfail` describe known bugs. They start to fail once the bug is fixed; remove the marker then. Use
`--runxfail` to see how they currently fail.

Dependencies
------------
tagify - MIT License - https://github.com/yairEO/tagify