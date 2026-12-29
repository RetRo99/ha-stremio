"""Constants for the Stremio integration."""

DOMAIN = "stremio"

CONF_AUTH_KEY = "auth_key"
CONF_EMAIL = "email"
CONF_PASSWORD = "password"
CONF_TV_REMOTE_ENTITY = "tv_remote_entity"
CONF_AUTO_SELECT_MS = "auto_select_ms"

DEFAULT_TV_REMOTE_ENTITY = "remote.tv"
DEFAULT_AUTO_SELECT_MS = 0

STREMIO_LOGIN_API = "https://api.strem.io/api/login"
STREMIO_DATASTORE_API = "https://api.strem.io/api/datastoreGet"
CINEMETA_BASE = "https://v3-cinemeta.strem.io"

POLL_INTERVAL_SECONDS = 120
TV_DEDUPE_SECONDS = 5.0
TV_PRE_LAUNCH_SETTLE_SECONDS = 0.8
TV_WAKE_TIMEOUT_SECONDS = 8.0
TV_WAKE_SETTLE_SECONDS = 6.0  # the TV says "on" before its home screen can open links
