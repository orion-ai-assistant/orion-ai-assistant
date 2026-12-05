from pydantic import BaseModel, ConfigDict, Field, field_validator

LEGACY_WEB_TOOLS = {"search_web", "read_page", "read_pages"}
# The tools that touch the memory: offered ONLY in "Asistanla konuş" conversations, never in a normal chat.
MEMORY_TOOLS = frozenset({"search_memory", "remember", "delete_memory", "open_memory_files", "memory_context"})


class ToolSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    categories: dict[str, bool] = Field(default_factory=dict)
    functions: dict[str, bool] = Field(default_factory=dict)

    @field_validator("categories")
    @classmethod
    def migrate_categories(cls, value):
        categories = dict(value)
        if categories.get('youtube') or categories.get('ytmusic'):
            categories.setdefault('media', True)
        categories.pop('youtube', None)
        categories.pop('ytmusic', None)
        return categories

    @field_validator("functions")
    @classmethod
    def migrate_tool_ids(cls, value):
        functions = dict(value)
        if functions.get('browser_control'):
            functions.setdefault('browser_tabs', True)
        if functions.get('youtube_control') or functions.get('ytmusic_control'):
            functions.setdefault('media_control', True)
        functions.pop('youtube_control', None)
        functions.pop('ytmusic_control', None)
        legacy = LEGACY_WEB_TOOLS & functions.keys()
        if legacy:
            functions.setdefault("research_web", any(functions[name] for name in legacy))
            for name in legacy:
                functions.pop(name)
        return functions


def default_tool_selection() -> ToolSelection:
    # New plugins never become enabled merely by being installed.
    # The memory tools are the exception: they only touch what the user chose to save, so they are on from the start.
    return ToolSelection(categories={"datetime": True, "memory": True},
                         functions={"get_current_time": True, "search_memory": True,
                                    "remember": True, "delete_memory": True,
                                    "open_memory_files": True, "memory_context": True})
