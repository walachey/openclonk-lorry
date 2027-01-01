"""Tests for /api/*, which is used by the mods screen of the game (src/gui/C4StartupModsDlg.cpp in openclonk).

Released versions of the game rely on this format. Do not change these tests without considering them.
"""
import datetime
import hashlib
import uuid

import pytest

from conftest import DESCRIPTION, parse_xml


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
		date = datetime.datetime(2026, 12, 24, 18, 30, tzinfo=datetime.timezone.utc)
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
		assert datetime.datetime.fromisoformat(entry.findtext("updatedAt")) == date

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

	@pytest.mark.parametrize("package_id", ["invalid", uuid.UUID(int=1).hex])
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

	@pytest.mark.parametrize("file_id", ["invalid", uuid.UUID(int=1).hex])
	def test_unknown_file(self, client, file_id):
		assert client.get("/api/files/" + file_id).status_code == 404
