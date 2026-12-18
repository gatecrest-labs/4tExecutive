import pytest


def test_theme_defaults_to_light(client):
    response = client.get("/login")
    assert b'data-theme="light"' in response.data


def test_post_theme_sets_cookie_and_flips_rendered_attribute(client):
    response = client.post(
        "/theme", data={"theme": "dark", "next": "/login"}, follow_redirects=True
    )
    assert response.status_code == 200
    assert b'data-theme="dark"' in response.data


def test_theme_cookie_persists_across_requests(client):
    client.post("/theme", data={"theme": "dark", "next": "/login"})
    response = client.get("/login")
    assert b'data-theme="dark"' in response.data


def test_post_theme_rejects_invalid_value(client):
    response = client.post(
        "/theme", data={"theme": "purple", "next": "/login"}, follow_redirects=True
    )
    assert b'data-theme="light"' in response.data


def test_post_theme_rejects_absolute_url_redirect(client):
    response = client.post(
        "/theme",
        data={"theme": "dark", "next": "https://evil.example"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    location = response.headers.get("Location")
    assert location == "/"


def test_post_theme_rejects_protocol_relative_url_redirect(client):
    response = client.post(
        "/theme",
        data={"theme": "dark", "next": "//evil.example"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    location = response.headers.get("Location")
    assert location == "/"


@pytest.mark.parametrize(
    "next_value",
    [
        "/\\evil.example",
        "\\\\evil.example",
        "/\\/evil.example",
        "javascript:alert(1)",
        "evil.example/path",
        "/%0d%0aSet-Cookie:x=1".replace("%0d%0a", "\r\n"),
        "///evil.example",
    ],
)
def test_post_theme_refuses_off_site_next_values(client, next_value):
    response = client.post("/theme", data={"theme": "dark", "next": next_value})

    assert response.status_code == 302
    assert response.headers.get("Location") == "/"


def test_post_theme_keeps_same_site_path_and_query(client):
    response = client.post("/theme", data={"theme": "dark", "next": "/board?domain=logging"})

    assert response.headers.get("Location") == "/board?domain=logging"


def test_theme_cookie_is_httponly_and_lax(client):
    response = client.post("/theme", data={"theme": "dark", "next": "/login"})

    cookie = next(c for c in response.headers.getlist("Set-Cookie") if c.startswith("theme="))
    assert cookie.startswith("theme=dark;")
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie
