"""Shared fixtures.

The models use PostgreSQL-specific types, so the tests run against a real PostgreSQL server. A temporary one is
started when the first test needs it. It only listens on a unix socket in a temporary directory, so that no existing
database can be touched.
"""
import io
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import uuid
import xml.etree.ElementTree as ElementTree

import flask_login
import pytest

SSO_ENDPOINT = "https://sso.example.com/login"
SSO_SECRET = "test sso secret"
DESCRIPTION = "A description that is long enough to satisfy the minimum length."

# Values for IDs in URLs: one that is not a UUID, and one that does not exist.
UNKNOWN_IDS = ["invalid", uuid.UUID(int=1).hex]

# Not below pytest's own temporary directory, as the length of unix socket paths is limited.
_base_dir = pathlib.Path(tempfile.mkdtemp(prefix="lorry-"))


def pytest_configure(config):
	"""The application reads its config on import, so it has to exist before any test module is imported."""
	config.add_cleanup(lambda: shutil.rmtree(_base_dir, ignore_errors=True))
	resources = _base_dir / "resources"
	resources.mkdir()
	config_file = _base_dir / "config.py"
	write_config(
		config_file,
		TESTING=True,
		DEBUG=False,
		SECRET_KEY=b"test",
		SQLALCHEMY_DATABASE_URI="postgresql://lorry@/postgres?host={}".format(_base_dir),
		CACHE_TYPE="SimpleCache",
		CACHE_DEFAULT_TIMEOUT=60,
		OWN_HOST="lorry.example.com",
		RESOURCES_PATH=str(resources),
		ALLOWED_FILE_EXTENSIONS=("ocs", "ocf", "ocd"),
		SSO_ENDPOINT=SSO_ENDPOINT,
		SSO_HMAC_SECRET=SSO_SECRET,
		WTF_CSRF_ENABLED=False,
	)
	os.environ["LORRY_CONFIG"] = str(config_file)


def write_config(path, **settings):
	path.write_text("\n".join("{} = {!r}".format(*item) for item in settings.items()))


def _find_postgres_binary(name):
	path = shutil.which(name)
	if path:
		return path
	# Debian and Ubuntu do not add the server binaries to the PATH.
	candidates = sorted(pathlib.Path("/usr/lib/postgresql").glob("*/bin/" + name))
	if candidates:
		return str(candidates[-1])
	pytest.fail("The tests need the PostgreSQL server binaries, but '{}' was not found.".format(name), pytrace=False)


@pytest.fixture(scope="session")
def database():
	"""Runs the PostgreSQL server."""
	initdb, pg_ctl = _find_postgres_binary("initdb"), _find_postgres_binary("pg_ctl")
	data = str(_base_dir / "data")
	options = "-c listen_addresses='' -c unix_socket_directories='{}' -c fsync=off -c timezone=UTC".format(_base_dir)
	subprocess.run([initdb, "-D", data, "-U", "lorry", "-A", "trust", "-E", "UTF8", "--locale=C", "--no-sync"],
					check=True, stdout=subprocess.DEVNULL)
	subprocess.run([pg_ctl, "-D", data, "-w", "-l", str(_base_dir / "postgres.log"), "-o", options, "start"],
					check=True, stdout=subprocess.DEVNULL)
	try:
		from lorryserver.db.init_database import init_database
		init_database()
		yield
	finally:
		subprocess.run([pg_ctl, "-D", data, "-m", "immediate", "stop"], stdout=subprocess.DEVNULL)


@pytest.fixture
def app(database):
	"""The application with an empty database, cache and file storage."""
	from lorryserver import app as lorry
	from lorryserver.db import models

	with lorry.app_context():
		for table in reversed(models.db.metadata.sorted_tables):
			models.db.session.execute(table.delete())
		models.db.session.commit()
	_get_cache().clear()
	resources = pathlib.Path(lorry.config["RESOURCES_PATH"])
	shutil.rmtree(resources)
	resources.mkdir()
	lorry.test_client_class = flask_login.FlaskLoginClient
	return lorry


def _get_cache():
	# "lorryserver.app" as an attribute is the Flask object and not the module.
	return sys.modules["lorryserver.app"].cache


@pytest.fixture
def clear_cache():
	"""Package queries are cached. Call this to make changes visible before the cache times out."""
	return _get_cache().clear


@pytest.fixture
def client(app):
	"""A browser that is not logged in."""
	return app.test_client()


@pytest.fixture
def make_user(app):
	from lorryserver.db import models
	counter = iter(range(1000, 2000))

	def make(name="Wipf", is_moderator=False):
		with app.app_context():
			user = models.User(name=name, external_id=next(counter), is_moderator=is_moderator)
			models.db.session.add(user)
			models.db.session.commit()
			# Load all values again, so that they are still available without a session.
			models.db.session.refresh(user)
			return user
	return make


@pytest.fixture
def login(app):
	"""Returns a function that returns a browser in which the given user is logged in."""
	return lambda user: app.test_client(user=user)


@pytest.fixture
def user(make_user):
	return make_user()


@pytest.fixture
def user_client(user, login):
	return login(user)


@pytest.fixture
def moderator_client(make_user, login):
	return login(make_user("Moderator", is_moderator=True))


@pytest.fixture
def make_package(app, user):
	"""Creates a package directly in the database and returns its ID."""
	from lorryserver.db import models
	from werkzeug.datastructures import FileStorage

	def make(title="Caedes", owner=None, tags=(), files=None, dependencies=(), **kwargs):
		with app.app_context():
			tag_objects = [models.Tag.query.filter_by(title=t).first() or models.Tag(title=t) for t in tags]
			kwargs.setdefault("author", "Wipf")
			kwargs.setdefault("description", DESCRIPTION)
			package = models.Package(title=title, owner=(owner or user).id, tags=tag_objects, **kwargs)
			package.update_search_text()
			models.db.session.add(package)
			for filename, content in (files or {}).items():
				resource = models.Resource()
				resource.init_from_file_storage(filename, FileStorage(io.BytesIO(content)))
				package.resources.append(resource)
			for dependency in dependencies:
				package.dependencies.append(models.PackageDependencies(get_package(dependency)))
			models.db.session.commit()
			return package.id.hex
	return make


@pytest.fixture
def count_queries(app):
	"""Returns a function that counts the SQL queries during a request."""
	import sqlalchemy
	from lorryserver.db import models
	with app.app_context():
		engine = models.db.engine

	def do_count(client, path):
		queries = []

		def on_execute(connection, cursor, statement, *args):
			queries.append(statement)
		sqlalchemy.event.listen(engine, "before_cursor_execute", on_execute)
		try:
			assert client.get(path).status_code == 200
		finally:
			sqlalchemy.event.remove(engine, "before_cursor_execute", on_execute)
		return len(queries)
	return do_count


@pytest.fixture
def break_database(app, monkeypatch):
	"""Returns a function that makes all following queries fail. Requests get an error page instead of an exception."""
	import sqlalchemy
	from lorryserver.db import models
	with app.app_context():
		engine = models.db.engine

	def on_execute(*args):
		raise sqlalchemy.exc.OperationalError("SELECT", {}, Exception("connection lost"))

	def do_break():
		monkeypatch.setitem(app.config, "PROPAGATE_EXCEPTIONS", False)
		sqlalchemy.event.listen(engine, "before_cursor_execute", on_execute)
	yield do_break
	if sqlalchemy.event.contains(engine, "before_cursor_execute", on_execute):
		sqlalchemy.event.remove(engine, "before_cursor_execute", on_execute)


def get_package(package_id):
	"""Needs an application context."""
	from lorryserver.db import models
	return models.db.session.get(models.Package, uuid.UUID(package_id))


def upload_form(files=None, **fields):
	"""The data that a browser sends for the upload form."""
	form = dict(title="Caedes", author="", description=DESCRIPTION, long_description="", tags="", dependencies="",
				delete_entry="")
	form.update(fields)
	form["files"] = [(io.BytesIO(content), name) for name, content in (files or {}).items()]
	return form


def stored_files(app):
	return sorted(p.name for p in pathlib.Path(app.config["RESOURCES_PATH"]).rglob("*") if p.is_file())


def parse_xml(response):
	assert response.status_code == 200
	assert response.mimetype == "text/xml"
	root = ElementTree.fromstring(response.data)
	# The game expects this name.
	assert root.tag == "root"
	return root
