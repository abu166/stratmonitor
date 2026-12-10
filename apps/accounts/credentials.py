from django.contrib.auth.tokens import PasswordResetTokenGenerator


SESSION_CREDENTIAL_VERSION = "_auth_credential_version"


def bind_credential_version(sender, request, user, **kwargs):
    request.session[SESSION_CREDENTIAL_VERSION] = user.credential_version


class CredentialTokenGenerator(PasswordResetTokenGenerator):
    def _make_hash_value(self, user, timestamp):
        return f"{super()._make_hash_value(user, timestamp)}:{user.credential_version}"


credential_token_generator = CredentialTokenGenerator()
