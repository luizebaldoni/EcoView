from django.shortcuts import redirect


class RequirePasswordChangeMiddleware:
    allowed_url_names = {'password_change', 'logout'}

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if not request.user.is_authenticated:
            return None

        profile = getattr(request.user, 'perfil', None)
        if (
            profile
            and profile.must_change_password
            and request.resolver_match.url_name not in self.allowed_url_names
        ):
            return redirect('password_change')
        return None
