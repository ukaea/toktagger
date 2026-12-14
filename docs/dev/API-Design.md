# API Endpoints
Below is a brief outline of the design of the backend API and what each endpoint does. For full documentation of these endpoints, launch the application and go to `http://localhost:8002/docs`.

## `/users/me/tokens`
- **GET**: List the current user's bearer tokens; optionally filter with `purpose=api` or `purpose=mcp`.
- **POST**: Create a bearer token with `name`, a required `scope`, `expires_in_days`, and `purpose` (`api` by default). The raw token is returned only once.
- **DELETE `/users/me/tokens/{token_id}`**: Revoke a token owned by the current user.

Token management requires a browser session. API tokens authenticate REST requests. MCP-purpose tokens authenticate only routes tagged `MCP`, including direct REST calls; other protected routes reject them with HTTP 401. This restriction is enforced centrally in personal-token authentication and preserves existing account and authorization checks. Adding the `MCP` tag grants MCP-token access as well as exposing a tool. MCP tool calls forward the incoming `Authorization` header per request to the in-process FastAPI backend, where normal authentication and authorization run. Shared client headers are not modified. MCP initialization and tool discovery do not currently require authentication.
REST requests and internal MCP tool requests use the same FastAPI application, sharing exception handlers, middleware, dependency overrides, and application state. The MCP HTTP application is mounted at `/mcp`; its lifespan runs alongside the backend lifespan. Resource lock timeouts return HTTP 409, which MCP reports as a tool error with the same conflict status and detail.

Both token purposes require a non-empty `scope` list of `read`, `create`, `update`, or `delete`. Each application API endpoint declares one or more of those tags based on the operations it can perform, not its HTTP method. The token must grant **every** declared operation, even if a particular request doesn't exercise them all. For example, fetching data or the next sample via POST requires `read`; saving a sample's annotations requires `create`, `update`, and `delete` because saving can insert, edit, and remove annotations. Internal lookups and initialization of a newly created record don't require additional grants. Grants do not imply each other. A valid token missing any required scope, or calling a protected route without an operation tag, receives HTTP 403; authentication and role checks still apply. Browser sessions, identity-provider tokens and internal worker credentials are not scoped by these tags.

Bearer tokens are stored in the `bearer_tokens` collection; documents without a purpose are treated as `api` tokens. Existing tokens without `scope` are rejected with HTTP 401 and omitted from token lists. Reissue them from a browser session.

## `/projects`
- **GET**: Get a list of all available projects
- **POST**: Create a new project

## `/projects/{project_id}`
- **GET**: Get a single project using its ID
- **PUT**: Update a project using its ID
- **DELETE**: Delete a project using its ID

## `/projects/{project_id}/members`
- **POST**: Add a member (requires `create`).
- **PUT `/{user_id}`**: Edit a membership (requires `update` only, even when setting a global admin’s own preferences creates their membership record).

## `/projects/{project_id}/samples`
- **GET**: Get info about which samples are being investigated in this project (which pulses etc)
- **PUT**: Add extra samples to this project
- **DELETE**: Remove samples from this project

## `/projects/{project_id}/samples/next`
- **GET**: Get the next shot which needs annotations, ie the one which is most uncertain from the model or fallback predictions

## `/projects/{project_id}/samples/{sample_id}/data?{params}`
**GET**: Get data required for visualising this task for this shot (params could be eg frame number, or channel, etc)
**PUT**: Add data for this sample (not implemented)
**DELETE**: Delete data for this sample (not implemented)

## `/projects/{project_id}/annotations?{filters}`
- **GET**: Tell me information about annotations available for this project
- **DELETE**: Delete ALL annotations for ALL samples for this project

## `/projects/{project_id}/samples/{sample_id}/annotations`
- **GET**: Tell me the annotations already stored for this sample
- **POST**: Append new annotations to this sample without replacing existing records; returns new IDs in input order. Exposed to MCP as `create_sample_annotations`. Accepts a list of `AnnotationTypes` (without IDs); `created_by` is optional on inputs and required on stored annotation outputs. Requires annotator/admin access. Supplied IDs are ignored, and project/sample/shot identity comes from the URL's sample. Human authorship is assigned to the caller; registered machine authors are preserved. Any validated addition marks the sample validated without clearing an existing validation flag. An empty list changes nothing. Other samples sharing the shot ID are untouched.
- **PUT**: Replace the caller's annotations and edit other authors' annotations by ID
- **DELETE**: Delete the annotations whose IDs are in the request body (a JSON list). If there is no body, delete ALL annotations for this sample

## `/projects/{project_id}/samples/{sample_id}/annotations/{annotation_id}`
- **GET**: Fetch one annotation by ID with resolved author information. Exposed to MCP as `get_annotation`. Requires viewer, annotator or admin access. Direct-ID lookups ignore `show_others_annotations`, which only filters lists. Missing or out-of-scope annotations return 404.
- **PUT**: Update one annotation by ID without returning an updated schema (success returns JSON `null`). Fetch the saved annotation with GET. Exposed to MCP as `update_annotation`. Accepts an `AnnotationTypes` payload with the same type as the stored annotation; label and geometry are required, while omitted optional fields and `None` values are left unchanged. Requires annotator/admin access, including for edits to another author's annotation. Preserves ID, project/sample/shot identity, author and creation timestamp. Other annotations are untouched. A validated annotation has zero uncertainty. Only an update explicitly setting `validated=True` marks its sample validated; other updates leave the sample validation flag unchanged. Returns 404 for an annotation outside the requested project/sample and 422 for a type change.
- **DELETE**: Delete the specified annotation, regardless of authorship; requires annotator/admin access.

## `/projects/{project_id}/annotator/`
- **GET**: Get a list of all annotators available for this task (not implemented)

## `/projects/{project_id}/samples/{sample_id}/annotator/{annotator_id}?{params}`
- **GET**: Get suggested annotations for this sample (doesn't get put into DB)

## `/projects/{project_id}/models/`
- **GET**: Get a list of models trained for this project

## `/projects/{project_id}/models/{model_type}`
- **GET**: Get information about a specific model (eg accuracy, path to saved weights, etc)
- **DELETE**: Delete this model

## `/projects/{project_id}//models/{model_type}/train`
- **GET**: Current status of training for this model
- **PUT**: Retrain model with new data
- **DELETE**: Cancel training (not implemented)

## `/projects/{project_id}/models/{model_type}/predict?{filters}`
  (filters here might be a single shot ID, a range of shots, or a number of shots to sample at random...)

- **POST**: Create predictions using specified model on shots specified by filters
- **DELETE**: Delete predictions using specified model on shots specified by filters

## `/projects/{project_id}/sampels/{sample_id}/models/{model_type}/predict?{filters}`
- **POST**: Get modle predictions for this sample - blocking endpoint

## `/projects/{project_id}/models/{model_type}/evaluate?{filters}`
- **GET**: Returns statistics about how the predictions from the model compare to the human annotations for the shot(s) specified by filters (not implemented)

# Database
The rest API connects to a MongoDB database on the backend to store results. There are four collections:

      * Projects
      * Samples
      * Annotations
      * Models

When an endpoint is called which creates a new entry in any of these collections, a new JSON document is added according to a Pydantic schema which defines the expected fields. These documents are linked by storing the relevant IDs to other documents in the other collections - eg if a new Sample is added to a certain project, the Sample document will be given a `"project_id": ObjectID(...)` which links it back tot he correct document in the Projects collection.
```

# Program flow:

1. User loads webpage, UI queries `/projects` endpoint, displays clickable list of projects
2. User selects a project, UI queries `/projects{project_id}/samples` and displays a list of clickable samples
3. User selects a sample to load, UI queries:
      * `/projects{project_id}/samples/{sample_id}/data` to get the data to display to the user
      * `/projects/{project_id}/samples/{sample_id}/annotations` to get any annotations from the DB to plot over the data
4. If the user wishes to use an annotator or model to make automated predictions, UI queries `/projects/{project_id}/samples/{sample_id}/annotators/{annotator_type}` and/or `/projects/{project_id}/samples/{sample_id}/models/{model_type}` and gets back predictions to also plot over the data
5. User changes predictions if required and presses save, UI PUTs to `/projects/{project_id}/samples/{sample_id}/annotations`endpoint with that sample ID
6. User presses Next, UI queries `/projects/{project_id}/samples/{next` which uses the Query Strategy for the project (random, uncertainty, sequential etc) to pick the next sample to annotate. This returns a sample, the UI loops back to step 3.
7. After a few labels, user (or UI automatically?) triggers retraining, PUTs to `/projects/{project_id}/model/{model_type}/train`.
8. Once trained, the model can be used to make batch predictions on unannotated samples by doing a POST to `/projects/{project_id}/model/{model_type}/predict`

The following are unimplemented currently, but are potential future work:

1. The user might want to designate an evaluation set of images? ie they could go through a set of however many random pulses and the UI does GETs to `/projects/}{project_id}/annotations?{shot_id}` and `/projects/{project_id}/data?{shot_id}` for each. If they tick a ‘evalauation set’ tickbox on the UI,then when it does a PUT to `/projects/{project_id}/annotations?{shot_id}` it passes in a ‘evaluation=True’ parameter in the request body. This is then saved in the database and these pulses arent used in the training set. 

2. User could then do `/projects/{project_id}/model/evaluate`  to compare predictions against this pulse using the model with human annotations and get statistics from it

3. User could also want to see predictions vs human annotations and statistics about a specific pulse or group of pulses. So would do…
    1. `/annotions?{shot_id}` to add ‘unbiased’ human annotations
    2. `/predictions?{shot_id}` to get model predictions
    3. `/evaluate?{shot_id}` to compare the above and get statistics