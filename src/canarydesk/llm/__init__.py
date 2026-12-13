from canarydesk.llm.base import Generation, GenerationError, Generator

__all__ = ["Generation", "GenerationError", "Generator", "make_generator"]


def make_generator(provider: str) -> Generator:
    if provider == "offline":
        from canarydesk.llm.offline import OfflineGenerator

        return OfflineGenerator()
    if provider == "claude":
        from canarydesk.llm.claude import ClaudeGenerator

        return ClaudeGenerator()
    raise ValueError(f"unknown provider '{provider}' (use 'offline' or 'claude')")
