"""Pluggable CI/CD release provider adapters for `ngpowers release`."""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from ngpowers.ops.release_providers.base import (
    VALID_BATCH_MODES,
    CredentialCheckResult,
    ReleaseProvider,
    ReleaseProviderError,
    ReleaseRunRef,
    ReleaseRunStatus,
    VerdictFetchResult,
    resolve_service_ci_config,
    validate_ci_config,
)

PROVIDER_ALIASES: Dict[str, str] = {
    "github": "github_actions",
    "github_actions": "github_actions",
    "gitea": "gitea_actions",
    "forgejo": "gitea_actions",
    "gitverse": "gitea_actions",
    "gitea_actions": "gitea_actions",
    "gitlab": "gitlab_ci",
    "gitlab_ci": "gitlab_ci",
    "jenkins": "jenkins",
    "bitbucket": "bitbucket_pipelines",
    "bitbucket_pipelines": "bitbucket_pipelines",
    "custom": "custom_cli",
    "custom_cli": "custom_cli",
}


def normalize_provider_name(name: str) -> str:
    return PROVIDER_ALIASES.get(str(name or "").strip().lower(), str(name or "").strip().lower())


def create_provider(
    provider_name: str,
    ci_cfg: Dict[str, Any],
    project_root: str,
    http_fn: Optional[Callable[..., Any]] = None,
) -> ReleaseProvider:
    """Instantiate a configured ReleaseProvider adapter (zero external dependencies)."""
    canonical = normalize_provider_name(provider_name)
    if canonical == "custom_cli":
        from ngpowers.ops.release_providers.custom_cli import CustomCliProvider

        return CustomCliProvider(ci_cfg, project_root)
    if canonical == "github_actions":
        from ngpowers.ops.release_providers.actions_base import GitHubActionsProvider

        return GitHubActionsProvider(ci_cfg, project_root, http_fn=http_fn)
    if canonical == "gitea_actions":
        from ngpowers.ops.release_providers.actions_base import GiteaActionsProvider

        return GiteaActionsProvider(ci_cfg, project_root, http_fn=http_fn)
    if canonical == "gitlab_ci":
        from ngpowers.ops.release_providers.gitlab_ci import GitLabCIProvider

        return GitLabCIProvider(ci_cfg, project_root, http_fn=http_fn)
    if canonical == "jenkins":
        from ngpowers.ops.release_providers.jenkins import JenkinsProvider

        return JenkinsProvider(ci_cfg, project_root, http_fn=http_fn)
    if canonical == "bitbucket_pipelines":
        from ngpowers.ops.release_providers.bitbucket import BitbucketPipelinesProvider

        return BitbucketPipelinesProvider(ci_cfg, project_root, http_fn=http_fn)
    raise ReleaseProviderError(
        f"Unsupported CI release provider '{provider_name}'. "
        "Supported: github_actions, gitea_actions (gitea/forgejo/gitverse), gitlab_ci, jenkins, bitbucket_pipelines, custom_cli.",
        error_code="release_config_invalid",
    )


__all__ = [
    "CredentialCheckResult",
    "PROVIDER_ALIASES",
    "ReleaseProvider",
    "ReleaseProviderError",
    "ReleaseRunRef",
    "ReleaseRunStatus",
    "VALID_BATCH_MODES",
    "VerdictFetchResult",
    "create_provider",
    "normalize_provider_name",
    "resolve_service_ci_config",
    "validate_ci_config",
]
