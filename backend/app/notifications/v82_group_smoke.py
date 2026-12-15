"""One explicit Telegram group connection test. No data reads or writes."""
import logging
import os
import httpx
from app.notifications.v82_setup import call, check_group, TelegramSetupError


def smoke(client, token, chat):
    check_group(client, token, chat)
    result=call(client,token,"sendMessage",{
        "chat_id":chat,
        "text":"MAÇ ANALİSTİ | Grup bağlantısı başarılı. Bu yalnızca bir bağlantı testidir.",
        "protect_content":True,
    })
    if str(result.get("chat",{}).get("id"))!=chat or not result.get("message_id"):
        raise TelegramSetupError("DELIVERY_UNCERTAIN")


def main():
    logging.getLogger("httpx").setLevel(logging.CRITICAL)
    logging.getLogger("httpcore").setLevel(logging.CRITICAL)
    token=os.getenv("TELEGRAM_BOT_TOKEN","")
    chat=os.getenv("TELEGRAM_CHAT_ID","")
    if not token or not chat:
        raise SystemExit("TELEGRAM_SECRETS_MISSING")
    try:
        with httpx.Client(timeout=15,follow_redirects=False,trust_env=False) as client:
            smoke(client,token,chat)
    except TelegramSetupError as exc:
        raise SystemExit(str(exc)) from None
    except Exception:
        raise SystemExit("TELEGRAM_SMOKE_UNCERTAIN") from None
    print("GROUP_TEST_SENT")


if __name__=="__main__":
    main()
