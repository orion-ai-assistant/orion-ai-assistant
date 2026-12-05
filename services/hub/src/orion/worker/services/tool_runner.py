import asyncio
import json
import re
from contextlib import aclosing
from dataclasses import replace
from urllib.parse import quote

from pydantic import ValidationError

from orion.contracts.tools import LEGACY_WEB_TOOLS, MEMORY_TOOLS, expand_split_tools
from orion.worker.tools._base import ToolContext
from orion.worker.tools._registry import get_registry
from orion.worker.services.tool_history import MODEL_MEDIA_KINDS

WEB_TOOLS = {"research_web", "google_ai_mode", *LEGACY_WEB_TOOLS}


def google_failure_message(result):
    return {
        'timeout': 'Google AI Mode’dan süre içinde okunabilir bir yanıt alınamadı.',
        'blocked': 'Google, CAPTCHA veya trafik engeli gösterdi.',
        'interaction_required': 'Google tarayıcıda giriş veya doğrulama istiyor.',
        'busy': 'Başka bir tarayıcı işlemi sürüyor. Tamamlandıktan sonra yeniden deneyin.',
        'verification_required': 'Tarayıcı doğrulaması gerekiyor. Ayarlar → Tarayıcı bölümünden bağlanın.',
        'not_configured': 'Mevcut tarayıcınıza bağlanmanız gerekiyor.',
        'unavailable': 'Google AI Mode bu oturumda kullanılamıyor.',
    }.get(result.get('status'), 'Google AI Mode yanıtı alınamadı.')


class ToolCancelled(Exception):
    pass


def _input_problem(tool, exc) -> str:
    """A clear, English message for the model from a pydantic/JSON validation error: which fields, what was wrong, what the
    tool wants (the input model's `usage_hint`)."""
    if isinstance(exc, ValidationError):
        parts = []
        for error in exc.errors():
            where = ".".join(str(p) for p in error.get("loc", ())) or "arguments"
            parts.append(f"{where}: {error.get('msg')}")
        detail = "; ".join(parts)
    else:
        detail = f"the arguments are not valid JSON ({exc})"
    hint = getattr(tool.input_model, "usage_hint", "")
    return (f"Invalid arguments for {tool.id}: {detail}. Nothing was executed; call it again with corrected arguments."
            + (f" {hint}" if hint else ""))


def google_direct_text(answer, result=None, *, answer_format=None):
    def escape(text):
        return re.sub(r'([\\`*_{}\[\]<>])', r'\\\1', text)
    answer_format = answer_format or (result or {}).get('answer_format', 'text')
    text = '**Google AI Mode**\n\n' + (answer if answer_format == 'markdown' else escape(answer))
    if result:
        if result.get('sources'):
            text += '\n\n**Kaynaklar**\n\n' + '\n'.join(
                '- [' + escape(source.get('title') or source['url']) + '](<' +
                quote(source['url'], safe=':/?&=%#@+;,-._~') + '>)' for source in result['sources'])
    return text


async def stream_tool_answer(tool, arguments, context):
    """Coalesce page snapshots; closing the consumer also cancels its browser task."""
    snapshots = asyncio.Queue(maxsize=1)

    async def emit(text):
        if snapshots.full():
            snapshots.get_nowait()
        snapshots.put_nowait(text)

    task = asyncio.create_task(execute_tool(tool, arguments, replace(context, emit_answer=emit)))
    try:
        while not task.done():
            await asyncio.wait({task}, timeout=.05)
            if not snapshots.empty():
                yield 'answer', snapshots.get_nowait()
        if not snapshots.empty():
            yield 'answer', snapshots.get_nowait()
        yield 'result', task.result()
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def execute_tool(tool, arguments, context):
    """Only async, cooperative handlers; cancellation never retries a handler."""
    if await context.cancelled():
        raise ToolCancelled()
    args = tool.input_model.model_validate_json(arguments)  # ValidationError: nothing ran (the runner explains it).
    task = asyncio.create_task(tool.handler(args, context))
    try:
        async with asyncio.timeout(tool.timeout_seconds):
            while True:
                ready, _ = await asyncio.wait({task}, timeout=0.05)
                if ready:
                    result = json.dumps(task.result(), ensure_ascii=False, allow_nan=False)
                    return json.loads(result)
                if await context.cancelled():
                    raise ToolCancelled()
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


class ToolConversation:
    def __init__(self, context, enabled, assistant: bool = False):  # Memory tools only when the caller says it is "Asistanla konuş".
        self.context = context
        self.enabled = set(expand_split_tools(enabled))  # A job queued before add_memory was split still names it.
        if not assistant:  # Memory belongs to "Asistanla konuş" only: a normal chat never gets a memory tool.
            self.enabled.difference_update(MEMORY_TOOLS)
        if self.enabled & {'youtube_control', 'ytmusic_control'}:
            self.enabled.difference_update({'youtube_control', 'ytmusic_control'})
            self.enabled.add('media_control')
        # Queued jobs can still contain the old catalog IDs after an upgrade.
        if self.enabled & LEGACY_WEB_TOOLS:
            self.enabled.difference_update(LEGACY_WEB_TOOLS)
            self.enabled.add("research_web")
        self.transcript = []
        self.activity = []
        self.final_content = ""
        self.direct_tool_call_id = None
        self.rounds = 0
        self.research_used = False
        self.failed_tools = set()
        self.tools_tokens = 0  # Estimated tokens of the tool schemas the LAST request carried (the token breakdown).
        self.opened_memory = set()  # Files (sha256) this turn already attached for the model (no second copy).

    async def stream(self, messages, settings, stop_checker, stream_fn):
        registry = get_registry()
        unknown = self.enabled - registry.tools.keys()
        if unknown:
            raise RuntimeError(f"Tools no longer installed: {', '.join(sorted(unknown))}")
        context = ToolContext(self.context.user_id, self.context.chat_id, self.context.turn_id, stop_checker)
        prefix = ""
        seen_ids = set()
        while not await stop_checker():
            schemas = [registry.tools[name].schema() for name in sorted(self.enabled)
                       if name not in self.failed_tools and not (self.research_used and name in WEB_TOOLS)]
            calls = []
            round_content = ""
            kwargs = {"stop_checker": stop_checker}
            if schemas:
                kwargs["tools"] = schemas
            from orion.kernel.memory import estimate_tokens
            self.tools_tokens = estimate_tokens(json.dumps(schemas, ensure_ascii=False, default=str)) if schemas else 0
            async with aclosing(stream_fn(messages, settings, **kwargs)) as stream:
                async for kind, value in stream:
                    if kind == "tool_calls":
                        calls = json.loads(value)
                    elif kind == "tool_delta":
                        continue
                    elif kind == "content":
                        round_content += value
                        self.final_content = round_content
                        yield kind, value
                    elif kind == "content_snapshot":
                        round_content = value
                        self.final_content = round_content
                        yield kind, prefix + value
                    else:
                        # A multi-request turn is timed by the worker, not the last request.
                        if kind != "metrics" or self.rounds == 0:
                            yield kind, value
            if await stop_checker():
                return
            if not calls:
                if not round_content.strip():
                    # No text and no tool call: a provider that cut the reply short (Gemini's malformed function call
                    # arrives like this) must not look like a finished, silent turn.
                    raise RuntimeError("Model boş yanıt verdi: ne metin ne araç çağrısı geldi. "
                                       "Sağlayıcı yanıtı yarıda kesmiş olabilir; tekrar deneyin.")
                return
            self.rounds += 1
            max_rounds = getattr(settings, "max_tool_rounds", 32)
            max_calls = getattr(settings, "max_tool_calls", 64)
            if self.rounds > max_rounds or len(seen_ids) + len(calls) > max_calls:
                raise RuntimeError(f"Tool limit exceeded ({max_rounds} rounds / {max_calls} calls)")
            if len({call['id'] for call in calls}) != len(calls):
                raise RuntimeError("Repeated tool call ID in one response")
            # Some model backends reuse IDs on the next response. Give those
            # calls unique transcript IDs before sending their tool results.
            occupied_ids = seen_ids | {call['id'] for call in calls}
            for index, call in enumerate(calls):
                if call['id'] in seen_ids:
                    original = call['id']
                    replacement = f'{original}_{self.rounds}_{index}'
                    while replacement in occupied_ids:
                        replacement += '_'
                    call['id'] = replacement
                    occupied_ids.add(replacement)
            seen_ids.update(call["id"] for call in calls)
            assistant = {"role": "assistant", "content": round_content or None, "tool_calls": calls}
            messages.append(assistant)
            self.transcript.append(assistant)
            self.final_content = ""
            cancelled = False
            google_failure = None
            google_direct_result = None
            round_media = []
            for call in calls:
                function = call["function"]
                name, arguments = function["name"], function["arguments"]
                item = {"call_id": call["id"], "name": name,
                        "label": registry.tools[name].name if name in registry.tools else name,
                        "arguments": arguments, "status": "running", "turn_id": context.turn_id}
                self.activity.append(item)
                yield "tool_call", json.dumps(item)
                google_preview = None
                media_refs = None
                # False until a handler is started: only a call that may have had side effects blocks a retry.
                started = False
                uncertain = False
                try:
                    if google_failure:
                        raise ValueError("Google AI Mode failed; further web calls were skipped")
                    if cancelled or await stop_checker():
                        raise ToolCancelled()
                    if name in self.failed_tools:
                        raise ValueError('This tool previously failed or has an uncertain result in this turn; automatic retry is disabled')
                    if name not in self.enabled or name not in registry.tools:
                        raise ValueError("Tool is not enabled or registered")
                    if self.research_used and name in WEB_TOOLS:
                        raise ValueError("Research is complete for this request. Answer from the existing sources "
                                         "or explain missing evidence; do not call web tools again.")
                    if name in {"research_web", "google_ai_mode"}:
                        self.research_used = True
                    started = True
                    if name == 'google_ai_mode' and settings.google_ai_direct_stream:
                        async with aclosing(stream_tool_answer(registry.tools[name], arguments, context)) as updates:
                            async for update, value in updates:
                                if update == 'answer':
                                    google_preview = value
                                    self.final_content = google_direct_text(value, answer_format='markdown')
                                    yield 'content_snapshot', prefix + round_content + self.final_content
                                else:
                                    result = value
                        google_direct_result = result
                    else:
                        result = await execute_tool(registry.tools[name], arguments, context)
                        # Files a tool opened for the model (open_memory_files): references, never in the JSON.
                        media_refs = result.pop('_model_media', None) if isinstance(result, dict) else None
                        # The files themselves for the user: shown under this turn like attachments (references).
                        shown = result.pop('_show_user', None) if isinstance(result, dict) else None
                        if shown:
                            item['media'] = shown
                    if name == 'google_ai_mode' and settings.google_ai_direct_stream and not (
                            result.get('status') in ('ok', 'partial') and result.get('answer')):
                        google_failure = google_failure_message(result) + ' normal web aramasına geçilmedi.'
                        item.update(status="error", result=result)
                    else:
                        item.update(status="completed", result=result)
                    if (name == 'media_control' and len(calls) == 1
                            and json.loads(arguments).get('action') == 'seek'
                            and result.get('status') not in ('ok', 'ambiguous')):
                        item['status'] = 'error'
                except ToolCancelled:
                    cancelled = True
                    if name == 'google_ai_mode' and google_preview:
                        item.update(status="cancelled", result={
                            "status": "partial", "provider": "google_ai_mode",
                            "answer": google_preview, "answer_format": "markdown",
                            "cancelled": True,
                            "message": "Google AI Mode was stopped before the answer completed. Sources were not collected.",
                        })
                        self.direct_tool_call_id = call["id"]
                    else:
                        item.update(status="cancelled", result={"error": {"type": "cancelled", "message": "Tool execution cancelled"}})
                except ValidationError as exc:
                    # The arguments were refused before the handler ran: nothing executed, a corrected call is allowed.
                    started = False
                    item.update(status="error", result={"error": {
                        "type": "ValidationError", "message": _input_problem(registry.tools[name], exc)[:2000]}})
                except Exception as exc:
                    uncertain = True  # Raised mid-run: its side effects are unknown.
                    item.update(status="error", result={"error": {"type": type(exc).__name__, "message": str(exc)[:2000] or "Tool timed out"}})
                outcome = item.get('result')
                if item['status'] == 'completed' and isinstance(outcome, dict) and (
                    outcome.get('error') or outcome.get('status') in {'failed', 'error', 'timeout', 'unknown'}
                ):
                    item['status'] = 'error'
                # Only an uncertain result blocks a retry: a crash or a timeout mid-run. A tool that answered with its own
                # {"error": ...} refused cleanly (nothing done), so a corrected call is allowed.
                if item['status'] == 'error' and started and (uncertain or (isinstance(outcome, dict) and outcome.get(
                        'status') in {'timeout', 'unknown'})):
                    self.failed_tools.add(name)
                result_message = {"role": "tool", "tool_call_id": call["id"],
                                  "content": json.dumps(item["result"], ensure_ascii=False)}
                if media_refs and item['status'] == 'completed':
                    # Opened again in this same turn: already attached above, not a second copy.
                    # Keyed by content (sha256): the same bytes under another memory row are the same file.
                    def key(ref):
                        return ref.get('source') or ref.get('media_id')
                    fresh = [ref for ref in media_refs if key(ref) not in self.opened_memory]
                    repeated = sorted({ref.get('memory_id') for ref in media_refs if key(ref) in self.opened_memory})
                    if repeated and isinstance(item.get('result'), dict):
                        item['result']['already_open'] = [
                            *item['result'].get('already_open', []),
                            *({"id": m, "note": "Just opened earlier in this answer; look at it there."}
                              for m in repeated)]
                        for shown in item.get('media') or []:
                            if shown.get('memory_id') in repeated:
                                shown['already'] = True
                        result_message["content"] = json.dumps(item["result"], ensure_ascii=False)
                    self.opened_memory.update(key(ref) for ref in fresh)
                    media_refs = fresh
                if media_refs and item['status'] == 'completed':
                    # Kept with the chat: model_history shows them again on every later turn.
                    result_message["media_refs"] = media_refs
                    # Documents and files the model cannot take are kept only to know they were opened.
                    round_media.extend(ref for ref in media_refs if ref.get('kind') in MODEL_MEDIA_KINDS)
                messages.append(result_message)
                self.transcript.append(result_message)
                yield "tool_result", json.dumps(item)
            if round_media:
                from orion.kernel.media_store import hydrate_model_media
                from orion.worker.services.tool_history import media_message
                messages.extend(await hydrate_model_media(context.chat_id, [media_message(round_media)]))
            if google_direct_result and google_direct_result.get('status') in ('ok', 'partial') and google_direct_result.get('answer'):
                self.final_content = google_direct_text(google_direct_result['answer'], google_direct_result)
                self.direct_tool_call_id = next(
                    entry['call_id'] for entry in self.activity
                    if entry['name'] == 'google_ai_mode' and entry['result'] is google_direct_result)
                yield 'content_snapshot', prefix + round_content + self.final_content
                return
            if cancelled or await stop_checker():
                return
            if google_failure:
                self.final_content = google_failure
                yield 'content_snapshot', prefix + round_content + self.final_content
                return
            prefix += round_content
            self.final_content = ""
