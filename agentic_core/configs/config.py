from dotenv import load_dotenv
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# Settings only reads .env into its own fields; LangSmith tracing reads os.environ.
load_dotenv()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    customerdb_manager_url: str
    operationsdb_manager_url: str

    customer_api_base_url: str
    operations_api_base_url: str

    redis_url: str

    jwt_secret_key: str
    jwt_algorithm: str = "HS256"

    sql_mcp_url: str = "http://127.0.0.1:8010/mcp"
    rag_mcp_url: str = "http://127.0.0.1:8011/mcp"
    api_mcp_url: str = "http://127.0.0.1:8012/mcp"

    # A model_name from litellm/config.yaml.
    agent_model: str = "gemini-2.5-flash-lite"
    litellm_base_url: str = "http://localhost:4000"
    litellm_master_key: SecretStr
    # Grades answers in offline scoring; kept apart so changing AGENT_MODEL does not change the grader.
    judge_model: str = "gemini-3.5-flash-lite"
    # Off by default so the scored baseline does not change.
    rag_graded_retrieval: bool = False


# Required fields come from the environment, which Pylance cannot see.
settings = Settings()  # pyright: ignore[reportCallIssue]
