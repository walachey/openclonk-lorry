"""Tests for /api/*, which is used by the mods screen of the game (src/gui/C4StartupModsDlg.cpp in openclonk).

Released versions of the game rely on this format. Do not change these tests without considering them.
"""
import datetime
import hashlib
import uuid
import xml.etree.ElementTree as ElementTree

import pytest

from conftest import DESCRIPTION, UNKNOWN_IDS, parse_xml, stored_files


def titles(response):
	return [e.findtext("title") for e in parse_xml(response).find("resources")]


def items(element):
	assert all(e.tag == "item" for e in element)
	return [e.text for e in element]


class TestPackageList:
	def test_empty(self, client):
		root = parse_xml(client.get("/api/uploads"))
		assert root.findtext("meta/total") == "0"
		assert root.findtext("meta/skip") == "0"
		assert len(root.find("resources")) == 0

	def test_fields(self, client, make_package):
		date = datetime.datetime(2026, 12, 24, 18, 30, 15, 123456, tzinfo=datetime.timezone.utc)
		package_id = make_package("Hazard & Friends <3", author="Zapper", long_description="Long text", tags=["melee", ".scenario"],
									modification_date=date)

		root = parse_xml(client.get("/api/uploads"))

		assert [e.tag for e in root.find("resources")] == ["item"]
		entry = root.find("resources/item")
		assert entry.findtext("id") == package_id
		assert entry.findtext("title") == "Hazard & Friends <3"
		assert entry.findtext("author") == "Zapper"
		assert entry.findtext("slug") == "hazard-friends-3"
		assert entry.findtext("description") == DESCRIPTION
		assert entry.findtext("long_description") == "Long text"
		assert sorted(items(entry.find("tags"))) == [".scenario", "melee"]
		# The game compares this as a string to detect updates, so the format must not change.
		assert entry.findtext("updatedAt") == "2026-12-24T18:30:15.123456+00:00"

	def test_unicode(self, client, make_package):
		make_package("戦争と平和")
		assert titles(client.get("/api/uploads")) == ["戦争と平和"]

	def test_newest_first_by_default(self, client, make_package):
		for day in (2, 3, 1):
			make_package("Day {}".format(day), modification_date=datetime.datetime(2026, 1, day, tzinfo=datetime.timezone.utc))
		assert titles(client.get("/api/uploads")) == ["Day 3", "Day 2", "Day 1"]

	@pytest.mark.parametrize("sort, expected", [
		("title", ["A", "B", "C"]),
		("-title", ["C", "B", "A"]),
		("updatedAt", ["C", "A", "B"]),
		("-updatedAt", ["B", "A", "C"]),
	])
	def test_sort(self, client, make_package, sort, expected):
		for title, day in (("B", 3), ("C", 1), ("A", 2)):
			make_package(title, modification_date=datetime.datetime(2026, 1, day, tzinfo=datetime.timezone.utc))
		assert titles(client.get("/api/uploads", query_string=dict(sort=sort))) == expected

	def test_limit_and_skip(self, client, make_package):
		for title in "ABCDE":
			make_package(title)

		def get_page(skip):
			return client.get("/api/uploads", query_string=dict(sort="title", limit=2, skip=skip))

		assert titles(get_page(0)) == ["A", "B"]
		assert titles(get_page(2)) == ["C", "D"]
		assert titles(get_page(4)) == ["E"]
		assert titles(get_page(6)) == []
		assert parse_xml(get_page(2)).findtext("meta/skip") == "2"

	@pytest.mark.xfail(reason="Known bug: returns the number of packages on the current page")
	def test_total_counts_all_pages(self, client, make_package):
		"""The game uses this to find out whether there are more pages."""
		for title in "ABC":
			make_package(title)
		assert parse_xml(client.get("/api/uploads?limit=2")).findtext("meta/total") == "3"

	def test_filter_requires_all_tags(self, client, make_package):
		make_package("Both", tags=["openclonk-9", ".scenario"])
		make_package("Only version", tags=["openclonk-9"])
		make_package("Only type", tags=[".scenario"])
		make_package("None")
		assert titles(client.get("/api/uploads?tags=openclonk-9,.scenario")) == ["Both"]
		assert titles(client.get("/api/uploads?tags=openclonk-9&sort=title")) == ["Both", "Only version"]
		assert titles(client.get("/api/uploads?tags=unknown")) == []

	@pytest.mark.parametrize("query", [
		pytest.param("q=", marks=pytest.mark.xfail(reason="Known bug: an empty search matches nothing")),
		pytest.param("tags=", marks=pytest.mark.xfail(reason="Known bug: an empty list of tags matches nothing")),
	])
	def test_empty_filters_are_ignored(self, client, make_package, query):
		make_package("Caedes")
		assert titles(client.get("/api/uploads?" + query)) == ["Caedes"]

	@pytest.mark.xfail(reason="Known bug: PostgreSQL does not accept NUL characters", raises=ValueError)
	def test_nul_character_in_tags(self, client):
		assert client.get("/api/uploads?tags=%00").status_code in (200, 400)

	@pytest.mark.xfail(reason="Known bug: characters that are not allowed in XML are not removed", raises=ElementTree.ParseError)
	@pytest.mark.parametrize("character", ["\x01", "\x1b", "\ufffe"])
	def test_control_characters(self, client, make_package, character):
		"""The parser of the game accepts them, but others reject the whole list because of a single package."""
		make_package("Bad{}title".format(character))
		assert len(titles(client.get("/api/uploads"))) == 1

	@pytest.mark.parametrize("path", [
		pytest.param("/", marks=pytest.mark.xfail(reason="Known bug: additional queries for every package on the page")),
		pytest.param("/api/uploads", marks=pytest.mark.xfail(reason="Known bug: additional queries for every returned package")),
		pytest.param("/api/uploads?tags=melee&limit=1",
						marks=pytest.mark.xfail(reason="Known bug: additional queries for every package with one of the tags")),
	])
	def test_number_of_queries_is_constant(self, client, make_package, count_queries, clear_cache, path):
		"""Also checks the overview page, which shows the same list."""
		make_package(tags=["melee"])
		before = count_queries(client, path)
		for _ in range(5):
			make_package(tags=["melee"])
		clear_cache()
		assert count_queries(client, path) == before

	@pytest.fixture
	def set_timezone(self, app):
		"""Returns a function that changes the time zone of the database server."""
		from lorryserver.db import models

		def do_set(timezone):
			with app.app_context():
				models.db.session.execute(models.db.text("ALTER ROLE lorry SET timezone = '{}'".format(timezone)))
				models.db.session.commit()
				# Only affects new connections.
				models.db.engine.dispose()
		yield do_set
		do_set("UTC")

	@pytest.mark.xfail(reason="Known bug: uses the time zone of the database server")
	def test_date_format_does_not_depend_on_timezone(self, client, make_package, set_timezone):
		"""The game compares dates as strings, so all mods would be shown as outdated after the time zone has changed."""
		make_package(modification_date=datetime.datetime(2026, 7, 1, tzinfo=datetime.timezone.utc))
		set_timezone("UTC")
		before = parse_xml(client.get("/api/uploads")).findtext("resources/item/updatedAt")
		set_timezone("Europe/Berlin")
		assert parse_xml(client.get("/api/uploads")).findtext("resources/item/updatedAt") == before


class TestSearch:
	@pytest.fixture(autouse=True)
	def packages(self, make_package):
		make_package("Caedes", author="Zapper", tags=["melee"])
		make_package("Castle Siege", author="Kanibal", description="Two teams, a lot of catapults and far too few walls to hide.")

	@pytest.mark.parametrize("query, expected", [
		("caedes", ["Caedes"]),
		("CAEDES", ["Caedes"]),
		("kanibal", ["Castle Siege"]),
		("catapults", ["Castle Siege"]),
		("melee", ["Caedes"]),
		("nothing", []),
	])
	def test_search(self, client, query, expected):
		assert titles(client.get("/api/uploads", query_string=dict(q=query))) == expected

	def test_quoted_like_the_game_does(self, client):
		assert titles(client.get("/api/uploads?q=%22caedes%22&limit=30&skip=0&")) == ["Caedes"]
		assert titles(client.get("/api/uploads?q=%22castle%20siege%22&limit=30&skip=0&")) == ["Castle Siege"]

	@pytest.mark.parametrize("query", ["'", "a' | !", "& | !", "(", ":*", "\\"])
	def test_special_characters_are_harmless(self, client, query):
		assert client.get("/api/uploads", query_string=dict(q=query)).status_code == 200

	def test_all_keywords_have_to_match(self, client):
		"""get_all_package_ids joins the keywords with "|", but SQLAlchemy 2 ignores such operators in match()."""
		assert titles(client.get("/api/uploads?q=siege+castle")) == ["Castle Siege"]
		assert titles(client.get("/api/uploads?q=caedes+siege")) == []

	def test_combined_with_tags(self, client):
		assert titles(client.get("/api/uploads?q=caedes&tags=melee")) == ["Caedes"]
		assert titles(client.get("/api/uploads?q=siege&tags=melee")) == []


class TestPackageDetails:
	def test_files(self, client, make_package):
		content = b"some content"
		package_id = make_package(files={"Caedes.ocs": content})

		root = parse_xml(client.get("/api/uploads/" + package_id))

		assert root.findtext("id") == package_id
		assert [e.tag for e in root.find("files")] == ["item"]
		file = root.find("files/item")
		assert file.findtext("filename") == "Caedes.ocs"
		assert file.findtext("length") == str(len(content))
		assert file.findtext("sha1") == hashlib.sha1(content).hexdigest()
		assert file.findtext("md5") == hashlib.md5(content).hexdigest()
		assert uuid.UUID(file.findtext("id"))

	def test_dependencies(self, client, make_package):
		first, second = make_package("First"), make_package("Second")
		package_id = make_package("Bundle", dependencies=[first, second])
		root = parse_xml(client.get("/api/uploads/" + package_id))
		assert sorted(items(root.find("dependencies"))) == sorted([first, second])

	@pytest.mark.parametrize("package_id", UNKNOWN_IDS)
	def test_unknown_package_is_empty(self, client, package_id):
		assert len(parse_xml(client.get("/api/uploads/" + package_id))) == 0


class TestDownload:
	def test_download(self, client, make_package):
		package_id = make_package(files={"Caedes.ocs": b"\x00binary\xff"})
		file_id = parse_xml(client.get("/api/uploads/" + package_id)).findtext("files/item/id")

		response = client.get("/api/files/" + file_id)

		assert response.status_code == 200
		assert response.data == b"\x00binary\xff"
		assert response.mimetype == "application/octet-stream"
		assert "filename=Caedes.ocs" in response.headers["Content-Disposition"]

	@pytest.mark.parametrize("file_id", UNKNOWN_IDS)
	def test_unknown_file(self, client, file_id):
		assert client.get("/api/files/" + file_id).status_code == 404

	@pytest.mark.xfail(reason="Known bug: not handled", raises=FileNotFoundError)
	def test_file_missing_on_disk(self, app, client, make_package):
		from lorryserver.utils.resources import resource_manager
		package_id = make_package(files={"A.ocs": b"a"})
		file_id = parse_xml(client.get("/api/uploads/" + package_id)).findtext("files/item/id")
		for name in stored_files(app):
			resource_manager.remove_resource(name)
		assert client.get("/api/files/" + file_id).status_code == 404


@pytest.mark.parametrize("path", [
	pytest.param("/api/uploads/{}", marks=pytest.mark.xfail(reason="Known bug: all errors are treated like an unknown package")),
	pytest.param("/api/files/{}", marks=pytest.mark.xfail(reason="Known bug: all errors are treated like an unknown file")),
	pytest.param("/uploads/{}", marks=pytest.mark.xfail(reason="Known bug: all errors are treated like an unknown package")),
])
def test_database_errors_are_reported(client, break_database, path):
	"""Otherwise, existing packages seem to be gone while the database is not available."""
	break_database()
	assert client.get(path.format(uuid.UUID(int=1).hex)).status_code >= 500
