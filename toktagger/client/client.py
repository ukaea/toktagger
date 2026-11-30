"""Stateless Python client for managing projects and retrieving TokTagger data."""

from __future__ import annotations

from typing import Any, Literal

import httpx
import os
from pydantic import TypeAdapter

from toktagger.api.schemas.annotations import (
    AnnotationTypes,
)
from toktagger.api.schemas.data import (
    DataParamTypes,
    DataParams,
    DataResponseType,
)
from toktagger.api.schemas.projects import ProjectIn, ProjectUpdate
from toktagger.api.schemas.samples import (
    SampleIn,
    SampleSummary,
    SampleUpdate,
    SampleUpdateBatchItem,
)
from toktagger.api.schemas.views import ViewParamTypes, ViewParams

from toktagger.client.exceptions import (
    MultipleResultsFoundError,
    NotFoundError,
    AuthenticationError,
    TokTaggerPermissionError,
    TokTaggerAPIError,
    TokTaggerClientError,
)
from toktagger.client.schemas import (
    AnnotationOutTypeAdapter,
    AnnotationOutTypes,
    Project,
    Sample,
)

# Parse the heterogeneous data responses into their concrete types
DataResponseTypeAdapter = TypeAdapter(DataResponseType)


class TokTaggerClient:
    """Stateless, synchronous client for the TokTagger API.

    Every method takes explicit project/sample IDs and returns Pydantic models
    parsed from the server response.

    Use it as a context manager so the underlying HTTP connection is closed on
    exit:

        with TokTaggerClient() as client:
            project = client.get_project_by_name("MST example")
            samples = client.list_samples(project.id, count=100)

    Alternatively, call close() when finished using the client without a with block.

    You can also chain together requests on the returned Project / Sample objects,
    without having to provide the ID:

        with TokTaggerClient() as client:
            project = client.get_project_by_name("MST example")
            samples = project.list_samples(count=100)


    Raises
    ------
    TokTaggerClientError
        Raised when the server cannot be reached, or when a bootstrapped model
        is used without an attached client.
    TokTaggerAPIError
        Raised when the API returns a non-2xx response. ``NotFoundError`` (a
        subclass) is raised on a 404 or a lookup that matched nothing.
    """

    def __init__(
        self,
        base_url: str = "http://localhost:8002",
        api_token: str | None = None,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ):
        """Create a client for the TokTagger API.

        Parameters
        ----------
        base_url : str
            Base URL of the TokTagger server; a trailing slash is stripped, by default "http://localhost:8002"
        api_token : str, optional
            API bearer token, defaulting to TOKTAGGER_API_TOKEN env var if not specified.
        timeout : float
            Per-request HTTP timeout, in seconds, by default 30.0
        transport : httpx.BaseTransport, optional
            A custom httpx transport. Intended as a test hook (e.g.
            `httpx.MockTransport`); leave unset for normal use.
        """
        api_token = api_token or os.environ.get("TOKTAGGER_API_TOKEN")
        if not api_token:
            raise TokTaggerClientError(
                "No API token specified! Create one via the UI and specify it when initializing the Client, or set it as the `TOKTAGGER_API_TOKEN` environment variable."
            )

        # transport is a test hook, eg httpx.MockTransport
        self._base_url = base_url.rstrip("/")
        self._http = httpx.Client(
            base_url=self._base_url,
            timeout=timeout,
            headers={
                "Authorization": f"Bearer {api_token}",
            },
            transport=transport,
        )

    def __enter__(self) -> TokTaggerClient:
        """Return the client so it can be used in a `with` block."""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Close the underlying HTTP connection, ignoring any in-flight error."""
        self.close()

    def close(self) -> None:
        """Close the underlying HTTP connection; safe to call more than once."""
        self._http.close()

    def health(self) -> dict[str, Any]:
        """Check that the server is running and its database is connected.

        Returns
        -------
        dict
            The parsed JSON body of `GET /health`.

        Raises
        ------
        TokTaggerClientError
            If the server cannot be reached.
        TokTaggerAPIError
            If the API returns a non-2xx response (e.g. 500 when the database
            is not connected).
        """
        return self._request("GET", "/health").json()

    def list_projects(
        self,
        name: str | None = None,
        start: int = 0,
        count: int | None = None,
        sort_by: str = "_id",
        sort_direction: Literal["ascending", "descending"] = "descending",
    ) -> list[Project]:
        """List projects, most recent first by default.

        Parameters
        ----------
        name : str, optional
            If provided, only return projects whose name contains this value.
        start : int
            Number of matching projects to skip (pagination offset), by default: 0
        count : int | None, default: None
            Maximum number of projects to return; None returns all matching results.
        sort_by : str
            Field to sort the results by, by default: "_id"
        sort_direction : Literal["ascending", "descending"]
            Sort order, by default "descending"

        Returns
        -------
        list[Project]
            The matching projects, each bootstrapped with this client so their
            methods can be called for further lookups.

        Raises
        ------
        TokTaggerClientError
            If the server cannot be reached.
        TokTaggerAPIError
            If the API returns a non-2xx response.

        Examples
        --------
        Fetch the first five projects:

            projects = client.list_projects(count=5)

        Fetch the next 5 projects:

            projects = client.list_projects(start=5, count=5)

        Fetch first ten projects with name containing "MAST", sorted alphabetically

            projects = client.list_projects(
                name="MAST",
                sort_by="name",
                sort_direction="descending"
            )
        """
        params = {
            "start": start,
            "sort_by": sort_by,
            "sort_direction": sort_direction,
        }
        if count is not None:
            params["count"] = count
        if name is not None:
            params["name"] = name

        data = self._request("GET", "/projects", params=params).json()
        return [self._bootstrap_project(project) for project in data]

    def get_project(self, project_id: str) -> Project:
        """Get a single project by its ID.

        Parameters
        ----------
        project_id : str
            The ID of the project to fetch.

        Returns
        -------
        Project
            The requested project, bootstrapped with this client.

        Raises
        ------
        TokTaggerClientError
            If the server cannot be reached.
        NotFoundError
            If no project with this ID exists (404).
        TokTaggerAPIError
            If the API returns another non-2xx response.
        """
        data = self._request("GET", f"/projects/{project_id}").json()
        return self._bootstrap_project(data)

    def get_project_by_name(self, name: str) -> Project:
        """Get a single project by its name.

        Parameters
        ----------
        name : str
            The name of the project to fetch; must match exactly one project.

        Returns
        -------
        Project
            The project with this name, bootstrapped with this client.

        Raises
        ------
        NotFoundError
            If no project has this name.
        MultipleResultsFoundError
            If more than one project has this name; use
            `list_projects(name=...)` to see all matches.
        TokTaggerClientError
            If the server cannot be reached.
        TokTaggerAPIError
            If the API returns a non-2xx response.
        """
        projects = self.list_projects(name=name)
        exact_matches = [project for project in projects if project.name == name]
        if len(exact_matches) == 0:
            raise NotFoundError(None, f"No project found matching name '{name}'.")
        if len(exact_matches) > 1:
            raise MultipleResultsFoundError(
                f"{len(exact_matches)} projects matched name '{name}'; "
                f"use list_projects(name={name}) to see all projects matching this name, "
                "or use get_project() with a specific project ID."
            )
        return exact_matches[0]

    def create_project(self, project: ProjectIn) -> Project:
        """Create a project and return it bound to this client.

        Parameters
        ----------
        project : ProjectIn
            The project's name, task, data loader and annotation configuration.

        Returns
        -------
        Project
            The freshly fetched project, bound to this client.

        Raises
        ------
        TokTaggerClientError
            If the server cannot be reached.
        TokTaggerAPIError
            If the API returns a non-2xx response.

        Notes
        -----
        Creation is followed by get_project(). If that fetch fails, the
        project may already have been saved."""
        body = project.model_dump(mode="json", include=set(ProjectIn.model_fields))
        data = self._request("POST", "/projects", json=body).json()
        # Creation returns only an ID; fetch the server's stored configuration.
        return self.get_project(data["_id"])

    def update_project(self, project_id: str, updates: ProjectUpdate) -> Project:
        """Apply partial updates and return a freshly fetched, client-bound project.

        Parameters
        ----------
        project_id : str
            The ID of the project to update.
        updates : ProjectUpdate
            Project fields to change. Omitted fields and None values are
            left unchanged.

        Returns
        -------
        Project
            The freshly fetched project, bound to this client.

        Raises
        ------
        TokTaggerClientError
            If the server cannot be reached.
        TokTaggerAPIError
            If the API returns a non-2xx response (e.g. 404 if the project
            does not exist, or 403 for insufficient permissions).

        Notes
        -----
        The update is followed by get_project(). If that fetch fails, the
        update may already have been saved."""
        body = updates.model_dump(mode="json", exclude_unset=True)
        self._request("PUT", f"/projects/{project_id}", json=body)
        return self.get_project(project_id)

    def list_samples(
        self,
        project_id: str,
        shot_id: int | None = None,
        start: int = 0,
        count: int | None = None,
        sort_by: str = "_id",
        sort_direction: Literal["ascending", "descending"] = "descending",
    ) -> list[Sample]:
        """List the samples in a project, most recent first by default.

        Parameters
        ----------
        project_id : str
            The ID of the project whose samples to list.
        shot_id : int, optional
            If provided, only return samples with this shot ID.
        start : int, default: 0
            Number of matching samples to skip (pagination offset).
        count : int | None, default: None
            Maximum number of samples to return; None returns all matching results.
        sort_by : str, default: ``"_id"``
            Field to sort the results by.
        sort_direction : {"ascending", "descending"}, default: ``"descending"``
            Sort order.

        Returns
        -------
        list[Sample]
            The matching samples, each bootstrapped with this client.

        Raises
        ------
        TokTaggerClientError
            If the server cannot be reached.
        TokTaggerAPIError
            If the API returns a non-2xx response (e.g. 404 if the project does
            not exist).
        """
        params = {
            "start": start,
            "sort_by": sort_by,
            "sort_direction": sort_direction,
        }
        if count is not None:
            params["count"] = count
        if shot_id is not None:
            params["shot_id"] = shot_id
        data = self._request(
            "GET", f"/projects/{project_id}/samples", params=params
        ).json()
        return [self._bootstrap_sample(sample) for sample in data]

    def create_samples(self, project_id: str, samples: list[SampleIn]) -> list[Sample]:
        """Create samples and return them bound to this client in input order.

        Parameters
        ----------
        project_id : str
            The ID of the project to add samples to.
        samples : list[SampleIn]
            Samples to create, including their shot IDs, data sources and
            optional initial annotations.

        Returns
        -------
        list[Sample]
            Freshly fetched, client-bound samples in input order, or an empty
            list if no samples were supplied.

        Raises
        ------
        TokTaggerClientError
            If the server cannot be reached.
        NotFoundError
            If the follow-up fetch does not return all created samples.
        TokTaggerAPIError
            If the API returns a non-2xx response (e.g. 404 if the project
            does not exist, or 403 for insufficient permissions).

        Notes
        -----
        Creation is followed by a fetch of the new samples. If that fetch
        fails, the samples may already have been saved."""
        body = [
            sample.model_dump(mode="json", include=set(SampleIn.model_fields))
            for sample in samples
        ]
        sample_ids = self._request(
            "POST", f"/projects/{project_id}/samples", json=body
        ).json()
        if not sample_ids:
            return []
        data = self._request(
            "GET",
            f"/projects/{project_id}/samples",
            params={
                "ids": sample_ids,
                "count": len(sample_ids),
                "sort_by": "_id",
                "sort_direction": "ascending",
            },
        ).json()
        samples = [self._bootstrap_sample(sample) for sample in data]
        if len(samples) != len(sample_ids):
            raise NotFoundError(None, "Some samples were not created correctly!")
        return samples

    def update_sample(
        self, project_id: str, sample_id: str, updates: SampleUpdate
    ) -> Sample:
        """Apply partial updates and return a freshly fetched, client-bound sample.

        Parameters
        ----------
        project_id : str
            The ID of the project containing the sample.
        sample_id : str
            The ID of the sample to update.
        updates : SampleUpdate
            Sample fields to change. Omitted fields and None values are
            left unchanged.

        Returns
        -------
        Sample
            The freshly fetched sample, bound to this client.

        Raises
        ------
        TokTaggerClientError
            If the server cannot be reached.
        NotFoundError
            If no sample with this ID exists in the project.
        TokTaggerAPIError
            If the API returns another non-2xx response (e.g. 403 for
            insufficient permissions).

        Notes
        -----
        The update is followed by get_sample(). If that fetch fails, the
        update may already have been saved."""
        # The bulk endpoint does not check that the sample belongs to this project.
        self.get_sample(project_id, sample_id)
        body = SampleUpdateBatchItem(id=sample_id, updates=updates).model_dump(
            mode="json", by_alias=True, exclude_unset=True
        )
        self._request("PUT", f"/projects/{project_id}/samples", json=[body])
        return self.get_sample(project_id, sample_id)

    def get_sample(self, project_id: str, sample_id: str) -> Sample:
        """Get a single sample by project and sample ID.

        Parameters
        ----------
        project_id : str
            The ID of the project the sample belongs to.
        sample_id : str
            The ID of the sample to fetch.

        Returns
        -------
        Sample
            The requested sample, bootstrapped with this client.

        Raises
        ------
        TokTaggerClientError
            If the server cannot be reached.
        NotFoundError
            If no sample with this ID exists in the project (404).
        TokTaggerAPIError
            If the API returns another non-2xx response.
        """
        data = self._request(
            "GET", f"/projects/{project_id}/samples/{sample_id}"
        ).json()
        return self._bootstrap_sample(data)

    def get_sample_by_shot_id(self, project_id: str, shot_id: int) -> Sample:
        """Get the sample in a project with the given shot ID.

        Parameters
        ----------
        project_id : str
            The ID of the project to search.
        shot_id : int
            The shot ID to look up.

        Returns
        -------
        Sample
            The sample with this shot ID, bootstrapped with this client.

        Raises
        ------
        NotFoundError
            If no sample in the project has this shot ID.
        MultipleResultsFoundError
            If more than one sample in the project has this shot ID; use
            ``list_samples(project_id, shot_id=...)`` to see all matches.
        TokTaggerClientError
            If the server cannot be reached.
        TokTaggerAPIError
            If the API returns a non-2xx response.
        """
        samples = self.list_samples(project_id, shot_id=shot_id)
        if len(samples) == 0:
            raise NotFoundError(
                None,
                f"No sample found with shot ID {shot_id} in project {project_id}.",
            )
        if len(samples) > 1:
            raise MultipleResultsFoundError(
                f"{len(samples)} samples matched shot ID {shot_id} in project "
                f"{project_id}; use list_samples() to see all samples matching this shot ID, "
                f"or use get_sample() with a specific sample ID."
            )
        return samples[0]

    def get_samples_summary(self, project_id: str) -> SampleSummary:
        """Get the aggregated sample statistics for a project.

        Parameters
        ----------
        project_id : str
            The ID of the project to summarise.

        Returns
        -------
        SampleSummary
            Aggregate statistics (counts by annotation type, etc.) over all of
            the project's samples.

        Raises
        ------
        TokTaggerClientError
            If the server cannot be reached.
        TokTaggerAPIError
            If the API returns a non-2xx response.
        """
        data = self._request("GET", f"/projects/{project_id}/samples/summary").json()
        return SampleSummary.model_validate(data)

    def get_data(
        self,
        project_id: str,
        sample_id: str,
        params: DataParamTypes = DataParams(),
        view: ViewParamTypes = ViewParams(),
    ) -> DataResponseType:
        """Get data (e.g. a time trace, profile-2d or image) about a sample.

        Parameters
        ----------
        project_id : str
            The ID of the project the sample belongs to.
        sample_id : str
            The ID of the sample to fetch data for.
        params : DataParams or ImageParams, default: DataParams()
            Data loader parameters (e.g. ``ImageParams(frame=...)`` to fetch a
            single frame from video data).
        view : ViewParams or Profile2DViewParams, default: ViewParams()
            View parameters controlling how the raw data is processed.

        Returns
        -------
        DataResponseType
            The sample data, parsed into its concrete type (e.g.
            ``MultiVariateTimeSeriesData``, ``ImageData``).

        Raises
        ------
        TokTaggerClientError
            If the server cannot be reached.
        NotFoundError
            If the project or sample does not exist, or the underlying data
            cannot be found (404).
        TokTaggerAPIError
            If the API returns another non-2xx response (e.g. 400 for an
            invalid view).

        Notes
        -----
        Use `to_processed()` on the `Data` object returned by this method to
        get the data into a format ready for analysis, eg a pandas Dataframe
        for time-series, an xarray Dataset for profile-2d, or a numpy Array for images.
        """
        body = {
            "params": params.model_dump(mode="json"),
            "view": view.model_dump(mode="json"),
        }
        data = self._request(
            "POST", f"/projects/{project_id}/samples/{sample_id}/data", json=body
        ).json()
        return DataResponseTypeAdapter.validate_python(data)

    def create_annotations(
        self, project_id: str, sample_id: str, annotations: list[AnnotationTypes]
    ) -> list[AnnotationOutTypes]:
        """Append new annotations to a single sample without replacing existing ones.

        Parameters
        ----------
        project_id : str
            The ID of the project containing the sample.
        sample_id : str
            The ID of the sample to add annotations to.
        annotations : list[AnnotationTypes]
            New annotations, such as TimeRegion or VideoBoundingBox.
            Shot, project and sample IDs are derived from the target sample;
            supplied annotation IDs are ignored.

        Returns
        -------
        list[AnnotationOutTypes]
            Freshly fetched, client-bound annotations in input order, or an
            empty list if no annotations were supplied.

        Raises
        ------
        TokTaggerClientError
            If the server cannot be reached.
        TokTaggerAPIError
            If the API returns a non-2xx response (e.g. 404 if the project or
            sample does not exist, or 403 if the caller cannot annotate it).

        Notes
        -----
        Requires project annotator/admin or global-admin access. Human
        annotations are attributed to the authenticated caller; registered
        machine authors are preserved. Any validated addition marks the sample
        validated; unvalidated additions do not clear its validation flag.
        Other samples are untouched, including those sharing the same shot ID.

        Creation and the follow-up bulk fetch are not transactional; check for
        saved annotations before retrying a failed request to avoid duplicates.
        """
        body = [
            annotation.model_dump(mode="json", by_alias=True, exclude={"id"})
            for annotation in annotations
        ]
        path = f"/projects/{project_id}/samples/{sample_id}/annotations"
        annotation_ids = self._request("POST", path, json=body).json()
        if not annotation_ids:
            return []
        data = self._request(
            "GET",
            path,
            params={
                "ids": annotation_ids,
                "count": len(annotation_ids),
                "sort_by": "_id",
                "sort_direction": "ascending",
            },
        ).json()
        annotations = [self._bootstrap_annotation(annotation) for annotation in data]
        if len(annotations) != len(annotation_ids):
            raise NotFoundError(None, "Some annotations were not created correctly!")
        return annotations

    def get_annotation(
        self, project_id: str, sample_id: str, annotation_id: str
    ) -> AnnotationOutTypes:
        """Get one annotation by its project, sample and annotation IDs.

        Parameters
        ----------
        project_id : str
            The ID of the project containing the annotation.
        sample_id : str
            The ID of the sample containing the annotation.
        annotation_id : str
            The ID of the annotation to retrieve.

        Returns
        -------
        AnnotationOutTypes
            The concrete annotation, with resolved author information and
            this client attached for chained updates.

        Raises
        ------
        TokTaggerClientError
            If the server cannot be reached.
        TokTaggerAPIError
            If the API rejects the request, including 404 for missing,
            or out-of-scope annotations, or 403 for insufficient access.

        Notes
        -----
        Direct ID lookups ignore the annotation list preference.
        Project access is still required.
        """
        data = self._request(
            "GET",
            f"/projects/{project_id}/samples/{sample_id}/annotations/{annotation_id}",
        ).json()
        return self._bootstrap_annotation(data)

    def update_annotation(
        self,
        project_id: str,
        sample_id: str,
        annotation_id: str,
        annotation: AnnotationTypes,
    ) -> AnnotationOutTypes:
        """Update one annotation by ID and return it bound to this client.

        Parameters
        ----------
        project_id : str
            The ID of the project containing the annotation.
        sample_id : str
            The ID of the sample containing the annotation.
        annotation_id : str
            The ID of the annotation to update.
        annotation : AnnotationTypes
            The label and geometry, plus optional fields to update. The type
            must match the stored annotation. Omitted optional fields and
            None values are left unchanged.

        Returns
        -------
        AnnotationOutTypes
            The updated annotation, parsed into its concrete type and bound
            to this client.

        Raises
        ------
        TokTaggerClientError
            If the server cannot be reached.
        TokTaggerAPIError
            If the API returns a non-2xx response (e.g. 404 for an annotation
            outside this project/sample, 403 for insufficient permissions, or
            422 for an annotation type change).

        Notes
        -----
        IDs, authorship, shot ID and creation timestamp are preserved.
        Other annotations are untouched. Setting validated=True marks the
        sample validated; other updates leave its validation flag unchanged.

        The update is followed by get_annotation(). If that fetch fails,
        the update may already have been saved.
        """
        body = annotation.model_dump(mode="json", by_alias=True, exclude_unset=True)
        self._request(
            "PUT",
            f"/projects/{project_id}/samples/{sample_id}/annotations/{annotation_id}",
            json=body,
        )
        return self.get_annotation(project_id, sample_id, annotation_id)

    def list_annotations(
        self,
        project_id: str,
        sample_id: str | None = None,
        validated: bool | None = None,
        start: int = 0,
        count: int | None = None,
        sort_by: str = "_id",
        sort_direction: Literal["ascending", "descending"] = "descending",
    ) -> list[AnnotationOutTypes]:
        """List annotations for a project or a single sample in it.

        Parameters
        ----------
        project_id : str
            The ID of the project to list annotations for.
        sample_id : str, optional
            If provided, only return annotations for this sample.
        validated : bool, optional
            If provided, only return annotations with this validation status.
        start : int, default: 0
            Number of matching annotations to skip (pagination offset).
        count : int | None, default: None
            Maximum number of annotations to return; None returns all matching results.
        sort_by : str, default: ``"_id"``
            Field to sort the results by (``"_id"`` is equivalent to timestamp).
        sort_direction : {"ascending", "descending"}, default: ``"descending"``
            Sort order.

        Returns
        -------
        list[AnnotationOutTypes]
            The matching annotations, parsed into their concrete types
            (e.g. ``TimeRegion``, ``VideoBoundingBox``).

        Raises
        ------
        TokTaggerClientError
            If the server cannot be reached.
        TokTaggerAPIError
            If the API returns a non-2xx response (e.g. 404 if the project or
            sample does not exist).
        """
        params = {
            "start": start,
            "sort_by": sort_by,
            "sort_direction": sort_direction,
        }
        if count is not None:
            params["count"] = count
        if validated is not None:
            params["validated"] = validated

        if sample_id is not None:
            path = f"/projects/{project_id}/samples/{sample_id}/annotations"
        else:
            path = f"/projects/{project_id}/annotations"
        data = self._request("GET", path, params=params).json()
        # Parse each annotation once so callers get concrete typed objects
        return [self._bootstrap_annotation(annotation) for annotation in data]

    def _request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        json: dict | list | None = None,
    ) -> httpx.Response:
        try:
            response = self._http.request(method, path, params=params, json=json)
        except httpx.HTTPError as e:
            raise TokTaggerClientError(
                f"Failed to reach TokTagger server at {self._base_url}: {e}"
            ) from e

        if response.status_code >= 400:
            detail = self._extract_detail(response)
            if response.status_code == 401:
                raise AuthenticationError(
                    response.status_code,
                    "Client could not authenticate with the TokTagger server - have you set a valid API token?",
                )
            elif response.status_code == 403:
                raise TokTaggerPermissionError(response.status_code, detail)
            elif response.status_code == 404:
                raise NotFoundError(response.status_code, detail)
            raise TokTaggerAPIError(response.status_code, detail)
        return response

    @staticmethod
    def _extract_detail(response: httpx.Response) -> str:
        try:
            body = response.json()
        except ValueError:
            return response.text
        detail = body.get("detail") if isinstance(body, dict) else body
        return detail if isinstance(detail, str) else str(detail)

    def _bootstrap_annotation(self, data: dict[str, Any]) -> AnnotationOutTypes:
        annotation = AnnotationOutTypeAdapter.validate_python(data)
        annotation._client = self
        return annotation

    def _bootstrap_project(self, data: dict[str, Any]) -> Project:
        # Attach this client so the returned model can be used for chained calls
        project = Project.model_validate(data)
        project._client = self
        return project

    def _bootstrap_sample(self, data: dict[str, Any]) -> Sample:
        sample = Sample.model_validate(data)
        sample._client = self
        return sample
