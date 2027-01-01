OpenClonk - Lorry
=================

This repository contains the backend and web-frontend of the package management solution for OpenClonk.



Tests
-----
The tests need the PostgreSQL server binaries (`initdb` and `pg_ctl`). They start their own temporary server, so that no
existing database is used and no configuration is necessary.

With Nix:

    nix develop -c pytest

Or in a virtual environment, with PostgreSQL installed by other means:

    pip install -e ".[test]"
    pytest

Add `--cov=lorryserver --cov-report=term-missing` to see the test coverage.

Tests marked with `xfail` describe known bugs. They start to fail once the bug is fixed; remove the marker then. Use
`--runxfail` to see how they currently fail.

Dependencies
------------
tagify - MIT License - https://github.com/yairEO/tagify