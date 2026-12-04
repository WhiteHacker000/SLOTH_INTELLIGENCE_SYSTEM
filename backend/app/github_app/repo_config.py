import base64
import logging
from fnmatch import fnmatch

import yaml
from pydantic import BaseModel, Field, ValidationError

from app.ingestion.github_client import GitHubReader, RepositoryNotFound

logger = logging.getLogger(__name__)

CONFIG_PATH = ".github/sils.yml"


class RepoConfig(BaseModel):
    """What maintainers can set in .github/sils.yml."""

    # Comment on pull requests with related decisions.
    comments: bool = True
    # Changed files matching these patterns are left out when matching.
    ignore_paths: list[str] = Field(default=[], max_length=50)
    # Cite only decisions a maintainer confirmed, not unreviewed ones.
    only_confirmed: bool = False

    def keeps(self, path: str) -> bool:
        return not any(fnmatch(path, pattern) for pattern in self.ignore_paths)


def load_config(github: GitHubReader, full_name: str) -> RepoConfig:
    """Reads the repository's sils.yml. A missing or broken file means defaults."""
    try:
        file = github.get_json(f"/repos/{full_name}/contents/{CONFIG_PATH}")
        text = base64.b64decode(file["content"]).decode()
        return RepoConfig.model_validate(yaml.safe_load(text) or {})
    except RepositoryNotFound:
        return RepoConfig()
    except (KeyError, ValueError, yaml.YAMLError, ValidationError):
        logger.warning("Ignoring an invalid %s in %s", CONFIG_PATH, full_name)
        return RepoConfig()
