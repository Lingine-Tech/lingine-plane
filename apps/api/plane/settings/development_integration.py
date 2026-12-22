# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import json
import re
from uuid import UUID

from django.core.exceptions import ImproperlyConfigured


def project_bindings(raw):
    """Each repository and runner credential belongs to exactly one project."""
    try:
        projects = json.loads(raw)
        repositories = set()
        credentials = set()
        for key, config in projects.items():
            org = config.get("organization")
            if "organization" in config and (
                not isinstance(org, dict)
                or type(org.get("id")) is not int
                or org["id"] < 1
                or not re.fullmatch("[A-Za-z0-9-]+", org["login"])
                or config.get("enable_delegation")
                or config.get("runner_sha256")
            ):
                raise ValueError
            if str(UUID(key)) != key or (not config["repos"] and not org):
                raise ValueError
            for repo, binding in config["repos"].items():
                if binding.get("webhook") == "repository":
                    organization = binding.get("organization_id")
                    if "installation" in binding or (
                        "organization_id" in binding and (type(organization) is not int or organization < 1)
                    ):
                        raise ValueError
                elif (
                    "webhook" in binding
                    or "organization_id" in binding
                    or type(binding.get("installation")) is not int
                    or binding["installation"] < 1
                ):
                    raise ValueError
                if (
                    repo in repositories
                    or not re.fullmatch("[1-9][0-9]{0,17}", repo)
                    or not re.fullmatch("[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", binding["name"])
                    or binding["name"].split("/")[1] in (".", "..")
                ):
                    raise ValueError
                repositories.add(repo)
            if not isinstance(config.get("enable_delegation", False), bool):
                raise ValueError
            if not isinstance(config.get("link_only", False), bool):
                raise ValueError
            digest = config.get("runner_sha256")
            if digest is not None:
                if digest in credentials or not re.fullmatch("[0-9a-f]{64}", digest):
                    raise ValueError
                credentials.add(digest)
            if not all(isinstance(v, str) and v for v in [config.get("open", "-"), *config.get("merged", {}).values()]):
                raise ValueError
        return projects
    except (AttributeError, ValueError, KeyError, TypeError):
        raise ImproperlyConfigured("Invalid DEVELOPMENT_PROJECTS or shared repository/credential") from None
