import typing

from fastapi import APIRouter, Depends, Request

from toktagger.api import config
from toktagger.api.auth.dependencies import get_current_user
from toktagger.api.core.data_loaders import LoaderRegistry
from toktagger.api.models import check_models_enabled, models_dependencies_installed
from toktagger.api.schemas.auth import Operation
from toktagger.api.schemas.data import SignalNameRules
from toktagger.api.schemas.models import LoadMethods
from toktagger.api.schemas.annotators import ANNOTATOR_REGISTRY
from toktagger.api.schemas.projects import Task

if models_dependencies_installed():
    from toktagger.api.models.base import ModelRegistry
else:
    ModelRegistry = None

router = APIRouter(
    prefix="/meta",
    tags=["Metadata", "MCP"],
    dependencies=[Depends(get_current_user)],
)


@router.get("/dataloader", operation_id="get_dataloaders", tags=[Operation.READ])
async def get_dataloaders(request: Request) -> list[str]:
    """
    Get a list of all registered data loader names
    (e.g. "uda", "tabular", "image", "uda_camera", "fair_mast", "sal").

    Returns
    -------
    list[str]
        A list of string data loader names.

    Notes
    -----
    Requires an active authenticated user (browser session or bearer token).

    Use When:
        - Creating a new project and need to choose a valid data loader
        - Discovering which data sources are available
        - Validating a data_loader name before creating samples
    Do Not Use When:
        - You already know the data loader and need its schema - use get_data_schema instead
        - You need to know which dataloader a specific project uses - use get_projects instead
        - You need information about diagnostic data for a sample - retrieve raw data with the Python client instead
    Example User Requests:
        - "What data loaders are available?"
        - "Can I load data from UDA?"
    """
    return LoaderRegistry.names()


@router.get(
    "/dataloader/{loader}", operation_id="get_data_schema", tags=[Operation.READ]
)
async def get_data_schema(loader: str) -> dict[str, typing.Any]:
    """
    Get the data parameter schema required for getting data with this data
    loader, describing the parameters needed to fetch sample data.

    Parameters
    ----------
    loader : str
        The name of the data loader to get the schema for.

    Returns
    -------
    dict[str, typing.Any]
        A dict describing the data schema (parameter names, types, defaults).

    Notes
    -----
    Requires an active authenticated user (browser session or bearer token).

    Use When:
        - You need to know what parameters to pass to the data endpoint
        - You need to know which parameters to prompt the user for when getting data for a sample
    Do Not Use When:
        - You need to know which dataloader a specific project uses - use get_projects instead
        - You need information about diagnostic data for a sample - retrieve raw data with the Python client instead
    Example User Requests:
        - "What parameters does the UDA loader need?"
        - "Show me the schema for the tabular data loader"
    """
    return LoaderRegistry.get_data_schema(loader)


@router.get(
    "/dataloader/{loader}/help",
    operation_id="get_signal_name_help",
    tags=[Operation.READ],
)
async def get_signal_name_help(loader: str) -> str | None:
    """
    Get help text describing the signal names a data loader expects, if the
    loader defines any.

    Parameters
    ----------
    loader : str
        The name of the data loader to get signal name help for.

    Returns
    -------
    str | None
        Help text describing the expected signal names, or None if the loader
        defines no help text.

    Notes
    -----
    Requires an active authenticated user (browser session or bearer token).
    Unknown loader names return an error.

    Use When:
        - You are setting a project's signal names and need to know which signal names its data loader expects
        - You are unsure what values to use for a loader's signal parameters
    Do Not Use When:
        - You need the loader's full parameter schema - use get_data_schema instead
        - You need the list of available loaders - use get_dataloaders instead
    Example User Requests:
        - "What signal names does the UDA loader expect?"
        - "How do I pick signal names for this data loader?"
    """
    return LoaderRegistry.get_signal_name_help(loader)


@router.get(
    "/dataloader/{loader}/signal-names",
    operation_id="get_signal_name_rules",
    tags=[Operation.READ],
)
async def get_signal_name_rules(loader: str) -> SignalNameRules:
    """
    Get the minimum and maximum number of signal names a data loader accepts.

    Parameters
    ----------
    loader : str
        The name of the data loader to get the signal name rules for.

    Returns
    -------
    SignalNameRules
        The minimum and maximum number of signal names. A maximum of None
        means there is no limit. A maximum of 0 means the loader does not use
        signal names.

    Notes
    -----
    Requires an active authenticated user (browser session or bearer token).
    Unknown loader names return an error.

    Use When:
        - You are creating a project and need to know how many signal names its data loader needs
        - You are changing a project's signal names and need to check the permitted count
    Do Not Use When:
        - You need to know which signal names a loader expects - use get_signal_name_help instead
        - You need the loader's full parameter schema - use get_data_schema instead
    Example User Requests:
        - "How many signal names can I give the UDA camera loader?"
        - "Does the image loader use signal names?"
    """
    loader_class = LoaderRegistry.get(loader)
    return SignalNameRules(
        min=loader_class.min_signal_names, max=loader_class.max_signal_names
    )


@router.get(
    "/dataloader/{loader}/latest-shot-support",
    operation_id="get_latest_shot_support",
    tags=[Operation.READ],
)
async def get_latest_shot_support(loader: str) -> bool:
    """
    Get whether a data loader can find new shots, so that a project can add
    them automatically.

    Parameters
    ----------
    loader : str
        The name of the data loader to check.

    Returns
    -------
    bool
        True if the loader can find the latest shot, else False.

    Notes
    -----
    Requires an active authenticated user (browser session or bearer token).
    Unknown loader names return an error.

    Use When:
        - You want to set auto_add_shots on a project and must check that its data loader supports it
    Do Not Use When:
        - You need the list of available loaders - use get_dataloaders instead
    Example User Requests:
        - "Can this project add new shots automatically?"
        - "Which data loaders support adding new shots automatically?"
    """
    return LoaderRegistry.supports_latest_shot(loader)


@router.get(
    "/models",
    operation_id="get_model_types",
    dependencies=[Depends(check_models_enabled)],
    tags=[Operation.READ],
)
async def get_model_types(task: str) -> list[str]:
    """
    Get a list of available ML model types for a specified task
    ("time-series", "video", "profile-2d").

    Parameters
    ----------
    task : Task
        The task type to get model types for.

    Returns
    -------
    list[str]
        A list of model type strings (e.g. ["disruption_cnn"]).

    Notes
    -----
    Requires an active authenticated user (browser session or bearer token).

    Use When:
        - Seeing what models can be trained or used for predictions
        - Validating a model_type before starting training
    Do Not Use When:
        - The user has asked specifically for 'annotators' or 'automated annotators' - use get_annotator_types instead
        - You need model training parameters - use get_model_training_schema instead
        - You need model prediction parameters - use get_model_prediction_schema instead
        - ML models are not enabled - this endpoint returns an error if ML is disabled
    Example User Requests:
        - "What ML models are available for time-series tasks?"
        - "Can I train a disruption detection model for this project?"
    """
    return ModelRegistry.names(task)


@router.get(
    "/models/load",
    operation_id="get_model_load_methods",
    dependencies=[Depends(check_models_enabled)],
    tags=[Operation.READ],
)
async def get_model_load_methods() -> list[str]:
    """
    Get a list of enabled methods for loading pretrained ML model weights
    into the server (local path, GitLab, Hugging Face).

    Returns
    -------
    list[str]
        A list of enabled load method strings (e.g. ["local", "huggingface"]).

    Notes
    -----
    Requires an active authenticated user (browser session or bearer token).

    Use When:
        - You want to know which weight loading methods are configured and available
        - You are planning to load model weights and need to choose a method
    Do Not Use When:
        - You want to actually load model weights - use load_model_weights_local, load_model_weights_gitlab, or load_model_weights_hugging_face instead
        - You need a list of available model types for the given project/task - use get_model_types instead
        - ML models are not enabled - this endpoint returns an error if ML is disabled
    Example User Requests:
        - "What methods are available for loading model weights?"
        - "Can I load models from Hugging Face?"
    """
    enabled = []
    if config.settings.models.local_load_enabled:
        enabled.append(LoadMethods.LOCAL)
    if config.settings.models.gitlab_load_enabled:
        enabled.append(LoadMethods.GITLAB)
    if config.settings.models.huggingface_load_enabled:
        enabled.append(LoadMethods.HUGGINGFACE)

    return enabled


@router.get(
    "/models/load/{load_method}",
    operation_id="get_model_load_method_allowlist",
    dependencies=[Depends(check_models_enabled)],
    tags=[Operation.READ],
)
async def get_model_load_method_allowlist(load_method: LoadMethods) -> str | None:
    """
    Get the allowed project/organization ID for loading models from online
    projects, if applicable to the specified load method (GitLab project ID,
    or Hugging Face userspace).

    This may be set on the server for enhanced security, or is None if any
    user specified project ID / userspace is accepted.

    Parameters
    ----------
    load_method : LoadMethods
        The model load method to check the allowlist for.

    Returns
    -------
    str | None
        A string (project ID or userspace) if selection is restricted by the
        server, or None if no restriction applies.

    Notes
    -----
    Requires an active authenticated user (browser session or bearer token).

    Use When:
        - You need the GitLab project ID before calling the GitLab weights loader
        - You need the Hugging Face userspace/organization before loading from HuggingFace
    Do Not Use When:
        - You want to load weights directly - use load_model_weights_gitlab or load_model_weights_hugging_face instead
        - You need the list of enabled load methods - use get_model_load_methods instead
        - ML models are not enabled - this endpoint returns an error if ML is disabled
    Example User Requests:
        - "What GitLab projects can I load models from?"
        - "Which Hugging Face userspace(s) can I load models from?"
        - "Can I load an ML model from my personal gitlab project?"
        - "Can I load an ML model from the Ultralytics HuggingFace repository?"
    """
    match load_method:
        case LoadMethods.LOCAL:
            return None
        case LoadMethods.GITLAB:
            return (
                str(config.settings.models.gitlab_project_id)
                if config.settings.models.gitlab_project_id
                else None
            )
        case LoadMethods.HUGGINGFACE:
            return config.settings.models.huggingface_userspace


@router.get(
    "/models/{model}/train",
    operation_id="get_model_training_schema",
    dependencies=[Depends(check_models_enabled)],
    tags=[Operation.READ],
)
async def get_model_training_schema(model: str) -> dict[str, typing.Any] | None:
    """
    Get the required training parameter schema for a specific model type.

    Parameters
    ----------
    model : str
        The type of model to get the training schema for.

    Returns
    -------
    dict[str, typing.Any] | None
        A JSON schema dict describing required training parameters, or None
        if no parameters are required.

    Notes
    -----
    Requires an active authenticated user (browser session or bearer token).

    Use When:
        - You are about to start model training and need to know what parameters are required
        - You want to validate training parameters before calling the training endpoint
    Do Not Use When:
        - You want to actually train a model - use start_model_training instead
        - You need prediction parameters - use get_model_prediction_schema instead
    Example User Requests:
        - "What parameters do I need to train a disruption CNN model?"
    """
    return ModelRegistry.get_params_schema(
        model, schema_type="training", return_draft_07=True
    )


@router.get(
    "/models/{model}/predict",
    operation_id="get_model_prediction_schema",
    dependencies=[Depends(check_models_enabled)],
    tags=[Operation.READ],
)
async def get_model_prediction_schema(model: str) -> dict[str, typing.Any] | None:
    """
    Get the required prediction parameter schema for a specific model type.

    Parameters
    ----------
    model : str
        The type of model to get the prediction schema for.

    Returns
    -------
    dict[str, typing.Any] | None
        A JSON schema dict describing required prediction parameters, or None
        if no parameters are required.

    Notes
    -----
    Requires an active authenticated user (browser session or bearer token).

    Use When:
        - You are about to create model predictions and need to know what parameters are required
        - You want to validate prediction parameters before calling the prediction endpoint
    Do Not Use When:
        - You want to actually run predictions - use create_model_predictions or create_sample_model_predictions instead
        - You need training parameters - use get_model_training_schema instead
    Example User Requests:
        - "What parameters do I need to run predictions with the disruption CNN model?"
    """
    return ModelRegistry.get_params_schema(
        model, schema_type="prediction", return_draft_07=True
    )


@router.get(
    "/annotators",
    operation_id="get_annotator_types",
    tags=[Operation.READ],
)
async def get_annotator_types(task: Task) -> list[str]:
    """
    Get a list of available automated annotators for a specified task
    ("time-series", "video", "profile-2d").

    Parameters
    ----------
    task : Task
        The task type to get annotators for.

    Returns
    -------
    list[str]
        A list of annotator type strings (e.g. ["peak_detection"]).

    Notes
    -----
    Requires an active authenticated user (browser session or bearer token).

    Use When:
        - You need to know which automated annotators can be used for a given task
        - You need to check which annotators can label samples in a project - find the task associated with the project first via get_projects
    Do Not Use When:
        - The user has asked for available ML models - use get_model_types instead
    Example User Requests:
        - "Which annotators are available for time-series tasks?"
        - "Can I use the peak-detection annotator for this project?"
    """
    return ANNOTATOR_REGISTRY.get(task, [])
