"""API of the administration of publishers. Only for the administrator."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path

from geoportal.container import Services, services
from geoportal.identity.interfaces.rest.resources import DeletionResource, ProfileResource
from geoportal.identity.interfaces.rest.session import administrator
from geoportal.identity.interfaces.rest.transform import user_resource, user_summary_resource
from geoportal.shared.interfaces.rest.localization import localized_json

router = APIRouter(prefix="/api/v1/users", tags=["Users"], dependencies=[Depends(administrator)])

UserId = Annotated[str, Path(min_length=36, max_length=36)]


@router.get("", summary="The administrator and the publishers, with their projects")
def get_all(s: Services = Depends(services)):
    return localized_json([user_summary_resource(u) for u in s.user_administration.all()])


@router.post("", status_code=201, summary="Creates a publisher with a temporary password",
             description="The temporary password is returned ONLY in this answer: the "
                         "administrator gives it to the person, who must change it when they "
                         "sign in.")
def create(resource: ProfileResource, s: Services = Depends(services)):
    result = s.user_administration.create_publisher(resource.firstNames, resource.lastNames,
                                                    resource.email)
    return localized_json({"user": user_resource(result.user),
                           "temporaryPassword": result.temporary_password}, status_code=201)


@router.post("/{user_id}/password-reset", summary="Gives a publisher a new temporary password",
             description="Closes all their sessions. Returned only in this answer.")
def reset_password(user_id: UserId, s: Services = Depends(services)):
    result = s.user_administration.reset_password(user_id)
    return localized_json({"user": user_resource(result.user),
                           "temporaryPassword": result.temporary_password})


@router.delete("/{user_id}", summary="Deletes a publisher and ALL their projects",
               description="Irreversible: each project is deleted completely (layers in "
                           "GeoServer, PDF files, flights, chat). The body must repeat the "
                           "publisher's email.")
def delete(user_id: UserId, resource: DeletionResource, s: Services = Depends(services)):
    return localized_json(s.user_administration.delete_publisher(user_id, resource.confirmEmail))
