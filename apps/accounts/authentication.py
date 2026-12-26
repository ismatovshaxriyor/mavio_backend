from apps.accounts import sessions
from apps.core import authentication


class SessionAuthentication(authentication.SessionAuthentication):
    def authenticate(self, request):
        result = super().authenticate(request)
        if result is None or not sessions.touch(result[0], request.session.session_key):
            return None
        return result
