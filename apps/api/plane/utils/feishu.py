# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from urllib.parse import urlencode

import requests
from django.conf import settings

FEISHU_API = "https://open.feishu.cn/open-apis"


def feishu_chat_url(open_id: str) -> str:
    return f"https://applink.feishu.cn/client/chat/open?{urlencode({'openId': open_id})}"


class FeishuRequestError(Exception):
    def __init__(self, operation: str, reason: str, *, retryable: bool = False):
        super().__init__(f"{operation}: {reason}")
        self.retryable = retryable


def feishu_post(path: str, payload: dict, *, token: str | None = None) -> dict:
    try:
        response = requests.post(
            f"{FEISHU_API}/{path}",
            json=payload,
            headers={"Authorization": f"Bearer {token}"} if token else {},
            timeout=(3.05, 8),
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        # Do not include contact data, request bodies, or credentials in errors.
        raise FeishuRequestError(path, type(exc).__name__, retryable=True) from None

    if response.status_code == 429 or response.status_code >= 500:
        raise FeishuRequestError(path, f"HTTP {response.status_code}", retryable=True)

    try:
        data = response.json()
    except ValueError:
        raise FeishuRequestError(path, f"non-JSON response (HTTP {response.status_code})") from None

    code = data.get("code") if isinstance(data, dict) else None
    if not 200 <= response.status_code < 300 or code != 0:
        reason = (
            f"Feishu code {code}" if isinstance(code, int) else f"HTTP {response.status_code} without a Feishu code"
        )
        raise FeishuRequestError(path, reason, retryable=code in (230020, 230049, 99991400))
    return data


def get_feishu_tenant_token() -> str:
    auth = feishu_post(
        "auth/v3/tenant_access_token/internal",
        {"app_id": settings.FEISHU_APP_ID, "app_secret": settings.FEISHU_APP_SECRET},
    )
    token = auth.get("tenant_access_token")
    if not isinstance(token, str) or not token:
        raise FeishuRequestError("tenant_access_token", "missing token")
    return token
