# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import base64
import hashlib
import json
import logging
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode
from uuid import UUID, uuid4

import requests
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator, validate_email
from django.db import transaction
from django.http import HttpResponse, HttpResponseRedirect
from django.middleware.csrf import get_token
from django.utils.html import format_html
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from plane.authentication.utils.login import user_login
from plane.db.models import FeishuLoginIdentity, FeishuUserBinding, Profile, User, Workspace, WorkspaceMember
from plane.license.models import Instance
from plane.utils.feishu import FEISHU_API, feishu_post
from plane.utils.permissions.base import ROLE


audit = logging.getLogger("plane.external")


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def issuer():
    return [settings.FEISHU_APP_ID, settings.FEISHU_TENANT_KEY, settings.FEISHU_WORKSPACE_SLUG]


def enterprise_email(info):
    value = info.get("enterprise_email")
    if not isinstance(value, str):
        raise ValueError
    email = value.strip().lower()
    validate_email(email)
    if len(email) > 255 or email.rsplit("@", 1)[1] not in settings.FEISHU_JIT_DOMAINS:
        raise ValueError
    return email


def provision(workspace, info):
    # Called only for unseen subjects, inside the callback transaction.
    email = enterprise_email(info)
    if User.objects.filter(email__iexact=email).exists():
        raise ValueError
    avatar = info.get("avatar_url") or ""
    try:
        URLValidator(schemes=["https"])(avatar)
    except ValidationError:
        avatar = ""
    name = (info.get("name") or "").strip()[:255]
    user = User(
        username=uuid4().hex,
        email=email,
        first_name=name,
        display_name=name,
        avatar=avatar,
        is_password_autoset=True,
        is_email_verified=True,
        last_login_medium="feishu",
    )
    user.set_unusable_password()
    user.save(force_insert=True)
    Profile.objects.create(user=user, is_onboarded=True, last_workspace_id=workspace.pk)
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=ROLE.MEMBER.value)
    subject = dict(user=user, workspace=workspace, app_id=settings.FEISHU_APP_ID, open_id=info["open_id"])
    binding = FeishuLoginIdentity.objects.create(**subject, tenant_key=settings.FEISHU_TENANT_KEY)
    FeishuUserBinding.objects.create(**subject)
    return binding


def resolve(open_id, *, oauth_info=None):
    # Only the verified browser callback may provision. Consent and MCP are read-only.
    if not settings.FEISHU_LOGIN_ENABLED or not re.fullmatch(r"ou_[a-zA-Z0-9_-]{1,125}", open_id):
        raise ValueError
    pins = json.loads(Path(settings.FEISHU_LOGIN_MAP).read_text(), object_pairs_hook=unique_keys)
    if pins["issuer"] != issuer() or not Instance.objects.filter(is_setup_done=True).exists():
        raise ValueError
    users = pins["users"]
    if (
        not isinstance(users, dict)
        or any(
            not re.fullmatch(r"ou_[a-zA-Z0-9_-]{1,125}", key) or str(UUID(value)) != value
            for key, value in users.items()
        )
        or len(set(users.values())) != len(users)
    ):
        raise ValueError

    subject = dict(app_id=settings.FEISHU_APP_ID, open_id=open_id)
    trusted = FeishuLoginIdentity.objects.filter(**subject)
    identity_row = trusted.first()
    expected = users.get(open_id)
    if not expected and not identity_row and oauth_info is not None and settings.FEISHU_JIT_ENABLED:
        # Serialize first sign-ins, then recheck after waiting for another callback.
        workspace = Workspace.objects.select_for_update().get(slug=settings.FEISHU_WORKSPACE_SLUG)
        identity_row = trusted.first()
        if not identity_row:
            if oauth_info["open_id"] != open_id or oauth_info["tenant_key"] != settings.FEISHU_TENANT_KEY:
                raise ValueError
            if FeishuUserBinding.all_objects.filter(**subject).exists():
                raise ValueError
            identity_row = provision(workspace, oauth_info)

    row = FeishuUserBinding.objects.select_related("user").get(
        workspace__slug=settings.FEISHU_WORKSPACE_SLUG,
        workspace__deleted_at__isnull=True,
        app_id=settings.FEISHU_APP_ID,
        open_id=open_id,
        deleted_at__isnull=True,
    )
    if identity_row:
        if (
            identity_row.tenant_key != settings.FEISHU_TENANT_KEY
            or identity_row.workspace_id != row.workspace_id
            or identity_row.user_id != row.user_id
            or (expected and expected != str(row.user_id))
            or (not expected and str(row.user_id) in users.values())
        ):
            raise ValueError
        expected = str(identity_row.user_id)
    elif FeishuLoginIdentity.objects.filter(user_id=row.user_id).exclude(**subject).exists():
        raise ValueError
    if not row.user.is_active or row.user.is_bot or row.user.masked_at or expected != str(row.user_id):
        raise ValueError
    if not WorkspaceMember.objects.filter(
        workspace_id=row.workspace_id, member_id=row.user_id, is_active=True, deleted_at__isnull=True
    ).exists():
        raise ValueError
    return row


def grant_key(row):
    fields = [*issuer(), row.open_id, str(row.user_id), str(row.pk), str(row.updated_at), settings.LINGINE_PUBLIC_KEY]
    return "lingine:" + hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def denied():
    return HttpResponse(
        "飞书登录或授权不可用。请联系管理员核对企业邮箱、应用范围和成员绑定，已有账号可用原方式登录。", status=403
    )


@never_cache
@require_GET
def begin(request):
    if not settings.FEISHU_LOGIN_ENABLED or request.user.is_authenticated:
        return denied()
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    request.session["feishu_flow"] = [state, verifier, time.time(), issuer()]
    params = urlencode(
        dict(
            client_id=settings.FEISHU_APP_ID,
            state=state,
            redirect_uri=callback_url(),
            code_challenge_method="S256",
            code_challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("="),
        )
    )
    return HttpResponseRedirect("https://accounts.feishu.cn/open-apis/authen/v1/authorize?" + params)


def callback_url():
    return settings.WEB_URL.rstrip("/") + "/auth/feishu/callback/"


def identity(code, verifier):
    token = feishu_post(
        "authen/v2/oauth/token",
        dict(
            client_id=settings.FEISHU_APP_ID,
            client_secret=settings.FEISHU_APP_SECRET,
            grant_type="authorization_code",
            code=code,
            code_verifier=verifier,
            redirect_uri=callback_url(),
        ),
    )
    if token["expires_in"] <= 0 or not token["access_token"]:
        raise ValueError
    response = requests.get(
        FEISHU_API + "/authen/v1/user_info",
        headers={"Authorization": "Bearer " + token["access_token"]},
        timeout=(3, 8),
        allow_redirects=False,
    )
    info = response.json()
    if response.status_code != 200 or info["code"] != 0 or info["data"]["tenant_key"] != settings.FEISHU_TENANT_KEY:
        raise ValueError
    return info["data"]


@never_cache
@require_GET
def callback(request):
    try:
        if not settings.FEISHU_LOGIN_ENABLED or request.user.is_authenticated:
            return denied()
        state, verifier, started, source = request.session.pop("feishu_flow")
        if source != issuer():
            return denied()
        if not secrets.compare_digest(state, request.GET["state"]) or not 0 <= time.time() - started <= 300:
            return denied()
        if not request.GET["code"] or not cache.add("feishu-used:" + state, True, 310):
            return denied()
        info = identity(request.GET["code"], verifier)
        with transaction.atomic():
            row = resolve(info["open_id"], oauth_info=info)
            user_login(request=request, user=row.user, is_app=True)
    except Exception as exc:
        audit.warning("Feishu callback denied reason=%s", type(exc).__name__)
        if "_auth_user_id" in request.session:
            request.session.flush()
        return denied()
    audit.info("Feishu login user=%s", row.user_id)
    return HttpResponseRedirect(settings.WEB_URL)


@never_cache
@require_http_methods(["GET", "POST"])
def consent(request):
    if not request.user.is_authenticated or not settings.LINGINE_PUBLIC_KEY:
        return denied()
    try:
        row = FeishuUserBinding.objects.get(
            user=request.user,
            workspace__slug=settings.FEISHU_WORKSPACE_SLUG,
            app_id=settings.FEISHU_APP_ID,
            deleted_at__isnull=True,
        )
        checked = resolve(row.open_id)
        if checked.user_id != request.user.pk:
            return denied()
        key = grant_key(checked)
        if request.method == "POST":
            if request.POST.get("decision") == "allow":
                cache.set(key, True, 86400)
                audit.info("Lingine grant user=%s", checked.user_id)
            elif request.POST.get("decision") == "revoke":
                cache.delete(key)
                audit.info("Lingine revoke user=%s", checked.user_id)
            else:
                return denied()
        return HttpResponse(
            format_html(
                '<meta charset="utf-8"><h1>Lingine MCP</h1><p>{} · {}</p>'
                "<p>允许同一飞书账号在 24 小时内按本人权限读写 {} 工作区的工作项和周期。</p>"
                '<form method="post"><input type="hidden" name="csrfmiddlewaretoken" value="{}">'
                '<button name="decision" value="allow">允许</button> '
                '<button name="decision" value="revoke">撤销</button></form>',
                request.user.email,
                "已授权" if cache.get(key) else "未授权",
                settings.FEISHU_WORKSPACE_SLUG,
                get_token(request),
            )
        )
    except Exception:
        return denied()


def allowed_route(method, path):
    if path == "/api/v1/users/me/":
        return method == "GET"
    prefix = "/api/v1/workspaces/" + settings.FEISHU_WORKSPACE_SLUG + "/"
    if not path.startswith(prefix):
        return False
    relative = path[len(prefix) :]
    if method == "GET" and re.fullmatch(r"projects-lite/|work-items/[\w-]+-\d+/", relative):
        return True
    project = re.fullmatch(r"projects/[a-f0-9-]{36}/(.*)", relative)
    if not project:
        return False
    routes = {
        "GET": r"|(?:project-members-lite|modules-lite|states|cycles|work-items)/"
        r"|work-items/[a-f0-9-]{36}/(?:links/)?|cycles/[a-f0-9-]{36}/(?:cycle-issues/)?"
        r"|modules/[a-f0-9-]{36}/module-issues/",
        "POST": r"work-items/|work-items/[a-f0-9-]{36}/links/|cycles/[a-f0-9-]{36}/(?:cycle|transfer)-issues/"
        r"|modules/[a-f0-9-]{36}/module-issues/",
        "PATCH": r"work-items/[a-f0-9-]{36}/",
    }
    return method in routes and bool(re.fullmatch(routes[method], project[1]))


def delegated_user(request, token):
    # One proof covers one exact request and dies with the personal grant.
    _, payload, signature = token.split(".")
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(settings.LINGINE_PUBLIC_KEY)).verify(
        bytes.fromhex(signature), payload.encode()
    )
    issued, nonce, source, subject, uid, method, target, digest = json.loads(base64.urlsafe_b64decode(payload))
    if source != issuer() or not 0 <= time.time() - issued <= 30:
        raise ValueError
    if (method, target, digest) != (request.method, request.get_full_path(), hashlib.sha256(request.body).hexdigest()):
        raise ValueError
    if not allowed_route(method, request.path):
        raise ValueError
    row = resolve(subject)
    if (
        uid != str(row.user_id)
        or cache.get(grant_key(row)) is not True
        or not cache.add("lingine-used:" + nonce, True, 60)
    ):
        raise ValueError
    audit.info("Lingine delegated user=%s method=%s", row.user_id, method)
    return row.user
