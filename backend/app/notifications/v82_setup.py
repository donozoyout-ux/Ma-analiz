"""Explicit local Telegram setup and private-chat or group smoke test.

No R2, SQL, worker schedule, forecast publication, or token persistence.
Do not run discovery against a bot already using a webhook.
"""
from argparse import ArgumentParser
from getpass import getpass
import logging
import os
import re
import httpx


class TelegramSetupError(RuntimeError):
    pass


def call(client, token, method, params=None):
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+",token):
        raise TelegramSetupError("TOKEN_FORMAT")
    if method not in ("getMe","getUpdates","getChat","sendMessage"):
        raise TelegramSetupError("METHOD_SCOPE")
    try:
        r=client.post("https://api.telegram.org/bot"+token+"/"+method,json=params or {})
        if r.status_code!=200:
            raise TelegramSetupError("TELEGRAM_HTTP_"+str(r.status_code))
        body=r.json()
        if body.get("ok") is not True:
            raise TelegramSetupError("TELEGRAM_REJECTED")
        return body["result"]
    except TelegramSetupError:
        raise
    except Exception:
        # HTTP exceptions contain the token in the request URL. Never print them.
        raise TelegramSetupError("TELEGRAM_REQUEST_UNCERTAIN") from None


def discover(client, token, *, group=False):
    updates=call(client,token,"getUpdates",{"timeout":0,"limit":100})
    types=("group","supergroup") if group else ("private",)
    return sorted({str(chat["id"]) for update in updates
                   if (chat:=update.get("message",{}).get("chat",{})).get("type") in types
                   and type(chat.get("id")) is int and (chat["id"]<0 if group else chat["id"]>0)})


def check_private(client, token, chat_id):
    if not re.fullmatch(r"[1-9][0-9]{0,18}",chat_id):
        raise TelegramSetupError("PRIVATE_CHAT_ID_REQUIRED")
    chat=call(client,token,"getChat",{"chat_id":chat_id})
    if chat.get("type")!="private" or str(chat.get("id"))!=chat_id:
        raise TelegramSetupError("PRIVATE_CHAT_REQUIRED")


def check_group(client, token, chat_id):
    if not re.fullmatch(r"-[1-9][0-9]{0,18}",chat_id):
        raise TelegramSetupError("GROUP_CHAT_ID_REQUIRED")
    chat=call(client,token,"getChat",{"chat_id":chat_id})
    if chat.get("type") not in ("group","supergroup") or str(chat.get("id"))!=chat_id:
        raise TelegramSetupError("GROUP_CHAT_REQUIRED")


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("--discover",action="store_true")
    parser.add_argument("--group",action="store_true",help="Require an explicit group target")
    parser.add_argument("--send-test",action="store_true")
    args=parser.parse_args()
    if os.getenv("CI") or os.getenv("RENDER"):
        raise SystemExit("LOCAL_SETUP_ONLY")
    logging.getLogger("httpx").setLevel(logging.CRITICAL)
    logging.getLogger("httpcore").setLevel(logging.CRITICAL)
    token=os.getenv("TELEGRAM_BOT_TOKEN") or getpass("Bot token (gizli): ")
    try:
        with httpx.Client(timeout=15,follow_redirects=False,trust_env=False) as client:
            bot=call(client,token,"getMe")
            print("BOT_CONNECTED:",bot.get("username",""))
            if args.discover:
                ids=discover(client,token,group=args.group)
                print("GROUP_CHAT_IDS:" if args.group else "PRIVATE_CHAT_IDS:",", ".join(ids) if ids else "NONE; hedef sohbette bota komut gönderin.")
            if args.send_test:
                chat=os.getenv("TELEGRAM_CHAT_ID") or input("Hedef grup chat ID: " if args.group else "Kendi özel chat ID: ").strip()
                (check_group if args.group else check_private)(client,token,chat)
                if input("Bir adet test mesajı göndermek için EVET yazın: ")!="EVET":
                    return
                result=call(client,token,"sendMessage",{
                    "chat_id":chat,"text":"MAÇ ANALİSTİ | Telegram bağlantı testi başarılı. Bu bir test mesajıdır.",
                    "protect_content":True})
                if str(result.get("chat",{}).get("id"))!=chat or not result.get("message_id"):
                    raise TelegramSetupError("DELIVERY_UNCERTAIN")
                print("TEST_SENT")
    except TelegramSetupError as exc:
        raise SystemExit(str(exc)) from None


if __name__=="__main__":
    main()
