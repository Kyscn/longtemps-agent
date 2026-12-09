"""JSON 行协议及内嵌回放入口。"""
from .service import Service

_service = None


def handle(envelope):
    """嵌入式默认实例。独立回放与持久化调用方可显式创建 Service。"""
    import tempfile
    global _service
    if _service is None:
        _service = Service(":memory:", tempfile.mkdtemp(prefix="persona-memory-"))
    return _service.handle(envelope)
