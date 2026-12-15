"""Context arithmetic shared by route-check, `auto` and (as a copy) the LiteLLM hook (F21).

The hook runs inside the LiteLLM container and cannot import `melli`, so litellm/custom_callbacks.py carries an identical copy of
estimate_prompt/out_tokens/margin/fits. tests/test_context.py checks that both give the same numbers. Change both together."""
import json

CHARS_PER_TOKEN = 3.5
MSG_OVERHEAD = 4            # role, separators: a few tokens per message
IMAGE_TOKENS = 800          # an image part counts flat (its base64 data says nothing about tokens)
MIN_OUT = 1024              # F21.2: less room than this for the answer -> the request is too big
DEFAULT_CTX = 8000          # F21.4: context of a deployment whose server tells us nothing (phones/OlliteRT, Ollama, plain OpenAI servers)
OUT_KEYS = ("max_tokens", "max_completion_tokens", "max_output_tokens")


def _part_chars(p) -> tuple[int, int]:
    """-> (characters, flat tokens) of one content part in the OpenAI, Anthropic or Responses shape"""
    if isinstance(p, str):
        return len(p), 0
    if not isinstance(p, dict):
        return 0, 0
    t = p.get("type")
    if t in ("image_url", "image", "input_image", "input_audio", "file", "input_file", "document"):
        return 0, IMAGE_TOKENS
    n = 0
    for k in ("text", "thinking", "output", "refusal"):
        v = p.get(k)
        if isinstance(v, str):
            n += len(v)
    if t in ("tool_use", "function_call"):
        n += len(str(p.get("name") or "")) + len(_dump(p.get("input") if "input" in p else p.get("arguments")))
    if t == "tool_result" or "content" in p:
        c, f = _content_chars(p.get("content"))
        return n + c, f
    return n, 0


def _content_chars(c) -> tuple[int, int]:
    if c is None:
        return 0, 0
    if isinstance(c, str):
        return len(c), 0
    if isinstance(c, list):
        n = f = 0
        for p in c:
            a, b = _part_chars(p)
            n += a; f += b
        return n, f
    if isinstance(c, dict):
        return _part_chars(c)
    return len(str(c)), 0


def _dump(v) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    try:
        return json.dumps(v, default=str, ensure_ascii=False)
    except Exception:
        return str(v)


def estimate_prompt(data) -> int:
    """Prompt tokens without the answer (F21.1): messages (str or parts), system, instructions, Responses `input`, tool definitions
    and tool calls, plus a few tokens per message. ~3.5 characters per token; never throws on odd input."""
    if not isinstance(data, dict):
        return 0
    chars = flat = msgs = 0
    items = []
    for key in ("messages", "input"):
        v = data.get(key)
        if isinstance(v, list):
            items += v
        elif isinstance(v, str):
            chars += len(v); msgs += 1
    for m in items:
        msgs += 1
        if isinstance(m, str):
            chars += len(m)
            continue
        if not isinstance(m, dict):
            continue
        if "content" in m:
            a, b = _content_chars(m.get("content"))
        else:
            a, b = _part_chars(m)                   # Responses items without content: function_call, function_call_output
        chars += a; flat += b
        for tc in m.get("tool_calls") or []:
            if isinstance(tc, dict):
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                chars += len(str(fn.get("name") or "")) + len(_dump(fn.get("arguments")))
    for key in ("system", "instructions", "prompt"):          # prompt: legacy /v1/completions (str or list of str)
        a, b = _content_chars(data.get(key))
        chars += a; flat += b
    tools = data.get("tools")
    if isinstance(tools, list) and tools:
        chars += len(_dump(tools))
    return int(chars / CHARS_PER_TOKEN) + flat + MSG_OVERHEAD * msgs


def out_tokens(data) -> int:
    """the answer length the client asked for (0 = not set)"""
    if not isinstance(data, dict):
        return 0
    for k in OUT_KEYS:
        try:
            v = int(data.get(k) or 0)
        except (TypeError, ValueError):
            v = 0
        if v > 0:
            return v
    return 0


def margin(have: int) -> int:
    """reserve between prompt + answer and the context end, for estimate errors (F21.2)"""
    return max(256, int(have * 0.02))


def fits(prompt: int, have, out: int = MIN_OUT) -> bool:
    """does a deployment with context `have` hold this prompt plus `out` answer tokens (with reserve)?"""
    if not have:
        return True
    return prompt + max(int(out or 0), 0) + margin(int(have)) <= int(have)


def effective_ctx(loaded, loaded_context, context_length) -> int:
    """Context a deployment really has (F21.4): the loaded context, else the model's maximum as the backend reports it,
    else the cautious default."""
    if loaded and loaded_context:
        return int(loaded_context)
    if context_length:
        return int(context_length)
    return DEFAULT_CTX
