import asyncio
import pathlib
import random
import shutil
from collections import defaultdict

from bson.objectid import ObjectId
from fastapi import APIRouter, Body, Depends, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from toktagger.api import config
from toktagger.api.auth.dependencies import (
    get_current_user,
    require_project_admin_role,
    require_project_annotator,
    require_project_annotator_or_internal,
    require_project_viewer,
)
from toktagger.api.crud import utils
from toktagger.api.crud.db import MongoDBClient
from toktagger.api.models import check_models_enabled, models_dependencies_installed
from toktagger.api.schemas.auth import Operation
from toktagger.api.schemas.annotations import AnnotationBatchTypes
from toktagger.api.schemas.data import DataParams, DataParamTypes
from toktagger.api.schemas.models import (
    GitlabLoadParams,
    HuggingfaceLoadParams,
    LocalLoadParams,
    Model,
    ModelIn,
    ModelUpdate,
)
from toktagger.api.schemas.projects import Project
from toktagger.api.schemas.samples import Sample
from toktagger.api.schemas.users import UserOut

# Only import large packages if models dependencies installed
if models_dependencies_installed():
    import ray

    from toktagger.api.core.worker import (
        get_predictions,
        load_model_gitlab,
        load_model_huggingface,
        load_model_local,
        train_model,
    )
    from toktagger.api.models.base import ModelRegistry
else:
    ModelRegistry = None

import logging

logger = logging.getLogger(__name__)

# Strong references, so a pending write is not garbage-collected before it runs.
_prediction_writes: set[asyncio.Task] = set()


async def _write_predictions(
    db_client: MongoDBClient,
    project_id: str,
    model: Model,
    samples: list[Sample],
    predict_task: "ray.ObjectRef",
) -> None:
    try:
        result = await predict_task
        await utils.store_predictions(
            db_client, project_id, model, samples, result["annotations_batch"]
        )
    except Exception:
        logger.exception(f"Failed to store predictions for project {project_id}")


def store_predictions_when_done(
    db_client: MongoDBClient,
    project_id: str,
    model: Model,
    samples: list[Sample],
    predict_task: "ray.ObjectRef",
) -> None:
    """Write a prediction task's results to the database when it finishes, without blocking."""
    write = asyncio.create_task(
        _write_predictions(db_client, project_id, model, samples, predict_task)
    )
    _prediction_writes.add(write)
    write.add_done_callback(_prediction_writes.discard)


def validate_model_params(model_type: str, schema_type: str, params: dict):
    # Get model params model from registry and validate
    params_model = ModelRegistry.get_params(model_type, schema_type)
    if params_model and not params:
        raise HTTPException(
            status_code=422,
            detail=f"Model training parameters are missing! Requires '{params_model.__name__}' parameters.",
        )
    try:
        params_validated = params_model.model_validate(params) if params_model else None
    except ValidationError as e:
        error_str = ""
        for error in e.errors():
            loc = error.get("loc", [])
            msg = error.get("msg", "Invalid Field!")
            error_str += f"'{loc[0] if len(loc) == 1 else loc}': {msg} \n"
        raise HTTPException(
            status_code=422,
            detail=error_str,
        )
    return params_validated


async def create_model(db_client, project: Project, model_type: str) -> Model:
    # Check that this model type is valid for this project
    if model_type not in project.model_types:
        raise HTTPException(
            status_code=422,
            detail=f"This model type is not valid for your current project! Valid types are: {project.model_types}",
        )

    # Try to get model for this project from database if it exists
    db_models = await utils.get_models(db_client, project.id, model_type)

    if (
        len(
            [
                db_model
                for db_model in db_models
                if db_model.status in ["queued", "training", "loading"]
            ]
        )
        > 0
    ):
        raise HTTPException(
            status_code=409,
            detail=f"Training or loading of {model_type} model already in progress!",
        )

    if len(db_models) == 0:
        # This is the first time a model has been saved for this project, so version = 1
        version = 1
    else:
        version = db_models[0].version + 1

    model_in = ModelIn(
        type=model_type,
        version=version,
        status="queued",
        progress=0,
        score=0,
    )

    model_id = await utils.add_model(
        db_client=db_client, project_id=project.id, model=model_in
    )

    # Find the latest queued model for this project
    model = await utils.get_model(
        db_client, project.id, model_type=model_type, model_id=model_id
    )

    return model


router = APIRouter(
    prefix="/projects/{project_id}",
    tags=["Models"],
    # Authenticate every endpoint. The models-enabled gate is deliberately NOT here:
    # router-level dependencies are solved before any endpoint-parameter dependency,
    # so it would return 503 to a non-member before their role was ever checked.
    # Each endpoint declares it after its role dependency instead, so permission
    # errors take precedence over "ML extras not installed".
    dependencies=[Depends(get_current_user)],
)


@router.get("/models", operation_id="get_trained_models", tags=["MCP", Operation.READ])
async def get_models(
    request: Request,
    project_id: str = Path(description="The ID of the project to get models for."),
    current_user: UserOut = Depends(require_project_viewer),
    _models_enabled: None = Depends(check_models_enabled),
    start: int = Query(
        0,
        description="Index of the first model you want returned when sorted by version",
    ),
    end: int = Query(
        None,
        description="Index of the last model you want returned when sorted by version, leave blank to return all entries",
    ),
) -> list[Model]:
    # Return details about models being used by this project
    # Could be eg the ID, type of model, the accuracy, the version. link to mlflow / simvue instance, etc...
    """
    Return details about trained/loaded models being used by this project,
    with version information and optional pagination.

    Parameters
    ----------
    project_id : str
        The ID of the project to get models for.
    start : int
        Index of the first model you want returned when sorted by version.
    end : int | None
        Index of the last model you want returned when sorted by version,
        leave blank to return all entries.

    current_user : UserOut
        The authenticated project member (viewer, annotator, or admin), or a
        global admin. Resolved by the server, not supplied in the request.

    Returns
    -------
    list[Model]
        A list of Model objects with: id, type, version, status, progress,
        score, project_id.

    Notes
    -----
    Use When:
        - You want to see which models have been trained or loaded for a project
        - You need to know available model versions before making predictions
    Do Not Use When:
        - You need a specific model instance's details - use get_model instead
        - You want to start training - use start_model_training instead
        - You are querying metadata about the project itself - use get_projects instead
        - You need to know which models are available to be trained/loaded within this project/task - use get_model_types instead
    Example User Requests:
        - "What models have been trained for this project?"
        - "Show me all model versions available for disruption_cnn"
        - "Did the most recent model training for this project complete successfully?"
    """
    db_client: MongoDBClient = request.app.state.db_client
    models = await utils.get_models(
        db_client=db_client,
        project_id=project_id,
        model_type=None,
        start=start,
        end=end,
    )
    return models


@router.get(
    "/models/{model_type}", operation_id="get_model", tags=["MCP", Operation.READ]
)
async def get_model(
    request: Request,
    project_id: str = Path(description="The ID of the project to get models for."),
    current_user: UserOut = Depends(require_project_viewer),
    _models_enabled: None = Depends(check_models_enabled),
    model_type: str = Path(
        description="The type of model to return information about."
    ),
    version: int = Query(
        None,
        description="The version of the model to return, leave blank to return the latest model.",
    ),
) -> Model:
    """
    Get full details about a specific model type and version for a project.

    Parameters
    ----------
    project_id : str
        The ID of the project to get models for.
    model_type : str
        The type of model to return information about.
    version : int | None
        The version of the model to return, leave blank to return the latest
        model.

    current_user : UserOut
        The authenticated project member (viewer, annotator, or admin), or a
        global admin. Resolved by the server, not supplied in the request.

    Returns
    -------
    Model
        A Model object with: id, type, version, status, progress, score,
        project_id.

    Notes
    -----
    Use When:
        - You need the status, version, and score of a specific trained model
        - You are checking if a model is ready for predictions (status = "completed")
        - You want to verify a specific model version exists
    Do Not Use When:
        - You need all models - use get_trained_models instead
        - You want to train a model - use start_model_training instead
    Example User Requests:
        - "What is the status of the disruption_cnn model?"
        - "What accuracy score did version 1 of this model achieve?"
    """
    db_client: MongoDBClient = request.app.state.db_client
    model = await utils.get_model(
        db_client, project_id=project_id, model_type=model_type, version=version
    )
    return model


@router.delete(
    "/models/{model_type}", operation_id="delete_models", tags=[Operation.DELETE]
)
async def delete_models(
    request: Request,
    project_id: str = Path(description="The ID of the project to get models for."),
    current_user: UserOut = Depends(require_project_admin_role),
    _models_enabled: None = Depends(check_models_enabled),
    model_type: str = Path(description="The type of model to delete."),
    version: int = Query(
        None,
        description="The version of the model to delete, leave blank to delete all models",
    ),
):
    """
    Delete a trained model version.

    Parameters
    ----------
    project_id : str
        The ID of the project to delete models from.
    model_type : str
        The type of model to delete.
    version : int | None
        The version of the model to delete, leave blank to delete all models.

    current_user : UserOut
        The authenticated project admin, or a global admin.
        Resolved by the server, not supplied in the request.

    Returns
    -------
    None
        No response body on success.

    Notes
    -----
    This endpoint is not exposed to the MCP server.
    """
    db_client: MongoDBClient = request.app.state.db_client

    await utils.get_project(db_client, project_id)

    if version:
        models_to_delete = [
            await utils.get_model(
                db_client, project_id=project_id, model_type=model_type, version=version
            )
        ]
    else:
        models_to_delete = await utils.get_models(db_client, project_id, model_type)

    if not models_to_delete:
        raise HTTPException(
            status_code=404,
            detail=f"Version {version} of model type {model_type} not found!"
            if version
            else f"No models of type {model_type} found for this project!",
        )

    # Delete from DB
    for model in models_to_delete:
        # Validated annotations are treated as finalized, so they outlive their model.
        await utils.delete_annotations(
            db_client,
            project_id=project_id,
            model_id=model.id,
            validated=False,
        )

        await utils.delete_model(
            db_client=db_client, project_id=project_id, model_id=model.id
        )

        # And delete file from storage (if it exists - may not if the job failed)
        model_dir = config.settings.models.cache_dir.joinpath(model.id)
        if model_dir.exists():
            shutil.rmtree(model_dir)


@router.get(
    "/models/{model_type}/train",
    operation_id="get_model_training_info",
    tags=["MCP", Operation.READ],
)
async def get_training_info(
    request: Request,
    project_id: str,
    model_type: str,
    current_user: UserOut = Depends(require_project_viewer),
    _models_enabled: None = Depends(check_models_enabled),
) -> Model:
    """
    Get information about an in-progress model training job, checking whether
    it is queued, training, or loading weights.

    Parameters
    ----------
    project_id : str
        The ID of the project to get training information for.
    model_type : str
        The type of model to get training information for.

    current_user : UserOut
        The authenticated project member (viewer, annotator, or admin), or a
        global admin. Resolved by the server, not supplied in the request.

    Returns
    -------
    Model
        A Model object if training is in progress; raises 404 if no training
        is active.

    Notes
    -----
    Use When:
        - You started training and want to check progress
        - You need to verify a training job is still running
        - You are polling for training completion
    Do Not Use When:
        - You want to start training - use start_model_training instead
        - The training is already complete - use get_model instead
    Example User Requests:
        - "How far along is the training of disruption_cnn?"
        - "Is the model still training?"
    """
    db_client: MongoDBClient = request.app.state.db_client
    await utils.get_project(db_client, project_id)
    latest_model = await utils.get_model(
        db_client, project_id=project_id, model_type=model_type
    )
    if latest_model.status not in ("queued", "training", "loading"):
        raise HTTPException(
            status_code=404, detail=f"No training in progress for {model_type}"
        )
    return latest_model


@router.put(
    "/models/{model_type}/train",
    operation_id="start_model_training",
    tags=["MCP", Operation.CREATE],
)
async def start_model_training(
    request: Request,
    project_id: str,
    model_type: str,
    current_user: UserOut = Depends(require_project_annotator),
    _models_enabled: None = Depends(check_models_enabled),
    use_gpu: bool = Query(False, description="Whether to use GPU to train the model"),
    params: dict = Body(
        {}, description="Optional parameters for training the model", embed=True
    ),
    name: str | None = Body(
        None,
        description="User-facing display name for the trained model",
        embed=True,
    ),
):
    """
    Start training an ML model on validated annotations for a project.
    The user should be prompted to provide relevant parameters, if required -
    use get_model_training_schema to find required parameters.
    Note that this is a non-blocking endpoint which will start the training
    task but not wait for it to complete.

    Parameters
    ----------
    project_id : str
        The ID of the project to train a model for.
    model_type : str
        The type of model to train.
    use_gpu : bool
        Whether to use GPU to train the model.
    params : dict
        Optional parameters for training the model.
    name : str | None
        A display name for the trained model. Versions are numbered per name.

    current_user : UserOut
        The authenticated project annotator/admin, or a global admin.
        Resolved by the server, not supplied in the request.

    Returns
    -------
    dict
        A dict with task_id and model_id for tracking training progress.

    Notes
    -----
    Use When:
        - You are training up a model for future predictions
        - You have enough validated samples/annotations to train a model
    Do Not Use When:
        - There are no validated annotations - the endpoint returns 404
        - Training for this model type is already in progress - returns 409
        - You want to load pre-trained weights instead - use one of the load_model_weights_* tools
        - You need to know which parameters the model needs from the user to train - use get_model_training_schema first
    Example User Requests:
        - "Start training the disruption_cnn model"
        - "Train this model on GPU with custom hidden layers"
    """
    db_client: MongoDBClient = request.app.state.db_client
    task_registry = request.app.state.task_registry

    # If GPU requested but not available, return error
    if use_gpu and not await task_registry.gpu_enabled.remote():
        raise HTTPException(
            status_code=409,
            detail="GPU was requested but GPU support not enabled on server!",
        )

    project = await utils.get_project(db_client, project_id)
    # Check that this model type is valid for this project
    if model_type not in project.model_types:
        raise HTTPException(
            status_code=422,
            detail=f"This model type is not valid for your current project! Valid types are: {project.model_types}",
        )

    # Get model params model from registry and validate
    params_validated = validate_model_params(model_type, "training", params)

    # Get annotations and samples
    annotations = await utils.get_annotations(db_client, project.id, validated=True)
    samples = await utils.get_samples(db_client, project.id, validated=True)

    # Get all validated samples and annotations for this project
    logger.info(f"Collected {len(annotations)} annotations.")
    logger.info(f"Collected {len(samples)} samples.")

    if len(samples) == 0:
        raise HTTPException(
            status_code=404, detail="No validated samples found to train a model on!"
        )
    if len(annotations) == 0:
        raise HTTPException(
            status_code=404,
            detail="No validated annotations found to train a model on!",
        )

    # Held until the queued model is inserted, so a second start sees it and backs off.
    async with db_client.lock(f"models:{project.id}:{model_type}"):
        # Try to get model for this project from database if it exists
        db_models = await utils.get_models(db_client, project_id, model_type)

        if (
            len(
                [
                    db_model
                    for db_model in db_models
                    if db_model.status in ["queued", "training", "loading"]
                ]
            )
            > 0
        ):
            raise HTTPException(
                status_code=409,
                detail=f"Training of {model_type} model already in progress!",
            )

        # Versioning is scoped to this name, so differently-named models of the same
        # type each start again at v1 instead of sharing one counter.
        same_name_models = [db_model for db_model in db_models if db_model.name == name]
        if len(same_name_models) == 0:
            version = 1
        else:
            version = same_name_models[0].version + 1

        model_in = ModelIn(
            type=model_type,
            name=name,
            version=version,
            status="queued",
            progress=0,
            score=0,
        )

        model_id = await utils.add_model(
            db_client=db_client, project_id=project.id, model=model_in
        )

    # Split annotations into 2D list, so annotations[idx] is a list of annotations for samples[idx]
    sample_annotations_mapping = defaultdict(list)
    for annotation in annotations:
        sample_annotations_mapping[annotation.sample_id].append(annotation)
    annotations_2d = [sample_annotations_mapping[sample.id] for sample in samples]

    model = Model(**model_in.model_dump(), id=model_id, project_id=project.id)

    await task_registry.update_actors.remote(model.id, use_gpu)

    # Pickling every sample and annotation is slow enough to stall the event loop
    train_task = await asyncio.to_thread(
        train_model.remote,
        model=model,
        project=project,
        samples=samples,
        annotations=annotations_2d,
        params=params_validated,
        use_gpu=use_gpu,
    )

    task_id = await task_registry.register.remote([train_task])

    # Associate the task ID with the model in the database
    await utils.update_model(
        db_client=db_client,
        project_id=project.id,
        model_id=model_id,
        updates=ModelUpdate(task_id=task_id),
    )

    return {"task_id": task_id, "model_id": model_id}


@router.delete(
    "/models/{model_type}/train",
    operation_id="stop_model_training",
    tags=["MCP", Operation.UPDATE],
)
async def stop_model_training(
    request: Request,
    project_id: str,
    model_type: str,
    current_user: UserOut = Depends(require_project_annotator),
    _models_enabled: None = Depends(check_models_enabled),
    model_id: str | None = Query(
        None, description="ID of the model to stop, leave blank for all in progress"
    ),
):
    """
    Stop training ML model(s) which are currently in progress, by type and
    (optionally) model ID.
    If model_id is not specified, stops queued and training models of that type;
    loading models are included only when explicitly selected by model_id.

    Parameters
    ----------
    project_id : str
        The ID of the project to stop model training for.
    model_type : str
        The type of model to stop training.
    model_id : str | None
        ID of the model to stop, leave blank to stop all in progress models
        of the given type. Get it from get_trained_models.

    current_user : UserOut
        The authenticated project annotator/admin, or a global admin.
        Resolved by the server, not supplied in the request.

    Returns
    -------
    list[str]
        A list of the aborted models' IDs.

    Notes
    -----
    Use When:
        - You need to cancel an ML model training run
        - You need to cancel training of all ML models of a specified type
    Do Not Use When:
        - An explicitly selected model is not queued/training/loading - returns 409;
          without a model_id, no matching jobs returns an empty list
        - You want to delete a model instance - this is not supported by agentic workflows in TokTagger (use delete_models)
    Example User Requests:
        - "Stop training the disruption_cnn model"
        - "Stop training my disruption_cnn model named 'baseline', if it is in progress."
    """
    db_client: MongoDBClient = request.app.state.db_client
    task_registry = request.app.state.task_registry

    if model_id:
        model = await utils.get_model(
            db_client, project_id, model_type=model_type, model_id=model_id
        )
        if model.status not in ("queued", "training", "loading"):
            raise HTTPException(
                status_code=409,
                detail="Model training is not in progress for this model!",
            )
        models = [model]
    else:
        # Get models which are either queued or in progress
        models = await utils.get_models(
            db_client=db_client,
            project_id=project_id,
            model_type=model_type,
            status="queued",
        )
        models += await utils.get_models(
            db_client=db_client,
            project_id=project_id,
            model_type=model_type,
            status="training",
        )

    # Get the task IDs and stop them
    for model in models:
        if model.task_id:
            await task_registry.cancel.remote(model.task_id)
            try:
                actor = ray.get_actor(model.id)
                ray.kill(actor)
            except ValueError:
                pass
        await utils.update_model(
            db_client=db_client,
            project_id=project_id,
            model_id=model.id,
            updates=ModelUpdate(status="aborted"),
        )

    # Return list of model IDs which were stopped
    return [model.id for model in models]


@router.post(
    "/models/{model_type}/load/local",
    operation_id="load_model_weights_local",
    tags=["MCP", Operation.CREATE],
)
async def load_model_weights_local(
    request: Request,
    project_id: str,
    model_type: str,
    params: LocalLoadParams,
    current_user: UserOut = Depends(require_project_annotator),
    _models_enabled: None = Depends(check_models_enabled),
):
    """
    Load pre-trained model weights from a local file system path.
    Note that this is a non-blocking endpoint which will start the loading
    task but not wait for it to complete.

    Parameters
    ----------
    project_id : str
        The ID of the project to load a model for.
    model_type : str
        The type of model to load weights for.
    params : LocalLoadParams
        Parameters for loading weights from a local path.

    current_user : UserOut
        The authenticated project annotator/admin, or a global admin.
        Resolved by the server, not supplied in the request.

    Returns
    -------
    dict
        A dict with task_id and model_id for tracking load progress.

    Notes
    -----
    Use When:
        - The user wishes to load pretrained model weights saved on the server's local disk
        - You want to use a locally trained model for predictions
        - You are running in an offline environment without GitLab/HuggingFace access
    Do Not Use When:
        - The weights file doesn't exist at the specified path — returns 422
        - Local loading is disabled in config — returns 403
        - You want to load from GitLab or HuggingFace - use load_model_weights_gitlab, or load_model_weights_hugging_face instead
    Example User Requests:
        - "Load model weights for disruption_cnn model from /path/to/model.pt"
    """
    db_client: MongoDBClient = request.app.state.db_client
    task_registry = request.app.state.task_registry

    # Check file available at weights path
    weights_path: pathlib.Path = pathlib.Path(params.weights_path)
    if not weights_path.exists():
        raise HTTPException(
            status_code=422, detail="Weights file not found at specified path!"
        )

    # Check if that load method is enabled
    if not config.settings.models.local_load_enabled:
        raise HTTPException(
            status_code=403, detail="Loading from local weights is disabled."
        )

    project = await utils.get_project(db_client, project_id)
    model = await create_model(db_client, project, model_type)

    task = load_model_local.remote(project=project, model=model, params=params)
    await task_registry.update_actors.remote(model.id, False)
    task_id = await task_registry.register.remote([task])

    # Associate the task ID with the model in the database
    await utils.update_model(
        db_client=db_client,
        project_id=project.id,
        model_id=model.id,
        updates=ModelUpdate(task_id=task_id),
    )

    return {"task_id": task_id, "model_id": model.id}


@router.post(
    "/models/{model_type}/load/gitlab",
    operation_id="load_model_weights_gitlab",
    tags=["MCP", Operation.CREATE],
)
async def load_model_weights_gitlab(
    request: Request,
    project_id: str,
    model_type: str,
    params: GitlabLoadParams,
    current_user: UserOut = Depends(require_project_annotator),
    _models_enabled: None = Depends(check_models_enabled),
):
    """
    Load pre-trained ML model weights from a GitLab project's model registry.
    The user should be prompted to provide required input parameters.
    The project_id which can be loaded from may be limited by the server -
    check using get_model_load_method_allowlist first.
    Note that this is a non-blocking endpoint which will start the loading
    task but not wait for it to complete.

    Parameters
    ----------
    project_id : str
        The ID of the project to load a model for.
    model_type : str
        The type of model to load weights for.
    params : GitlabLoadParams
        Parameters for loading weights from a GitLab project.

    current_user : UserOut
        The authenticated project annotator/admin, or a global admin.
        Resolved by the server, not supplied in the request.

    Returns
    -------
    dict
        A dict with task_id and model_id for tracking load progress.

    Notes
    -----
    Use When:
        - You want to load weights hosted on a GitLab project
        - You are using a shared model repository via GitLab
        - GitLab loading is enabled and configured on the server
    Do Not Use When:
        - GitLab loading is disabled - returns 403
        - Required GitLab URL/token settings are not configured on the server - returns 409
        - You want to load from local files or HuggingFace - use load_model_weights_local, or load_model_weights_hugging_face instead
    Example User Requests:
        - "Import disruption_cnn weights from GitLab"
    """
    db_client: MongoDBClient = request.app.state.db_client
    task_registry = request.app.state.task_registry

    # Check if Gitlab load method is enabled
    if not config.settings.models.gitlab_load_enabled:
        raise HTTPException(
            status_code=403, detail="Loading model weights from Gitlab is disabled."
        )

    # Check if required env vars have been set
    if not all(
        (config.settings.models.gitlab_url, config.settings.models.gitlab_token)
    ):
        raise HTTPException(
            status_code=409,
            detail="Gitlab URL and Token env vars must be set for ML Model loading from Gitlab.",
        )
    if (
        not params.gitlab_project_id
        and config.settings.models.gitlab_project_id is None
    ):
        raise HTTPException(
            status_code=422,
            detail="Must set a Gitlab Project ID either via UI or config setting.",
        )
    elif config.settings.models.gitlab_project_id:
        params.gitlab_project_id = config.settings.models.gitlab_project_id

    project = await utils.get_project(db_client, project_id)
    model = await create_model(db_client, project, model_type)

    task = load_model_gitlab.remote(project=project, model=model, params=params)

    await task_registry.update_actors.remote(model.id, False)
    task_id = await task_registry.register.remote([task])

    # Associate the task ID with the model in the database
    await utils.update_model(
        db_client=db_client,
        project_id=project.id,
        model_id=model.id,
        updates=ModelUpdate(task_id=task_id),
    )

    return {"task_id": task_id, "model_id": model.id}


@router.post(
    "/models/{model_type}/load/hugging_face",
    operation_id="load_model_weights_hugging_face",
    tags=["MCP", Operation.CREATE],
)
async def load_model_weights_hugging_face(
    request: Request,
    project_id: str,
    model_type: str,
    params: HuggingfaceLoadParams,
    current_user: UserOut = Depends(require_project_annotator),
    _models_enabled: None = Depends(check_models_enabled),
):
    """
    Load pre-trained model weights from a Hugging Face model repository.
    The user should be prompted to provide required input parameters.
    The userspace which can be loaded from may be limited by the server -
    check using get_model_load_method_allowlist first.
    Note that this is a non-blocking endpoint which will start the loading
    task but not wait for it to complete.

    Parameters
    ----------
    project_id : str
        The ID of the project to load a model for.
    model_type : str
        The type of model to load weights for.
    params : HuggingfaceLoadParams
        Parameters for loading weights from a Hugging Face repository.

    current_user : UserOut
        The authenticated project annotator/admin, or a global admin.
        Resolved by the server, not supplied in the request.

    Returns
    -------
    dict
        A dict with task_id and model_id for tracking load progress.

    Notes
    -----
    Use When:
        - You want to load weights from a Hugging Face model hub repository
        - HuggingFace loading is enabled and configured on the server
    Do Not Use When:
        - HuggingFace loading is disabled — returns 403
        - Required userspace/organization is not configured — returns 422
        - You want to load from local files or GitLab - use load_model_weights_local, or load_model_weights_gitlab instead
    Example User Requests:
        - "Load a disruption_cnn model from Hugging Face"
    """
    db_client: MongoDBClient = request.app.state.db_client
    task_registry = request.app.state.task_registry

    # Check if HF load method is enabled
    if not config.settings.models.huggingface_load_enabled:
        raise HTTPException(
            status_code=403,
            detail="Loading model weights from Hugging Face is disabled.",
        )
    # Check if config setting limits userspace to load from
    if (
        not params.huggingface_userspace
        and config.settings.models.huggingface_userspace is None
    ):
        raise HTTPException(
            status_code=422,
            detail="Must set a Hugging Face userspace / organisation to load from, either via UI or config setting.",
        )
    elif config.settings.models.huggingface_userspace:
        params.huggingface_userspace = config.settings.models.huggingface_userspace

    project = await utils.get_project(db_client, project_id)
    model = await create_model(db_client, project, model_type)

    task = load_model_huggingface.remote(project=project, model=model, params=params)

    await task_registry.update_actors.remote(model.id, False)
    task_id = await task_registry.register.remote([task])

    # Associate the task ID with the model in the database
    await utils.update_model(
        db_client=db_client,
        project_id=project.id,
        model_id=model.id,
        updates=ModelUpdate(task_id=task_id),
    )

    return {"task_id": task_id, "model_id": model.id}


@router.get(
    "/models/{model_type}/load/{task_id}",
    operation_id="get_load_model_status",
    tags=["MCP", Operation.READ, Operation.UPDATE],
)
async def get_load_model_status(
    request: Request,
    project_id: str = Path(description="The ID of the project to load a model for."),
    model_type: str = Path(description="The type of model to load."),
    task_id: str = Path(description="The load task to get results from."),
    current_user: UserOut = Depends(require_project_viewer),
    _models_enabled: None = Depends(check_models_enabled),
) -> bool | str:
    """
    Get the status of a model weight loading task, checking whether it is
    still queued, in progress, or completed.

    Parameters
    ----------
    project_id : str
        The ID of the project to load a model for.
    model_type : str
        The type of model to load.
    task_id : str
        The load task to get status from.

    current_user : UserOut
        The authenticated project member (viewer, annotator, or admin), or a
        global admin. Resolved by the server, not supplied in the request.

    Returns
    -------
    bool | str
        True on success, or HTTP 202 with {"message": "Load task in the
        queue!"} while loading.

    Notes
    -----
    Use When:
        - You started loading weights and need to check if it's finished
        - You are polling for load completion before making predictions
        - You want to detect load failures
    Do Not Use When:
        - You want to actually load weights - use load_model_weights_* instead
        - You want to check training status - use get_model_training_info instead
    Example User Requests:
        - "Has the model loading finished?"
        - "Check the status of the weight loading task"
    """
    db_client: MongoDBClient = request.app.state.db_client
    task_registry = request.app.state.task_registry

    project = await utils.get_project(db_client, project_id)

    if model_type not in project.model_types:
        raise HTTPException(
            status_code=422,
            detail=f"This model type is not valid for your current project! Valid types are: {project.model_types}",
        )

    # Check whether predictions are complete
    is_ready = await task_registry.is_ready.remote(task_id)
    if is_ready is None:
        raise HTTPException(detail="Load task not found with that ID!", status_code=404)

    if not is_ready:
        return JSONResponse(
            content={"message": "Load task in the queue!"}, status_code=202
        )

    # Get model which has this task ID associated
    model = await utils.get_model(
        db_client,
        project_id,
        model_type=model_type,
        task_id=task_id,
    )
    try:
        result: dict[str, str | None] = await task_registry.get_result.remote(task_id)

    except Exception as e:
        err_lines = str(e).strip().splitlines()
        err_msg = err_lines[-1] if err_lines else repr(e)
        await utils.update_model(
            db_client=db_client,
            project_id=project_id,
            model_id=model.id,
            updates=ModelUpdate(status="failed", progress=0),
        )
        raise HTTPException(
            detail=f"Load task failed unexpectedly - {err_msg}",
            status_code=500,
        ) from e

    if result.get("message"):
        await utils.update_model(
            db_client=db_client,
            project_id=project_id,
            model_id=result["model_id"],
            updates=ModelUpdate(status="failed", progress=0),
        )
        raise HTTPException(
            detail=f"Failed to load weights - {result['message']}",
            status_code=500,
        )

    return True


@router.post(
    "/models/{model_type}/predict",
    operation_id="create_model_predictions",
    tags=["MCP", Operation.CREATE, Operation.UPDATE],
)
async def predict(
    request: Request,
    project_id: str = Path(description="The ID of the project to get models for."),
    current_user: UserOut = Depends(require_project_annotator),
    _models_enabled: None = Depends(check_models_enabled),
    model_type: str = Path(description="The type of model to use for predictions."),
    model_id: str | None = Query(
        None, description="ID of the model to use, leave blank for the latest model"
    ),
    num_predictions: int = Query(
        20,
        description="The maximum number of samples to make predictions for, default is 20.",
    ),
    sample_ids: list[str] = Query(
        None,
        description="A list of specific sample IDs to make predictions for, leave blank for random selection.",
    ),
    use_gpu: bool = Query(
        False, description="Whether to use GPU to create these predictions"
    ),
    params: dict = Body(
        {}, description="Optional parameters for training the model", embed=True
    ),
):
    """
    Predict on a set of samples with an ML model, running inference with a
    trained model to generate predicted annotations.
    The user should be prompted to provide relevant parameters, if required -
    use get_model_prediction_schema to find required parameters.
    Note that this is a non-blocking endpoint which will start the
    predictions task but not wait for it to complete.

    Parameters
    ----------
    project_id : str
        The ID of the project to get models for.
    model_type : str
        The type of model to use for predictions.
    model_id : str | None
        ID of the model to use, leave blank for the latest model. Get it from
        get_trained_models.
    num_predictions : int
        The maximum number of samples to make predictions for, default is 20.
    sample_ids : list[str] | None
        A list of specific sample IDs to make predictions for, leave blank
        for random selection.
    use_gpu : bool
        Whether to use GPU to create these predictions.
    params : dict
        Optional parameters for the prediction task.

    current_user : UserOut
        The authenticated project annotator/admin, or a global admin.
        Resolved by the server, not supplied in the request.

    Returns
    -------
    dict
        A dict with task_id for tracking prediction progress.

    Notes
    -----
    Successful predictions are persisted asynchronously as annotations with
    created_by=model::{model_type}; polling is not required to trigger storage.
    Stored predictions are unvalidated, and affected samples have their validation
    status reset. Task completion and persistence are separate: stored annotations
    may appear
    after the task result becomes available.

    Use When:
        - You have a trained model and want to generate predictions on unannotated samples
        - You want to pre-populate annotations for human review
        - You need model-assisted labeling for batch samples
        - You want to evaluate model performance on new data
    Do Not Use When:
        - The model isn't trained - use start_model_training first
        - You want quick, automated annotations from built in annotators - use create_automated_sample_annotations instead
        - You want predictions for a single specific sample - use create_sample_model_predictions instead
        - You are querying model info - use get_trained_models instead
    Example User Requests:
        - "Generate predictions using the disruption_cnn model on 20 samples"
    """
    db_client: MongoDBClient = request.app.state.db_client
    task_registry = request.app.state.task_registry

    # If GPU requested but not available, return error
    if use_gpu and not await task_registry.gpu_enabled.remote():
        raise HTTPException(
            status_code=409,
            detail="GPU was requested but GPU support not enabled on server!",
        )

    project = await utils.get_project(db_client, project_id)

    if model_type not in project.model_types:
        raise HTTPException(
            status_code=422,
            detail=f"This model type is not valid for your current project! Valid types are: {project.model_types}",
        )

    model = await utils.get_model(
        db_client,
        project_id,
        model_type=model_type,
        status="completed",
        model_id=model_id,
    )
    if model.status != "completed":
        raise HTTPException(
            status_code=409,
            detail="Cannot make predictions using a model version which has not successfully finished training.",
        )

    # Get model params model from registry and validate
    params_validated = validate_model_params(model_type, "prediction", params)

    # Create predictions using the given model for this project
    # Predict on samples as specified by filters
    # Stores results in the database with validated=False
    if not sample_ids:
        # Get samples with no human annotations
        selected_samples = await utils.get_samples(
            db_client, project.id, validated=False
        )
    else:
        selected_samples = [
            await utils.get_sample(db_client, project_id, sample_id)
            for sample_id in sample_ids
        ]
        if None in selected_samples:
            selected_samples.remove(
                None
            )  # Better way to handle this if user provides non existant sample IDs?
    if len(selected_samples) == 0:
        raise HTTPException(
            status_code=404, detail="No samples found to perform predictions on!"
        )
    elif num_predictions > len(selected_samples):
        samples = selected_samples
    else:
        samples = random.sample(selected_samples, num_predictions)

    await task_registry.update_actors.remote(model.id, use_gpu)

    predict_task = await asyncio.to_thread(
        get_predictions.remote,
        project=project,
        model=model,
        samples=samples,
        params=params_validated,
        use_gpu=use_gpu,
    )
    task_id = await task_registry.register.remote([predict_task])
    store_predictions_when_done(db_client, project.id, model, samples, predict_task)

    return {"task_id": task_id}


@router.delete(
    "/models/{model_type}/predict",
    operation_id="delete_model_predictions",
    tags=[Operation.DELETE],
)
async def delete_predictions(
    request: Request,
    project_id: str = Path(description="The ID of the project to get models for."),
    current_user: UserOut = Depends(require_project_annotator),
    _models_enabled: None = Depends(check_models_enabled),
    model_type: str = Path(description="The type of model to delete predictions from."),
):
    """
    Delete all stored predictions by a model type for this project.

    Only annotations whose created_by is model::{model_type} are removed,
    across all samples and model versions. Returns 404 if none exist.

    Parameters
    ----------
    project_id : str
        The project containing the predictions.
    model_type : str
        The model type whose predictions should be deleted.

    current_user : UserOut
        The authenticated project annotator/admin, or a global admin.
        Resolved by the server, not supplied in the request.

    Returns
    -------
    None
        No response body on success.

    Notes
    -----
    This endpoint is not exposed to the MCP server.
    """
    db_client: MongoDBClient = request.app.state.db_client
    # Delete predictions using the given model for this project
    # Predict on samples as specified by filters
    project = await utils.get_project(db_client, project_id)

    if model_type not in project.model_types:
        raise HTTPException(
            status_code=422,
            detail=f"This model type is not valid for your current project! Valid types are: {project.model_types}",
        )

    models = await utils.get_models(db_client, project_id, model_type=model_type)
    model_ids = [model.id for model in models]

    result = await request.app.state.db_client.delete_filtered_documents(
        collection="annotations",
        filters={
            "project_id": ObjectId(project.id),
            "model_id": {"$in": model_ids},
            "validated": False,
        },
    )

    if result.deleted_count == 0:
        raise HTTPException(
            status_code=404,
            detail=f"No annotations produced by {model_type} could be found for this Project.",
        )


@router.post(
    "/samples/{sample_id}/models/{model_type}/predict",
    operation_id="create_sample_model_predictions",
    tags=["MCP", Operation.CREATE, Operation.UPDATE],
)
async def create_sample_predictions(
    request: Request,
    project_id: str = Path(
        description="The ID of the project to make model predictions for."
    ),
    sample_id: str = Path(
        description="The ID of the sample to make model predictions for."
    ),
    current_user: UserOut = Depends(require_project_annotator),
    _models_enabled: None = Depends(check_models_enabled),
    model_type: str = Path(description="The type of model to make predictions from."),
    model_id: str | None = Query(
        None, description="ID of the model to use, leave blank for the latest model"
    ),
    use_gpu: bool = Query(
        False, description="Whether to use GPU to create these predictions"
    ),
    params: dict = Body(
        {}, description="Optional parameters for training the model", embed=True
    ),
    data_params: DataParamTypes = Body(
        DataParams(), description="Data parameters fort this sample", embed=True
    ),
) -> dict[str, str]:
    """
    Create model predictions for a single specific sample, running inference
    to generate predicted annotations.

    Note that this is a non-blocking endpoint which will start the
    predictions task but not wait for it to complete.

    Parameters
    ----------
    project_id : str
        The ID of the project to make model predictions for.
    sample_id : str
        The ID of the sample to make model predictions for.
    model_type : str
        The type of model to make predictions from.
    model_id : str | None
        ID of the model to use, leave blank for the latest model. Get it from
        get_trained_models.
    use_gpu : bool
        Whether to use GPU to create these predictions.
    params : dict
        Optional parameters for the prediction task.
    data_params : DataParamTypes
        Data parameters for this sample.

    current_user : UserOut
        The authenticated project annotator/admin, or a global admin.
        Resolved by the server, not supplied in the request.

    Returns
    -------
    dict[str, str]
        A dict with task_id for tracking prediction progress.

    Notes
    -----
    Successful predictions are persisted asynchronously as annotations with
    created_by=model::{model_type}; polling is not required to trigger storage.
    Stored predictions are unvalidated, and affected samples have their validation
    status reset. Task completion and persistence are separate: stored annotations
    may appear
    after the task result becomes available.

    Use When:
        - You want predictions for one specific sample
        - You are comparing model predictions against your own annotations for a sample
    Do Not Use When:
        - You don't know the required parameters to start predictions - use get_model_prediction_schema to find required parameters.
        - You need batch predictions across many samples - use create_model_predictions instead
        - You want quick, automated annotations from built in annotators - use create_automated_sample_annotations instead
        - The model isn't trained - use start_model_training first
    Example User Requests:
        - "Get predictions for shot 30421 using the disruption_cnn model"
        - "Show me the model prediction for this sample before I annotate it"
    """
    db_client: MongoDBClient = request.app.state.db_client
    task_registry = request.app.state.task_registry

    # If GPU requested but not available, return error
    if use_gpu and not await task_registry.gpu_enabled.remote():
        raise HTTPException(
            status_code=409,
            detail="GPU was requested but GPU support not enabled on server!",
        )

    project = await utils.get_project(db_client, project_id)

    if model_type not in project.model_types:
        raise HTTPException(
            status_code=422,
            detail=f"This model type is not valid for your current project! Valid types are: {project.model_types}",
        )

    model = await utils.get_model(
        db_client,
        project_id=project.id,
        model_type=model_type,
        status="completed",
        model_id=model_id,
    )

    # Get model params model from registry and validate
    params_validated = validate_model_params(model_type, "prediction", params)

    sample = await utils.get_sample(db_client, project_id, sample_id)

    await task_registry.update_actors.remote(model.id, use_gpu)

    task = get_predictions.remote(
        project=project,
        model=model,
        samples=[sample],
        params=params_validated,
        data_params=data_params,
        use_gpu=use_gpu,
    )
    task_id = await task_registry.register.remote([task])
    store_predictions_when_done(db_client, project.id, model, [sample], task)

    return {"task_id": task_id}


@router.get(
    "/samples/{sample_id}/models/{model_type}/predict/{task_id}",
    operation_id="get_sample_model_predictions",
    tags=["MCP", Operation.READ],
)
async def get_sample_predictions(
    request: Request,
    project_id: str = Path(
        description="The ID of the project to get model predictions for."
    ),
    sample_id: str = Path(
        description="The ID of the sample to get model predictions for."
    ),
    current_user: UserOut = Depends(require_project_viewer),
    _models_enabled: None = Depends(check_models_enabled),
    model_type: str = Path(description="The type of model to get predictions from."),
    task_id: str = Path(description="The prediction task to get results from."),
) -> list[AnnotationBatchTypes]:
    """
    Get the model prediction results for a sample, retrieving the annotation
    predictions produced by a model for it if they have been completed.

    Parameters
    ----------
    project_id : str
        The ID of the project to get model predictions for.
    sample_id : str
        The ID of the sample to get model predictions for.
    model_type : str
        The type of model to get predictions from.
    task_id : str
        The prediction task to get results from.

    current_user : UserOut
        The authenticated project member (viewer, annotator, or admin), or a
        global admin. Resolved by the server, not supplied in the request.

    Returns
    -------
    list[AnnotationBatchTypes]
        A list of predicted Annotation objects for the specified sample, or a
        202 response if the predict task has not yet completed.

    Notes
    -----
    Use When:
        - You started a prediction task and need to check if it is complete
        - You want to see model predictions before human annotation
    Do Not Use When:
        - You want to create predictions - use create_model_predictions or create_sample_model_predictions instead
        - You want to retrieve all annotations for a sample - use get_sample_annotations instead (optionally filtering by created_by with the model name)
    Example User Requests:
        - "Has the disruption_cnn model completed its predictions for this sample?"
        - "Did the most recent model prediction task create predictions for this sample?"
    """
    db_client: MongoDBClient = request.app.state.db_client
    task_registry = request.app.state.task_registry

    project = await utils.get_project(db_client, project_id)

    if model_type not in project.model_types:
        raise HTTPException(
            status_code=422,
            detail=f"This model type is not valid for your current project! Valid types are: {project.model_types}",
        )

    await utils.get_sample(db_client, project_id, sample_id)

    # Check whether predictions are complete
    is_ready = await task_registry.is_ready.remote(task_id)
    if is_ready is None:
        raise HTTPException(
            detail="Predict task not found with that ID!", status_code=404
        )

    if not is_ready:
        return JSONResponse(
            content={"message": "Predict task in the queue!"}, status_code=202
        )

    try:
        result = await task_registry.get_result.remote(task_id)
    except Exception as e:
        logger.error(f"Prediction task failed: {e}")
        raise HTTPException(
            detail="Predict task failed - no predictions available",
            status_code=500,
        ) from e

    # Check project ID and model type match those expected by user
    if result["project_id"] != project_id:
        raise HTTPException(
            detail="Project ID for this task does not match!", status_code=422
        )

    # Check model type matches
    if result["model_type"] != model_type:
        raise HTTPException(
            detail="Model used for this task does not match!", status_code=422
        )

    prediction_annotations = result.get("annotations_batch")

    # Check that annotations contain results for this sample ID
    if prediction_annotations and not all(
        ann.sample_id == sample_id for ann in prediction_annotations
    ):
        raise HTTPException(
            status_code=404,
            detail="This task does not have results for the specified sample!",
        )

    return prediction_annotations


@router.put(
    "/models/{model_id}", operation_id="update_model_status", tags=[Operation.UPDATE]
)
async def update_model(
    request: Request,
    model_updates: ModelUpdate,
    project_id: str = Path(
        description="The ID of the project to make model predictions for."
    ),
    current_user: UserOut = Depends(require_project_annotator_or_internal),
    _models_enabled: None = Depends(check_models_enabled),
    model_id: str = Path(
        description="The ID of the model to update information about."
    ),
) -> None:
    # Update model status
    """
    Update the information stored about a model.

    Parameters
    ----------
    model_updates : ModelUpdate
        The fields to update on the model.
    project_id : str
        The ID of the project the model belongs to.
    model_id : str
        The ID of the model to update information about.

    current_user : UserOut
        The authenticated project annotator/admin, global admin, or internal
        worker identity. The internal token is valid only for this model-status
        callback. Resolved by the server, not supplied in the request.

    Returns
    -------
    None
        No response body on success.

    Notes
    -----
    This endpoint is for internal TokTagger use and is not exposed to the MCP
    server.
    """
    db_client: MongoDBClient = request.app.state.db_client
    await utils.get_project(db_client, project_id)
    await utils.update_model(
        db_client=db_client,
        project_id=project_id,
        model_id=model_id,
        updates=model_updates,
    )


@router.get("/models/{model_id}/evaluate", tags=[Operation.READ])
async def evaluate(
    project_id: str,
    model_id: str,
    current_user: UserOut = Depends(require_project_viewer),
    _models_enabled: None = Depends(check_models_enabled),
):
    # Get evaluation of model by comparing model predictions to human evaluations
    # Specify samples to use via filters
    # Return overall statistics, as well as correct/incorrect for each sample ID
    pass
