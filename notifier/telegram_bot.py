import os

import requests
from dotenv import load_dotenv

from logs.logger import logger

load_dotenv()

TOKEN = os.getenv("TELEGRAM_TOKEN")
# Used only as the Admin Chat ID identity (migration + legacy single-user flow).
ADMIN_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
API = f"https://api.telegram.org/bot{TOKEN}"


def get_updates(offset: int | None = None) -> list[dict]:
    """Retrieve pending Telegram updates once per run.

    ``offset`` is the last processed ``update_id`` + 1; supplying it confirms
    (acknowledges) every update with a smaller id so Telegram does not return
    them again (Req 9.1, 9.2).
    """
    params = {"timeout": 0}
    if offset is not None:
        params["offset"] = offset
    resp = requests.get(f"{API}/getUpdates", params=params, timeout=30)
    resp.raise_for_status()
    return resp.json().get("result", [])


def send_message(chat_id: int, message: str) -> bool:
    """Send ``message`` to ``chat_id``.

    Returns ``True`` when Telegram reports ``ok``, and ``False`` on any failure
    (network error, non-OK response, malformed JSON). Failures are logged so the
    caller can simply continue to the next recipient (Req 7.1, 7.3).
    """
    try:
        resp = requests.post(
            f"{API}/sendMessage",
            data={"chat_id": chat_id, "text": message},
            timeout=30,
        )
        return resp.json().get("ok", False)
    except Exception as error:
        logger.error(f"send_message to {chat_id} failed: {error}")
        return False


def notify_user(chat_id: int, job: dict, score: int) -> bool:
    """Format and send a job notification to ``chat_id``.

    The message contains the job's company, title, location, computed score,
    source, and link. Returns the send result from :func:`send_message`
    (Req 7.1, 7.2).
    """
    message = (
        f"🚀 NEW JOB\n\n"
        f"Company: {job['company']}\n"
        f"Role: {job['title']}\n"
        f"Location: {job['location']}\n"
        f"Score: {score}\n"
        f"Source: {job['source']}\n"
        f"Link: {job['url']}"
    )
    return send_message(chat_id, message)
