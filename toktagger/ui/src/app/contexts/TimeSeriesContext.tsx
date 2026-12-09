"use client";

import {
  Annotation,
  SelectionRange,
  TimeSeriesAnnotation,
  TimeSeriesAnnotationType,
  TimeSeriesCategory,
  TimeSeriesToolDefinition,
  ToolingCallbacks,
} from "@/types";
import React, {
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";
import { v4 as uuidv4 } from "uuid";
import { useSample } from "./SampleContext";
import { useAuth } from "./AuthContext";
import {
  convertRawAnnotationsToTimeSeries,
  convertTimeSeriesToRawAnnotations,
  isTimeSeriesAnnotation,
  randomColor,
} from "../utils";
import { Item, ItemParams, Menu, Submenu } from "react-contexify";

type TimeSeriesActions = {
  setAnnotations: (annotations: TimeSeriesAnnotation[]) => void;
  createAnnotation: (
    type: TimeSeriesAnnotationType,
    label: string,
  ) => TimeSeriesAnnotation;
  addAnnotation: (annotation: TimeSeriesAnnotation) => void;
  removeAnnotation: (id: string) => void;
  updateAnnotation: (annotation: TimeSeriesAnnotation) => void;
  getAnnotation: (id: string) => TimeSeriesAnnotation | null;
  setAnnotationTool: (tool: TimeSeriesToolDefinition | null) => void;
  registerTooling: (
    type: TimeSeriesAnnotationType,
    callbacks: ToolingCallbacks,
  ) => void;
  triggerUpdate: () => void;
  selectAnnotations: (ids: string[]) => void;
  findSelectedAnnotations: (range: SelectionRange | null) => void;
  setEditMode: (turnOn: boolean) => void;
  setOngoingAction: (state: boolean) => void;
  setFocusXRange: (range: [number, number] | null) => void;
  setAnnotationsHidden: (ids: string[], hidden: boolean) => void;
  showAllAnnotations: () => void;
  removeAnnotations: (ids: string[]) => void;
};

type TimeSeriesState = {
  annotations: TimeSeriesAnnotation[];
  activeAnnotationTool: TimeSeriesToolDefinition | null;
  toolingCallbacks: Map<TimeSeriesAnnotationType, ToolingCallbacks>;
  forceUpdate: number;
  isDrawing: boolean;
  ongoingAction: boolean;
  categories: Map<string, TimeSeriesCategory>;
  editMode: boolean;
  canAnnotate: boolean;
  focusXRange: [number, number] | null;
  hiddenIds: ReadonlySet<string>;
  visibleAnnotations: TimeSeriesAnnotation[];
};

const TimeSeriesActionsContext = createContext<TimeSeriesActions | null>(null);
const TimeSeriesStateContext = createContext<TimeSeriesState | null>(null);

export const useTimeSeriesActions = () => {
  const context = useContext(TimeSeriesActionsContext);
  if (!context) {
    throw new Error(
      "useTimeSeriesActions must be used within a TimeSeriesProvider",
    );
  }
  return context;
};

export const useTimeSeriesState = () => {
  const context = useContext(TimeSeriesStateContext);
  if (!context) {
    throw new Error(
      "useTimeSeriesState must be used within a TimeSeriesProvider",
    );
  }
  return context;
};

export const TIME_SERIES_ANNOTATION_MENU = "time-series-annotation-menu";

function isEditableEventTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable) return true;
  if (target instanceof HTMLTextAreaElement) return true;
  if (target instanceof HTMLSelectElement) return true;
  if (target instanceof HTMLInputElement) {
    return target.type !== "checkbox" && target.type !== "radio";
  }
  return false;
}

const activeToolKey = (projectId: string) => `ts-active-tool-${projectId}`;

// Reads a persisted tool, discarding anything that isn't a well-formed
// TimeSeriesToolDefinition so that corrupt storage cannot throw during render.
// The label is not checked here - that needs the project's categories, which
// are not loaded yet at this point.
function readSavedTool(projectId: string): TimeSeriesToolDefinition | null {
  if (!projectId) return null;
  const saved = sessionStorage.getItem(activeToolKey(projectId));
  if (!saved) return null;

  try {
    const parsed: unknown = JSON.parse(saved);
    if (
      typeof parsed === "object" &&
      parsed !== null &&
      typeof (parsed as TimeSeriesToolDefinition).label === "string" &&
      Object.values(TimeSeriesAnnotationType).includes(
        (parsed as TimeSeriesToolDefinition).type,
      )
    ) {
      return parsed as TimeSeriesToolDefinition;
    }
  } catch {
    // Malformed JSON - fall through and discard.
  }

  sessionStorage.removeItem(activeToolKey(projectId));
  return null;
}

const EMPTY_HIDDEN_IDS: ReadonlySet<string> = new Set();

const annotationSignature = (annotation: TimeSeriesAnnotation): string =>
  JSON.stringify([
    annotation.type,
    annotation.label,
    annotation.signal_name,
    annotation.points,
  ]);

export const TimeSeriesProvider = ({
  signalName = null,
  children,
}: {
  // Binds annotations created here to a signal; null for single-signal views.
  signalName?: string | null;
  children: React.ReactNode;
}) => {
  const {
    annotations: rawAnnotations,
    setAnnotations: setRawAnnotations,
    project,
    sample,
    canAnnotate,
  } = useSample();

  // project is guaranteed non-null here: TimeSeriesProvider is only rendered
  // after SampleView confirms project is loaded.
  const projectId = project?._id ?? "";
  const sampleId = sample?._id;
  const { user } = useAuth();

  const [annotations, setAnnotations] = useState<TimeSeriesAnnotation[]>([]);
  const [toolingCallbacks, setToolingCallbacks] = useState<
    Map<TimeSeriesAnnotationType, ToolingCallbacks>
  >(new Map());
  const [activeTool, setActiveTool] = useState<TimeSeriesToolDefinition | null>(
    null,
  );
  // A restored tool cannot be applied on mount: tooling callbacks register from
  // child components and categories come from the project, so neither is
  // available yet. Hold it here until both are, then validate and apply.
  const [pendingTool, setPendingTool] =
    useState<TimeSeriesToolDefinition | null>(() => readSavedTool(projectId));
  const [updateCounter, setUpdateCounter] = useState(0);
  const [syncCounter, setSyncCounter] = useState(0);
  const [syncRequest, setSyncRequest] = useState(0);
  const [isDrawing, setIsDrawing] = useState(false);
  const [categories, setCategories] = useState<Map<string, TimeSeriesCategory>>(
    new Map(),
  );
  const [editMode, setEditModeRaw] = useState<boolean>(
    () => sessionStorage.getItem(`ts-edit-mode-${projectId}`) === "true",
  );
  const [ongoingAction, setOngoingAction] = useState(false);
  const [focusXRange, setFocusXRange] = useState<[number, number] | null>(null);
  // Keyed by sample so hidden rows are dropped on navigation without a reset effect
  const [hiddenIdsState, setHiddenIdsState] = useState<{
    sampleId: string | undefined;
    ids: ReadonlySet<string>;
  }>({ sampleId, ids: EMPTY_HIDDEN_IDS });
  const hiddenIds =
    hiddenIdsState.sampleId === sampleId
      ? hiddenIdsState.ids
      : EMPTY_HIDDEN_IDS;

  // Viewers can't enter edit mode - gated here (rather than only disabling the
  // toolbar button) so the "e" keyboard shortcut is blocked too.
  const setEditMode = (update: boolean | ((prev: boolean) => boolean)) => {
    setEditModeRaw((prev) => {
      const next = typeof update === "function" ? update(prev) : update;
      return canAnnotate ? next : false;
    });
  };

  // If the role check resolves to "can't annotate" after edit mode was already on
  // (e.g. restored from a previous session, or a mid-session role change), drop back
  // to view mode.
  useEffect(() => {
    if (!canAnnotate) setEditModeRaw(false);
  }, [canAnnotate]);

  // Persist editMode to sessionStorage on every change
  useEffect(() => {
    if (!projectId) return;
    sessionStorage.setItem(`ts-edit-mode-${projectId}`, String(editMode));
  }, [editMode, projectId]);

  // Selection is an Edit Mode concept, so leaving Edit Mode clears it
  useEffect(() => {
    if (editMode) return;
    setAnnotations((prev) =>
      prev.some((annotation) => annotation.selected)
        ? prev.map((annotation) => ({ ...annotation, selected: false }))
        : prev,
    );
  }, [editMode]);

  // Persist activeTool to sessionStorage on every change. Skipped while a
  // restore is pending, so the initial null does not wipe the saved tool.
  useEffect(() => {
    if (!projectId || pendingTool) return;
    if (activeTool) {
      sessionStorage.setItem(
        activeToolKey(projectId),
        JSON.stringify(activeTool),
      );
    } else {
      sessionStorage.removeItem(activeToolKey(projectId));
    }
  }, [activeTool, projectId, pendingTool]);

  const lastSyncCount = useRef<number>(0);
  // Raw annotations have no id, so keep the id of each one written here stable across re-parses
  const rawAnnotationIds = useRef(new WeakMap<Annotation, string>());

  const parseRawAnnotations = (
    annotations: Annotation[],
    previous: TimeSeriesAnnotation[],
  ): TimeSeriesAnnotation[] => {
    // A save re-fetches every annotation, so match each to its previous id to keep hidden rows hidden
    const knownIds = new Set(
      annotations.flatMap((annotation) => {
        const id = rawAnnotationIds.current.get(annotation);
        return id ? [id] : [];
      }),
    );
    const idsByDbId = new Map<string, string>();
    const unsavedIdsBySignature = new Map<string, string[]>();
    previous.forEach((annotation) => {
      if (annotation.db_id) {
        idsByDbId.set(annotation.db_id, annotation.id);
      } else if (!knownIds.has(annotation.id)) {
        const signature = annotationSignature(annotation);
        unsavedIdsBySignature.set(signature, [
          ...(unsavedIdsBySignature.get(signature) ?? []),
          annotation.id,
        ]);
      }
    });

    const parsedAnnotations: TimeSeriesAnnotation[] = [];
    annotations.forEach((annotation) => {
      const parsedAnnotation = convertRawAnnotationsToTimeSeries(annotation);
      if (!parsedAnnotation) return;
      const id =
        rawAnnotationIds.current.get(annotation) ??
        (parsedAnnotation.db_id
          ? idsByDbId.get(parsedAnnotation.db_id)
          : undefined) ??
        unsavedIdsBySignature
          .get(annotationSignature(parsedAnnotation))
          ?.shift() ??
        parsedAnnotation.id;
      parsedAnnotations.push({ ...parsedAnnotation, id });
    });
    return parsedAnnotations;
  };

  const parseTimeSeriesAnnotations = (
    annotations: TimeSeriesAnnotation[],
  ): Annotation[] => {
    const parsedAnnotations: Annotation[] = [];
    annotations.forEach((annotation) => {
      const parsedAnnotation = convertTimeSeriesToRawAnnotations(annotation);
      if (parsedAnnotation) parsedAnnotations.push(parsedAnnotation);
    });
    return parsedAnnotations;
  };

  // The sample's annotations are shared with other tools, so this view must replace
  // only its own and carry the rest through untouched. Without this, annotations it
  // cannot represent - shot labels, for example - are lost on every edit.
  const mergeTimeSeriesAnnotations = (
    previous: Annotation[],
    updated: TimeSeriesAnnotation[],
  ): Annotation[] => {
    // TimeSeriesAnnotation carries none of project_id, sample_id, shot_id, timestamp,
    // validated or uncertainty, so the conversion back has to invent them. Right for a
    // shape drawn here, but for an annotation that already exists those invented values
    // would be written over the stored ones - downgrading somebody else's validated
    // work on any edit before a save, and making every untouched annotation look edited
    // to othersHaveUnsavedEdits (see core.tsx), which diffs on the full object.
    const stored = new Map(
      previous
        .filter((annotation) => annotation._id)
        .map((annotation) => [annotation._id, annotation]),
    );
    return [
      ...previous.filter((annotation) => !isTimeSeriesAnnotation(annotation)),
      ...updated.flatMap((annotation) => {
        const converted = convertTimeSeriesToRawAnnotations(annotation);
        if (!converted) return [];
        const existing = converted._id ? stored.get(converted._id) : undefined;
        const raw: Annotation = existing
          ? {
              ...converted,
              project_id: existing.project_id,
              sample_id: existing.sample_id,
              shot_id: existing.shot_id,
              timestamp: existing.timestamp,
              validated: existing.validated,
              uncertainty: existing.uncertainty,
            }
          : converted;
        rawAnnotationIds.current.set(raw, annotation.id);
        return [raw];
      }),
    ];
  };

  // Discards any in-progress annotation for the currently active tool and clears the
  // ongoing-action flag - used whenever a draw is abandoned rather than completed normally
  const cancelOngoingAction = () => {
    if (!ongoingAction) return;
    if (activeTool) {
      toolingCallbacks.get(activeTool.type)?.cancel?.();
    }
    setOngoingAction(false);
  };

  useEffect(() => {
    if (!project) return;
    const timeSeriesCategories: Map<string, TimeSeriesCategory> = new Map();
    if (project.time_point_labels) {
      project.time_point_labels.forEach((label, index) => {
        const category_id = `${TimeSeriesAnnotationType.TIME_POINT}_${label}`;
        timeSeriesCategories.set(category_id, {
          label,
          color: randomColor(index),
          type: TimeSeriesAnnotationType.TIME_POINT,
        });
      });
    }
    if (project.time_region_labels) {
      project.time_region_labels.forEach((label, index) => {
        const category_id = `${TimeSeriesAnnotationType.TIME_REGION}_${label}`;
        timeSeriesCategories.set(category_id, {
          label,
          color: randomColor(index),
          type: TimeSeriesAnnotationType.TIME_REGION,
        });
      });
    }
    if (project.bounding_box_labels) {
      project.bounding_box_labels.forEach((label, index) => {
        const category_id = `${TimeSeriesAnnotationType.BOUNDING_BOX}_${label}`;
        timeSeriesCategories.set(category_id, {
          label,
          color: randomColor(index),
          type: TimeSeriesAnnotationType.BOUNDING_BOX,
        });
      });
    }
    if (project.polygon_labels) {
      project.polygon_labels.forEach((label, index) => {
        const category_id = `${TimeSeriesAnnotationType.POLYGON}_${label}`;
        timeSeriesCategories.set(category_id, {
          label,
          color: randomColor(index),
          type: TimeSeriesAnnotationType.POLYGON,
        });
      });
    }
    setCategories(timeSeriesCategories);
  }, [project]);

  // This is a reference to allow the up-to-date function to be called from within an effect without triggering a refresh
  const cancelOngoingActionRef = useRef(cancelOngoingAction);
  useEffect(() => {
    cancelOngoingActionRef.current = cancelOngoingAction;
  }, [cancelOngoingAction]);

  useEffect(() => {
    cancelOngoingActionRef.current(); // If the annotations are changed, any ongoing annotations must be cancelled
    setAnnotations((previous) => parseRawAnnotations(rawAnnotations, previous));
  }, [parseRawAnnotations, rawAnnotations]);

  // Each request restarts the timer; a ref-held timeout would stop the compiler memoising the callers.
  const requestSync = () => {
    setSyncRequest((prev) => prev + 1);
  };

  useEffect(() => {
    if (syncRequest === 0) return;
    const timeout = setTimeout(() => {
      setSyncCounter((prev) => (prev + 1) % 100);
    }, 100);
    return () => clearTimeout(timeout);
  }, [syncRequest]);

  const syncAnnotations = () => {
    if (ongoingAction) {
      requestSync();
      return;
    }
    setRawAnnotations((prev) => mergeTimeSeriesAnnotations(prev, annotations));
  };

  useEffect(() => {
    if (lastSyncCount.current === syncCounter) return;
    lastSyncCount.current = syncCounter;
    syncAnnotations();
  }, [syncAnnotations, syncCounter]);

  const createAnnotation = (
    type: TimeSeriesAnnotationType,
    label: string,
  ): TimeSeriesAnnotation => {
    const id = uuidv4();
    return {
      id,
      db_id: null,
      created_by: user?._id ?? "manual",
      created_by_name: user?.username,
      label,
      signal_name: signalName,
      type,
      points: [],
      selected: false,
    };
  };

  const addAnnotation = (annotation: TimeSeriesAnnotation) => {
    requestSync();
    setAnnotations((prev) => [...prev, annotation]);
  };

  const removeAnnotation = (id: string) => {
    requestSync();
    setAnnotations((prev) => prev.filter((annotation) => annotation.id !== id));
  };

  const getAnnotation = (id: string) => {
    annotations.forEach((annotation) => {
      if (annotation.id === id) return annotation;
    });
    console.warn(`Annotation with id: ${id} could not be found`);
    return null;
  };

  const registerTooling = (
    type: TimeSeriesAnnotationType,
    callbacks: ToolingCallbacks,
  ) => {
    setToolingCallbacks((prev) => {
      if (prev.has(type)) return prev;
      const newMap = new Map(prev);
      newMap.set(type, callbacks);
      return newMap;
    });
  };

  const setAnnotationTool = (tool: TimeSeriesToolDefinition | null) => {
    if (!tool || toolingCallbacks.has(tool.type)) {
      cancelOngoingAction(); // Switching tools mid-draw abandons whatever was in progress
      setActiveTool(tool);
      return;
    }
    console.warn(
      `Could not set ${tool.type} as active tool since no callback has been registered`,
    );
  };

  // Lets a mid-draw annotation be abandoned via Escape, in addition to switching tools
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        cancelOngoingAction();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [cancelOngoingAction]);

  // Apply a restored tool once tooling and categories have registered. The
  // label is checked against the project's current categories, since it may
  // have been removed since the tool was saved; setAnnotationTool applies the
  // remaining guard that a callback exists for the type.
  useEffect(() => {
    if (!pendingTool) return;
    if (toolingCallbacks.size === 0 || categories.size === 0) return;

    const labelExists = Array.from(categories.values()).some(
      (category) =>
        category.type === pendingTool.type &&
        category.label === pendingTool.label,
    );
    if (labelExists) {
      setAnnotationTool(pendingTool);
    } else {
      sessionStorage.removeItem(activeToolKey(projectId));
    }
    setPendingTool(null);
  }, [pendingTool, toolingCallbacks, categories, projectId, setAnnotationTool]);

  const updateAnnotation = (annotation: TimeSeriesAnnotation) => {
    requestSync();
    setAnnotations((prev) =>
      prev.map((item) =>
        item.id === annotation.id
          ? { ...annotation, selected: item.selected }
          : item,
      ),
    );
  };

  const triggerUpdate = () => {
    setUpdateCounter((prev) => (prev + 1) % 100);
  };

  const isAnnotationHidden = (annotation: TimeSeriesAnnotation) =>
    hiddenIds.has(annotation.id);

  const visibleAnnotations = annotations.filter(
    (annotation) => !isAnnotationHidden(annotation),
  );

  const setAnnotationsHidden = (ids: string[], hidden: boolean) => {
    const next = new Set(hiddenIds);
    ids.forEach((id) => (hidden ? next.add(id) : next.delete(id)));
    setHiddenIdsState({ sampleId, ids: next });

    if (hidden) {
      const changed = new Set(ids);
      setAnnotations((prev) =>
        prev.map((annotation) =>
          annotation.selected && changed.has(annotation.id)
            ? { ...annotation, selected: false }
            : annotation,
        ),
      );
    }
  };

  const showAllAnnotations = () => {
    setHiddenIdsState({ sampleId, ids: EMPTY_HIDDEN_IDS });
  };

  const selectAnnotations = (ids: string[]) => {
    if (!editMode) return;

    const updated_state: TimeSeriesAnnotation[] = annotations.map(
      (annotation) => {
        if (ids.includes(annotation.id)) {
          return { ...annotation, selected: true };
        }
        return { ...annotation, selected: false };
      },
    );

    setAnnotations(updated_state);
  };

  const findSelectedAnnotations = (range: SelectionRange | null) => {
    if (!editMode) return;

    if (!range) {
      const updated_state: TimeSeriesAnnotation[] = annotations.map(
        (annotation) => ({ ...annotation, selected: false }),
      );
      setAnnotations(updated_state);
      return;
    }

    const updated_state: TimeSeriesAnnotation[] = annotations.map(
      (annotation) => {
        if (isAnnotationHidden(annotation)) {
          return { ...annotation, selected: false };
        }
        if (annotation.type === TimeSeriesAnnotationType.TIME_REGION) {
          if (
            annotation.points[0].x > range.x.low &&
            annotation.points[1].x < range.x.high
          ) {
            return { ...annotation, selected: true };
          }
          return { ...annotation, selected: false };
        }
        if (annotation.type === TimeSeriesAnnotationType.TIME_POINT) {
          if (
            annotation.points[0].x > range.x.low &&
            annotation.points[0].x < range.x.high
          ) {
            return { ...annotation, selected: true };
          }
          return { ...annotation, selected: false };
        }
        if (annotation.type === TimeSeriesAnnotationType.BOUNDING_BOX) {
          if (
            annotation.points[0].x > range.x.low &&
            annotation.points[1].x < range.x.high &&
            annotation.points[1].y > range.y.low &&
            annotation.points[0].y < range.y.high
          ) {
            return { ...annotation, selected: true };
          }
          return { ...annotation, selected: false };
        }
        if (annotation.type === TimeSeriesAnnotationType.POLYGON) {
          const selected =
            annotation.points.length > 0 &&
            annotation.points.every(
              (point) =>
                point.x >= range.x.low &&
                point.x <= range.x.high &&
                point.y >= range.y.low &&
                point.y <= range.y.high,
            );

          return {
            ...annotation,
            selected,
          };
        }
        return { ...annotation, selected: false };
      },
    );

    setAnnotations(updated_state);
  };

  const batchUpdateLabels = (category: TimeSeriesCategory) => {
    const updatedState: TimeSeriesAnnotation[] = annotations.map(
      (annotation) => {
        // Label should only be changed if it is the annotation is the correct type and selected
        if (annotation.type === category.type && annotation.selected) {
          return { ...annotation, label: category.label };
        }
        return annotation;
      },
    );

    setRawAnnotations((prev) => mergeTimeSeriesAnnotations(prev, updatedState));
  };

  // Writes straight through to the sample's annotations, unlike removeAnnotation,
  // which only drops a half-drawn shape from this view's own working copy.
  const deleteAnnotations = (
    shouldDelete: (annotation: TimeSeriesAnnotation) => boolean,
  ) => {
    setRawAnnotations((prev) =>
      mergeTimeSeriesAnnotations(
        prev,
        annotations.filter((annotation) => !shouldDelete(annotation)),
      ),
    );
  };

  const batchDeleteAnnotations = () =>
    deleteAnnotations((annotation) => annotation.selected ?? false);

  const removeAnnotations = (ids: string[]) => {
    const removed = new Set(ids);
    deleteAnnotations((annotation) => removed.has(annotation.id));
  };

  const actionsValue: TimeSeriesActions = {
    setAnnotations,
    createAnnotation,
    addAnnotation,
    removeAnnotation,
    setAnnotationTool,
    registerTooling,
    updateAnnotation,
    getAnnotation,
    triggerUpdate,
    selectAnnotations,
    findSelectedAnnotations,
    setEditMode,
    setOngoingAction,
    setFocusXRange,
    setAnnotationsHidden,
    showAllAnnotations,
    removeAnnotations,
  };

  const stateValue: TimeSeriesState = {
    annotations,
    activeAnnotationTool: activeTool,
    toolingCallbacks,
    forceUpdate: updateCounter,
    isDrawing,
    ongoingAction,
    categories,
    editMode,
    canAnnotate,
    focusXRange,
    hiddenIds,
    visibleAnnotations,
  };

  useEffect(() => {
    if (!editMode) return;

    const deleteSelection = (event: KeyboardEvent) => {
      if (event.key === "Delete" || event.key === "Backspace") {
        batchDeleteAnnotations();
      }
    };

    document.addEventListener("keydown", deleteSelection);

    return () => {
      document.removeEventListener("keydown", deleteSelection);
    };
  }, [
    annotations,
    batchDeleteAnnotations,
    editMode,
    parseTimeSeriesAnnotations,
    setRawAnnotations,
  ]);

  // setEditMode is re-created whenever canAnnotate changes, so it's read through a ref
  // rather than a dependency here - re-registering these listeners on that change would
  // tear down the "Control" keydown/keyup pair mid-drag and break the ctrl-drag gesture
  // tools rely on to draw. The ref always has the latest guard.
  const setEditModeRef = useRef(setEditMode);
  useEffect(() => {
    setEditModeRef.current = setEditMode;
  }, [setEditMode]);

  useEffect(() => {
    const keyDownHandler = (event: KeyboardEvent) => {
      if (isEditableEventTarget(event.target)) return;

      if (event.key === "Control") {
        setIsDrawing(true);
      }

      if (event.key === "e") {
        setEditModeRef.current((prev) => !prev);
      }
    };

    const keyUpHandler = (event: KeyboardEvent) => {
      if (event.key === "Control") {
        setIsDrawing(false);
      }
    };

    document.addEventListener("keydown", keyDownHandler);
    document.addEventListener("keyup", keyUpHandler);

    return () => {
      document.removeEventListener("keydown", keyDownHandler);
      document.removeEventListener("keyup", keyUpHandler);
    };
  }, []);

  const annotationLabels = Array.from(categories.values()).map(
    (category, index) => {
      return (
        <Item
          key={`update${index}`}
          id={`update${index}`}
          hidden={({ props }) => props.annotation.type !== category.type}
          onClick={({ props }) => {
            const annotation = props.annotation as TimeSeriesAnnotation;
            // If this annotation is selected, batch update all selected annotation
            if (annotation.selected) {
              batchUpdateLabels(category);
              return;
            }

            // If the annotation is not selected, only update this one
            const newAnnotation: TimeSeriesAnnotation = {
              ...props.annotation,
              label: category.label,
            };
            updateAnnotation(newAnnotation);
          }}
        >
          {category.label}
        </Item>
      );
    },
  );

  return (
    <TimeSeriesActionsContext.Provider value={actionsValue}>
      <TimeSeriesStateContext value={stateValue}>
        {children}
        <Menu id={`${TIME_SERIES_ANNOTATION_MENU}`}>
          <Item
            id="delete"
            onClick={({ props }: ItemParams) => {
              const annotation = props.annotation as TimeSeriesAnnotation;
              // If this annotation is selected, batch delete all selected annotation
              if (annotation.selected) {
                batchDeleteAnnotations();
                return;
              }

              // If the annotation is not selected, only delete this one
              deleteAnnotations(
                (candidate) => candidate.id === props.annotation.id,
              );
            }}
          >
            Delete
          </Item>
          <Submenu label="Set type">{annotationLabels}</Submenu>
        </Menu>
      </TimeSeriesStateContext>
    </TimeSeriesActionsContext.Provider>
  );
};
