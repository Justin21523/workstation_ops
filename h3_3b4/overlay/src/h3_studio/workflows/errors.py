# backend/src/h3_studio/workflows/errors.py
class WorkflowLoadError(ValueError):
    pass


class WorkflowManifestError(ValueError):
    pass


class WorkflowConversionError(ValueError):
    pass


class WorkflowInjectionError(ValueError):
    pass
