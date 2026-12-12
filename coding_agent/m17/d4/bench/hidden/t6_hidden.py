import config, app
def test_config_values():
    assert config.TIMEOUT == 60 and config.RETRIES == 5 and config.LOG_LEVEL == "info" and config.NAME == "svc"
def test_app():
    assert app.describe() == "svc:60"
