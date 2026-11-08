"use client";

import React, { useMemo } from "react";
import { TaskType } from "@/types";
import { TimeSeriesView } from "@/app/time_series/components/time-series";
import { Profile2dView } from "@/app/profile2d/components/profile2d";
import { RadialProfileView } from "@/app/radial_profile/components/radial-profile";
import ToolBar from "@/app/components/tools/toolbar";
import { useParams } from "react-router-dom";
import ErrorView from "@/app/views/error";
import ForbiddenView from "@/app/views/forbidden";
import LoadingView from "@/app/views/loading";
import { SampleProvider, useSample } from "@/app/contexts/SampleContext";
import {
  LEGACY_PANEL_ID,
  PanelDataProvider,
  PanelScope,
  panelsForProject,
  usePanelData,
} from "@/app/contexts/PanelDataContext";
import { VideoProviders, VideoView } from "@/app/video/components/video-view";
import { SampleHistoryProvider } from "@/app/contexts/SampleHistoryContext";
import { useBreadcrumbs } from "@/app/contexts/BreadcrumbContext";

const SampleView = () => {
  const { project } = useSample();
  const { error, isLoading, data } = usePanelData();
  if (!project) return null;
  if (error) return <ErrorView message={error} />;

  // Only swap in the loading view before there is anything to show: doing it on a
  // background refetch unmounts the view and loses annotations not yet synced to the sample.
  if (project.task === TaskType.TimeSeries)
    return isLoading && !data ? <LoadingView /> : <TimeSeriesView />;
  if (project.task === TaskType.Video)
    return isLoading && !data ? <LoadingView /> : <VideoView />;
  if (project.task === TaskType.Profile2D)
    return isLoading && !data ? <LoadingView /> : <Profile2dView />;
  if (project.task === TaskType.RadialProfile)
    return isLoading && !data ? <LoadingView /> : <RadialProfileView />;
  return null;
};

function SampleTaskProviders({ children }: { children: React.ReactNode }) {
  const { project } = useSample();

  if (project?.task === TaskType.Video) {
    return <VideoProviders>{children}</VideoProviders>;
  }

  return <>{children}</>;
}

function SamplePageContent(props: { sampleId: string }) {
  const { project, sample, isLoading, error, errorStatus } = useSample();
  const panels = useMemo(
    () => (project && sample ? panelsForProject(project, sample) : []),
    [project, sample],
  );
  useBreadcrumbs(
    project && sample
      ? [
          { key: "projects", label: "Projects", href: "/ui/projects" },
          {
            key: "project",
            label: `Project: ${project.name}`,
            href: `/ui/projects/${project._id}`,
          },
          { key: "samples", label: `Shot: ${sample.shot_id}` },
        ]
      : error
        ? [
            { key: "projects", label: "Projects", href: "/ui/projects" },
            {
              key: "denied",
              label: errorStatus === 403 ? "Access Denied" : "Error",
            },
          ]
        : // Spectrum renders the last breadcrumb as the (unclickable) current
          // page, so a single "Projects" crumb here can't act as a link.
          [{ key: "projects", label: "Projects", href: "/ui/projects" }],
  );

  // Data errors are shown in place of the view by SampleView so the toolbar stays usable.
  if (error && errorStatus === 403) return <ForbiddenView message={error} />;

  if (!project) {
    return isLoading ? (
      <LoadingView />
    ) : (
      <ErrorView message={error ?? "Project not found."} />
    );
  }

  if (!sample) {
    return isLoading ? (
      <LoadingView />
    ) : (
      <ErrorView message={error ?? "Sample not found."} />
    );
  }

  //  Prevent a stale render during route param transitions
  if (sample._id !== props.sampleId) {
    return error ? <ErrorView message={error} /> : <LoadingView />;
  }

  // h-full/min-h-0 hand the height of the area below the top bar down to the
  // toolbar and the view, so each can scroll internally instead of the whole
  // page growing past the bottom of the window.
  return (
    <div className="flex h-full min-h-0">
      <PanelDataProvider
        key={sample._id}
        project={project}
        sample={sample}
        panels={panels}
      >
        <PanelScope panelId={LEGACY_PANEL_ID}>
          <SampleTaskProviders>
            <ToolBar />
            <SampleView />
          </SampleTaskProviders>
        </PanelScope>
      </PanelDataProvider>
    </div>
  );
}

export default function SamplePage() {
  const { project_id, sample_id } = useParams();

  if (!project_id || !sample_id) return null;

  return (
    <SampleProvider projectId={project_id} sampleId={sample_id}>
      <SampleHistoryProvider projectId={project_id}>
        <SamplePageContent sampleId={sample_id} />
      </SampleHistoryProvider>
    </SampleProvider>
  );
}
