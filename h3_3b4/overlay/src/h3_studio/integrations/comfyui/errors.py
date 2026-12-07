# backend/src/h3_studio/integrations/comfyui/errors.py
from __future__ import annotations


class ComfyUIError(RuntimeError):
    """Base error for all ComfyUI adapter failures."""


class ComfyUIUnavailable(ComfyUIError):
    pass


class ComfyUITimeout(ComfyUIError):
    pass


class ComfyUIProtocolError(ComfyUIError):
    pass


class ComfyUISubmissionRejected(ComfyUIError):
    def __init__(
        self,
        status_code: int,
        node_error_ids: tuple[str, ...] = (),
        error_detail: str | None = None,
    ) -> None:
        detail = f"ComfyUI rejected the workflow (HTTP {status_code})"
        if node_error_ids:
            detail += f"; invalid nodes: {', '.join(node_error_ids)}"
        if error_detail:
            detail += f"; {error_detail}"

        super().__init__(detail)

        self.status_code = status_code
        self.node_error_ids = node_error_ids
        self.error_detail = error_detail


class ComfyUICancellationConflict(ComfyUIError):
    pass
