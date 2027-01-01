import pytest


@pytest.mark.xfail(reason="Known bug: the default CACHE_TYPE does not exist anymore in Flask-Caching")
def test_starts_with_default_settings(starts):
	"""Only the secrets, the database and the path for the files have to be configured."""
	assert starts(SECRET_KEY=b"secret")
