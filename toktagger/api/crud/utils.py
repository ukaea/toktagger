import time
from datetime import datetime
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal

from bson import ObjectId
from fastapi import HTTPException
from pydantic import TypeAdapter

from toktagger.api.core.data_loaders import LoaderRegistry
from toktagger.api.crud.db import MongoDBClient
from toktagger.api.models.base import ModelRegistry
from toktagger.api.schemas import convert_to_objectid
from toktagger.api.schemas.annotations import (
    RESERVED_CREATED_BY_PREFIXES,
    AnnotationBatchTypes,
    AnnotationOutTypeAdapter,
    AnnotationOutTypes,
)
from toktagger.api.schemas.annotators import AnnotatorTypes
from toktagger.api.schemas.auth import BearerTokenOut
from toktagger.api.schemas.models import Model, ModelIn, ModelUpdate
from toktagger.api.schemas.projects import (
    Project,
    ProjectMember,
    ProjectMemberOut,
    ProjectMemberUpdate,
    ProjectShotsChecked,
    ProjectUpdate,
)
from toktagger.api.schemas.samples import (
    FileData,
    Sample,
    SampleIn,
    SampleSummary,
    SampleUpdate,
    SampleWithAnnotationCount,
    ShotData,
)
from toktagger.api.schemas.users import (
    UserBase,
    UserIn,
    UserOut,
    UserUpdate,
)


async def get_projects(
    db_client: MongoDBClient,
    name: str | None = None,
    project_ids: list[ObjectId] | None = None,
    sort_by: str | None = "_id",
    sort_direction: Literal["ascending", "descending"] | None = "descending",
    start: int | None = 0,
    count: int | None = None,
) -> list[Project]:
    filters: dict = {}
    if project_ids is not None:
        filters["_id"] = {"$in": project_ids}
    if name:
        # Search with regex, return any projects which start with the searched for string, case insensitive
        filters["name"] = {"$regex": f"{name}", "$options": "i"}

    # Return a list of all projects and info about them
    docs = await db_client.get_filtered_documents(
        collection="projects",
        filters=filters,
        sort_by=sort_by,
        sort_direction=sort_direction,
        start=start,
        limit=count if count is not None else 0,
    )

    return [Project(**d) for d in docs]


async def get_project(db_client: MongoDBClient, project_id: str) -> Project:
    obj_id = convert_to_objectid(project_id, "projects")

    projects = await db_client.get_filtered_documents(
        collection="projects", filters={"_id": obj_id}
    )

    if len(projects) == 0:
        raise HTTPException(status_code=404, detail="Project not found with that ID.")

    return Project(**projects[0])


async def _get_sample_filters(
    db_client: MongoDBClient,
    project_id: str,
    validated: bool | None = None,
    shot_id: int | None = None,
) -> dict[str, Any]:
    project_obj_id = convert_to_objectid(project_id, "projects")

    if not await db_client.get_document_by_id("projects", project_obj_id):
        raise HTTPException(status_code=404, detail="Project not found with that ID.")

    filters: dict[str, Any] = {"project_id": project_obj_id}

    if validated is not None:
        filters["validated_annotations"] = validated

    if shot_id:
        filters["shot_id"] = shot_id

    return filters


async def get_samples(
    db_client: MongoDBClient,
    project_id: str,
    validated: bool | None = None,
    shot_id: int | None = None,
    sort_by: str = "_id",
    sort_direction: Literal["ascending", "descending"] = "descending",
    start: int = 0,
    count: int | None = None,
) -> list[Sample]:
    # Return a list of all samples for this project and info about them
    filters = await _get_sample_filters(db_client, project_id, validated, shot_id)

    samples = await db_client.get_filtered_documents(
        collection="samples",
        filters=filters,
        sort_by=sort_by,
        sort_direction=sort_direction,
        start=start,
        limit=count if count is not None else 0,
    )

    samples = [TypeAdapter(Sample).validate_python(s) for s in samples]
    return samples


async def get_samples_with_annotation_counts(
    db_client: MongoDBClient,
    project_id: str,
    shot_id: int | None = None,
    sort_by: str = "_id",
    sort_direction: Literal["ascending", "descending"] = "descending",
    start: int = 0,
    count: int | None = None,
) -> list[SampleWithAnnotationCount]:
    """Get samples with their annotation counts, sortable by any field incl. the count."""
    filters = await _get_sample_filters(db_client, project_id, shot_id=shot_id)
    direction = 1 if sort_direction == "ascending" else -1
    pipeline: list[dict[str, Any]] = [
        {"$match": filters},
        {
            "$lookup": {
                "from": "annotations",
                "localField": "_id",
                "foreignField": "sample_id",
                # Only the IDs are joined, so large annotations never enter the sample.
                "pipeline": [{"$project": {"_id": 1}}],
                "as": "annotation_ids",
            }
        },
        {"$addFields": {"annotation_count": {"$size": "$annotation_ids"}}},
        {"$project": {"annotation_ids": 0}},
        {"$sort": {sort_by: direction, "_id": direction}},
        {"$skip": start},
    ]
    if count:
        pipeline.append({"$limit": count})

    samples = await db_client.aggregate("samples", pipeline)
    return [
        TypeAdapter(SampleWithAnnotationCount).validate_python(sample)
        for sample in samples
    ]


async def update_sample(
    db_client: MongoDBClient, sample_id: str, updates: SampleUpdate
):
    sample_obj_id = convert_to_objectid(sample_id, "samples")

    # Check sample already exists
    if not await db_client.get_document_by_id(
        collection="samples", object_id=sample_obj_id
    ):
        raise HTTPException(
            status_code=404, detail="Tried to update a sample which does not exist!"
        )

    # Update sample
    result = await db_client.update(
        collection="samples", model=updates, object_id=sample_obj_id
    )

    if result.matched_count != 1:
        raise HTTPException(status_code=500, detail="Failed to update sample")


async def get_models(
    db_client: MongoDBClient,
    project_id: str,
    model_type: str | None = None,
    status: (
        Literal["queued", "training", "loading", "failed", "completed", "aborted"]
        | None
    ) = None,
    start: int = 0,
    end: int | None = None,
) -> list[Model]:
    project_obj_id = convert_to_objectid(project_id, "projects")
    filters = {"project_id": project_obj_id}
    if model_type:
        filters["type"] = model_type
    if status:
        filters["status"] = status

    if not await db_client.get_document_by_id("projects", project_obj_id):
        raise HTTPException(status_code=404, detail="Project not found with that ID.")

    models = await db_client.get_filtered_documents(
        collection="models",
        filters=filters,
        sort_by="version",
        sort_direction=-1,
        start=start,
        limit=end - start + 1 if end is not None else 0,
    )
    return [Model(**model) for model in models]


async def get_model(
    db_client: MongoDBClient,
    project_id: str,
    model_type: str,
    version: int | None = None,
    status: Literal["queued", "training", "loading", "failed", "completed", "aborted"]
    | None = None,
    model_id: str | None = None,
    task_id: str | None = None,
) -> Model:
    project_obj_id = convert_to_objectid(project_id, "projects")
    filters = {"project_id": project_obj_id, "type": model_type}
    if version:
        filters["version"] = version
    if status:
        filters["status"] = status
    if model_id:
        filters["_id"] = convert_to_objectid(model_id, "models")
    if task_id:
        filters["task_id"] = task_id

    if not await db_client.get_document_by_id("projects", project_obj_id):
        raise HTTPException(status_code=404, detail="Project not found with that ID.")

    models = await db_client.get_filtered_documents(
        collection="models",
        filters=filters,
        sort_by="version",
        sort_direction=-1,
    )
    if not models:
        raise HTTPException(
            status_code=404,
            detail="No models found of that type for this project!",
        )

    return Model(**models[0])


async def update_model(
    db_client: MongoDBClient, project_id: str, model_id: str, updates: ModelUpdate
):
    project_obj_id = convert_to_objectid(project_id, "projects")
    model_obj_id = convert_to_objectid(model_id, "models")

    # Check model already exists
    if not await db_client.get_filtered_documents(
        collection="models",
        filters={"_id": model_obj_id, "project_id": project_obj_id},
    ):
        raise HTTPException(
            status_code=404, detail="Model not found belonging to this Project."
        )

    # Update model
    result = await db_client.update(
        collection="models", model=updates, object_id=model_obj_id
    )

    if result.matched_count != 1:
        raise HTTPException(status_code=500, detail="Failed to update model")


async def add_model(db_client: MongoDBClient, project_id: str, model: ModelIn):
    project_obj_id = convert_to_objectid(project_id, "projects")

    return await db_client.insert(
        collection="models", model=model, ids={"project_id": project_obj_id}
    )


async def delete_model(
    db_client: MongoDBClient, project_id: str, model_id: str
) -> None:
    project_obj_id = convert_to_objectid(project_id, "projects")
    model_obj_id = convert_to_objectid(model_id, "models")

    filters = {"project_id": project_obj_id, "_id": model_obj_id}

    result = await db_client.delete_filtered_documents(
        collection="models", filters=filters
    )

    if result.deleted_count == 0:
        raise HTTPException(
            status_code=404, detail="Model not found belonging to this Project."
        )


async def update_project(
    db_client: MongoDBClient,
    project_id: str,
    project: ProjectUpdate,
    data_loader: str,
) -> None:
    """Update a project, and write changed signal names to all of its samples."""
    project_id = convert_to_objectid(project_id, "projects")

    result = await db_client.update("projects", project, project_id)
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Project not found with that ID.")

    if project.signal_names is not None:
        fields = LoaderRegistry.signal_name_fields(data_loader, project.signal_names)
        if fields:
            await db_client.update_filtered(
                "samples",
                {"project_id": project_id},
                {f"data.{field}": value for field, value in fields.items()},
            )


def apply_project_signal_names(project: Project, samples: list[SampleIn]) -> None:
    """Set the signal names of each sample to the signal names of the project."""
    fields = LoaderRegistry.signal_name_fields(
        project.data_loader, project.signal_names
    )
    for sample in samples:
        sample.data = sample.data.model_copy(update=fields)


async def backfill_project_signal_names(db_client: MongoDBClient) -> None:
    """Give projects made before project-level signal names the signal names of their first sample."""
    for document in await db_client.get_all_documents("projects"):
        if "signal_names" in document:
            continue
        first_samples = await db_client.get_filtered_documents(
            collection="samples",
            filters={"project_id": document["_id"]},
            sort_by="shot_id",
            sort_direction="ascending",
            limit=1,
        )
        sample_data = first_samples[0]["data"] if first_samples else {}
        if sample_data.get("signal_names"):
            signal_names = list(sample_data["signal_names"])
        elif sample_data.get("signal_name"):
            signal_names = [sample_data["signal_name"]]
        else:
            signal_names = []
        await db_client.update(
            "projects", ProjectUpdate(signal_names=signal_names), document["_id"]
        )


async def delete_projects(
    db_client: MongoDBClient, project_id: str | None = None
) -> None:
    if project_id:
        project_id = convert_to_objectid(project_id, "projects")

    # Clean up all associated samples
    await db_client.delete_filtered_documents(
        collection="samples", filters={"project_id": project_id} if project_id else {}
    )

    # Clean up all associated annotations
    await db_client.delete_filtered_documents(
        collection="annotations",
        filters={"project_id": project_id} if project_id else {},
    )

    # Clean up all associated models
    await db_client.delete_filtered_documents(
        collection="models",
        filters={"project_id": project_id} if project_id else {},
    )

    # Clean up all associated project memberships
    await db_client.delete_filtered_documents(
        collection="project_members",
        filters={"project_id": project_id} if project_id else {},
    )

    # Delete this specific project
    result = await db_client.delete_filtered_documents(
        collection="projects", filters={"_id": project_id} if project_id else {}
    )

    if project_id and result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Project not found with that ID.")


async def get_sample(
    db_client: MongoDBClient, project_id: str, sample_id: str
) -> Sample:
    # Convert project ID to ObhectID
    project_obj_id = convert_to_objectid(project_id, "projects")

    # Get sample with this ID
    sample_obj_id = convert_to_objectid(sample_id, "samples")

    samples = await db_client.get_filtered_documents(
        collection="samples",
        filters={"_id": sample_obj_id, "project_id": project_obj_id},
    )

    if len(samples) == 0:
        raise HTTPException(
            status_code=404,
            detail="Sample not found with that ID belonging to specified Project.",
        )

    return Sample(**samples[0])


async def delete_samples(
    db_client: MongoDBClient, project_id: str, sample_id: str | None = None
) -> None:
    project_obj_id = convert_to_objectid(project_id, "projects")
    filters = {"project_id": project_obj_id}

    if sample_id:
        sample_obj_id = convert_to_objectid(sample_id, "samples")
        filters["_id"] = sample_obj_id

    result = await db_client.delete_filtered_documents(
        collection="samples", filters=filters
    )

    if result.deleted_count == 0:
        raise HTTPException(
            status_code=404, detail="Sample not found belonging to this Project."
        )


async def get_annotations(
    db_client: MongoDBClient,
    project_id: str,
    sample_id: str | None = None,
    validated: bool | None = None,
    created_by: str | None = None,
    sort_by: str = "_id",
    sort_direction: Literal["ascending", "descending"] = "descending",
    start: int = 0,
    count: int | None = None,
) -> list[AnnotationOutTypes]:
    db_filters = {"project_id": convert_to_objectid(project_id, "projects")}

    if sample_id:
        db_filters["sample_id"] = convert_to_objectid(sample_id, "samples")

    if validated is not None:
        db_filters["validated"] = validated
    if created_by is not None:
        db_filters["created_by"] = created_by

    annotations = await db_client.get_filtered_documents(
        collection="annotations",
        filters=db_filters,
        sort_by=sort_by,
        sort_direction=sort_direction,
        start=start,
        limit=count if count is not None else 0,
    )

    return [AnnotationOutTypeAdapter.validate_python(a) for a in annotations]


def is_machine_author(created_by: str | None) -> bool:
    """Whether created_by names a registered model or a built-in annotator."""
    prefix, _, name = (created_by or "").partition("::")
    if prefix == "model":
        return name in ModelRegistry.names()
    if prefix == "annotators":
        return (
            name in {annotator.value for annotator in AnnotatorTypes}
            and name != AnnotatorTypes.MANUAL_ANNOTATION.value
        )
    return False


async def add_author_names(
    db_client: MongoDBClient, annotations: list[AnnotationOutTypes]
) -> list[AnnotationOutTypes]:
    """Set created_by_name on each annotation from its created_by value.

    A user ID resolves to that user's username and a model:: or annotators:: value to
    the name after the prefix. A user ID with no user (a deleted account) keeps a None
    name and sets created_by_deleted, and any other legacy value, such as "manual", is
    shown as it is.
    """
    user_ids = {
        annotation.created_by
        for annotation in annotations
        if annotation.created_by and ObjectId.is_valid(annotation.created_by)
    }
    usernames = await get_usernames_by_ids(db_client, user_ids)
    for annotation in annotations:
        author = annotation.created_by or ""
        if author.startswith(RESERVED_CREATED_BY_PREFIXES):
            annotation.created_by_name = author.split("::", 1)[1]
        elif ObjectId.is_valid(author):
            annotation.created_by_name = usernames.get(author)
            annotation.created_by_deleted = author not in usernames
        else:
            annotation.created_by_name = author or None
    return annotations


async def get_annotation_authors(
    db_client: MongoDBClient, project_id: str, sample_id: str
) -> dict[str, str]:
    """Map each stored annotation id on a sample to the author recorded for it.

    Lets a write route decide whose an annotation is without trusting the created_by
    in the request body, in one query rather than one per annotation.
    """
    annotations = await get_annotations(db_client, project_id, sample_id=sample_id)
    return {a.id: a.created_by for a in annotations}


async def add_annotations(
    db_client: MongoDBClient,
    project_id: str,
    sample_id: str,
    annotations: list[AnnotationBatchTypes],
    keep_ids: Iterable[str] = (),
) -> list[str]:
    """Insert annotations, reusing the stored `_id` of any annotation in `keep_ids`."""
    project_obj_id = convert_to_objectid(project_id, "projects")
    sample_obj_id = convert_to_objectid(sample_id, "samples")
    available_ids = set(keep_ids)

    db_ids = []
    for annotation in annotations:
        db_id = {"project_id": project_obj_id, "sample_id": sample_obj_id}
        if annotation.id in available_ids:
            available_ids.remove(annotation.id)
            db_id["_id"] = convert_to_objectid(annotation.id, "annotations")
        db_ids.append(db_id)

    return await db_client.insert_many(
        collection="annotations", models=annotations, ids=db_ids, exclude={"id"}
    )


async def delete_annotations(
    db_client: MongoDBClient,
    project_id: str,
    sample_id: str | None = None,
    annotation_id: str | None = None,
    annotation_ids: list[str] | None = None,
    created_by: str | None = None,
) -> int:
    """Delete annotations matching the given filters, returning how many were removed."""
    project_obj_id = convert_to_objectid(project_id, "projects")
    filters = {"project_id": project_obj_id}

    if sample_id:
        sample_obj_id = convert_to_objectid(sample_id, "samples")
        filters["sample_id"] = sample_obj_id

    if annotation_id:
        annotation_obj_id = convert_to_objectid(annotation_id, "annotations")
        filters["_id"] = annotation_obj_id

    if annotation_ids is not None:
        filters["_id"] = {
            "$in": [convert_to_objectid(aid, "annotations") for aid in annotation_ids]
        }

    if created_by is not None:
        # Scope the delete to only this user's annotations (concurrent-safe)
        filters["created_by"] = created_by

    result = await db_client.delete_filtered_documents(
        collection="annotations", filters=filters
    )

    return result.deleted_count


async def update_annotations(
    db_client: MongoDBClient,
    project_id: str,
    sample_id: str,
    annotations: list[AnnotationBatchTypes],
    created_by: Iterable[str] | None = None,
) -> list[str]:
    """Replace a sample's annotations for each author in `created_by`.

    `created_by=None` replaces annotations from every author.

    A re-saved annotation keeps its `_id`, so a colleague holding that id can still
    edit it in place after this save.
    """
    async with db_client.lock(f"annotations:{project_id}:{sample_id}"):
        replaced_authors = set(created_by) if created_by is not None else set()
        stored_authors = await get_annotation_authors(db_client, project_id, sample_id)
        replaced_ids = {
            annotation_id
            for annotation_id, author in stored_authors.items()
            if created_by is None or author in replaced_authors
        }

        if created_by is None:
            await delete_annotations(
                db_client=db_client, project_id=project_id, sample_id=sample_id
            )
        else:
            for author in replaced_authors:
                await delete_annotations(
                    db_client=db_client,
                    project_id=project_id,
                    sample_id=sample_id,
                    created_by=author,
                )

        if len(annotations) == 0:
            return []

        return await add_annotations(
            db_client=db_client,
            project_id=project_id,
            sample_id=sample_id,
            annotations=annotations,
            keep_ids=replaced_ids,
        )


async def update_annotation_by_id(
    db_client: MongoDBClient,
    project_id: str,
    sample_id: str,
    annotation_id: str,
    annotation: AnnotationBatchTypes,
) -> bool:
    """Edit one existing annotation in place, keeping its original author.

    `update_annotations` above replaces annotations by delete-then-reinsert scoped to
    a single `created_by`, so it cannot touch annotations written by someone else (or
    by a model) without deleting work the caller may not even be able to see. An
    annotator editing a colleague's annotation therefore comes through here instead.

    The filter is scoped to project and sample, so an annotation ID belonging to
    another project cannot be reached. Returns False if nothing matched.
    """
    filters = {
        "_id": convert_to_objectid(annotation_id, "annotations"),
        "project_id": convert_to_objectid(project_id, "projects"),
        "sample_id": convert_to_objectid(sample_id, "samples"),
    }

    # Identity is never taken from the request body: `created_by` keeps whatever the
    # database already holds, and the id/project/sample triple is pinned by the filter.
    updates = annotation.model_dump(
        mode="python",
        exclude_unset=True,
        exclude_none=True,
        exclude={"id", "created_by", "project_id", "sample_id"},
    )
    if not updates:
        return True

    result = await db_client.db["annotations"].update_one(filters, {"$set": updates})
    return result.matched_count > 0


async def get_files(dir_path: str, file_type: str) -> list[str]:
    file_names = Path(dir_path).glob(f"*.{file_type}")
    file_names = map(str, file_names)
    file_names = sorted(file_names)
    return file_names


async def get_directories(dir_path: str) -> list[str]:
    dir_names = Path(dir_path).glob("*/")
    dir_names = filter(lambda p: p.is_dir(), dir_names)
    dir_names = map(str, dir_names)
    dir_names = sorted(dir_names)
    return dir_names


async def filter_directories_by_file_type(
    dir_paths: list[str], file_type: str
) -> list[str]:
    filtered_dirs = []
    for dir_path in dir_paths:
        files = await get_files(dir_path, file_type)
        if files:
            filtered_dirs.append(dir_path)
    return filtered_dirs


async def get_sample_summary(
    db_client: MongoDBClient, project_id: str
) -> SampleSummary:
    samples = await get_samples(db_client, project_id)

    summary = SampleSummary(
        total=len(samples),
        shot_min=min(sample.shot_id for sample in samples) if samples else None,
        shot_max=max(sample.shot_id for sample in samples) if samples else None,
        data=samples[0].data if samples else None,
    )

    if isinstance(summary.data, FileData):
        summary.data.file_name = str(Path(summary.data.file_name).parent)

    return summary


async def get_max_shot_id(db_client: MongoDBClient, project_id: str) -> int | None:
    """Return the highest shot ID in this project, or None if it has no samples."""
    project_obj_id = convert_to_objectid(project_id, "projects")
    samples = await db_client.get_filtered_documents(
        collection="samples",
        filters={"project_id": project_obj_id},
        sort_by="shot_id",
        sort_direction="descending",
        limit=1,
    )
    return int(samples[0]["shot_id"]) if samples else None


async def get_auto_add_shots_projects(db_client: MongoDBClient) -> list[Project]:
    docs = await db_client.get_filtered_documents(
        collection="projects", filters={"auto_add_shots.enabled": True}
    )
    return [Project(**doc) for doc in docs]


async def add_new_shots(
    db_client: MongoDBClient, project: Project, latest_shot: int, max_shots: int
) -> list[int]:
    """Add samples for the shots above the project's highest shot ID, up to `latest_shot`.

    A project with no samples gets only `latest_shot`, so that old shots are not backfilled.
    Returns the shot IDs which were added.
    """
    if not project.auto_add_shots:
        return []

    max_shot_id = await get_max_shot_id(db_client, project.id)
    first_shot = latest_shot if max_shot_id is None else max_shot_id + 1
    shot_ids = list(range(first_shot, min(latest_shot, first_shot + max_shots - 1) + 1))
    if not shot_ids:
        return []

    project_obj_id = convert_to_objectid(project.id, "projects")
    existing = await db_client.get_filtered_documents(
        collection="samples",
        filters={"project_id": project_obj_id, "shot_id": {"$in": shot_ids}},
    )
    existing_shot_ids = {doc["shot_id"] for doc in existing}
    new_shot_ids = [shot_id for shot_id in shot_ids if shot_id not in existing_shot_ids]
    if not new_shot_ids:
        return []

    shot_data = ShotData.model_validate(
        {"protocol": project.data_loader, "signal_names": project.signal_names}
    )
    samples = [SampleIn(shot_id=shot_id, data=shot_data) for shot_id in new_shot_ids]
    await db_client.insert_many(
        collection="samples", models=samples, ids={"project_id": project_obj_id}
    )
    return new_shot_ids


async def set_shots_last_checked(
    db_client: MongoDBClient, project_id: str, checked: datetime
) -> None:
    project_obj_id = convert_to_objectid(project_id, "projects")
    await db_client.update(
        "projects", ProjectShotsChecked(shots_last_checked=checked), project_obj_id
    )


async def import_annotations(
    db_client: MongoDBClient,
    project_id: str,
    annotations: list[AnnotationBatchTypes],
) -> None:
    ids = {
        "project_id": convert_to_objectid(project_id, "projects"),
    }

    if not await db_client.get_document_by_id("projects", ids["project_id"]):
        raise HTTPException(status_code=404, detail="Project not found with that ID.")

    if len(annotations) == 0:
        return

    sample_groups = defaultdict(list)
    for annotation in annotations:
        sample_groups[annotation.shot_id].append(annotation)

    shot_ids = list(sample_groups.keys())
    samples = await db_client.get_filtered_documents(
        collection="samples",
        filters={"project_id": ids["project_id"], "shot_id": {"$in": shot_ids}},
        sort_by="shot_id",
        sort_direction="ascending",
    )

    sample_shot_ids = [sample["shot_id"] for sample in samples]
    for shot_id in shot_ids:
        if shot_id not in sample_shot_ids:
            raise HTTPException(
                status_code=404,
                detail=f"Sample not found with shot ID {shot_id}.",
            )

    for sample in samples:
        sample_id = str(sample["_id"])
        shot_id = sample["shot_id"]
        sample_obj_id = convert_to_objectid(sample_id, "samples")
        sample_annotations: list[AnnotationOutTypes] = sample_groups[shot_id]

        # Set shot_id for each annotation
        for annotation in sample_annotations:
            annotation.sample_id = sample_id
            annotation.shot_id = shot_id

        ids["sample_id"] = sample_obj_id
        await db_client.insert_many(
            collection="annotations",
            models=sample_annotations,
            ids=ids,
            exclude={"id"},
        )

        # If all annotations are validated, mark sample as validated
        if all(ann.validated for ann in sample_annotations):
            await update_sample(
                db_client, sample_id, SampleUpdate(validated_annotations=True)
            )
        # Else mark as unvalidated (if there are any annotations)
        elif sample_annotations:
            await update_sample(
                db_client, sample_id, SampleUpdate(validated_annotations=False)
            )


async def store_predictions(
    db_client: MongoDBClient,
    project_id: str,
    model_type: str,
    samples: list[Sample],
    annotations: list[AnnotationBatchTypes],
) -> None:
    """Write a finished prediction task's output, trusting only what the server sent it.

    Authorship, validation and the target samples come from the server, so a
    compromised worker cannot pass predictions off as a user's validated work or
    write outside the predicted samples.
    """
    shot_ids = {sample.shot_id for sample in samples}
    predictions = [
        annotation for annotation in annotations if annotation.shot_id in shot_ids
    ]
    for annotation in predictions:
        annotation.created_by = f"model::{model_type}"
        annotation.validated = False
    for sample in samples:
        await update_sample(
            db_client, sample.id, SampleUpdate(validated_annotations=False)
        )
    await import_annotations(db_client, project_id, predictions)


async def get_user_by_username(
    db_client: MongoDBClient, username: str
) -> UserOut | None:
    docs = await db_client.get_filtered_documents(
        "users", filters={"username": username}
    )
    return UserOut.model_validate(docs[0]) if docs else None


async def get_usernames_by_ids(
    db_client: MongoDBClient, user_ids: Iterable[str]
) -> dict[str, str]:
    """Map each user ID that still exists to its username, in one query."""
    object_ids = [ObjectId(user_id) for user_id in user_ids]
    if not object_ids:
        return {}
    docs = await db_client.get_filtered_documents(
        "users", filters={"_id": {"$in": object_ids}}
    )
    return {str(doc["_id"]): doc["username"] for doc in docs}


async def get_user_by_oidc_identity(
    db_client: MongoDBClient, issuer: str, sub: str
) -> UserOut | None:
    docs = await db_client.get_filtered_documents(
        "users", filters={"oidc_issuer": issuer, "oidc_sub": sub}
    )
    return UserOut.model_validate(docs[0]) if docs else None


async def sync_user_from_idp(
    db_client: MongoDBClient,
    user_id: str,
    global_role: Literal["admin", "user"],
    email: str | None,
    display_name: str | None,
) -> UserOut:
    obj_id = convert_to_objectid(user_id, "users")
    await db_client.update(
        "users",
        UserBase(global_role=global_role, email=email, display_name=display_name),
        obj_id,
    )
    user = await get_user_by_id(db_client, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return user


async def get_user_by_id(db_client: MongoDBClient, user_id: str) -> UserOut | None:
    obj_id = convert_to_objectid(user_id, "users")
    doc = await db_client.get_document_by_id("users", obj_id)
    return UserOut.model_validate(doc) if doc else None


async def get_all_users(db_client: MongoDBClient) -> list[UserOut]:
    docs = await db_client.get_all_documents("users")
    return [UserOut.model_validate(d) for d in docs]


async def get_bearer_tokens(
    db_client: MongoDBClient,
    user_id: str,
    purpose: Literal["api", "mcp"] | None = None,
) -> list[BearerTokenOut]:
    await db_client.delete_filtered_documents(
        "bearer_tokens", {"expires_at": {"$lt": time.time()}}
    )
    filters: dict = {"user_id": convert_to_objectid(user_id, "users")}
    if purpose is not None:
        filters["purpose"] = purpose
    docs = await db_client.get_filtered_documents(
        "bearer_tokens",
        filters,
        sort_by="created_at",
        sort_direction="descending",
    )
    return [
        BearerTokenOut.model_validate({**doc, "_id": str(doc["_id"])}) for doc in docs
    ]


async def create_user(db_client: MongoDBClient, user: UserIn) -> str:
    async with db_client.lock(f"users:username:{user.username}"):
        existing = await get_user_by_username(db_client, user.username)
        if existing:
            raise HTTPException(status_code=409, detail="Username already exists")
        return await db_client.insert("users", user)


async def update_user(
    db_client: MongoDBClient, user_id: str, updates: UserUpdate
) -> None:
    obj_id = convert_to_objectid(user_id, "users")
    user = await get_user_by_id(db_client, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    await db_client.update("users", updates, obj_id)


async def delete_user(db_client: MongoDBClient, user_id: str) -> None:
    obj_id = convert_to_objectid(user_id, "users")
    result = await db_client.delete_filtered_documents("users", {"_id": obj_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="User not found")
    # Also remove their project memberships
    await db_client.delete_filtered_documents("project_members", {"user_id": obj_id})


async def get_project_members(
    db_client: MongoDBClient, project_id: str
) -> list[ProjectMemberOut]:
    project_oid = convert_to_objectid(project_id, "projects")
    docs = await db_client.get_filtered_documents(
        "project_members", filters={"project_id": project_oid}
    )
    result = []
    for doc in docs:
        user = await get_user_by_id(db_client, str(doc["user_id"]))
        doc["username"] = user.username if user else "unknown"
        doc["user_id"] = str(doc["user_id"])
        result.append(ProjectMemberOut.model_validate(doc))
    return result


async def _get_project_membership_doc(
    db_client: MongoDBClient, project_oid: ObjectId, user_oid: ObjectId
) -> dict | None:
    docs = await db_client.get_filtered_documents(
        "project_members",
        filters={"project_id": project_oid, "user_id": user_oid},
    )
    return docs[0] if docs else None


async def _get_user_membership_docs(
    db_client: MongoDBClient, user_oid: ObjectId
) -> list[dict]:
    """Raw membership documents for one user, project_id left as an ObjectId."""
    return await db_client.get_filtered_documents(
        "project_members", filters={"user_id": user_oid}
    )


async def get_user_memberships(
    db_client: MongoDBClient, user_id: str
) -> list[ProjectMemberOut]:
    """Every project membership held by one user.

    Lets a client learn its own role in all its projects with a single request,
    instead of one `get_project_members` call per project.
    """
    docs = await _get_user_membership_docs(
        db_client, convert_to_objectid(user_id, "users")
    )
    result = []
    for doc in docs:
        doc["user_id"] = str(doc["user_id"])
        doc["project_id"] = str(doc["project_id"])
        user = await get_user_by_id(db_client, doc["user_id"])
        doc["username"] = user.username if user else "unknown"
        result.append(ProjectMemberOut.model_validate(doc))
    return result


async def get_project_membership(
    db_client: MongoDBClient, project_id: str, user_id: str
) -> ProjectMemberOut | None:
    project_oid = convert_to_objectid(project_id, "projects")
    user_oid = convert_to_objectid(user_id, "users")
    doc = await _get_project_membership_doc(db_client, project_oid, user_oid)
    if doc is None:
        return None
    doc["user_id"] = str(doc["user_id"])
    user = await get_user_by_id(db_client, doc["user_id"])
    doc["username"] = user.username if user else "unknown"
    return ProjectMemberOut.model_validate(doc)


async def add_project_member(
    db_client: MongoDBClient,
    project_id: str,
    user_id: str,
    role: str = "annotator",
) -> str:
    project_oid = convert_to_objectid(project_id, "projects")
    user_oid = convert_to_objectid(user_id, "users")

    async with db_client.lock(f"project_members:{project_id}:{user_id}"):
        existing = await get_project_membership(db_client, project_id, user_id)
        if existing:
            raise HTTPException(
                status_code=409, detail="User is already a member of this project"
            )

        member = ProjectMember(role=role)
        return await db_client.insert(
            "project_members",
            member,
            ids={"project_id": project_oid, "user_id": user_oid},
        )


async def update_project_member(
    db_client: MongoDBClient,
    project_id: str,
    user_id: str,
    updates: ProjectMemberUpdate,
) -> None:
    project_oid = convert_to_objectid(project_id, "projects")
    user_oid = convert_to_objectid(user_id, "users")

    doc = await _get_project_membership_doc(db_client, project_oid, user_oid)
    if doc is None:
        raise HTTPException(status_code=404, detail="Membership not found")

    member_oid = convert_to_objectid(str(doc["_id"]), "project_members")
    await db_client.update("project_members", updates, member_oid)


async def remove_project_member(
    db_client: MongoDBClient, project_id: str, user_id: str
) -> None:
    project_oid = convert_to_objectid(project_id, "projects")
    user_oid = convert_to_objectid(user_id, "users")
    result = await db_client.delete_filtered_documents(
        "project_members",
        {"project_id": project_oid, "user_id": user_oid},
    )
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Membership not found")


async def get_user_projects(
    db_client: MongoDBClient,
    user_id: str,
    global_role: str,
    name: str | None = None,
    sort_by: str = "_id",
    sort_direction: Literal["ascending", "descending"] = "descending",
    start: int = 0,
    count: int | None = None,
) -> list[Project]:
    project_ids = None
    if global_role != "admin":
        memberships = await _get_user_membership_docs(
            db_client, convert_to_objectid(user_id, "users")
        )
        project_ids = [m["project_id"] for m in memberships]
        if not project_ids:
            return []

    return await get_projects(
        db_client,
        name=name,
        project_ids=project_ids,
        sort_by=sort_by,
        sort_direction=sort_direction,
        start=start,
        count=count,
    )
