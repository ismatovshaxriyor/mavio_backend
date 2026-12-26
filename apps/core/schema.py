from drf_spectacular.authentication import SessionScheme


class MavioSessionScheme(SessionScheme):
    target_class = "apps.core.authentication.SessionAuthentication"
