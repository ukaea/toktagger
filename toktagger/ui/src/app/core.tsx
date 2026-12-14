"use client";
import type { SortDescriptor } from "@react-types/shared";
import { z } from "zod/v4";
import {
  AnnotationConflictSchema,
  ProjectMemberSchema,
  SampleWithAnnotationCountSchema,
} from "@/types";
import type {
  Project,
  ProjectMember,
  Sample,
  SamplesSummary,
  SampleUpdate,
  SampleWithAnnotationCount,
  Annotation,
  DataParams,
  GitlabLoadForm,
  LocalLoadForm,
} from "@/types";
import { RJSFSchema } from "@rjsf/utils";

// Empty in a production build so requests stay on whatever origin served the app,
// which is what lets the session cookie be sent under any hostname or scheme.
export let BACKEND_API_URL = import.meta.env.DEV ? "http://localhost:8002" : "";
if (import.meta.env.VITE_DATA_API_URL) {
  BACKEND_API_URL = import.meta.env.VITE_DATA_API_URL;
}

const CSRF_COOKIE = "tt_csrf";
const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

function readCookie(name: string): string | null {
  const match = document.cookie.match(new RegExp(`(?:^|; )${name}=([^;]*)`));
  return match ? decodeURIComponent(match[1]) : null;
}

let onUnauthorized: (() => void) | null = null;

// Registered by AuthProvider. The session cookie can expire at any point and is
// unreadable from here, so a 401 is the only signal that it has gone.
export function setUnauthorizedHandler(handler: (() => void) | null) {
  onUnauthorized = handler;
}

function isBackendRequest(url: string): boolean {
  const origin = window.location.origin;
  return (
    new URL(url, origin).origin ===
    new URL(BACKEND_API_URL || origin, origin).origin
  );
}

export async function apiFetch(
  url: string,
  options: RequestInit = {},
): Promise<Response> {
  if (!isBackendRequest(url)) {
    throw new Error(`apiFetch only supports requests to the backend: ${url}`);
  }
  // The session token lives in an httpOnly cookie the browser attaches itself, so
  // credentials must be included even cross-origin against the dev server.
  const method = (options.method ?? "GET").toUpperCase();
  const csrf = SAFE_METHODS.has(method) ? null : readCookie(CSRF_COOKIE);
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...((options.headers as Record<string, string>) ?? {}),
    ...(csrf ? { "X-CSRF-Token": csrf } : {}),
  };
  const response = await fetch(url, {
    ...options,
    headers,
    credentials: "include",
  });
  if (response.status === 401) {
    onUnauthorized?.();
  }
  return response;
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

// A save carried edits to other users' annotations that have since been deleted.
export class AnnotationConflictError extends ApiError {
  staleIds: string[];
  constructor(message: string, staleIds: string[]) {
    super(409, message);
    this.name = "AnnotationConflictError";
    this.staleIds = staleIds;
  }
}

export function formatApiDetail(body: unknown, fallback: string): string {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const messages = detail
      .map((issue: unknown) => (issue as { msg?: unknown } | null)?.msg)
      .filter((msg): msg is string => typeof msg === "string");
    if (messages.length > 0) return messages.join("; ");
  }
  return fallback;
}

// Fetch helpers below cast the response body directly, so a non-2xx response
// (e.g. 403 for a project you're not a member of) would otherwise be silently
// cast as if it were valid data. Call this before reading the body so callers
// get a real error to catch instead of garbage state.
export async function ensureOk(response: Response): Promise<Response> {
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = await response.json();
      if (body && typeof body.detail === "string") {
        detail = body.detail;
      }
    } catch {
      // Body wasn't JSON — fall back to statusText.
    }
    throw new ApiError(response.status, detail);
  }
  return response;
}

export const getURL = async (url: string) => {
  const response = await apiFetch(url);
  const payload = await response.json();
  return payload;
};

// Fails closed to [] rather than throwing, since callers use this to derive a
// per-project preference/role and have no user-facing way to retry a failed fetch.
export async function getMyMemberships(): Promise<ProjectMember[]> {
  const response = await apiFetch(`${BACKEND_API_URL}/users/me/memberships`);
  if (!response.ok) {
    return [];
  }
  const data = await response.json();
  const parsed = z.array(ProjectMemberSchema).safeParse(data);
  return parsed.success ? parsed.data : [];
}

export async function getSamplesSummary(
  project_id: string,
): Promise<SamplesSummary> {
  const url = `${BACKEND_API_URL}/projects/${project_id}/samples/summary`;
  const response = await apiFetch(url);
  const data = await response.json();
  const summary = data as SamplesSummary;
  return summary;
}

export const getSamples = async (
  sortDescriptor: SortDescriptor,
  project_id: string,
  page: number,
  samplesPerPage: number,
  shotId: string,
): Promise<SampleWithAnnotationCount[]> => {
  const params = new URLSearchParams();
  params.append("sort_by", sortDescriptor.column.toString());
  params.append("sort_direction", sortDescriptor.direction);
  params.append("start", ((page - 1) * samplesPerPage).toString());
  params.append("count", samplesPerPage.toString());

  if (shotId !== "") {
    params.append("shot_id", shotId);
  }

  const url = `${BACKEND_API_URL}/projects/${project_id}/samples?${params.toString()}`;
  const response = await ensureOk(await apiFetch(url));
  const data = await response.json();
  const parsed = z.array(SampleWithAnnotationCountSchema).safeParse(data);
  if (!parsed.success) {
    throw new Error("Received malformed sample data from the server.");
  }
  return parsed.data;
};

export const getNextSample = async (
  project_id: string,
  visited_sample_ids: string[],
  sortDescriptor: SortDescriptor | null,
): Promise<Sample | null> => {
  const params = new URLSearchParams();
  if (sortDescriptor) {
    params.append("sort_by", sortDescriptor.column.toString());
    params.append("sort_direction", sortDescriptor.direction);
  }
  const NEXT_URL =
    `${BACKEND_API_URL}/projects/${project_id}/samples/next` +
    (params.toString() ? `?${params.toString()}` : "");
  const sampleResult = await apiFetch(NEXT_URL, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(visited_sample_ids),
  });

  if (sampleResult.status === 204) {
    return null; // No next sample available
  } else if (!sampleResult.ok) {
    throw new Error(
      `Failed to fetch next sample: ${sampleResult.status} ${sampleResult.statusText}`,
    );
  }
  const data = await sampleResult.json();
  const sample = data as Sample;
  return sample;
};

export const getProjects = async (
  sortDescriptor: SortDescriptor,
  page: number,
  projectsPerPage: number,
  name: string,
): Promise<Project[]> => {
  const params = new URLSearchParams();
  params.append("sort_by", sortDescriptor.column.toString());
  params.append("sort_direction", sortDescriptor.direction);
  params.append("start", ((page - 1) * projectsPerPage).toString());
  params.append("count", projectsPerPage.toString());
  if (name !== "") {
    params.append("name", name);
  }

  const response = await ensureOk(
    await apiFetch(`${BACKEND_API_URL}/projects?${params.toString()}`),
  );
  const data = await response.json();
  const projects = data as Project[];
  return projects;
};

export const getProject = async (project_id: string): Promise<Project> => {
  const response = await ensureOk(
    await apiFetch(`${BACKEND_API_URL}/projects/${project_id}`),
  );
  const data = await response.json();
  const project = data as Project;
  return project;
};

export const deleteProject = async (project_id: string) => {
  const response = await apiFetch(`${BACKEND_API_URL}/projects/${project_id}`, {
    method: "DELETE",
    headers: {
      "Content-Type": "application/json",
    },
  });
  if (!response.ok && response.status !== 404) {
    throw new Error(`Failed to delete project: ${response.statusText}`);
  }
};

export async function getShotSample(project_id: string, shot_id: string) {
  const NEXT_URL = `${BACKEND_API_URL}/projects/${project_id}/samples?shot_id=${shot_id}`;
  const sampleResult = await apiFetch(NEXT_URL);
  const sampleArray = await sampleResult.json();
  let sample = null;
  if (sampleArray.length > 0) {
    sample = sampleArray[0];
  }
  return sample;
}

export async function getAnnotationsForSample(
  project_id: string,
  sample_id: string,
): Promise<Annotation[]> {
  const ANNOTATIONS_URL = `${BACKEND_API_URL}/projects/${project_id}/samples/${sample_id}/annotations`;
  const response = await apiFetch(ANNOTATIONS_URL);
  if (!response.ok) {
    throw new Error(`Failed to fetch annotations: ${response.statusText}`);
  }
  const annotations = await response.json();
  return annotations;
}

export async function getAnnotations(
  project_id: string,
): Promise<Annotation[]> {
  const ANNOTATIONS_URL = `${BACKEND_API_URL}/projects/${project_id}/annotations`;
  const response = await apiFetch(ANNOTATIONS_URL);
  if (!response.ok) {
    throw new Error(`Failed to fetch annotations: ${response.statusText}`);
  }
  const annotations = await response.json();
  return annotations;
}

export async function saveSampleAnnotations(
  project_id: string,
  sample_id: string,
  annotations: Annotation[],
  saveOnNavigate: boolean = true,
  userId?: string,
) {
  if (!saveOnNavigate) {
    return;
  }
  // Only validate new (_id absent/null) or own annotations; others' are saved as-is so edits don't claim their validation.
  const updatedAnnotations = annotations.map((annotation: Annotation) => ({
    ...annotation,
    validated:
      !annotation._id || annotation.created_by === userId
        ? true
        : annotation.validated,
  }));

  const ANNOTATIONS_URL = `${BACKEND_API_URL}/projects/${project_id}/samples/${sample_id}/annotations?validated=True`;
  const response = await apiFetch(ANNOTATIONS_URL, {
    method: "PUT",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(updatedAnnotations),
  });
  if (response.status === 409) {
    const conflict = AnnotationConflictSchema.safeParse(
      await response.json().catch(() => null),
    );
    if (conflict.success) {
      throw new AnnotationConflictError(
        conflict.data.detail.message,
        conflict.data.detail.stale_ids,
      );
    }
  }
  if (!response.ok) {
    throw new ApiError(
      response.status,
      `Failed to save annotations: ${response.statusText}`,
    );
  }
}

// Removes every annotation on the sample, whoever created it. The batch save (PUT)
// only replaces the caller's own annotations, so clearing another user's - or a
// model's - has to be an explicit call.
export async function deleteSampleAnnotations(
  project_id: string,
  sample_id: string,
): Promise<void> {
  await ensureOk(
    await apiFetch(
      `${BACKEND_API_URL}/projects/${project_id}/samples/${sample_id}/annotations`,
      { method: "DELETE" },
    ),
  );
}

// "manual" is the placeholder created_by used until the auth context resolves.
export function isOwnAnnotation(
  annotation: Annotation,
  userId: string | undefined,
): boolean {
  return (
    annotation._id === null ||
    annotation.created_by === userId ||
    annotation.created_by === "manual"
  );
}

/** True if the user has edited or removed another author's annotation since the last fetch. */
export function othersHaveUnsavedEdits(
  annotations: Annotation[],
  serverAnnotations: Annotation[],
  userId: string | undefined,
): boolean {
  // afterSave marks local annotations validated, so ignore it. Keys are sorted before stringifying since the two annotations are built
  // through different code paths (a fresh fetch vs. round-tripped through the drawing
  // tool) and JSON.stringify is otherwise sensitive to key insertion order.
  const signature = (annotation: Annotation) =>
    JSON.stringify(
      { ...annotation, validated: null },
      Object.keys(annotation).sort(),
    );
  const local = new Map(
    annotations
      .filter((annotation) => !isOwnAnnotation(annotation, userId))
      .map((annotation) => [annotation._id, signature(annotation)]),
  );
  return serverAnnotations
    .filter((annotation) => !isOwnAnnotation(annotation, userId))
    .some((annotation) => local.get(annotation._id) !== signature(annotation));
}

// IDs the user removed locally that the batch save cannot remove for them: the PUT
// replaces only their own annotations, so another author's - or a model's - survives.
export function removedAnnotationIds(
  serverAnnotations: Annotation[],
  keptAnnotations: Annotation[],
  userId: string | undefined,
): string[] {
  const keptIds = new Set(
    keptAnnotations.map((annotation) => annotation._id).filter(Boolean),
  );
  return serverAnnotations
    .filter(
      (annotation) =>
        annotation._id !== null &&
        !keptIds.has(annotation._id) &&
        annotation.created_by !== userId,
    )
    .map((annotation) => annotation._id as string);
}

// A removed annotation the caller does not own outlives the batch save: the PUT's
// replace step is scoped to the caller's own created_by. Delete those explicitly so
// removing a colleague's annotation persists, as Clear already does. The endpoint
// tolerates unknown ids, so this is safe to retry and needs no per-id 404 handling.
export async function deleteAnnotationsByIds(
  project_id: string,
  sample_id: string,
  annotation_ids: string[],
): Promise<void> {
  const response = await apiFetch(
    `${BACKEND_API_URL}/projects/${project_id}/samples/${sample_id}/annotations`,
    {
      method: "DELETE",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify(annotation_ids),
    },
  );
  if (!response.ok) {
    throw new ApiError(
      response.status,
      `Failed to delete annotations: ${response.statusText}`,
    );
  }
}

export async function saveAnnotations(
  project_id: string,
  annotations: Annotation[],
) {
  const ANNOTATIONS_URL = `${BACKEND_API_URL}/projects/${project_id}/annotations`;
  const response = await apiFetch(ANNOTATIONS_URL, {
    method: "PUT",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(annotations),
  });
  if (!response.ok) {
    throw new Error(`Failed to save annotations: ${response.statusText}`);
  }
}

export function importJSONFile(
  project_id: string,
  shot_id: number | null,
  file: File,
  callback?: () => void,
  errorCallback?: () => void,
): void {
  const reader = new FileReader();
  reader.onload = async (e) => {
    try {
      const parsed = JSON.parse(e.target?.result as string);
      const annotations = parsed as Annotation[];

      // If shot_id is provided, set it for all annotations that don't have it
      if (shot_id !== null) {
        annotations.map((annotation: Annotation) => {
          if (!annotation.shot_id) {
            annotation.shot_id = shot_id;
          }
          return annotation;
        });
      }

      await saveAnnotations(project_id, annotations);
      callback?.();
    } catch {
      errorCallback?.();
    }
  };
  reader.readAsText(file);
}

export function saveJSONToFile(data: object, filename: string) {
  const jsonStr = JSON.stringify(data, null, 2); // pretty print with 2 spaces
  const blob = new Blob([jsonStr], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url); // Clean up
}

export const exportAnnotations = async (project: Project, sample?: Sample) => {
  if (sample) {
    // Export annotations for the current sample only
    const annotations = await getAnnotationsForSample(project._id, sample._id);
    saveJSONToFile(
      annotations,
      `${project.name}_${sample.shot_id}_annotations.json`,
    );
  } else {
    // Export annotations for all samples in the project
    const annotations = await getAnnotations(project._id);
    saveJSONToFile(annotations, `${project.name}_all_annotations.json`);
  }
};

export const deleteSample = async (project_id: string, sample_id: string) => {
  await apiFetch(
    `${BACKEND_API_URL}/projects/${project_id}/samples/${sample_id}`,
    {
      method: "DELETE",
    },
  );
};

export const updateSample = async (
  project_id: string,
  sample_id: string,
  updates: SampleUpdate,
) => {
  const response = await apiFetch(
    `${BACKEND_API_URL}/projects/${project_id}/samples`,
    {
      method: "PUT",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify([
        {
          _id: sample_id,
          updates: updates,
        },
      ]),
    },
  );
  const data = await response.json();
  const sample = data as Sample;
  return sample;
};

export const deleteSamples = async (project_id: string) => {
  await apiFetch(`${BACKEND_API_URL}/projects/${project_id}/samples`, {
    method: "DELETE",
  });
};

export const startTraining = async (
  project_id: string,
  selected_model: string,
  useGPU: boolean,
  params: Record<string, unknown>,
  name: string,
): Promise<Response> => {
  const response = await apiFetch(
    `${BACKEND_API_URL}/projects/${project_id}/models/${selected_model}/train?use_gpu=${useGPU}`,
    {
      method: "PUT",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ params: params, name: name }),
    },
  );
  return response;
};

export const stopTraining = async (
  project_id: string,
  selected_model: string,
  model_id: string,
): Promise<Response> => {
  const response = await apiFetch(
    `${BACKEND_API_URL}/projects/${project_id}/models/${selected_model}/train?model_id=${model_id}`,
    {
      method: "DELETE",
      headers: {
        "Content-Type": "application/json",
      },
    },
  );
  return response;
};

export const startPredictions = async (
  project_id: string,
  selected_model: string,
  model_id: string,
  num_predictions: number,
  use_gpu: boolean,
  params: Record<string, unknown>,
): Promise<Response> => {
  const response = await apiFetch(
    `${BACKEND_API_URL}/projects/${project_id}/models/${selected_model}/predict?model_id=${model_id}&num_predictions=${num_predictions}&use_gpu=${use_gpu}`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ params: params }),
    },
  );
  return response;
};

export const startSamplePredictions = async (
  project_id: string,
  sample_id: string,
  selected_model: string,
  model_id: string,
  use_gpu: boolean,
  params: Record<string, unknown>,
  data_params: DataParams,
): Promise<Response> => {
  const response = await apiFetch(
    `${BACKEND_API_URL}/projects/${project_id}/samples/${sample_id}/models/${selected_model}/predict?model_id=${model_id}&use_gpu=${use_gpu}`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ params: params, data_params: data_params }),
    },
  );
  return response;
};

export const getSamplePredictions = async (
  project_id: string,
  sample_id: string,
  selected_model: string,
  task_id: string,
): Promise<Response> => {
  const response = await apiFetch(
    `${BACKEND_API_URL}/projects/${project_id}/samples/${sample_id}/models/${selected_model}/predict/${task_id}`,
    {
      method: "GET",
      headers: {
        "Content-Type": "application/json",
      },
    },
  );
  return response;
};

export const getModels = async (project_id: string): Promise<Response> => {
  const response = await apiFetch(
    `${BACKEND_API_URL}/projects/${project_id}/models`,
  );
  return response;
};

export const getModelSchema = async (
  modelName: string,
  schemaType: string,
  projectId?: string,
): Promise<RJSFSchema | null> => {
  const url =
    `${BACKEND_API_URL}/meta/models/${modelName}/${schemaType}` +
    (projectId ? `?project_id=${projectId}` : "");
  const response = await apiFetch(url);
  if (!response.ok) {
    throw new Error(`Failed to fetch model schema!`);
  }
  const data = await response.json();
  if (!data) {
    return null;
  }
  const schema: RJSFSchema = data as RJSFSchema;
  return schema;
};

export const getModelMeta = async (
  modelName: string,
): Promise<{ name: string; description: string | null; tasks: string[] }> => {
  const response = await apiFetch(
    `${BACKEND_API_URL}/meta/models/${modelName}`,
  );
  if (!response.ok) {
    throw new Error(`Failed to fetch model metadata!`);
  }
  return response.json();
};

export const getModelTrainSchema = async (
  modelName: string,
  projectId?: string,
): Promise<RJSFSchema | null> => {
  return getModelSchema(modelName, "train", projectId);
};

export const getModelPredictSchema = async (
  modelName: string,
): Promise<RJSFSchema | null> => {
  return getModelSchema(modelName, "predict");
};

export const getModelTypes = async (task: string): Promise<Response> => {
  const response = await apiFetch(
    `${BACKEND_API_URL}/meta/models?task=${task}`,
  );
  if (!response.ok) {
    throw new Error(`Failed to fetch model types!`);
  }
  return response;
};

export const getModelLoadTypes = async (): Promise<Response> => {
  const response = await apiFetch(`${BACKEND_API_URL}/meta/models/load`);
  if (!response.ok) {
    throw new Error(`Failed to fetch model types!`);
  }
  return response;
};

export const getModelLoadAllowedIds = async (
  load_method: string,
): Promise<Response> => {
  const response = await apiFetch(
    `${BACKEND_API_URL}/meta/models/load/${load_method}`,
  );
  if (!response.ok) {
    throw new Error(`Failed to fetch model load metadata!`);
  }
  return response;
};

export const startLoadModelWeights = async (
  project_id: string,
  load_type: string,
  selected_model: string,
  params: LocalLoadForm | GitlabLoadForm,
): Promise<Response> => {
  const response = await apiFetch(
    `${BACKEND_API_URL}/projects/${project_id}/models/${selected_model}/load/${load_type}`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },

      body: JSON.stringify(params),
    },
  );
  return response;
};

export const getLoadModelStatus = async (
  project_id: string,
  selected_model: string,
  task_id: string,
): Promise<Response> => {
  const response = await apiFetch(
    `${BACKEND_API_URL}/projects/${project_id}/models/${selected_model}/load/${task_id}`,
    {
      method: "GET",
      headers: {
        "Content-Type": "application/json",
      },
    },
  );
  return response;
};
