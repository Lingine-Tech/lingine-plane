/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// components
import { Outlet, redirect } from "react-router";
import { AppHeader } from "@/components/core/app-header";
import { ContentWrapper } from "@/components/core/content-wrapper";
// local components
import { PagesListHeader } from "./header";
import type { Route } from "./+types/layout";

export function clientLoader({ params: { workspaceSlug, projectId } }: Route.ClientLoaderArgs) {
  return redirect(`/${workspaceSlug}/projects/${projectId}/issues/`);
}

export default function ProjectPagesListLayout() {
  return (
    <>
      <AppHeader header={<PagesListHeader />} />
      <ContentWrapper>
        <Outlet />
      </ContentWrapper>
    </>
  );
}
