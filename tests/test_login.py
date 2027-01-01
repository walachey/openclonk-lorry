import base64
import urllib.parse

import pytest

from conftest import SSO_ENDPOINT, SSO_SECRET
from lorryserver.db import models
from lorryserver.utils import passwords


def start_login(client, **query):
	"""Returns the nonce that is sent to the SSO service."""
	response = client.get("/login", query_string=query)
	assert response.status_code == 302
	endpoint, _, query_string = response.location.partition("?")
	assert endpoint == SSO_ENDPOINT
	query = urllib.parse.parse_qs(query_string)
	payload = query["sso"][0].encode()
	assert query["sig"][0] == passwords.generate_sso_payload_signature(payload, SSO_SECRET)
	return urllib.parse.parse_qs(base64.b64decode(payload).decode())["nonce"][0]


def sso_response(secret=SSO_SECRET, **fields):
	"""The query string with which the SSO service sends the user back."""
	payload = base64.b64encode(urllib.parse.urlencode(fields).encode())
	return dict(sso=payload.decode(), sig=passwords.generate_sso_payload_signature(payload, secret))


def log_in(client, next_page=None, **fields):
	nonce = start_login(client, **(dict(next=next_page) if next_page else {}))
	fields = dict(dict(nonce=nonce, external_id=42, username="Wipf"), **fields)
	return client.get("/login", query_string=sso_response(**fields))


def is_logged_in(client):
	return client.get("/upload").status_code == 200


def get_users(app):
	with app.app_context():
		return [(u.external_id, u.name, u.is_moderator) for u in models.User.query.all()]


def test_first_login_creates_user(app, client):
	response = log_in(client)
	assert response.status_code == 302
	assert response.location == "/"
	assert is_logged_in(client)
	assert get_users(app) == [(42, "Wipf", False)]


def test_later_login_updates_user(app):
	log_in(app.test_client(), username="Old", groups="Lorry Moderators")
	log_in(app.test_client(), username="New")
	assert get_users(app) == [(42, "New", False)]


@pytest.mark.parametrize("groups, is_moderator", [
	("Lorry Moderators", True),
	("Players,Lorry Moderators,Others", True),
	("Players", False),
	("Not Lorry Moderators", False),
	("", False),
])
def test_moderator_group(app, client, groups, is_moderator):
	log_in(client, groups=groups)
	assert get_users(app) == [(42, "Wipf", is_moderator)]


def test_wrong_signature(app, client):
	nonce = start_login(client)
	response = client.get("/login", query_string=sso_response("wrong secret", nonce=nonce, external_id=42, username="Wipf"))
	assert response.status_code == 403
	assert not is_logged_in(client)
	assert get_users(app) == []


def test_wrong_nonce(app, client):
	assert log_in(client, nonce="wrong").status_code == 403
	assert not is_logged_in(client)
	assert get_users(app) == []


def test_signature_with_special_characters(client):
	query = dict(sso_response(nonce=start_login(client), external_id=42, username="Wipf"), sig="ä")
	assert client.get("/login", query_string=query).status_code == 403


@pytest.mark.xfail(reason="Known bug: not handled", raises=KeyError)
def test_incomplete_response(client):
	"""This is also what happens when someone sends the request for the SSO service back to Lorry."""
	assert client.get("/login", query_string=sso_response(nonce=start_login(client))).status_code in (400, 403)


def test_response_without_request(client):
	response = client.get("/login", query_string=sso_response(nonce="any", external_id=42, username="Wipf"))
	assert response.status_code == 403
	assert not is_logged_in(client)


def test_response_can_not_be_replayed(client):
	nonce = start_login(client)
	query = sso_response(nonce=nonce, external_id=42, username="Wipf")
	assert client.get("/login", query_string=query).status_code == 302
	client.get("/logout")
	assert client.get("/login", query_string=query).status_code == 403


def test_forwards_to_next_page(client):
	assert log_in(client, next_page="/upload").location == "/upload"


@pytest.mark.xfail(reason="Known bug: reads the config value own_host instead of OWN_HOST")
def test_forwards_to_absolute_url_on_own_host(client):
	assert log_in(client, next_page="https://lorry.example.com/upload").status_code == 302


@pytest.mark.parametrize("next_page", ["https://evil.example.com/", "//evil.example.com/", "javascript:alert(1)"])
def test_does_not_forward_to_other_hosts(client, next_page):
	assert log_in(client, next_page=next_page).status_code == 400


def test_login_page_when_logged_in(user_client):
	assert user_client.get("/login").location == "/"


def test_logout(client):
	log_in(client)
	assert client.get("/logout").location == "/"
	assert not is_logged_in(client)


def test_logout_needs_login(client):
	assert client.get("/logout").status_code == 401


class TestWithoutSSO:
	QUERY = dict(id=7, username="Dev", is_moderator=1)

	@pytest.fixture(autouse=True)
	def disable_sso(self, app, monkeypatch):
		monkeypatch.setitem(app.config, "SSO_ENDPOINT", None)

	def test_any_user_in_debug_mode(self, app, client, monkeypatch):
		monkeypatch.setitem(app.config, "DEBUG", True)
		assert client.get("/login", query_string=self.QUERY).status_code == 302
		assert is_logged_in(client)
		assert get_users(app) == [(7, "Dev", True)]

	def test_impossible_outside_of_debug_mode(self, app, client):
		assert client.get("/login", query_string=self.QUERY).status_code == 404
		assert get_users(app) == []
