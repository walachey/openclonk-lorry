import hashlib
import json
import re
import threading
import uuid

import markupsafe
import pytest

from conftest import UNKNOWN_IDS, get_package, stored_files, upload_form
from sqlalchemy.exc import DataError
from lorryserver.db import models


def sha1(content):
	return hashlib.sha1(content).hexdigest()


def tagify(*values):
	"""The format in which the tagify library submits its input fields."""
	return json.dumps([dict(value=v) for v in values])


def submit(client, package_id=None, **kwargs):
	return client.post("/upload/" + package_id if package_id else "/upload", data=upload_form(**kwargs))


def upload(client, package_id=None, **kwargs):
	"""Expects success. Returns the ID of the package, or None if it was deleted."""
	response = submit(client, package_id, **kwargs)
	assert response.status_code == 302, response.text
	prefix, _, package_id = response.location.rpartition("/")
	return package_id if prefix == "/uploads" else None


def rejected(client, package_id=None, **kwargs):
	"""Expects that the form is shown again. Returns the page."""
	response = submit(client, package_id, **kwargs)
	assert response.status_code == 200
	return response.text


@pytest.fixture
def read(app):
	"""Returns the current state of a package."""
	def do_read(package_id):
		with app.app_context():
			package = get_package(package_id)
			if package is None:
				return None
			return dict(
				title=package.title, author=package.author, owner=package.owner, description=package.description,
				long_description=package.long_description, modified=package.modification_date,
				tags=sorted(t.title for t in package.tags),
				files={r.original_filename: r.sha1 for r in package.resources},
				file_ids={r.original_filename: r.id.hex for r in package.resources},
				dependencies=sorted(d.dependency_id.hex for d in package.dependencies))
	return do_read


@pytest.fixture
def count(app):
	def do_count(model):
		with app.app_context():
			return model.query.count()
	return do_count


class TestPermissions:
	def test_needs_login(self, client, make_package):
		for path in ("/upload", "/upload/" + make_package()):
			assert client.get(path).status_code == 401
			assert client.post(path, data=upload_form(files={"A.ocs": b"a"})).status_code == 401

	def test_other_users_can_not_edit(self, make_user, login, make_package, read):
		package_id = make_package()
		before = read(package_id)
		other = login(make_user("Other"))
		assert other.get("/upload/" + package_id).status_code == 403
		assert other.post("/upload/" + package_id, data=upload_form(title="Changed")).status_code == 403
		assert other.post("/upload/" + package_id, data=upload_form(delete_entry="Caedes")).status_code == 403
		assert read(package_id) == before

	def test_moderators_can_edit(self, user, moderator_client, make_package, read):
		package_id = make_package(files={"A.ocs": b"a"})
		upload(moderator_client, package_id, title="Changed", author="Someone")
		package = read(package_id)
		assert (package["title"], package["author"], package["owner"]) == ("Changed", "Someone", user.id)

	@pytest.mark.parametrize("package_id", UNKNOWN_IDS)
	def test_unknown_package(self, user_client, package_id):
		assert user_client.get("/upload/" + package_id).status_code == 400

	def test_csrf_protection(self, app, user_client, monkeypatch, count):
		monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", True)
		rejected(user_client, files={"A.ocs": b"a"})
		assert count(models.Package) == 0


class TestCreate:
	def test_form(self, user_client):
		page = user_client.get("/upload").text
		assert 'value="Wipf"' in page

	def test_create(self, app, user, user_client, read):
		package_id = upload(user_client, title="Caedes", long_description="Long", files={"Caedes.ocs": b"a", "Objects.ocd": b"b"})
		package = read(package_id)
		assert package["title"] == "Caedes"
		assert package["long_description"] == "Long"
		assert package["owner"] == user.id
		assert package["files"] == {"Caedes.ocs": sha1(b"a"), "Objects.ocd": sha1(b"b")}
		assert stored_files(app) == sorted([sha1(b"a"), sha1(b"b")])

	def test_author(self, user_client, moderator_client, read):
		files = {"A.ocs": b"a"}
		assert read(upload(user_client, author="Faked", files=files))["author"] == "Wipf"
		assert read(upload(moderator_client, author="Someone", files=files))["author"] == "Someone"

	@pytest.mark.parametrize("filename, tag", [("A.ocs", ".scenario"), ("A.ocf", ".scenario"), ("A.ocd", ".objects")])
	def test_automatic_tags(self, user_client, read, filename, tag):
		assert read(upload(user_client, files={filename: b"a"}))["tags"] == [tag]

	def test_tags(self, user_client, read, count):
		files = {"A.ocs": b"a"}
		first = upload(user_client, tags=tagify("Team Melee", "melee", "MELEE", "x"), files=files)
		# Normalized, without duplicates, and too short ones are ignored.
		assert read(first)["tags"] == [".scenario", "melee", "team-melee"]
		upload(user_client, tags=tagify("melee"), files=files)
		assert count(models.Tag) == 3

	@pytest.mark.xfail(reason="Known bug: dependencies are only saved when updating a package")
	def test_dependencies(self, user_client, make_package, read):
		library = make_package("Library")
		package_id = upload(user_client, dependencies=tagify(library + " Library"), files={"A.ocs": b"a"})
		assert read(package_id)["dependencies"] == [library]

	def test_filename_is_sanitized(self, app, user_client, read):
		package_id = upload(user_client, files={"../../My File.ocs": b"a"})
		assert list(read(package_id)["files"]) == ["My_File.ocs"]
		assert stored_files(app) == [sha1(b"a")]

	@pytest.mark.parametrize("filenames", [
		pytest.param(["戦争.ocs"], marks=pytest.mark.xfail(reason="Known bug: only the extension is left of the name")),
		pytest.param(["戦争.ocs", "平和.ocs"], marks=pytest.mark.xfail(reason="Known bug: only the extension is left of both names")),
		pytest.param(["Ä B.ocs", "A_B.ocs"], marks=pytest.mark.xfail(reason="Known bug: only one file is kept for each resulting name")),
	])
	def test_files_are_not_silently_lost(self, user_client, read, filenames):
		"""Either reject them or store all of them with a usable name."""
		contents = {name: name.encode() for name in filenames}
		response = user_client.post("/upload", data=upload_form(files=contents))
		if response.status_code == 302:
			files = read(response.location.rpartition("/")[2])["files"]
			assert sorted(files.values()) == sorted(sha1(c) for c in contents.values())
			assert all(re.fullmatch(r".+\.ocs", name) for name in files)

	@pytest.mark.xfail(reason="Known bug: accepted by the form, but then rejected by the upload route")
	def test_upper_case_extension(self, user_client, read):
		assert read(upload(user_client, files={"A.OCS": b"a"}))["tags"] == [".scenario"]

	@pytest.mark.parametrize("fields", [
		pytest.param(dict(tags="melee, race"),
						marks=pytest.mark.xfail(reason="Known bug: tags that are not JSON", raises=json.JSONDecodeError)),
		pytest.param(dict(tags='["melee"]'),
						marks=pytest.mark.xfail(reason="Known bug: tags that are not objects", raises=TypeError)),
		pytest.param(dict(tags='{"a": 1}'),
						marks=pytest.mark.xfail(reason="Known bug: tags that are not a list", raises=TypeError)),
		pytest.param(dict(tags=tagify("a" * 33)),
						marks=pytest.mark.xfail(reason="Known bug: tags that are too long", raises=DataError)),
		pytest.param(dict(dependencies="Library"),
						marks=pytest.mark.xfail(reason="Known bug: dependencies that are not JSON", raises=json.JSONDecodeError)),
		pytest.param(dict(title="NUL\0character"),
						marks=pytest.mark.xfail(reason="Known bug: NUL characters", raises=ValueError)),
		pytest.param(dict(description=None),
						marks=pytest.mark.xfail(reason="Known bug: missing fields", raises=AttributeError)),
	])
	def test_malformed_input(self, user_client, fields):
		form = upload_form(files={"A.ocs": b"a"}, **fields)
		form = {name: value for name, value in form.items() if value is not None}
		assert user_client.post("/upload", data=form).status_code in (200, 302, 400)

	def test_dependency_suggestions(self, user_client, make_package):
		title = 'Öl & "Gold" <3'
		package_id = make_package(title)
		whitelist = re.search(r"whitelist:\s*(\[.*\]), enforceWhitelist", user_client.get("/upload").text).group(1)
		assert json.loads(whitelist) == [dict(value="{} {}".format(package_id, title))]

	def test_line_breaks_are_removed_from_description(self, user_client, read):
		package_id = upload(user_client, description="a" * 30 + "\r\n" + "b" * 30, files={"A.ocs": b"a"})
		assert read(package_id)["description"] == "a" * 30 + "b" * 30

	def test_shows_up_in_list(self, user_client, client, clear_cache):
		assert "Caedes" not in client.get("/").text
		upload(user_client, files={"A.ocs": b"a"})
		clear_cache()
		assert "Caedes" in client.get("/").text

	@pytest.mark.parametrize("fields", [
		dict(title="ab"),
		dict(title="a" * 65),
		dict(description="a" * 49),
		dict(description="a" * 151),
		# Line breaks do not count.
		dict(description="a" * 49 + "\r\n" * 5),
		dict(files={}),
		dict(files={"A.exe": b"a"}),
		dict(files={"A.ocs": b"a", "B.exe": b"b"}),
		dict(files={"noextension": b"a"}),
	])
	def test_invalid(self, app, user_client, count, fields):
		rejected(user_client, **dict(dict(files={"A.ocs": b"a"}), **fields))
		assert count(models.Package) == 0
		assert count(models.Resource) == 0
		assert count(models.Tag) == 0
		assert stored_files(app) == []

	@pytest.mark.parametrize("fields", [
		dict(title="abc"), dict(title="a" * 64), dict(description="a" * 50), dict(description="a" * 150),
		dict(description="a" * 150 + "\r\n"),
	])
	def test_length_limits(self, user_client, fields):
		assert upload(user_client, files={"A.ocs": b"a"}, **fields)


class TestUpdate:
	@pytest.fixture
	def package_id(self, make_package):
		return make_package(tags=["melee", ".scenario"], files={"A.ocs": b"a"}, long_description="Long")

	def test_form_shows_current_values(self, user_client, make_package):
		"""Otherwise, saving the form would remove them."""
		library = make_package("Library")
		package_id = make_package("Siege", author="Zapper", description="Short text", long_description="Detailed text",
									tags=["melee", ".scenario"], files={"A.ocs": b"a"}, dependencies=[library])
		page = user_client.get("/upload/" + package_id).text
		for value in ("Siege", "Zapper", "melee", tagify(library + " Library")):
			assert 'value="{}"'.format(markupsafe.escape(value)) in page
		for text in ("Short text</textarea>", "Detailed text</textarea>", "A.ocs"):
			assert text in page
		# Automatic tags can not be edited.
		assert ".scenario" not in page

	def test_fields(self, user_client, package_id, read):
		before = read(package_id)
		assert upload(user_client, package_id, title="New title", author="Faked", description="b" * 50, long_description="New") == package_id
		after = read(package_id)
		assert (after["title"], after["description"], after["long_description"]) == ("New title", "b" * 50, "New")
		assert after["author"] == before["author"]
		assert after["files"] == before["files"]
		# The game uses this to detect updates.
		assert after["modified"] > before["modified"]

	def test_search_finds_new_title(self, client, user_client, package_id):
		upload(user_client, package_id, title="Renamed")
		assert package_id in client.get("/?q=renamed").text
		assert package_id not in client.get("/?q=caedes").text

	@pytest.mark.xfail(reason="Known bug: changing only the tags does not update the search index")
	def test_search_finds_new_tag(self, client, user_client, package_id):
		upload(user_client, package_id, tags=tagify("puzzle"))
		assert package_id in client.get("/?q=puzzle").text

	def test_tags(self, user_client, package_id, read, app):
		upload(user_client, package_id, tags=tagify("race"))
		assert read(package_id)["tags"] == [".scenario", "race"]
		with app.app_context():
			# The unused tag is removed.
			assert models.Tag.query.filter_by(title="melee").count() == 0

	def test_tags_used_by_others_are_kept(self, user_client, package_id, make_package, read):
		other = make_package("Other", tags=["melee"])
		upload(user_client, package_id, tags="")
		assert read(other)["tags"] == ["melee"]

	def test_add_file(self, user_client, package_id, read):
		upload(user_client, package_id, files={"B.ocd": b"b"})
		package = read(package_id)
		assert package["files"] == {"A.ocs": sha1(b"a"), "B.ocd": sha1(b"b")}
		assert package["tags"] == [".objects", ".scenario"]

	def test_replace_file(self, app, user_client, package_id, read):
		upload(user_client, package_id, files={"A.ocs": b"new"})
		assert read(package_id)["files"] == {"A.ocs": sha1(b"new")}
		assert stored_files(app) == [sha1(b"new")]

	def test_replace_file_with_same_content(self, app, user_client, package_id, read):
		upload(user_client, package_id, files={"A.ocs": b"a"})
		assert read(package_id)["files"] == {"A.ocs": sha1(b"a")}
		assert stored_files(app) == [sha1(b"a")]

	def test_remove_file(self, app, user_client, package_id, read):
		upload(user_client, package_id, files={"B.ocd": b"b"})
		upload(user_client, package_id, remove_existing_files=[read(package_id)["file_ids"]["A.ocs"]])
		assert read(package_id)["files"] == {"B.ocd": sha1(b"b")}
		assert read(package_id)["tags"] == [".objects"]
		assert stored_files(app) == [sha1(b"b")]

	def test_can_not_remove_last_file(self, app, user_client, package_id, read):
		before = read(package_id)
		page = rejected(user_client, package_id, title="Changed", remove_existing_files=[before["file_ids"]["A.ocs"]])
		assert "Need at least one remaining file." in page
		assert read(package_id) == before
		assert stored_files(app) == [sha1(b"a")]

	def test_shared_files_are_kept(self, app, user_client, package_id, make_package):
		make_package("Other", files={"Same.ocs": b"a"})
		upload(user_client, package_id, files={"A.ocs": b"new"})
		assert stored_files(app) == sorted([sha1(b"a"), sha1(b"new")])


	@pytest.mark.xfail(reason="Known bug: files are stored before the tags are checked, and not removed again")
	def test_no_unused_files_after_error(self, app, user_client, package_id, read):
		try:
			user_client.post("/upload/" + package_id, data=upload_form(tags=tagify("a" * 33), files={"B.ocs": b"b"}))
		except DataError:
			# See test_malformed_input.
			pass
		assert stored_files(app) == sorted(read(package_id)["files"].values())


class TestDependencies:
	@pytest.fixture
	def package_id(self, make_package):
		return make_package(files={"A.ocs": b"a"})

	def test_add_keep_and_remove(self, user_client, package_id, make_package, read):
		first, second = make_package("First"), make_package("Second")
		upload(user_client, package_id, dependencies=tagify(first + " First"))
		assert read(package_id)["dependencies"] == [first]
		upload(user_client, package_id, dependencies=tagify(first + " First", second + " Second"))
		assert read(package_id)["dependencies"] == sorted([first, second])
		upload(user_client, package_id, dependencies=tagify(second + " Second"))
		assert read(package_id)["dependencies"] == [second]

	def test_invalid_ones_are_ignored(self, user_client, package_id, read):
		upload(user_client, package_id, dependencies=tagify(package_id + " Itself", "invalid", uuid.UUID(int=1).hex + " Unknown"))
		assert read(package_id)["dependencies"] == []

	def test_circular_ones_are_ignored(self, user_client, package_id, make_package, read):
		direct = make_package("Direct", dependencies=[package_id])
		indirect = make_package("Indirect", dependencies=[direct])
		upload(user_client, package_id, dependencies=tagify(direct + " Direct", indirect + " Indirect"))
		assert read(package_id)["dependencies"] == []


class TestDelete:
	def test_delete(self, app, user_client, make_package, read, count):
		library = make_package("Library")
		package_id = make_package(tags=["melee"], files={"A.ocs": b"a"}, dependencies=[library])
		dependant = make_package("Dependant", dependencies=[package_id])

		assert upload(user_client, package_id, delete_entry="Caedes") is None

		assert read(package_id) is None
		assert read(library) is not None
		assert read(dependant)["dependencies"] == []
		assert count(models.Resource) == 0
		assert count(models.Tag) == 0
		assert stored_files(app) == []

	def test_shared_files_are_kept(self, app, user_client, make_package):
		package_id = make_package(files={"A.ocs": b"a"})
		make_package("Other", files={"B.ocs": b"a"})
		upload(user_client, package_id, delete_entry="Caedes")
		assert stored_files(app) == [sha1(b"a")]

	@pytest.mark.xfail(reason="Known bug: uploads that are not finished yet are not considered")
	def test_during_upload_of_the_same_file(self, app, user_client, moderator_client, make_package, read, monkeypatch):
		from lorryserver.utils.resources import resource_manager
		package_id = make_package(files={"A.ocs": b"a"})
		store = resource_manager.store_from_file_storage
		# In a thread, so that the deletion may also wait for the upload to finish.
		deletion = threading.Thread(target=lambda: upload(moderator_client, package_id, delete_entry="Caedes"), daemon=True)

		def store_and_delete(*args):
			store(*args)
			deletion.start()
			deletion.join(timeout=2)
		monkeypatch.setattr(resource_manager, "store_from_file_storage", store_and_delete)

		other = upload(user_client, title="Other", files={"B.ocs": b"a"})

		deletion.join(timeout=10)
		assert read(package_id) is None
		assert read(other)["files"] == {"B.ocs": sha1(b"a")}
		assert stored_files(app) == [sha1(b"a")]

	def test_needs_confirmation(self, app, user_client, make_package, read):
		package_id = make_package(files={"A.ocs": b"a"})
		assert "Title was not confirmed" in rejected(user_client, package_id, delete_entry="caedes")
		assert read(package_id) is not None
		assert stored_files(app) == [sha1(b"a")]
