from notifier.telegram_bot import ADMIN_CHAT_ID, send_message

# This is a manual smoke script, not an automated test. Guarding it under
# __main__ keeps pytest from sending a real Telegram message during collection
# and from breaking on the new send_message(chat_id, message) signature.
if __name__ == "__main__":
    if ADMIN_CHAT_ID:
        send_message(int(ADMIN_CHAT_ID), "🚀 Job monitor started successfully.")
