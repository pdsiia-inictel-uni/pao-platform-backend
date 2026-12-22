"""API of the session and of the own account."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response

from geoportal.container import Services, services
from geoportal.identity.interfaces.rest.resources import (
    PasswordChangeResource,
    ProfileResource,
    SignInResource,
)
from geoportal.identity.interfaces.rest.session import (
    clear_session_cookie,
    session_token,
    set_session_cookie,
    signed_in,
)
from geoportal.identity.interfaces.rest.transform import user_resource
from geoportal.shared.domain.viewer import Viewer
from geoportal.shared.infrastructure.viewer_context import current_viewer
from geoportal.shared.interfaces.rest.localization import localized_json
from geoportal.shared.interfaces.rest.responses import client_ip

router = APIRouter(prefix="/api/v1/auth", tags=["Session"])


@router.post("/session", summary="Signs in with email and password",
             description="Sets the HttpOnly session cookie. Several failures for the same "
                         "email from the same address close it for some minutes.")
def sign_in(resource: SignInResource, request: Request, s: Services = Depends(services)):
    client = client_ip(request.headers, request.client.host if request.client else None)
    result = s.authentication.sign_in(resource.email, resource.password, client)
    response = localized_json(user_resource(result.user))
    set_session_cookie(response, result.token, s.authentication.session_seconds,
                       s.settings.app_session_cookie_secure)
    return response


@router.delete("/session", status_code=204, summary="Signs out")
def sign_out(request: Request, s: Services = Depends(services)):
    s.authentication.sign_out(session_token(request))
    response = Response(status_code=204)
    clear_session_cookie(response, s.settings.app_session_cookie_secure)
    return response


@router.get("/me", summary="The signed-in user, or 204 for a visitor",
            description="204 (and not 401) for a visitor: not being signed in is the normal "
                        "state of the public, not an error.")
def me(s: Services = Depends(services)):
    viewer = current_viewer()
    if viewer is None:
        return Response(status_code=204)
    return localized_json(user_resource(s.authentication.me(viewer.user_id)))


@router.put("/me", summary="Edits the own names and email")
def update_me(resource: ProfileResource, viewer: Viewer = Depends(signed_in),
              s: Services = Depends(services)):
    user = s.authentication.update_profile(viewer.user_id, resource.firstNames,
                                           resource.lastNames, resource.email)
    return localized_json(user_resource(user))


@router.put("/me/password", summary="Changes the own password",
            description="Closes every session of the user and opens a new one here.")
def change_password(resource: PasswordChangeResource, viewer: Viewer = Depends(signed_in),
                    s: Services = Depends(services)):
    result = s.authentication.change_password(viewer.user_id, resource.currentPassword,
                                              resource.newPassword)
    response = localized_json(user_resource(result.user))
    set_session_cookie(response, result.token, s.authentication.session_seconds,
                       s.settings.app_session_cookie_secure)
    return response
