from config.email import CONSOLE_BACKEND, SMTP_BACKEND, email_settings


def test_without_mail_server_emails_go_to_the_log():
    assert email_settings({}) == {"EMAIL_BACKEND": CONSOLE_BACKEND}


def test_resend_key_alone_uses_resend_smtp():
    conf = email_settings({"RESEND_API_KEY": "re_test"})
    assert conf["EMAIL_BACKEND"] == SMTP_BACKEND
    assert (conf["EMAIL_HOST"], conf["EMAIL_PORT"]) == ("smtp.resend.com", 587)
    assert (conf["EMAIL_HOST_USER"], conf["EMAIL_HOST_PASSWORD"]) == ("resend", "re_test")
    assert conf["EMAIL_USE_TLS"] is True
    assert conf["EMAIL_TIMEOUT"] == 10


def test_explicit_smtp_server_wins_and_never_receives_the_resend_key():
    conf = email_settings({"RESEND_API_KEY": "re_test", "EMAIL_HOST": "smtp.example.com", "EMAIL_PORT": "2525"})
    assert (conf["EMAIL_HOST"], conf["EMAIL_PORT"]) == ("smtp.example.com", 2525)
    assert (conf["EMAIL_HOST_USER"], conf["EMAIL_HOST_PASSWORD"]) == ("", "")
