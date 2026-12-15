from larklab.utils.http import build_http_client


def test_user_agent_identifies_larklab_without_contact_email(monkeypatch):
    monkeypatch.delenv("CONTACT_EMAIL", raising=False)

    with build_http_client() as client:
        assert (
            client.headers["user-agent"]
            == "larklab/1.0 (https://github.com/JaeKyoung/larklab)"
        )


def test_user_agent_includes_mailto_when_contact_email_is_set(monkeypatch):
    monkeypatch.setenv("CONTACT_EMAIL", "researcher@example.com")

    with build_http_client() as client:
        assert (
            client.headers["user-agent"]
            == "larklab/1.0 (https://github.com/JaeKyoung/larklab;"
            " mailto:researcher@example.com)"
        )
