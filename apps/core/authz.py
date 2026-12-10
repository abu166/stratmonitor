from functools import wraps

from django.contrib.auth.mixins import AccessMixin
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied


def has_role(user, *roles):
    return user.is_authenticated and user.is_active and user.role in roles


def authorize(user, permission, obj=None, *, message=None):
    if not permission(user, obj):
        raise PermissionDenied(message) if message else PermissionDenied()


def role_required(*roles):
    def decorator(view):
        @wraps(view)
        def guarded(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if not has_role(request.user, *roles):
                raise PermissionDenied
            return view(request, *args, **kwargs)
        return guarded
    return decorator


class RoleRequiredMixin(AccessMixin):
    roles = ()

    def dispatch(self, request, *args, **kwargs):
        if not has_role(request.user, *self.roles):
            return self.handle_no_permission()
        return super().dispatch(request, *args, **kwargs)
