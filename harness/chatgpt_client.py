"""The client of a cloud model that is used by the user's ChatGPT plan: the same one, with a token
of the sign-in (chatgpt_account.py) in the place of the key. Nothing is paid by the reply, so the
record of money counts tokens, and only OpenAI says when the plan has no more to give."""

from . import chatgpt_account, cloud, cloud_failures
from .cloud_client import CloudModel
from .model import ModelFatal, ModelReply, ModelUnavailable, NeedsOwner


WORDS = {
    cloud_failures.ACCESS: "OpenAI does not allow your ChatGPT plan to be used here. It can be the"
    " kind of plan, a rule of your workspace or your country.",
    cloud_failures.PLAN: "Your ChatGPT plan allows no more use now. The limit can be that of the"
    " plan or one that is set for this program. ChatGPT's usage page shows both.",
}


def kind(connection: cloud.Connection) -> type[CloudModel]:
    """The client for this connection, if it is not through Claude Code (claude_code.kind)."""
    return PlanModel if connection.asks["provider"] == cloud.PLAN else CloudModel


class PlanModel(CloudModel):
    """`key`: gives what stands in the connection in the place of a key, the account's name. The
    record of money knows the account by it, however often the token changes."""

    def __init__(self, settings, connection, money, *, key, tls=None, **more):
        self.accounts = chatgpt_account.Accounts(cloud.home(), tls=tls)
        self._token, self._doubted = "", False
        super().__init__(settings, connection, money, key=key, tls=tls, **more)

    def _headers(self):
        if self.connection.asks["url"] != chatgpt_account.SITE.api:
            raise cloud_failures.owner(cloud_failures.GONE)
        self._token = self.accounts.token(self._key())
        return self.form.headers | {"Authorization": f"Bearer {self._token}"}

    def create(self, **given) -> ModelReply:
        try:
            reply = super().create(**given)
        except NeedsOwner as why:
            raise self._told(why) from None
        self._doubted = False
        return reply

    def _told(self, why: NeedsOwner) -> Exception:
        """A refused token is renewed once. Refused again, the user has to sign in."""
        if why.why == cloud_failures.KEY:
            if self._doubted:
                return cloud_failures.owner(cloud_failures.SIGN_IN)
            self._doubted = True
            self.accounts.doubt(self._key(), self._token)
            return ModelUnavailable("The sign-in with ChatGPT was not taken")
        return NeedsOwner(why.why, WORDS[why.why]) if why.why in WORDS else why

    def _model_records(self) -> list[dict]:
        """Those that OpenAI shows this account, in its own order."""
        try:
            return super()._model_records()
        except NeedsOwner as why:
            if why.why == cloud_failures.KEY:
                raise cloud_failures.owner(cloud_failures.SIGN_IN) from None
            raise self._told(why) from None

    def _rows(self, told: dict) -> list[dict]:
        shown = [row for row in told["models"] if row.get("visibility") == "list"]
        if any(not isinstance(row["slug"], str) for row in shown):
            raise ModelFatal("The list of models could not be read")
        return [row | {"id": row["slug"], "name": row.get("display_name")} for row in shown]
