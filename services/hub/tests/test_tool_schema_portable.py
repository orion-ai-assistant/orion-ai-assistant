import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from orion.contracts.settings import RuntimeSettings
from orion.worker.services.tool_runner import ToolConversation
from orion.worker.tools._registry import get_registry
from orion.worker.tools.memory import tools as memory_tools

PY_KEYWORDS = {"in", "from", "is", "not", "and", "or", "class", "def", "for", "if", "as", "with", "lambda", "global"}


def walk(node, path=()):
    if isinstance(node, dict):
        yield path, node
        for key, value in node.items():
            yield from walk(value, path + (key,))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from walk(value, path + (index,))


class PortableSchemaTests(unittest.TestCase):
    def test_no_tool_schema_has_null_branches_titles_null_defaults_or_keyword_argument_names(self):
        for name, tool in get_registry().tools.items():
            schema = tool.schema()["function"]["parameters"]
            self.assertNotIn("$defs", json.dumps(schema), name)
            for path, node in walk(schema):
                if "properties" in node:
                    self.assertFalse(PY_KEYWORDS & set(node["properties"]), (name, path))
                    continue
                self.assertFalse("title" in node and isinstance(node["title"], str), (name, path))
                self.assertIsNot(node.get("default", 1), None, (name, path))
                for option in node.get("anyOf") or []:
                    self.assertNotEqual(option.get("type"), "null", (name, path))

    def test_only_the_new_argument_names_are_accepted(self):
        new = memory_tools.MemorySearchInput.model_validate(
            {"collections": ["me"], "when": {"start": "2022", "end": "2022"}})
        self.assertEqual(new.collections, ["me"])
        self.assertEqual((new.when.start, new.when.end), ("2022", "2022"))
        self.assertIsNone(memory_tools.MemorySearchInput().when)
        for old in ({"in": ["me"]}, {"when": {"from": "2022", "to": "2022"}}):
            with self.assertRaises(ValueError):
                memory_tools.MemorySearchInput.model_validate(old)


class EmptyAnswerTests(unittest.IsolatedAsyncioTestCase):
    def conversation(self):
        return ToolConversation(SimpleNamespace(user_id="u", chat_id="c", turn_id="t"), [])

    async def test_a_reply_with_no_text_and_no_tool_call_is_an_error_not_a_silent_stop(self):
        async def silent(*args, **kwargs):
            yield "thinking", "I'll call get_current_time"
        with self.assertRaisesRegex(RuntimeError, "boş yanıt"):
            async for _ in self.conversation().stream([], RuntimeSettings(), AsyncMock(return_value=False), silent):
                pass

    async def test_a_reply_with_text_finishes_normally(self):
        async def talks(*args, **kwargs):
            yield "content", "Merhaba"
        got = [e async for e in self.conversation().stream([], RuntimeSettings(), AsyncMock(return_value=False), talks)]
        self.assertEqual(got, [("content", "Merhaba")])
