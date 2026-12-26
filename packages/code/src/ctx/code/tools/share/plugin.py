"""``share`` — the plugin row that mounts the session-sharing pipeline on ctx.

The pipeline works as a plain import (``ctx.code.tools.share.collect`` and
friends), so headless runs and tests never depend on this row. Composing the
row is what makes it addressable as ``ctx.share`` and what lets a profile
configure the defaults.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable
from contextlib import suppress
from typing import Any

from pydantic import BaseModel

from ctx.plugins.plugin import plugin

from .pipeline import (
    CollectOptions,
    ProgressUpdate,
    collect,
    grep_sessions,
    init_workspace,
    list_sessions,
    reject_session,
    review_pending,
)
from .upload import (
    UploadUnavailableError,
    download_remote_manifest,
    plan_upload,
    stage_upload,
    summarize,
    upload_staged,
)
from .workspace import load_remote_manifest, read_config, workspace_path


class Config(BaseModel):
    """Defaults for the pipeline; every one is overridable per call."""

    workspace: str = ".ctx/share"
    env_file: str = "~/.zshrc"
    no_images: bool = False
    parallel: int = 1


class ShareService:
    """``ctx.share`` — the pipeline, with the row's defaults applied."""

    def __init__(self, config: Config) -> None:
        self.config = config

    def init(self, *, cwd: str, repo: str, no_images: bool | None = None) -> Any:
        return init_workspace(
            self.config.workspace,
            cwd=cwd,
            repo=repo,
            no_images=self.config.no_images if no_images is None else no_images,
        )

    async def collect(
        self,
        *,
        secrets: builtins.list[str] | None = None,
        deny: builtins.list[str] | None = None,
        context_files: builtins.list[str] | None = None,
        force: bool = False,
        session: str = "",
        provider: str = "",
        model: str = "",
        thinking: str = "",
        parallel: int | None = None,
        provider_obj: Any = None,
        on_progress: Callable[[ProgressUpdate], None] | None = None,
    ) -> Any:
        options = CollectOptions(
            workspace=self.config.workspace,
            env_file=self.config.env_file,
            secrets=list(secrets or []),
            deny=list(deny or []),
            context_files=list(context_files or []),
            force=force,
            session=session,
            provider=provider,
            model=model,
            thinking=thinking,
            parallel=self.config.parallel if parallel is None else parallel,
            no_images=self.config.no_images,
            provider_obj=provider_obj,
            on_progress=on_progress,
        )
        return await collect(options)

    async def review(
        self,
        *,
        deny: builtins.list[str] | None = None,
        context_files: builtins.list[str] | None = None,
        provider: str = "",
        model: str = "",
        thinking: str = "",
        parallel: int | None = None,
        provider_obj: Any = None,
        on_progress: Callable[[ProgressUpdate], None] | None = None,
    ) -> int:
        options = CollectOptions(
            workspace=self.config.workspace,
            env_file=self.config.env_file,
            deny=list(deny or []),
            context_files=list(context_files or []),
            provider=provider,
            model=model,
            thinking=thinking,
            parallel=self.config.parallel if parallel is None else parallel,
            no_images=self.config.no_images,
            provider_obj=provider_obj,
            on_progress=on_progress,
        )
        return await review_pending(options)

    def list(self, *, uploadable_only: bool = False) -> builtins.list[dict[str, Any]]:
        return list_sessions(self.config.workspace, uploadable_only=uploadable_only)

    def grep(
        self, pattern: str, *, ignore_case: bool = True
    ) -> builtins.list[tuple[str, int, str]]:
        return grep_sessions(self.config.workspace, pattern, ignore_case=ignore_case)

    def reject(self, target: str) -> str:
        return reject_session(self.config.workspace, target)

    def plan(self) -> Any:
        config = read_config(self.config.workspace)
        remote = load_remote_manifest(
            workspace_path(self.config.workspace, "remote-manifest.jsonl")
        )
        return plan_upload(self.config.workspace, remote), config

    def upload(
        self, *, dry_run: bool = False, on_progress: Callable[[ProgressUpdate], None] | None = None
    ) -> str:
        from .hub import resolve_token

        config = read_config(self.config.workspace)

        def emit(detail: str, current: int = 0, total: int = 0) -> None:
            if on_progress is None:
                return
            with suppress(Exception):
                on_progress(
                    ProgressUpdate(action="upload", current=current, total=total, detail=detail)
                )

        if dry_run:
            remote = download_remote_manifest(config.repo, self.config.workspace)
            return summarize(plan_upload(self.config.workspace, remote))
        emit(f"fetching {config.repo}…")
        remote = download_remote_manifest(config.repo, self.config.workspace)
        plan = plan_upload(self.config.workspace, remote)
        if not plan.approved:
            return summarize(plan) + "\nnothing to upload."
        if resolve_token() is None:
            raise UploadUnavailableError(
                "no Hugging Face token found; set HF_TOKEN or run `hf auth login` to upload"
            )
        emit(f"packing {len(plan.approved)} session(s)…")
        staging = stage_upload(
            self.config.workspace,
            plan,
            remote,
            repo=config.repo,
            cwd=config.cwd,
            on_progress=on_progress,
        )
        emit(f"uploading {config.repo}…", current=len(plan.approved), total=len(plan.approved))
        upload_staged(config.repo, staging, on_progress=on_progress)
        return summarize(plan) + f"\nuploaded {len(plan.approved)} session(s) to {config.repo}."


@plugin(name="share", config=Config)
def apply(ctx: Any, config: Config) -> None:
    ctx.provide("share", ShareService(config))


PLUGIN = apply

#: vx contributes this row to the ``base`` bundle so ``/share`` exists by default.
CONTRIBUTED_ROWS: tuple[tuple[str, str], ...] = (("share", "ctx.code.tools.share.plugin:PLUGIN"),)


def contribute_rows() -> None:
    """Add the share row to the ``base`` bundle, once, before the profile is composed."""
    from ctx.plugins.builtins import BUNDLES
    from ctx.plugins.loader import Row

    rows = BUNDLES.setdefault("base", [])
    present = {getattr(row, "id", None) for row in rows}
    for row_id, name in CONTRIBUTED_ROWS:
        if row_id not in present:
            rows.append(Row(id=row_id, name=name))
            present.add(row_id)


contribute_row = contribute_rows


__all__ = [
    "CONTRIBUTED_ROWS",
    "PLUGIN",
    "Config",
    "ShareService",
    "UploadUnavailableError",
    "contribute_row",
    "contribute_rows",
]
