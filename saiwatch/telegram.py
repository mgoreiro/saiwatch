# Copyright (C) 2026 Miguel González Oreiro <mgoreiro@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Cliente mínimo de la API de Telegram Bot (solo stdlib)."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
import uuid


class TelegramError(Exception):
    pass


class Telegram:
    def __init__(self, token: str):
        self._base = f"https://api.telegram.org/bot{token}/"

    def _post(self, method: str, data: bytes, content_type: str, timeout: int):
        req = urllib.request.Request(self._base + method, data=data, headers={"Content-Type": content_type})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = json.load(r)
        except urllib.error.HTTPError as e:
            try:
                desc = json.load(e).get("description", "")
            except Exception:
                desc = ""
            raise TelegramError(f"HTTP {e.code} {desc}".strip()) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            # No incluimos la URL: contiene el token.
            raise TelegramError(f"Red: {getattr(e, 'reason', e)}") from None
        if not body.get("ok"):
            raise TelegramError(body.get("description", "error desconocido"))
        return body["result"]

    def call(self, method: str, params: dict | None = None, timeout: int = 40):
        return self._post(method, json.dumps(params or {}).encode(), "application/json", timeout)

    def send(self, chat_id: int, text: str, markup: dict | None = None):
        p = {"chat_id": chat_id, "text": text}
        if markup:
            p["reply_markup"] = markup
        return self.call("sendMessage", p, timeout=15)

    def edit(self, chat_id: int, message_id: int, text: str, markup: dict | None = None):
        p = {"chat_id": chat_id, "message_id": message_id, "text": text}
        if markup:
            p["reply_markup"] = markup
        return self.call("editMessageText", p, timeout=15)

    def answer_callback(self, callback_id: str, text: str = ""):
        return self.call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text}, timeout=15)

    def send_photo(self, chat_id: int, png: bytes, caption: str = "", markup: dict | None = None):
        boundary = uuid.uuid4().hex
        fields = {"chat_id": str(chat_id), "caption": caption}
        if markup:
            fields["reply_markup"] = json.dumps(markup)
        out = b""
        for k, v in fields.items():
            out += (
                f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
            ).encode()
        out += (
            f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="grafica.png"\r\n'
            "Content-Type: image/png\r\n\r\n"
        ).encode() + png + f"\r\n--{boundary}--\r\n".encode()
        return self._post("sendPhoto", out, f"multipart/form-data; boundary={boundary}", 30)

    def updates(self, offset: int, wait: int = 25):
        return self.call(
            "getUpdates",
            {"offset": offset, "timeout": wait, "allowed_updates": ["message", "callback_query"]},
            timeout=wait + 15,
        )
