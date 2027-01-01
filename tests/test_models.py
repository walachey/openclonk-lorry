import pytest
import sqlalchemy

from conftest import get_package
from lorryserver.db import models


@pytest.mark.parametrize("size, expected", [
	(0, "0.0B"), (1023, "1023.0B"), (1024, "1.0KiB"), (1536, "1.5KiB"), (5 * 1024 ** 2, "5.0MiB"), (1024 ** 3, "1.0GiB"),
])
def test_pretty_printed_size(size, expected):
	assert models.Resource(size=size).get_pretty_printed_size() == expected


def test_slug():
	assert models.Package(title="Öl & Gold!").get_slug() == "ol-gold"
	assert len(models.Package(title="long title " * 5).get_slug()) <= 32


def test_tags_string():
	package = models.Package(tags=[models.Tag(title="melee"), models.Tag(title=".scenario")])
	assert package.get_tags_string() == "melee, .scenario"
	assert package.get_tags_string(skip_automatic_tags=True) == "melee"


def test_tags_with_icons():
	package = models.Package(tags=[models.Tag(title=t) for t in (".objects", "race", "openclonk-9", "other")])
	assert list(package.get_tags_with_icons()) == [("objects", ".objects"), ("race", "race"), ("openclonk", "openclonk-9")]


def test_has_all_tags():
	package = models.Package(tags=[models.Tag(title="a"), models.Tag(title="b")])
	assert package.has_all_tags({"a"})
	assert package.has_all_tags({"a", "b"})
	assert not package.has_all_tags({"a", "c"})


def test_is_dependent_on(app, make_package):
	library = make_package("Library")
	middle = make_package("Middle", dependencies=[library])
	top = make_package("Top", dependencies=[middle])
	with app.app_context():
		library, middle, top = (get_package(p) for p in (library, middle, top))
		assert middle.is_dependent_on(library)
		assert top.is_dependent_on(library)
		assert not library.is_dependent_on(top)


@pytest.mark.parametrize("model, fields", [
	pytest.param(models.User, dict(external_id=1, name="Wipf"), marks=pytest.mark.xfail(reason="Known bug: no constraint for users")),
	pytest.param(models.Tag, dict(title="melee"), marks=pytest.mark.xfail(reason="Known bug: no constraint for tags")),
])
def test_unique(app, model, fields):
	"""Without a constraint, simultaneous requests can create duplicates."""
	with app.app_context():
		models.db.session.add_all([model(**fields), model(**fields)])
		with pytest.raises(sqlalchemy.exc.IntegrityError):
			models.db.session.commit()


def test_init_from_path(app, tmp_path):
	path = tmp_path / "Caedes.ocs"
	path.write_bytes(b"abc")
	resource = models.Resource()
	resource.init_from_path(path)
	assert (resource.original_filename, resource.size) == ("Caedes.ocs", 3)
	assert resource.sha1 == "a9993e364706816aba3e25717850c26c9cd0d89d"
	assert resource.md5 == "900150983cd24fb0d6963f7d28e17f72"
