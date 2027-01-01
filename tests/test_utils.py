import io

import pytest

from lorryserver.utils import passwords
from lorryserver.utils.resources import ResourceManager


class TestResourceManager:
	@pytest.fixture
	def manager(self, tmp_path):
		return ResourceManager(dict(RESOURCES_PATH=str(tmp_path)))

	def test_store_and_get(self, manager, tmp_path):
		content = b"x" * (2 ** 16 + 1)
		manager.store_from_file_storage("abcdef", io.BytesIO(content))
		assert manager.get_resource_path("abcdef") == tmp_path / "ab" / "cd" / "abcdef"
		assert manager.get_resource("abcdef").read() == content

	def test_existing_files_are_not_overwritten(self, manager):
		manager.store_from_file_storage("abcdef", io.BytesIO(b"first"))
		manager.store_from_file_storage("abcdef", io.BytesIO(b"second"))
		assert manager.get_resource("abcdef").read() == b"first"
		with pytest.raises(ValueError):
			manager.ensure_resource_path_valid("abcdef", exist_ok=False)

	def test_remove_cleans_up_empty_directories(self, manager, tmp_path):
		manager.store_from_file_storage("abcdef", io.BytesIO(b"1"))
		manager.store_from_file_storage("abcd00", io.BytesIO(b"2"))
		manager.remove_resource("abcdef")
		assert manager.get_resource("abcd00").read() == b"2"
		manager.remove_resource("abcd00")
		assert list(tmp_path.iterdir()) == []

	def test_remove_missing_file(self, manager):
		manager.remove_resource("abcdef")


def test_sso_signature():
	# Calculated with: printf payload | openssl dgst -sha256 -hmac secret
	signature = passwords.generate_sso_payload_signature(b"payload", "secret")
	assert signature == "b82fcb791acec57859b989b430a826488ce2e479fdf92326bd0a2e8375a42ba4"
	assert passwords.verify_sso_response_signature(b"payload", signature, "secret")
	assert not passwords.verify_sso_response_signature(b"payload", signature, "other")
	assert not passwords.verify_sso_response_signature(b"other", signature, "secret")


def test_nonces_differ():
	assert passwords.generate_nonce() != passwords.generate_nonce()
