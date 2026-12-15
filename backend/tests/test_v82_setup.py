import httpx
import pytest
from app.notifications.v82_setup import call, discover, check_private, TelegramSetupError

TOKEN="123:fake_test_token"

def test_discover_private_only():
    def handler(req):
        return httpx.Response(200,json={"ok":True,"result":[
            {"message":{"chat":{"id":42,"type":"private"}}},
            {"message":{"chat":{"id":-100,"type":"channel"}}}
        ]})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert discover(client,TOKEN)==["42"]

def test_private_scope_and_errors():
    with httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(200,json={"ok":True,"result":{"id":42,"type":"private"}}))) as client:
        check_private(client,TOKEN,"42")
        with pytest.raises(TelegramSetupError):
            check_private(client,TOKEN,"-100")
        with pytest.raises(TelegramSetupError):
            check_private(client,TOKEN,"43")
    def fail(req):
        raise httpx.ConnectError(str(req.url))
    with httpx.Client(transport=httpx.MockTransport(fail)) as client:
        with pytest.raises(TelegramSetupError,match="^TELEGRAM_REQUEST_UNCERTAIN$") as error:
            call(client,TOKEN,"getMe")
        assert TOKEN not in str(error.value)


def test_group_discovery_and_target_validation():
    from app.notifications.v82_setup import check_group
    def handler(req):
        if req.url.path.endswith("getUpdates"):
            return httpx.Response(200,json={"ok":True,"result":[
                {"message":{"chat":{"id":-100123,"type":"supergroup"}}},
                {"message":{"chat":{"id":42,"type":"private"}}},
                {"message":{"chat":{"id":-100456,"type":"channel"}}}]})
        return httpx.Response(200,json={"ok":True,"result":{"id":-100123,"type":"supergroup"}})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert discover(client,TOKEN,group=True)==["-100123"]
        check_group(client,TOKEN,"-100123")
        with pytest.raises(TelegramSetupError):
            check_group(client,TOKEN,"42")
        with pytest.raises(TelegramSetupError):
            check_group(client,TOKEN,"-100456")
