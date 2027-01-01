import pathlib
import re
import uuid

import pytest


class TestOverview:
	def test_empty(self, client):
		assert client.get("/").status_code == 200

	def test_lists_packages(self, client, make_package):
		package_id = make_package("Caedes", author="Zapper", tags=["melee", "openclonk-9", "other"])
		page = client.get("/").text
		assert "Caedes" in page
		assert "Zapper" in page
		assert "/uploads/" + package_id in page
		assert "icon-melee" in page
		assert "icon-openclonk" in page
		assert "icon-other" not in page

	def test_filters(self, client, make_package):
		make_package("Caedes", tags=["melee"])
		make_package("Siege")
		page = client.get("/?tags=melee").text
		assert "Caedes" in page
		assert "Siege" not in page

	def test_paging(self, client, make_package):
		for title in ("First", "Second", "Third"):
			make_package(title)

		page = client.get("/?sort=title&limit=1").text
		assert "First" in page and "Second" not in page
		assert "Page 1 of 3" in page
		assert "Next" in page and "Prev" not in page

		page = client.get("/?sort=title&limit=1&skip=1").text
		assert "Second" in page
		assert "Page 2 of 3" in page
		assert "Next" in page and "Prev" in page

		page = client.get("/?sort=title&limit=1&skip=2").text
		assert "Third" in page
		assert "Next" not in page and "Prev" in page

	@pytest.mark.xfail(reason="Known bug: division by zero", raises=ZeroDivisionError)
	def test_limit_of_zero(self, client):
		assert client.get("/?limit=0").status_code < 500

	@pytest.mark.xfail(reason="Known bug: negative values are not rejected")
	@pytest.mark.parametrize("query", ["limit=-1", "skip=-5&limit=2"])
	def test_negative_page_numbers(self, client, make_package, query):
		for title in "ABC":
			make_package(title)
		assert not re.search(r"Page (-\d+ of|\d+ of -)", client.get("/?" + query).text)

	@pytest.mark.xfail(reason="Known bug: additional queries for every package")
	def test_number_of_queries_is_constant(self, client, make_package, count_queries, clear_cache):
		make_package()
		before = count_queries(client, "/")
		for _ in range(5):
			make_package()
		clear_cache()
		assert count_queries(client, "/") == before


# Not strict, because developers can put the file there themselves.
@pytest.mark.xfail(reason="Known bug: GUIIcons.png is not part of the repository", strict=False)
def test_images_in_stylesheet_exist(app, client):
	stylesheet = pathlib.Path(app.static_folder, "base.css").read_text()
	for image in set(re.findall(r"url\((.+?)\)", stylesheet)):
		assert client.get("/static/" + image).status_code == 200, image


class TestPackageDetails:
	def test_contents(self, client, make_package):
		dependency = make_package("Library")
		package_id = make_package("Caedes", tags=["melee"], files={"Caedes.ocs": b"x" * 2048}, dependencies=[dependency],
									long_description="Some *emphasis*")

		page = client.get("/uploads/" + package_id).text

		assert "Caedes" in page
		assert "Library" in page
		assert "Caedes.ocs" in page
		assert "2.0KiB" in page
		assert "<em>emphasis</em>" in page
		# Handled by the game.
		assert "openclonk://installmod/" + package_id in page
		# The other direction of the dependency.
		assert "Caedes" in client.get("/uploads/" + dependency).text

	def test_escapes_html(self, client, make_package):
		script = "<script>alert(1)</script>"
		package_id = make_package(script, author=script, description=script, long_description=script)
		assert script not in client.get("/uploads/" + package_id).text
		assert script not in client.get("/").text

	def test_links_in_long_description(self, client, make_package):
		package_id = make_package(long_description="[Forum](https://forum.openclonk.org/)")
		assert '<a href="https://forum.openclonk.org/"' in client.get("/uploads/" + package_id).text

	@pytest.mark.xfail(reason="Known bug: the text is already escaped before it is converted from Markdown")
	@pytest.mark.parametrize("text, expected", [("`a < b`", "<code>a &lt; b</code>"), ("> Quote", "<blockquote>")])
	def test_special_characters_in_long_description(self, client, make_package, text, expected):
		assert expected in client.get("/uploads/" + make_package(long_description=text)).text

	def test_update_button(self, client, user_client, moderator_client, make_user, login, make_package):
		package_id = make_package()
		link = "/upload/" + package_id
		assert link in user_client.get("/uploads/" + package_id).text
		assert link in moderator_client.get("/uploads/" + package_id).text
		assert link not in client.get("/uploads/" + package_id).text
		assert link not in login(make_user("Other")).get("/uploads/" + package_id).text

	@pytest.mark.parametrize("package_id", ["invalid", uuid.UUID(int=1).hex])
	def test_unknown_package(self, client, package_id):
		assert client.get("/uploads/" + package_id).status_code == 404


class TestTagSuggestions:
	def get(self, client, tag):
		return [s["value"] for s in client.get("/fetch_tag_suggestion", query_string=dict(tag=tag)).json]

	def test_suggestions(self, user_client, make_package):
		make_package(tags=["melee", "team-melee", "race", ".scenario"])
		first, *others = self.get(user_client, "Mel")
		assert first == "mel"
		assert sorted(others) == ["melee", "team-melee"]

	def test_automatic_tags_are_not_suggested(self, user_client, make_package):
		make_package(tags=[".scenario"])
		assert self.get(user_client, "scen") == ["scen"]

	@pytest.mark.xfail(reason="Known bug: not handled", raises=TypeError)
	def test_missing_parameter(self, user_client):
		assert user_client.get("/fetch_tag_suggestion").status_code in (200, 400)

	def test_needs_login(self, client):
		assert client.get("/fetch_tag_suggestion?tag=x").status_code == 401
