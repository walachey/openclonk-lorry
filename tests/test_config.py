import os
import pathlib
import subprocess
import sys

import pytest

from conftest import write_config
from lorryserver import defaultconfig


def start(directory, **settings):
	"""Starts the application with these settings in a new process."""
	config_file = directory / "config.py"
	write_config(config_file, SQLALCHEMY_DATABASE_URI="postgresql://", RESOURCES_PATH=str(directory), **settings)
	return subprocess.run([sys.executable, "-c", "import lorryserver"], cwd=pathlib.Path(__file__).parent.parent,
							env=dict(os.environ, LORRY_CONFIG=str(config_file)), stderr=subprocess.PIPE, text=True)


@pytest.mark.xfail(reason="Known bug: the default CACHE_TYPE does not exist anymore in Flask-Caching")
def test_starts_with_default_settings(tmp_path):
	"""Only the secrets, the database and the path for the files have to be configured."""
	# The default is given explicitly, so that a config.py of the developer has no influence.
	process = start(tmp_path, SECRET_KEY=b"secret", CACHE_TYPE=defaultconfig.CACHE_TYPE)
	assert process.returncode == 0, process.stderr
