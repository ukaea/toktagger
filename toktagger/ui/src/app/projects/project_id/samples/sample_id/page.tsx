"use client";

import { useMemo } from "react";
import {
  Provider,
  defaultTheme,
  Breadcrumbs,
  Item,
  ToastContainer,
  Flex,
} from "@adobe/react-spectrum";
import { Project, Sample, TaskType } from "@/types";
import ToolBar from "@/app/components/tools/toolbar";
import { useParams } from "react-router-dom";
import ErrorView from "@/app/views/error";
import ForbiddenView from "@/app/views/forbidden";
import LoadingView from "@/app/views/loading";
import { SampleProvider, useSample } from "@/app/contexts/SampleContext";
import {
  PanelDataProvider,
  panelsForProject,
} from "@/app/contexts/PanelDataContext";
import { WorkspaceProvider } from "@/app/contexts/WorkspaceContext";
import { PanelFrame } from "@/app/panels/panel-frame";
import { WorkspaceView } from "@/app/panels/workspace-view";
import { SampleHistoryProvider } from "@/app/contexts/SampleHistoryContext";
import { useBreadcrumbs } from "@/app/contexts/BreadcrumbContext";

function SamplePageContent(props: { sampleId: string }) {
  const { project, sample, isLoading, error, errorStatus } = useSample();
  const panels = useMemo(
    () => (project && sample ? panelsForProject(project, sample) : []),
    [project, sample],
  );
  const panelIds = useMemo(() => panels.map((panel) => panel.id), [panels]);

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
    <div>
      <Provider theme={defaultTheme}>
        <ToastContainer placement="top" />
        <SampleDataBreadCrumbs project={project} sample={sample} />
        <PanelDataProvider
          key={sample._id}
          project={project}
          sample={sample}
          panels={panels}
        >
          <WorkspaceProvider
            panelIds={panelIds}
            linkTime={project.layout?.link_time ?? true}
          >
            <Flex>
              <ToolBar />
              {project.task === TaskType.MultiPanel ? (
                <WorkspaceView panels={panels} />
              ) : (
                panels.map((panel) => (
                  <PanelFrame key={panel.id} panel={panel} />
                ))
              )}
            </Flex>
          </WorkspaceProvider>
        </PanelDataProvider>
      </Provider>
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
