"""Settings read from environment variables on every access (easy to override in tests)."""
import os


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def _list(name: str, default: str = "") -> list[str]:
    return [x.strip() for x in os.getenv(name, default).split(",") if x.strip()]


class Settings:
    @property
    def llm_provider(self) -> str:
        return os.getenv("LLM_PROVIDER", "mock").lower()

    @property
    def llm_model(self) -> str:
        return os.getenv("LLM_MODEL", "deepseek-v4-1-flash")

    @property
    def ollama_base_url(self) -> str:
        return os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")

    @property
    def openai_base_url(self) -> str:
        # أي واجهة متوافقة مع OpenAI؛ الافتراضي Venice
        return os.getenv("OPENAI_BASE_URL", "https://api.venice.ai/api/v1").rstrip("/")

    @property
    def venice_api_key(self) -> str:
        # يُقرأ من الخادم فقط، ولا يُرسل إلى الواجهة أبدا
        return os.getenv("VENICE_API_KEY", "")

    @property
    def workspace_dir(self) -> str:
        return os.path.realpath(os.getenv("WORKSPACE_DIR", "./workspace"))

    @property
    def allowed_paths(self) -> list[str]:
        extra = [os.path.realpath(p) for p in _list("ALLOWED_PATHS")]
        return [self.workspace_dir] + extra

    @property
    def allowed_commands(self) -> list[str]:
        return _list("ALLOWED_COMMANDS", "ls,cat,echo,pwd,wc,head,tail,date")

    @property
    def command_timeout(self) -> int:
        return int(os.getenv("COMMAND_TIMEOUT_SECONDS", "20"))

    @property
    def database_path(self) -> str:
        return os.getenv("DATABASE_PATH", "./data/khutta.db")

    @property
    def auto_explore(self) -> bool:
        return _bool("AUTO_EXPLORE", True)

    @property
    def run_sync(self) -> bool:
        return _bool("RUN_SYNC", False)

    @property
    def cors_origins(self) -> list[str]:
        return _list("CORS_ORIGINS", "http://localhost:5173,http://localhost:8080")


settings = Settings()
