from dataclasses import dataclass, field
from threading import Lock


@dataclass
class AuthState:
    access_token: str | None = None
    refresh_token: str | None = None
    role: str | None = None
    user: dict | None = None
    expires_at_epoch: float | None = None
    _lock: Lock = field(default_factory=Lock, repr=False)

    def set(self, *, access_token, refresh_token, role, user, expires_at_epoch):
        with self._lock:
            self.access_token = access_token
            self.refresh_token = refresh_token
            self.role = role
            self.user = user
            self.expires_at_epoch = expires_at_epoch

    def clear(self):
        with self._lock:
            self.access_token = None
            self.refresh_token = None
            self.role = None
            self.user = None
            self.expires_at_epoch = None


auth_state = AuthState()
