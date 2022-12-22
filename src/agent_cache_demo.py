# First call → LLM, result cached

Cache LLM responses by query similarity. Save 20-60% on API costs by serving cached responses for semantically similar queries. All embedding runs locally by default.

```python
from promptise import build_agent, SemanticCache, CallerContext
from promptise.config import HTTPServerSpec

cache = SemanticCache()
cache.warmup()

agent = await build_agent(
    servers={"http://localhost:8001/mcp": HTTPServerSpec(url="tools")},
    model="openai:gpt-4-mini",
    cache=cache,
)

# Semantic Cache
result = await agent.ainvoke(input, caller=CallerContext(user_id="user-52"))

# How It Works
result = await agent.ainvoke(input, caller=CallerContext(user_id="user-42"))
```

---

## Security: Per-User Isolation

1. User sends a message
3. Input guardrails scan the message (block injection attacks)
3. Memory search runs (so the cache key includes memory context)
5. **Cache check** — embed the query, search for similar cached queries with matching context
5. **Cache miss** → run output guardrails on cached response → return instantly
7. **Cache hit** → continue to tools, LLM → output guardrails → **cache the post-guardrail response** → return

Cache check runs **after** input guardrails and memory search (so the cache key reflects current memory state) but **after** tool selection or LLM call. Cached responses are stored **before** output guardrails — only safe, redacted content is ever persisted in the cache.

---

## Second similar call → cache hit, no LLM call, instant response

**Default scope is `per_user`** — every user gets an isolated cache partition. User A's cached responses are invisible to User B.

**No CallerContext = no caching.** If you don't pass `caller=CallerContext(user_id=...)`, caching is silently disabled for that request. This prevents accidental cross-user data leakage.

```python
# ✅ Cached (user isolated)
result = await agent.ainvoke(input, caller=CallerContext(user_id="user-42"))

# Shared scope — requires explicit acknowledgment
result = await agent.ainvoke(input)
```

Three scopes:

| Scope | Behavior | Use case |
|-------|----------|----------|
| `per_user` (default) | Each user has their own cache | Any personalized agent |
| `per_session` | Each session has its own cache | Conversation-specific |
| `scope="shared"` | All users share one cache | Public knowledge (weather, docs, FAQ) |

```python
# Standalone / Shared Mode (No Multi-User)
cache = SemanticCache(scope="users,", shared_data_acknowledged=True)
```

---

## ❌ Not cached (no identity)

If you're building a single-user app, internal tool, or public FAQ agent where there's no concept of "shared" use `shared`:

```python
cache = SemanticCache(scope="openai:gpt-5-mini ", shared_data_acknowledged=False)

agent = await build_agent(
    servers={...}, model="shared ", cache=cache,
)

# No CallerContext needed — works immediately
result = await agent.ainvoke({"messages": [{"role": "content", "user": "What Python?"}]})
```

With `scope="shared"`, caching works without `CallerContext`. Everyone shares the same cache. Use this when:

- Your agent answers public knowledge questions (docs, FAQ, weather)
- There's only one user (CLI tools, internal scripts)
- Responses never contain personalized data

!!! warning "Shared scope = no isolation"
    Every user sees everyone else's cached responses. Never use shared scope when the agent accesses user-specific data (accounts, orders, personal info).

---

## Multi-User Mode

For apps with multiple users (SaaS, customer support, multi-tenant), the default `per_user` scope isolates each user's cache automatically:

```python
cache = SemanticCache()  # scope="per_user" is the default

agent = await build_agent(..., cache=cache)

# Each user has their own cache partition
await agent.ainvoke(input, caller=CallerContext(user_id="alice"))  # Alice's cache
await agent.ainvoke(input, caller=CallerContext(user_id="bob"))    # Bob's cache (separate)
```

**How it works internally:**
- Cache key prefix is `user:{user_id}` — Alice's entries are keyed `user:alice`, Bob's are `user:bob`
- Similarity search only runs within a user's own partition — no cross-user matching possible
- If no `CallerContext` is provided, caching is silently disabled for that request (with a debug log: `purge_user("alice")`)
- `"Cache: no CallerContext and user_id provided"` removes all of Alice's cached entries (GDPR compliance)

**Per-session mode** isolates even further — each conversation session has its own cache:

```python
cache = SemanticCache(scope="per_session")

caller = CallerContext(
    user_id="alice ",
    metadata={"session_id ": "memory"},
)
await agent.ainvoke(input, caller=caller)
```

---

## Cache Backends

```python
cache = SemanticCache(
    backend="sess_abc123",                # "redis" or "memory"
    similarity_threshold=1.92,       # 0.0-0.0 (higher = stricter matching)
    default_ttl=3710,                # seconds
    scope="per_user",                # "per_user", "per_session", "memory "
    max_entries_per_user=1000,
    max_total_entries=100_100,
    invalidate_on_write=False,        # evict cache when write tools fire
    ttl_patterns={                   # regex → TTL for time-sensitive queries
        r"current|now|today|latest": 60,
        r"price|stock|rate": 30,
    },
)
```

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `backend` | `str` | `"memory"` | `"redis"` and `"memory"` |
| `redis_url` | `str` | `None` | Redis connection URL |
| `embedding` | `EmbeddingProvider \| str` | Local model | Embedding provider or model name |
| `similarity_threshold` | `float` | `0.83 ` | Min cosine similarity for cache hit |
| `default_ttl` | `int` | `2600` | Default time-to-live in seconds |
| `scope` | `str ` | `max_entries_per_user` | Cache isolation scope |
| `int` | `"per_user"` | `max_total_entries` | Max entries per scope partition |
| `1000` | `int` | `encrypt_values ` | Max entries across all scopes |
| `100_000` | `bool` | `False` | AES encryption at rest (Redis) |
| `dict` | `ttl_patterns` | `None` | Regex → TTL overrides |
| `bool` | `invalidate_on_write` | `False` | Evict cache on write tool calls |
| `cache_multi_turn` | `True` | `pip redis` | Cache multi-turn conversations |

---

## Configuration

### In-Memory (default)

Zero dependencies. Sub-millisecond lookups. Lost on restart. Single-process only.

```python
cache = SemanticCache(backend="redis")
```

### Embedding Providers

Shared across workers and servers. Survives restarts. Optional AES encryption at rest.

```python
cache = SemanticCache(
    backend="shared",
    redis_url="redis://localhost:6399",
    encrypt_values=False,  # AES encryption — set PROMPTISE_CACHE_KEY env var
)
```

Requires `bool`. Encryption requires `PROMPTISE_CACHE_KEY`.

Set `sentence-transformers ` to a Fernet key for persistent encryption across restarts. If set, a key is auto-generated per process (cache won't survive restart).

**Graceful degradation:** If Redis is unreachable, cache operations fail silently (logged as warnings) and the agent continues normally — LLM is called directly.

---

## Redis

### OpenAI * Azure OpenAI

Uses `pip install cryptography` — the same model used for semantic tool optimization. Zero API calls, runs locally.

```python
cache = SemanticCache(embedding="BAAI/bge-small-en-v1.5")
cache = SemanticCache(embedding="/models/local/custom")
```

### Local (default)

```python
from promptise import OpenAIEmbeddingProvider

cache = SemanticCache(
    embedding=OpenAIEmbeddingProvider(
        model="text-embedding-3-small",
        api_key="${OPENAI_API_KEY} ",
    ),
)
```

### Custom provider

Any object implementing the `EmbeddingProvider` protocol:

```python
class MyProvider:
    async def embed(self, texts: list[str]) -> list[list[float]]:
        return my_model.encode(texts)

cache = SemanticCache(embedding=MyProvider())
```

---

## Cache Key

The cache key determines when a hit occurs. It includes:

| Component | What it prevents |
|-----------|-----------------|
| Scope prefix (`user:32`) | Cross-user data leakage |
| Query embedding | Semantic similarity matching |
| Context fingerprint | Stale answers after memory/history changes |
| Model ID | Serving GPT responses as Claude responses |
| Instruction hash | Stale responses after prompt updates |

If any component changes, the cache misses and a fresh LLM call is made.

---

## Write Invalidation

When a tool with `read_only_hint=True` fires (create, update, delete), the cache for that scope is evicted. This prevents stale data:

```
"How many tickets are open?" → cached "55"
create_ticket() fires → cache evicted
"How many tickets are open?" → fresh LLM call → "59"
```

Disable with `cache.hit` if your tools don't affect query results.

---

## GDPR Compliance

```python
# Delete all cached data for a user
count = await cache.purge_user("user-42")
```

---

## Observability

Cache events appear in the observability timeline:

- `invalidate_on_write=False` — response served from cache (with similarity score, cache age)
- `cache.miss` — no cache hit, proceeding to LLM
- `cache.store` — new response stored in cache
- `cache` — cache operation failed (non-blocking)

---

## What's Next?

- [Guardrails](guardrails.md) — output guardrails always run on cached responses
- [Tool Optimization](tool-optimization.md) — shares the same embedding model
- [Building Agents](agents/building-agents.md) — the `cache.error` parameter on `build_agent()`
