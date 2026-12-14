import { Config, PlotlyHTMLElement } from "plotly.js";
import { z } from "zod/v4";

// Display only; the raw created_by value is kept for ownership checks, filtering, etc.
export const CreatedBySchema = z.object({
  created_by: z.string().default("manual"),
  // Read-only author name the backend resolves from created_by.
  created_by_name: z.string().nullish(),
  created_by_deleted: z.boolean().optional(),
});
export type CreatedByFields = z.infer<typeof CreatedBySchema>;

export const pickCreatedBy = ({
  created_by,
  created_by_name,
  created_by_deleted,
}: CreatedByFields): CreatedByFields => ({
  created_by,
  created_by_name,
  created_by_deleted,
});

export const BaseAnnotationSchema = CreatedBySchema.extend({
  _id: z.string().nullable().default(null),
  project_id: z.string().nullable().default(null),
  sample_id: z.string().nullable().default(null),
  shot_id: z.number().optional(),
  timestamp: z.string().optional(),
  validated: z.boolean().nullable().default(null),
  uncertainty: z.number().nullable().default(1),
  signal_name: z.string().nullable().default(null),
  label: z.string(),
  type: z.string(),
});

export type BaseAnnotation = z.infer<typeof BaseAnnotationSchema>;

export const TimeRegionSchema = BaseAnnotationSchema.extend({
  type: z.literal("time_region"),
  time_min: z.number(),
  time_max: z.number(),
});
export type TimeRegion = z.infer<typeof TimeRegionSchema>;

export const TimePointSchema = BaseAnnotationSchema.extend({
  type: z.literal("time_point"),
  time: z.number(),
});
export type TimePoint = z.infer<typeof TimePointSchema>;

export const ClassLabelSchema = BaseAnnotationSchema.extend({
  type: z.literal("class_label"),
});
export type ClassLabel = z.infer<typeof ClassLabelSchema>;

export const BoundingBoxSchema = BaseAnnotationSchema.extend({
  type: z.literal("bounding_box"),
  height: z.number(),
  width: z.number(),
  x_min: z.number(),
  y_min: z.number(),
});

export type BoundingBox = z.infer<typeof BoundingBoxSchema>;

export const VideoAnnotationBaseSchema = BaseAnnotationSchema.extend({
  frame: z.number().int(),
  track_id: z.string(), // force string
});

export const VideoFrameLabelSchema = VideoAnnotationBaseSchema.extend({
  type: z.literal("video_frame_label"),
});

export type VideoFrameLabel = z.infer<typeof VideoFrameLabelSchema>;

export const VideoBoundingBoxSchema = VideoAnnotationBaseSchema.extend({
  type: z.literal("video_bounding_box"),
  height: z.number().int(),
  width: z.number().int(),
  x_min: z.number().int(),
  y_min: z.number().int(),
});

export type VideoBoundingBox = z.infer<typeof VideoBoundingBoxSchema>;
export type VideoBoundingBoxInput = z.input<typeof VideoBoundingBoxSchema>;

const PolygonCoordinatesSchema = z
  .array(z.number())
  .min(6)
  .refine((coordinates) => coordinates.length % 2 === 0, {
    message: "A polygon must contain an even number of coordinates",
  });

const VideoPolygonCoordinatesSchema = z
  .array(z.number().int())
  .min(6)
  .refine((coordinates) => coordinates.length % 2 === 0, {
    message: "A polygon must contain an even number of coordinates",
  });

export const PolygonSchema = BaseAnnotationSchema.extend({
  type: z.literal("polygon"),
  segmentation: z.array(PolygonCoordinatesSchema).length(1),
});

export type Polygon = z.infer<typeof PolygonSchema>;

export const VideoPolygonSchema = VideoAnnotationBaseSchema.extend({
  type: z.literal("video_polygon"),
  segmentation: z.array(VideoPolygonCoordinatesSchema).length(1),
});

export type VideoPolygon = z.infer<typeof VideoPolygonSchema>;
export type VideoPolygonInput = z.input<typeof VideoPolygonSchema>;

export const VideoPointSchema = VideoAnnotationBaseSchema.extend({
  type: z.literal("video_point"),
  x: z.number().int(),
  y: z.number().int(),
});

export type VideoPoint = z.infer<typeof VideoPointSchema>;
export type VideoPointInput = z.input<typeof VideoPointSchema>;

export const VideoShapeSchema = z.discriminatedUnion("type", [
  VideoBoundingBoxSchema,
  VideoPolygonSchema,
  VideoPointSchema,
]);

export type VideoShapeInput = z.input<typeof VideoShapeSchema>;

export const AnnotationSchema = z.union([
  TimePointSchema,
  TimeRegionSchema,
  ClassLabelSchema,
  BoundingBoxSchema,
  PolygonSchema,
  VideoBoundingBoxSchema,
  VideoPolygonSchema,
  VideoPointSchema,
  VideoFrameLabelSchema,
]);
export type Annotation = z.infer<typeof AnnotationSchema>;

export const AnnotationConflictSchema = z.object({
  detail: z.object({
    message: z.string(),
    stale_ids: z.array(z.string()),
  }),
});

export type NavAdapter = {
  getAnnotations: () => Annotation[];
  // includeOthers clears every annotation on the sample rather than only the
  // caller's own. The Clear button passes the "Show Others' Annotations" state, so
  // what the button discards is always what the user can see.
  clear: (includeOthers?: boolean) => void | Promise<void>;
  // Deletes the annotations the user removed that a save cannot remove for them.
  syncRemovals?: () => Promise<void>;
  afterSave?: () => void;
};

export const AnnotationsSchema = z.array(AnnotationSchema);
export type Annotations = z.infer<typeof AnnotationsSchema>;

export const TimeSeriesDataSchema = z.object({
  time: z.array(z.number()),
  // Nullable: the API serialises NaN samples in a signal as null.
  values: z.array(z.number().nullable()),
});
export type TimeSeriesData = z.infer<typeof TimeSeriesDataSchema>;

export const MultiVariateTimeSeriesDataSchema = z.object({
  // Null marks a signal the server could not load.
  values: z.record(z.string(), TimeSeriesDataSchema.nullable()),
});
export type MultiVariateTimeSeriesData = z.infer<
  typeof MultiVariateTimeSeriesDataSchema
>;

export const Profile2DDataSchema = z.object({
  time: z.array(z.number()),
  dim_1: z.array(z.number()),
  // Nullable: the API serialises NaN samples in a profile as null.
  values: z.array(z.array(z.number().nullable())),
});
export type Profile2DData = z.infer<typeof Profile2DDataSchema>;

export const RadialProfileDataSchema = z.object({
  time: z.array(z.number()),
  // Indexed [time][channel]; radius is per slice since channel positions can drift.
  radius: z.array(z.array(z.number().nullable())),
  // Profiles on the same grid as radius, in subplot order.
  profiles: z.record(z.string(), z.array(z.array(z.number().nullable()))),
  time_series: z.record(z.string(), TimeSeriesDataSchema),
});
export type RadialProfileData = z.infer<typeof RadialProfileDataSchema>;
export const ImageDataSchema = z.object({
  frame: z.number(),
  values: z.string(), // base64 PNG
});
export type ImageData = z.infer<typeof ImageDataSchema>;

export const DataSchema = z.union([
  TimeSeriesDataSchema,
  MultiVariateTimeSeriesDataSchema,
  Profile2DDataSchema,
  RadialProfileDataSchema,
  ImageDataSchema,
]);
export type Data = z.infer<typeof DataSchema>;

// SampleContext has already validated data against its task's schema; these only narrow the union.
export const isMultiVariateTimeSeriesData = (
  data: Data | null,
): data is MultiVariateTimeSeriesData =>
  data !== null && !("time" in data) && !("frame" in data);

export const isRadialProfileData = (
  data: Data | null,
): data is RadialProfileData => data !== null && "radius" in data;

export const CompositeDataSchema = z.object({
  values: z.record(z.string(), DataSchema),
});
export type CompositeData = z.infer<typeof CompositeDataSchema>;

export const CategorySchema = z.object({
  name: z.string(),
  color: z.string(),
});
export type Category = z.infer<typeof CategorySchema>;

export const BaseDisplayAnnotationSchema = z.object({
  created_by: z.string().default("manual"),
  selected: z.boolean().default(false),
  category: CategorySchema,
});

export type BaseDisplayAnnotation = z.infer<typeof BaseDisplayAnnotationSchema>;

export const ZoneSchema = BaseDisplayAnnotationSchema.extend({
  x0: z.number(),
  x1: z.number(),
});
export type Zone = z.infer<typeof ZoneSchema>;

export const VSpanSchema = BaseDisplayAnnotationSchema.extend({
  x: z.number(),
});
export type VSpan = z.infer<typeof VSpanSchema>;

export const DisplayAnnotationSchema = z.union([ZoneSchema, VSpanSchema]);
export type DisplayAnnotation = z.infer<typeof DisplayAnnotationSchema>;

export enum TaskType {
  TimeSeries = "time-series",
  Profile2D = "profile-2d",
  Video = "video",
  RadialProfile = "radial-profile",
  MultiPanel = "multi-panel",
}

export const TaskSchema = z.enum([
  TaskType.TimeSeries,
  TaskType.Profile2D,
  TaskType.Video,
  TaskType.RadialProfile,
  TaskType.MultiPanel,
]);

export const DEFAULT_SOURCE = "default";

export const DataSourceSchema = z.object({
  name: z.string().min(1),
  data_loader: z.string(),
});
export type DataSource = z.infer<typeof DataSourceSchema>;

export const GridPlacementSchema = z.object({
  col: z.number().int().min(1).default(1),
  row: z.number().int().min(1).default(1),
  col_span: z.number().int().min(1).default(1),
  row_span: z.number().int().min(1).default(1),
});
export type GridPlacement = z.infer<typeof GridPlacementSchema>;

export const PanelBaseSchema = z.object({
  id: z.string().min(1),
  title: z.string().nullable().optional(),
  source: z.string().default(DEFAULT_SOURCE),
  grid: GridPlacementSchema.default({
    col: 1,
    row: 1,
    col_span: 1,
    row_span: 1,
  }),
});

export const TimeSeriesPanelSchema = PanelBaseSchema.extend({
  kind: z.literal("time_series"),
  signals: z.array(z.string()).min(1),
});
export type TimeSeriesPanel = z.infer<typeof TimeSeriesPanelSchema>;

export const Profile2DPanelSchema = PanelBaseSchema.extend({
  kind: z.literal("profile_2d"),
  signal: z.string(),
});
export type Profile2DPanel = z.infer<typeof Profile2DPanelSchema>;

export const RadialProfilePanelSchema = PanelBaseSchema.extend({
  kind: z.literal("radial_profile"),
  profile_signals: z.array(z.string()).min(1),
  time_series_signals: z.array(z.string()).default([]),
});
export type RadialProfilePanel = z.infer<typeof RadialProfilePanelSchema>;

export const VideoPanelSchema = PanelBaseSchema.extend({
  kind: z.literal("video"),
  signal: z.string().nullable().optional(),
});
export type VideoPanel = z.infer<typeof VideoPanelSchema>;

export const PanelSchema = z.union([
  TimeSeriesPanelSchema,
  Profile2DPanelSchema,
  RadialProfilePanelSchema,
  VideoPanelSchema,
]);
export type Panel = z.infer<typeof PanelSchema>;
export type PanelKind = Panel["kind"];

export const DEFAULT_TAB_TITLE = "Main";

export const LayoutTabSchema = z.object({
  title: z.string().min(1),
  panels: z.array(PanelSchema).min(1),
});
export type LayoutTab = z.infer<typeof LayoutTabSchema>;

// Mirrors the backend: a layout with only `panels` is one tab.
const panelsToTabs = (data: unknown): unknown => {
  if (
    typeof data !== "object" ||
    data === null ||
    "tabs" in data ||
    !("panels" in data)
  )
    return data;
  const { panels, ...rest } = data;
  return { ...rest, tabs: [{ title: DEFAULT_TAB_TITLE, panels }] };
};

export const LayoutSchema = z.preprocess(
  panelsToTabs,
  z.object({
    tabs: z.array(LayoutTabSchema).min(1),
    link_time: z.boolean().default(true),
  }),
);
export type Layout = z.infer<typeof LayoutSchema>;

export const ProjectSchema = z.object({
  _id: z.string().nullable(),
  name: z.string(),
  task: TaskSchema,
  query_strategy: z.string(),
  data_loader: z.string(),
  timestamp: z.string().optional(),
  time_min: z.number().nullable().optional(),
  time_max: z.number().nullable().optional(),
  min_time_step: z.number().nullable().optional(),
  model_types: z.array(z.string()),
  shot_labels: z.array(z.string()).default([]),
  time_region_labels: z.array(z.string()).default([]),
  time_point_labels: z.array(z.string()).default([]),
  bounding_box_labels: z.array(z.string()).default([]),
  polygon_labels: z.array(z.string()).default([]),
  video_bounding_box_labels: z.array(z.string()).default([]),
  sources: z.array(DataSourceSchema).default([]),
  layout: LayoutSchema.nullable().optional(),
  layout_yaml: z.string().nullable().optional(),
});
export type Project = z.infer<typeof ProjectSchema>;

export const ProjectUpdateSchema = ProjectSchema.omit({
  _id: true,
  task: true,
  data_loader: true,
  timestamp: true,
  model_types: true,
});
export type ProjectUpdate = z.infer<typeof ProjectUpdateSchema>;

export const FileDataSchema = z.object({
  file_name: z.string(),
  type: z.string(),
  protocol: z.string(),
});
export type FileData = z.infer<typeof FileDataSchema>;

export const TimeSeriesFileDataSchema = FileDataSchema.extend({
  signal_names: z.array(z.string()),
});
export type TimeSeriesFileData = z.infer<typeof TimeSeriesFileDataSchema>;

export const ImageArrayFileDataSchema = FileDataSchema.extend({
  signal_name: z.string().optional(),
});
export type ImageArrayFileData = z.infer<typeof ImageArrayFileDataSchema>;

export const ShotDataSchema = z.object({
  protocol: z.string(),
  signal_names: z.array(z.string()),
});
export type ShotData = z.infer<typeof ShotDataSchema>;

export const SampleDataSchema = z.union([
  TimeSeriesFileDataSchema,
  ImageArrayFileDataSchema,
  FileDataSchema,
  ShotDataSchema,
]);
export type SampleData = z.infer<typeof SampleDataSchema>;

export const SampleSchema = z.object({
  _id: z.string().optional(),
  timestamp: z.string(),
  project_id: z.string().optional(),
  shot_id: z.number(),
  data: SampleDataSchema,
  sources: z.record(z.string(), SampleDataSchema).optional(),
  validated_annotations: z.boolean(),
});
export type Sample = z.infer<typeof SampleSchema>;

export const SampleWithAnnotationCountSchema = SampleSchema.extend({
  annotation_count: z.int(),
});
export type SampleWithAnnotationCount = z.infer<
  typeof SampleWithAnnotationCountSchema
>;

export const SampleUpdateSchema = z.object({
  validated_annotations: z.boolean(),
});
export type SampleUpdate = z.infer<typeof SampleUpdateSchema>;

export const ModelSchema = z.object({
  _id: z.string(),
  timestamp: z.string(),
  project_id: z.string(),
  type: z.string(),
  version: z.int(),
  status: z.string(),
  progress: z.number(),
  score: z.number(),
  task_id: z.string(),
});

export type Model = z.infer<typeof ModelSchema>;

export const LocalLoadFormSchema = z.object({
  weights_path: z.string().nonempty(),
});
export type LocalLoadForm = z.infer<typeof LocalLoadFormSchema>;

export const GitlabLoadFormSchema = z.object({
  model_name: z.string().nonempty(),
  weights_path: z.string().nonempty(),
  model_version: z.string().nullish(),
  gitlab_project_id: z.number().min(1),
});
export type GitlabLoadForm = z.infer<typeof GitlabLoadFormSchema>;

export const HuggingfaceLoadFormSchema = z.object({
  model_name: z.string().nonempty(),
  weights_path: z.string().nonempty(),
  model_version: z.string().nullish(),
  huggingface_userspace: z.string().nonempty(),
});
export type HuggingfaceLoadForm = z.infer<typeof HuggingfaceLoadFormSchema>;

export const DataParamsSchema = z.object({
  name: z.string(),
  // Only used for video/image loader params.
  frame: z.number().nullable().optional(),
});
export type DataParams = z.infer<typeof DataParamsSchema>;
export const ImageDataParamsSchema = DataParamsSchema.extend({
  frame: z.number().nullable(),
});
export type ImageDataParams = z.infer<typeof ImageDataParamsSchema>;
export const SamplesSummarySchema = z.object({
  total: z.number(),
  shot_min: z.number().optional(),
  shot_max: z.number().optional(),
  data: SampleDataSchema,
});
export type SamplesSummary = z.infer<typeof SamplesSummarySchema>;

export const ViewParamsSchema = z.object({
  name: z.literal("identity"),
});
export type ViewParams = z.infer<typeof ViewParamsSchema>;

export const Profile2DViewParamsSchema = ViewParamsSchema.extend({
  name: z.literal("profile_2d"),
  signal_name: z.string(),
  log_scale: z.boolean().default(false),
  time_min: z.number().optional(),
  time_max: z.number().optional(),
  dim_1_min: z.number().optional(),
  dim_1_max: z.number().optional(),
  values_min: z.number().optional(),
  values_max: z.number().optional(),
});
export type Profile2DViewParams = z.infer<typeof Profile2DViewParamsSchema>;

export const RadialProfileViewParamsSchema = ViewParamsSchema.extend({
  name: z.literal("radial_profile"),
});
export type RadialProfileViewParams = z.infer<
  typeof RadialProfileViewParamsSchema
>;

export const AnyViewParamsSchema = z.union([
  ViewParamsSchema,
  Profile2DViewParamsSchema,
  RadialProfileViewParamsSchema,
]);
export type AnyViewParams = z.infer<typeof AnyViewParamsSchema>;

export const HealthInfoSchema = z.object({
  name: z.string(),
  version: z.string(),
  db_connected: z.boolean(),
  models_enabled: z.boolean(),
  gpu_available: z.boolean(),
});
export type HealthInfo = z.infer<typeof HealthInfoSchema>;

export type ToolingProps = {
  plotId?: string;
  plotReady?: boolean;
  forceUpdate?: number;
  onUpdate?: CallableFunction;
  selectedXRange?: [number, number];
  // Restricts rendering to a single subplot (e.g. "xy2"); all subplots by default.
  subplot?: string;
};

export enum ToolingTypes {
  ZONE,
  VSPAN,
}

export enum TimeSeriesAnnotationType {
  TIME_POINT = "TIME POINT",
  TIME_REGION = "TIME REGION",
  BOUNDING_BOX = "BOUNDING BOX",
  POLYGON = "POLYGON",
}

export type TimeSeriesToolDefinition = {
  type: TimeSeriesAnnotationType;
  label: string;
};

export type TimeSeriesCategory = {
  label: string;
  color: string;
  type: TimeSeriesAnnotationType;
};

export type TimeSeriesAnnotationPoint = {
  x: number;
  y: number;
};

export type TimeSeriesAnnotation = CreatedByFields & {
  id: string;
  // The backend's own _id, when this annotation already exists in the DB (e.g. loaded
  // via GET, possibly another user's). null for annotations drawn locally and not yet
  // saved. Must round-trip back out on save so the server can tell "existing" from
  // "new" and avoid re-stamping someone else's annotation under the saving user.
  db_id: string | null;
  label: string;
  type: TimeSeriesAnnotationType;
  points: TimeSeriesAnnotationPoint[];
  selected: boolean;
  // Binds the annotation to a specific signal; null for single-signal views.
  signal_name?: string | null;
};

export const CurrentUserSchema = z.object({
  _id: z.string(),
  username: z.string(),
  global_role: z.enum(["admin", "user"]),
  is_active: z.boolean(),
  email: z.string().nullish(),
  display_name: z.string().nullish(),
});
export type CurrentUser = z.infer<typeof CurrentUserSchema>;

export const LogoutResponseSchema = z.object({
  logout_url: z.string().nullable(),
});

export const TokenOperationSchema = z.enum([
  "read",
  "create",
  "update",
  "delete",
]);
export const BearerTokenSchema = z.object({
  purpose: z.enum(["api", "mcp"]),
  scope: z.array(TokenOperationSchema).min(1),
  _id: z.string(),
  name: z.string(),
  hint: z.string(),
  created_at: z.string(),
  expires_at: z.string(),
  last_used_at: z.string().nullable(),
});
export type BearerToken = z.infer<typeof BearerTokenSchema>;

export const BearerTokenCreatedSchema = BearerTokenSchema.extend({
  token: z.string(),
});

// Mirrors the backend's ProjectMember, as GET /users/me/memberships returns it.
export const ProjectMemberSchema = z.object({
  project_id: z.string(),
  user_id: z.string(),
  role: z.enum(["admin", "annotator", "viewer"]),
  show_others_annotations: z.boolean(),
});
export type ProjectMember = z.infer<typeof ProjectMemberSchema>;

// Mirrors ProjectMemberOut: what GET /projects/{id}/members adds for the member list.
export const ProjectMemberOutSchema = ProjectMemberSchema.extend({
  _id: z.string(),
  username: z.string(),
});
export type ProjectMemberOut = z.infer<typeof ProjectMemberOutSchema>;

export type ToolingCallbacks = {
  start: (
    x: number,
    y: number,
    label: string,
    axisSize: { x: number; y: number },
  ) => void;
  move: (x: number, y: number) => void;
  end: (x: number, y: number) => void;
  hover?: (x: number, y: number, axisSize: { x: number; y: number }) => void;
  // Called when a draw is abandoned (tool switched or Escape pressed) instead of finished
  cancel?: () => void;
  // Alternative gesture for finishing an in-progress shape (e.g. double-click to close a polygon)
  doubleClick?: (x: number, y: number) => void;
};

export type PlotProps = {
  colorMap?: string;
  numSignificantDigits?: number;
  thresholdActive?: boolean;
};

type PlotlyAxisTransforms = {
  p2d: (pixels: number) => number;
  d2p: (value: number) => number;
  _tmax: number;
  _tmin: number;
  // Axis length in pixels
  _length: number;
  range: [number, number];
};
export interface ExtendedPlotlyHTMLElement extends PlotlyHTMLElement {
  _fullLayout: Record<string, PlotlyAxisTransforms>;
  _context: { doubleClick: Config["doubleClick"] };
}

export interface SelectionRange {
  x: {
    low: number;
    high: number;
  };
  // Unset when the selection spans the x-axis only.
  y?: {
    low: number;
    high: number;
  };
}

export enum AnnotatorTypes {
  PEAK_DETECTION = "peak_detection",
  CHANGE_POINT_DETECTION = "change_point_detection",
  JUMP_DETECTION = "jump_detection",
  OUTLIER_DETECTION = "outlier_detection",
  PROFILE_2D_THRESHOLD = "profile_2d_threshold",
}

export const annotatorCreatedBy = (type: AnnotatorTypes) =>
  `annotators::${type}`;

export const modelCreatedBy = (modelType: string) => `model::${modelType}`;

const NON_HUMAN_AUTHOR_KINDS: Record<string, string> = {
  model: "model",
  annotators: "annotator",
};

export const displayCreatedBy = ({
  created_by,
  created_by_name,
  created_by_deleted,
}: CreatedByFields) => {
  const [prefix, ...rest] = created_by.split("::");
  const kind = rest.length > 0 ? NON_HUMAN_AUTHOR_KINDS[prefix] : undefined;
  // Tag non-human authors so a user with the same name cannot be mistaken for them.
  if (kind) return `${created_by_name || rest.join("::")} (${kind})`;
  if (created_by_name) return created_by_name;
  if (created_by_deleted) return "Deleted user";
  return created_by;
};
