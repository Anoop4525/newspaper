"""One-time cloud to local migration. Run explicitly before starting the local worker."""
from getpass import getpass
import requests


def main():
    token = getpass("Dedicated Telegram bot token (hidden): ").strip()
    if not token or ":" not in token:
        raise SystemExit("Missing token")
    try:
        url = "https://api.telegram.org/bot" + token + "/"
        info = requests.get(url+"getMe",timeout=20).json()["result"]
        if input("Type the bot username to remove its webhook and log it out of cloud Bot API @" + info["username"] + " > ").strip() != info["username"]:
            raise SystemExit("Cancelled")
        for method in ["deleteWebhook","logOut"]:
            if not requests.post(url+method,timeout=30).json()["ok"]:
                raise SystemExit(method+" failed. Check the current bot server.")
        print("Cloud Bot API logged out. Start the local stack.")
    except (requests.RequestException,ValueError,KeyError):
        raise SystemExit("Telegram setup failed. Check network and credentials.") from None


if __name__=="__main__":
    main()
