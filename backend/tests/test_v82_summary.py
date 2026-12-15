import httpx
import pytest
from app.notifications import v82_summary as bot


def test_repeated_run_does_not_send_twice(tmp_path):
    seen=[]
    def handler(req):
        seen.append(req.url.path)
        return httpx.Response(200,json={"ok":True})
    transport=httpx.MockTransport(handler)
    assert bot.send_rehearsal(bot.IsolatedLedger(tmp_path),transport,day="2026-12-15",text="Özet")=="MOCK_SENT"
    assert bot.send_rehearsal(bot.IsolatedLedger(tmp_path),transport,day="2026-12-15",text="Özet")=="DEDUPED_OR_UNCERTAIN"
    assert len(seen)==1


def test_ambiguous_response_does_not_retry(tmp_path):
    def fail(req):
        raise httpx.ReadTimeout("test")
    transport=httpx.MockTransport(fail)
    assert bot.send_rehearsal(bot.IsolatedLedger(tmp_path),transport,day="2026-12-15",text="Özet")=="UNCERTAIN"
    assert bot.send_rehearsal(bot.IsolatedLedger(tmp_path),transport,day="2026-12-15",text="Özet")=="DEDUPED_OR_UNCERTAIN"
    with pytest.raises(PermissionError):
        bot.send_rehearsal(bot.IsolatedLedger(tmp_path),None,day="2026-12-15",text="Özet")


def test_verified_denominator(monkeypatch):
    from datetime import datetime,timezone
    monkeypatch.setattr(bot,"evaluate",lambda *args:{"records":{"m":{"a":{"status":"correct"},"b":{"status":"incorrect"},"c":{"status":"pending"}}}})
    state={"predictions":{"m":{"payload":{"day":"2026-12-15"}}}}
    text=bot.daily_summary(state,datetime(2026,12,15,tzinfo=timezone.utc),"2026-12-15")
    assert "%50.00 (n=2)" in text
    assert "Bekleyen: 1" in text
